"""Score the dedup merge against a hand-labelled fixture (eval/make_dedup_fixture.py).

    python eval/dedup_eval.py                  # HEAD b025d08's merge vs the current one

Per algorithm: output lines; wrong merges (distinct lines joined into one); missed merges (one line
exported more than once); lines lost (a labelled line's text appears in no output line); wrong text
(an output line's text isn't the text of the line most of its occurrences belong to); out of order.
"""
import json
import subprocess
import sys
import types
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from gametext.cli import STORY_SCREENS  # noqa: E402
from gametext.dedup import merge_lines, norm  # noqa: E402
from gametext.store import Store  # noqa: E402


def head_merge_with_provenance(entries):
    """b025d08's merge_lines, plus a record of which occurrences each output line absorbed.
    Checked against the real b025d08 code (loaded from git) below."""
    src = subprocess.run(["git", "show", "b025d08:gametext/dedup.py"], cwd=ROOT.parent,
                         capture_output=True, text=True, check=True).stdout
    old = types.ModuleType("dedup_b025d08")
    exec(src, old.__dict__)
    out = []
    for e in entries:
        n = old.norm(e["japanese"])
        if not n:
            continue
        for k in range(len(out) - 1, max(-1, len(out) - 1 - old.WINDOW), -1):
            if old._same_or_partial(n, out[k]["_norm"]):
                kept = out[k]
                kept["occurrences"].append((e["file"], e["idx"]))
                if len(n) > len(kept["_norm"]):
                    kept.update({key: e[key] for key in ("speaker", "japanese", "reading", "english", "file")},
                                _norm=n)
                break
        else:
            out.append({**e, "_norm": n, "occurrences": [(e["file"], e["idx"])]})
    real = old.merge_lines([{k: v for k, v in e.items()} for e in entries])
    assert [o["japanese"] for o in out] == [o["japanese"] for o in real], "provenance copy diverges from b025d08"
    return out


def evaluate(output, fixture):
    where = {(f, i): k for k, line in enumerate(fixture["lines"]) for f, i in line["occurrences"]}
    texts = [norm(line["text"]) for line in fixture["lines"]]
    wrong = missed = wrong_text = 0
    seen_in = Counter()
    order = []
    for o in output:
        ids = [where[tuple(x)] for x in o["occurrences"]]
        distinct = sorted(set(ids))
        wrong += len(distinct) - 1
        for k in distinct:
            seen_in[k] += 1
        main = Counter(ids).most_common(1)[0][0]
        wrong_text += norm(o["japanese"]) != texts[main]
        shown = [k for k in distinct if texts[k] == norm(o["japanese"])]
        order.append(shown[0] if shown else main)        # the line whose text this row shows
    missed = sum(c - 1 for c in seen_in.values())
    out_texts = {norm(o["japanese"]) for o in output}
    lost = [fixture["lines"][k]["text"] for k, t in enumerate(texts) if t not in out_texts]
    out_of_order = sum(1 for a, b in zip(order, order[1:]) if b < a)
    details = []
    for o in output:
        ids = [where[tuple(x)] for x in o["occurrences"]]
        main = Counter(ids).most_common(1)[0][0]
        if len(set(ids)) > 1 or norm(o["japanese"]) != texts[main]:
            details.append(f"{o['japanese']!r} <- " + " + ".join(repr(fixture['lines'][k]['text']) for k in sorted(set(ids))))
    for k, c in seen_in.items():
        if c > 1:
            details.append(f"split x{c}: {fixture['lines'][k]['text']!r}")
    return {"details": details, "lines": len(output), "wrong_merges": wrong, "missed_merges": missed, "lost": len(lost),
            "wrong_text": wrong_text, "out_of_order": out_of_order, "lost_lines": lost}


def main():
    fixture = json.loads((ROOT / "data" / "dedup_triangle_strategy__20261201_234633.json").read_text())
    store = Store(ROOT.parent / fixture["session"], readonly=True)
    entries = []
    for file, t, screen, lines in store.ordered_results():
        if screen in STORY_SCREENS:
            entries += [{"t": t, "file": file, "idx": k, "screen": screen, **ln} for k, ln in enumerate(lines)]
    print(f"{fixture['session']}: {len(entries)} occurrences, {len(fixture['lines'])} labelled lines\n")
    print("| merge | lines out | wrong merges | missed merges | lines lost | wrong text | out of order |")
    print("|---|---|---|---|---|---|---|")
    res = {}
    for name, fn in [("b025d08", head_merge_with_provenance), ("current", merge_lines)]:
        r = evaluate(fn([dict(e) for e in entries]), fixture)
        res[name] = r
        print(f"| {name} | {r['lines']} | {r['wrong_merges']} | {r['missed_merges']} | {r['lost']} "
              f"| {r['wrong_text']} | {r['out_of_order']} |")
    if "-v" in sys.argv:
        for name, r in res.items():
            print(f"\n{name}:\n  " + "\n  ".join(r["details"]))
    for name, r in res.items():
        if r["lost_lines"]:
            print(f"\n{name} lost: " + " / ".join(r["lost_lines"]))
    return res


if __name__ == "__main__":
    main()
