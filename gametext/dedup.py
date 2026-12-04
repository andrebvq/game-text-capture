"""Turn per-frame extractions into a clean list of lines.

Capture is deliberately eager, so the same line arrives several times: half typed, complete,
repeated in a backlog, read slightly differently. Each output line keeps every occurrence behind
it, and occurrences are joined only when they are clearly the same line:

  * identical text (any time later, e.g. in a backlog), unless two different speakers said it
  * typing: a shorter text that the longer one continues, at the same position on screen, shown
    shortly before it (the shorter one unfinished, or the longer one a finished sentence)
  * joined: a finished sentence captured together with the first characters of the next one
  * near-identical readings (one or two characters differ) of a line of 8+ characters with the
    same digits, seen recently
  * contained: a finished sentence found whole inside a longer line of the same speaker, shown within
    a few seconds of it in other frames (a bubble transcribed sentence by sentence in one frame, whole in another);
    the shorter line is dropped

Two entries from the same frame are never joined (they are different lines on one screen).
The text of a line is the one most occurrences agree on (ties: the longest); reading, English and
file come from an occurrence with that text, the speaker and screen from the majority. A line is
`complete` if any occurrence of its chosen text was complete; fragments whose finished version was
never captured are kept, marked incomplete, unless dropped on request.
Order follows the first time each line appeared.
"""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

WINDOW = 40            # near-identical readings are compared with this many recent lines
SIMILAR = 0.85         # ratio above which two readings count as the same line
MIN_SIMILAR_LEN = 8    # shorter lines are only joined when identical or typing
TYPING_GAP = 10.0      # seconds: a fragment and the text it grows into are shown close together
MIN_CONTAINED_LEN = 4  # shorter texts may be separate lines that happen to recur inside a longer one

_SPACE = re.compile(r"[\s　]+")
_DIGITS = re.compile(r"\d+")
_FINISHED = tuple("。．.!?！？…」』）)〜～♪")
_ANY_SPEAKER = {"", "???", "？？？"}


def norm(text: str) -> str:
    t = _SPACE.sub("", text)
    return t.replace("…", "...").replace("‥", "..").replace("！", "!").replace("？", "?")


def _speakers_compatible(a: str, b: str) -> bool:
    return a in _ANY_SPEAKER or b in _ANY_SPEAKER or a == b


def _finished(o: dict) -> bool:
    return bool(o.get("complete", 1)) and o["_norm"].endswith(_FINISHED)


def _continues(short: dict, long: dict) -> str | None:
    """'typing' if `long` is `short` typed further, 'joined' if `long` is the finished `short` plus the
    start of the next sentence, else None."""
    if (len(short["_norm"]) >= len(long["_norm"]) or not long["_norm"].startswith(short["_norm"])
            or short["file"] == long["file"] or short.get("idx") != long.get("idx")
            or not (0 <= long["t"] - short["t"] <= TYPING_GAP)
            or not _speakers_compatible(short["speaker"], long["speaker"])):
        return None
    if not _finished(short) or _finished(long):
        return "typing"
    return "joined"


def _similar(a: dict, b: dict) -> bool:
    x, y = a["_norm"], b["_norm"]
    return (min(len(x), len(y)) >= MIN_SIMILAR_LEN and _DIGITS.findall(x) == _DIGITS.findall(y)
            and SequenceMatcher(None, x, y).ratio() >= SIMILAR)


class _Line:
    def __init__(self, occ: dict):
        self.occ = [occ]
        self.norms = {occ["_norm"]}
        self.files = {occ["file"]}
        self.speaker = occ["speaker"]       # first named speaker, for compatibility checks
        self.joined: set[str] = set()       # norms that are a finished line plus the next one's start

    def add(self, occ: dict, joined: bool = False) -> None:
        self.occ.append(occ)
        self.norms.add(occ["_norm"])
        self.files.add(occ["file"])
        if self.speaker in _ANY_SPEAKER:
            self.speaker = occ["speaker"]
        if joined:
            self.joined.add(occ["_norm"])

    def accepts_speaker(self, s: str) -> bool:
        return _speakers_compatible(self.speaker, s)

    def result(self) -> dict:
        counts = Counter(o["_norm"] for o in self.occ)
        # Candidates for the line's text: not a fragment that a longer occurrence continues, and not
        # a finished line glued to the next line's start.
        def is_fragment(n):
            return any(m != n and m.startswith(n) and not any(_finished(o) for o in self.occ if o["_norm"] == n)
                       for m in counts)
        cands = [n for n in counts if not is_fragment(n) and n not in self.joined] or list(counts)
        best = max(cands, key=lambda n: (counts[n], len(n), -min(i for i, o in enumerate(self.occ)
                                                                  if o["_norm"] == n)))
        chosen = next(o for o in self.occ if o["_norm"] == best)
        speakers = Counter(o["speaker"] for o in self.occ if o["speaker"] not in _ANY_SPEAKER)
        screens = Counter(o["screen"] for o in self.occ)
        first = self.occ[0]
        return {
            "t": chosen["t"], "first_seen": first["t"], "screen": screens.most_common(1)[0][0],
            "speaker": speakers.most_common(1)[0][0] if speakers else chosen["speaker"],
            "japanese": chosen["japanese"], "reading": chosen["reading"], "english": chosen["english"],
            "complete": int(any(o.get("complete", 1) for o in self.occ if o["_norm"] == best)),
            "frames": len(self.files), "variants": len(cands), "file": chosen["file"],
            "occurrences": [(o["file"], o.get("idx")) for o in self.occ],
            "_occ": [(o["file"], o["t"], o["_norm"]) for o in self.occ],
        }


