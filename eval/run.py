"""Replay a recorded session through trigger variants and score them against ground truth.

    python eval/run.py sessions/triangle_strategy/20261201_234633 --oracle triangle_strategy \
        --variant head --variant fixes:noise_reset_ticks=3,fire_on_pending=0,pre_change=1

A variant is NAME or NAME:setting=value,...; settings are TriggerParams fields and start from the
session's recorded settings (session.json) or the defaults. All variants share one decoding pass.
Results go to stdout as a Markdown table (and --json for the raw numbers).
"""
from __future__ import annotations

import argparse
import dataclasses
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT))

from score import interval_hits, interval_timer, score, timer_baseline  # noqa: E402

from gametext.replay import recorded_params, replay_many  # noqa: E402
from gametext.trigger import TriggerParams  # noqa: E402


def parse_variant(spec: str, base: TriggerParams) -> tuple[str, TriggerParams]:
    name, _, sets = spec.partition(":")
    types = {f.name: f.type for f in dataclasses.fields(TriggerParams)}
    changes = {}
    for item in filter(None, sets.split(",")):
        k, v = item.split("=")
        if k not in types:
            raise SystemExit(f"unknown trigger setting {k}")
        cur = getattr(base, k)
        changes[k] = (v.lower() in ("1", "true", "yes")) if isinstance(cur, bool) else type(cur)(v)
    return name, dataclasses.replace(base, **changes)


def events_for(oracle: str, session: Path) -> list[dict]:
    cache = ROOT / "data" / f"{oracle}__{session.name}.events.json"
    if cache.exists():
        return json.loads(cache.read_text())
    mod = importlib.import_module(f"oracles.{oracle}")
    print(f"building {oracle} line events for {session} (one decoding pass)...", file=sys.stderr)
    events = mod.build(session)
    cache.write_text(json.dumps(events, indent=0))
    return events


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", type=Path)
    ap.add_argument("--oracle", required=True, help="module in eval/oracles (triangle_strategy, shinchan)")
    ap.add_argument("--variant", action="append", default=[], help="NAME[:setting=value,...] (repeatable)")
    ap.add_argument("--defaults", action="store_true",
                    help="start variants from TriggerParams() instead of the session's recorded settings")
    ap.add_argument("--blank", type=float, default=None,
                    help="treat frames darker than this as blank, as the live loop does (default: count every fire)")
    ap.add_argument("--json", type=Path, help="write raw results here")
    args = ap.parse_args(argv)

    base = TriggerParams() if args.defaults else recorded_params(args.session)
    variants = dict(parse_variant(v, base) for v in (args.variant or ["head"]))
    res = replay_many(args.session, variants, blank_brightness=args.blank)
    oracle = importlib.import_module(f"oracles.{args.oracle}")
    rows = {}
    if hasattr(oracle, "build"):
        events = events_for(args.oracle, args.session)
        print(f"\n{args.session}: {len(events)} line events, {next(iter(res.values()))['duration']:.0f} s\n")
        print("| variant | captures | pre-change | complete lines | same-count timer | lead over timer "
              "| mid-typing captures | never captured | too short | latency median / p90 s |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for name, r in res.items():
            s = score(events, r["fires"])
            tb = timer_baseline(events, len(r["fires"]), r["duration"])
            rows[name] = {**{k: v for k, v in s.items() if k != "latencies"}, "timer": tb,
                          "pre_change": len(r["pre_change"]), "blank": len(r["blank"]), "fires": r["fires"]}
            print(f"| {name} | {len(r['fires'])} | {len(r['pre_change'])} | {s['complete']}/{len(events)} "
                  f"| {tb:.0f} | {s['complete'] - tb:+.0f} | {s['partial_fires']} | {s['never']} "
                  f"| {s['too_short']} | {s['latency_median']:.2f} / {s['latency_p90']:.2f} |")
    else:
        lines = oracle.LINES
        print(f"\n{args.session}: {len(lines)} coarse labels (see eval/oracles/{args.oracle}.py: "
              "saturated, only flags variants worse than the timer)\n")
        print("| variant | captures | pre-change | hits | same-count timer |")
        print("|---|---|---|---|---|")
        for name, r in res.items():
            h = interval_hits(lines, r["fires"])
            tb = interval_timer(lines, len(r["fires"]), r["duration"])
            rows[name] = {"hits": h, "timer": tb, "captures": len(r["fires"]),
                          "pre_change": len(r["pre_change"]), "fires": r["fires"]}
            print(f"| {name} | {len(r['fires'])} | {len(r['pre_change'])} | {h}/{len(lines)} | {tb:.0f} |")
    if args.json:
        args.json.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
