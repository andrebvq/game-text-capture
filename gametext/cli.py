"""Command line.

  gametext capture --game shinchan            watch the game, save a frame whenever the screen settles
  gametext extract SESSION --batch            send new frames to Claude (Batch API, half price)
  gametext extract SESSION --collect [--wait] store results of finished batches
  gametext extract SESSION --direct 5         try a few frames right away (normal price)
  gametext extract SESSION                    show progress and cost so far
  gametext lines SESSION [--out lines.csv]    clean, de-duplicated list of lines
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from pathlib import Path

from .capture import run_capture
from .config import find_profile, load_profile


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="gametext")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="watch a game window and save frames when the screen settles")
    cap.add_argument("--game", required=True, help="profile name in games/ or path to a .toml")
    cap.add_argument("--out", default="sessions", help="output root (default: ./sessions)")
    cap.add_argument("--trace", action="store_true", help="log per-frame change values to trace.csv for tuning")
    cap.add_argument("--record", action="store_true", help="also save a lossless low-res stream for offline tuning")
    cap.add_argument("--quiet", action="store_true")

    ext = sub.add_parser("extract", help="transcribe captured frames with Claude")
    ext.add_argument("session", type=Path, help="session folder, e.g. sessions/shinchan/20261201_225645")
    ext.add_argument("--batch", action="store_true", help="submit all frames not yet done as one batch")
    ext.add_argument("--collect", action="store_true", help="store results of submitted batches")
    ext.add_argument("--wait", action="store_true", help="with --collect: poll until batches finish")
    ext.add_argument("--direct", type=int, metavar="N", help="send N frames now, one by one")
    ext.add_argument("--max-attempts", type=int, default=3)
    ext.add_argument("--key-file", type=Path, help="file holding the API key (default: $ANTHROPIC_API_KEY)")

    lin = sub.add_parser("lines", help="export the de-duplicated lines of a session")
    lin.add_argument("session", type=Path)
    lin.add_argument("--out", type=Path, help="CSV path (default: <session>/lines.csv)")
    lin.add_argument("--all-screens", action="store_true", help="include menu/other text, not just story text")
    lin.add_argument("--keep-incomplete", action="store_true",
                     help="keep lines captured mid-typing whose finished version was never captured")

    args = parser.parse_args(argv)
    if args.command == "capture":
        profile = load_profile(find_profile(args.game))
        run_capture(profile, Path(args.out), trace=args.trace, record=args.record, quiet=args.quiet)
    elif args.command == "extract":
        _extract(args)
    elif args.command == "lines":
        _lines(args)


def _extract(args) -> None:
    import anthropic

    from .extract import collect_batch, cost, run_direct, submit_batch
    from .store import Store

    store = Store(args.session)
    if args.batch or args.collect or args.direct:
        if args.key_file:
            os.environ["ANTHROPIC_API_KEY"] = args.key_file.expanduser().read_text().strip()
        client = anthropic.Anthropic()
        profile = load_profile(find_profile(args.session.parent.name))
        if args.direct:
            run_direct(client, profile, store, store.todo(args.max_attempts, limit=args.direct))
        if args.batch:
            files = store.todo(args.max_attempts)
            if files:
                print(f"Submitting {len(files)} frames as a batch...", flush=True)
                print(f"  batch id: {submit_batch(client, profile, store, files)}")
            else:
                print("Nothing to submit.")
        if args.collect:
            while True:
                pending = [b for b in store.open_batches() if not collect_batch(client, store, b)]
                if not pending or not args.wait:
                    break
                time.sleep(60)
    c = store.counts()
    print(f"Frames: {sum(c.values())} total | " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
    for via, (n, i, o) in store.usage().items():
        print(f"  {via}: {n} results, {i:,} input / {o:,} output tokens")
    print(f"  cost so far: ${cost(store):.2f}")
    if store.open_batches():
        print(f"  open batches: {', '.join(store.open_batches())} (run with --collect)")


STORY_SCREENS = {"dialogue", "backlog", "narration", "tutorial", "title_card", "other_text"}


def _lines(args) -> None:
    from .dedup import session_lines
    from .store import Store

    lines = session_lines(Store(args.session), None if args.all_screens else STORY_SCREENS,
                          keep_incomplete=args.keep_incomplete)
    out = args.out or args.session / "lines.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["t", "screen", "speaker", "japanese", "reading", "english",
                                          "complete", "frames", "file"])
        w.writeheader()
        w.writerows(lines)
    print(f"{len(lines)} lines -> {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
