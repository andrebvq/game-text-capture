"""Turn per-frame extractions into a clean list of lines.

Capture is deliberately eager, so the same line arrives several times: half typed, complete,
repeated after a menu, read slightly differently. Lines are merged at the text level:
  * a line that is the start of a later one (still typing) is replaced by the longer one
  * an identical or near-identical line seen recently is merged, keeping the longest reading
  * a line still marked incomplete after merging (its finished version was never captured)
    is dropped unless asked for
Order follows the first time each line appeared.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

WINDOW = 40            # how many recent distinct lines a new one is compared with
SIMILAR = 0.85         # ratio above which two readings count as the same line

_SPACE = re.compile(r"[\s　]+")


def norm(text: str) -> str:
    t = _SPACE.sub("", text)
    return t.replace("…", "...").replace("‥", "..").replace("！", "!").replace("？", "?")


def _same_or_partial(new: str, old: str) -> bool:
    if new == old:
        return True
    if min(len(new), len(old)) >= 2 and (old.startswith(new) or new.startswith(old)):
        return True
    return SequenceMatcher(None, new, old).ratio() >= SIMILAR


def merge_lines(entries: list[dict]) -> list[dict]:
    """entries: dicts with t, file, screen, speaker, japanese, reading, english (capture order)."""
    out: list[dict] = []
    for e in entries:
        n = norm(e["japanese"])
        if not n:
            continue
        for k in range(len(out) - 1, max(-1, len(out) - 1 - WINDOW), -1):
            if _same_or_partial(n, out[k]["_norm"]):
                kept = out[k]
                kept["frames"] += 1
                if len(n) > len(kept["_norm"]):          # longer = more complete; keep its text
                    kept.update({key: e[key] for key in ("speaker", "japanese", "reading", "english", "file")},
                                _norm=n)
                    kept["complete"] = e.get("complete", 1)
                elif len(n) == len(kept["_norm"]) and e.get("complete", 1):
                    kept["complete"] = 1
                break
        else:
            out.append({**e, "_norm": n, "frames": 1})
    for o in out:
        o.pop("_norm")
    return out


def session_lines(store, screens: set[str] | None = None, keep_incomplete: bool = False) -> list[dict]:
    entries = []
    for file, t, screen, lines in store.ordered_results():
        if screens and screen not in screens:
            continue
        entries.extend({"t": t, "file": file, "screen": screen, **ln} for ln in lines)
    merged = merge_lines(entries)
    return merged if keep_incomplete else [m for m in merged if m.get("complete", 1)]