def _at_sentence_boundary(short: str, long: str) -> bool:
    """`short` is a finished sentence found in `long` where a sentence starts and ends."""
    if not short.endswith(_FINISHED):
        return False
    start = long.find(short)
    while start != -1:
        end = start + len(short)
        if (start == 0 or long[:start].endswith(_FINISHED)) and \
                (end == len(long) or not long[end:].startswith(_FINISHED)):
            return True
        start = long.find(short, start + 1)
    return False


def _drop_contained(results: list[dict]) -> list[dict]:
    """Drop a line that is a whole sentence of a longer line of a compatible speaker, seen within
    TYPING_GAP seconds of it but never on a frame that shows the longer text (two lines on one
    screen are distinct)."""
    norms = [norm(r["japanese"]) for r in results]
    keep = []
    for i, r in enumerate(results):
        n = norms[i]

        def inside(j):
            if j == i or len(norms[j]) <= len(n) or not _at_sentence_boundary(n, norms[j]) \
                    or not _speakers_compatible(r["speaker"], results[j]["speaker"]):
                return False
            long_occ = [(f, t) for f, t, m in results[j]["_occ"] if n in m]
            long_files = {f for f, _ in long_occ}
            return all(f not in long_files for f, _, _ in r["_occ"]) and \
                any(abs(t - u) <= TYPING_GAP for _, t, _ in r["_occ"] for _, u in long_occ)

        if len(n) < MIN_CONTAINED_LEN or not any(inside(j) for j in range(len(results))):
            keep.append(r)
    for r in results:
        r.pop("_occ")
    return keep


def merge_lines(entries: list[dict]) -> list[dict]:
    """entries: dicts with t, file, idx (position in its frame), screen, speaker, japanese, reading,
    english, complete (in capture order). Returns one dict per distinct line."""
    lines: list[_Line] = []
    by_norm: dict[str, list[_Line]] = {}
    for e in entries:
        o = {**e, "_norm": norm(e["japanese"])}
        if not o["_norm"]:
            continue
        target, joined = None, False
        # 1. identical text, any time earlier (most recent line first)
        for line in reversed(by_norm.get(o["_norm"], [])):
            if o["file"] not in line.files and line.accepts_speaker(o["speaker"]):
                target = line
                break
        # 2. typing / joined, with occurrences shown just before
        if target is None:
            for line in reversed(lines[-WINDOW:]):
                if o["file"] in line.files or not line.accepts_speaker(o["speaker"]):
                    continue
                for prev in reversed(line.occ):
                    how = _continues(prev, o) or _continues(o, prev)
                    if how:
                        target = line
                        if how == "joined":
                            if len(o["_norm"]) > len(prev["_norm"]):
                                joined = True                   # o is the glued one
                            else:
                                line.joined.add(prev["_norm"])  # the glued one came first
                        break
                if target:
                    break
        # 3. near-identical reading of a recent line
        if target is None:
            for line in reversed(lines[-WINDOW:]):
                if (o["file"] not in line.files and line.accepts_speaker(o["speaker"])
                        and any(_similar(o, prev) for prev in line.occ)):
                    target = line
                    break
        if target is None:
            target = _Line(o)
            lines.append(target)
        else:
            target.add(o, joined=joined)
        by_norm.setdefault(o["_norm"], [])
        if target not in by_norm[o["_norm"]]:
            by_norm[o["_norm"]].append(target)
    return _drop_contained([line.result() for line in lines])


def session_lines(store, screens: set[str] | None = None, keep_incomplete: bool = True) -> list[dict]:
    entries = []
    for file, t, screen, lines in store.ordered_results():
        if screens and screen not in screens:
            continue
        entries.extend({"t": t, "file": file, "idx": k, "screen": screen, **ln} for k, ln in enumerate(lines))
    merged = merge_lines(entries)
    return merged if keep_incomplete else [m for m in merged if m["complete"]]
