"""Build the hand-labelled dedup fixture for a session from its per-frame results (read-only).

The labels are the GROUPS below: occurrence indices (in capture order, story screens only) that are
the same line although their text differs (typing fragments), plus SPLIT: identical texts that are
different lines (two speakers). Every other set of identical texts is one line. Each line's expected
text is the longest occurrence (or TEXT_FROM); `complete` is False for fragments whose finished text was never captured.
Labelled by reading all 342 occurrences of triangle_strategy/20261201_234633 (2026-12-03, draft:
spot-check before relying on it).
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from gametext.cli import STORY_SCREENS  # noqa: E402
from gametext.dedup import norm  # noqa: E402
from gametext.store import Store  # noqa: E402

SESSION = ROOT.parent / "sessions" / "triangle_strategy" / "20261201_234633"
GROUPS = [(28, 29), (30, 32), (33, 34), (36, 37), (47, 48), (49, 50), (51, 52), (56, 57), (59, 60), (62, 63),
          (70, 71), (119, 120), (122, 123), (127, 128, 129, 147), (135, 138), (219, 220), (269, 270),
          (271, 273), (277, 278, 279, 280, 281), (297, 298), (301, 302)]
SPLIT = [(34, 125)]       # ありがとう。 from セレノア and from フレデリカ
TEXT_FROM = {297: 297}    # 298 is 297's finished sentence glued to the next line's start: 297 is the text
INCOMPLETE = {22, 23, 38, 55, 61, 121, 221, 274, 276, 303, 341,       # never finished on screen
              30, 32, 62, 63}


def main():
    s = Store(SESSION, readonly=True)
    occ = []
    for file, t, screen, lines in s.ordered_results():
        if screen in STORY_SCREENS:
            occ += [{"file": file, "idx": k, "t": t, "speaker": ln["speaker"], "japanese": ln["japanese"]}
                    for k, ln in enumerate(lines)]
    parent = list(range(len(occ)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    split_of = {i: g for g, pair in enumerate(SPLIT) for i in pair}
    first = {}
    for i, o in enumerate(occ):
        key = (norm(o["japanese"]), None)
        if i in split_of or any(norm(occ[j]["japanese"]) == key[0] for pair in SPLIT for j in pair):
            key = (key[0], o["speaker"])                 # split identical text by speaker
        if key in first:
            parent[find(i)] = find(first[key])
        else:
            first[key] = i
    for g in GROUPS:
        for i in g[1:]:
            parent[find(i)] = find(g[0])
    groups = {}
    for i in range(len(occ)):
        groups.setdefault(find(i), []).append(i)
    lines = []
    for root in sorted(groups, key=lambda r: min(groups[r])):
        members = groups[root]
        best = next((TEXT_FROM[i] for i in members if i in TEXT_FROM), None)
        if best is None:
            best = max(members, key=lambda i: (len(norm(occ[i]["japanese"])), -i))
        speakers = [occ[i]["speaker"] for i in members if occ[i]["speaker"] not in ("", "???", "？？？")]
        lines.append({"text": occ[best]["japanese"], "speaker": max(set(speakers), key=speakers.count) if speakers else "",
                      "complete": not all(i in INCOMPLETE for i in members),
                      "occurrences": [[occ[i]["file"], occ[i]["idx"]] for i in members]})
    out = ROOT / "data" / f"dedup_triangle_strategy__{SESSION.name}.json"
    out.write_text(json.dumps({"session": str(SESSION.relative_to(ROOT.parent)), "occurrences": len(occ),
                               "lines": lines}, ensure_ascii=False, indent=1))
    print(f"{len(occ)} occurrences -> {len(lines)} lines ({sum(not l['complete'] for l in lines)} incomplete) -> {out}")


if __name__ == "__main__":
    main()
