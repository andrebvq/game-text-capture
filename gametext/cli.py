"""Command line.

  gametext capture --game shinchan            watch the game, save a frame whenever the screen settles
  gametext extract SESSION --batch            send new frames to Claude (Batch API, half price)
  gametext extract SESSION --collect [--wait] store results of finished batches
  gametext extract SESSION --direct 5         try a few frames right away (normal price)
  gametext extract SESSION                    show progress and cost so far
  gametext lines SESSION [--out lines.csv]    clean, de-duplicated list of lines
  gametext replay SESSION [--set k=v ...]     re-run the trigger over a --record recording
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


def _positive_int(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def _session_dir(path: Path) -> Path:
    if not (path / "captures.jsonl").exists():
        sys.exit(f"{path} is not a capture session (no captures.jsonl)")
    return path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="gametext")
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="watch a game window and save frames when a text box settles")
    cap.add_argument("--game", required=True, help="profile name in games/ or path to a .toml")
    cap.add_argument("--out", default="sessions", help="output root (default: ./sessions)")
    cap.add_argument("--trace", action="store_true", help="log per-frame change values to trace.csv for tuning")
    cap.add_argument("--record", action="store_true", help="also save a lossless low-res stream for offline tuning")
    cap.add_argument("--quiet", action="store_true", help="don't print a line for every saved frame")
    cap.add_argument("--box", action="store_true",
                     help="save when a text box's contents stop changing (the default; kept for old commands)")
    cap.add_argument("--stability", action="store_true",
                     help="use the older trigger: save whenever the whole screen settles")
    cap.add_argument("--hotkey", nargs="?", const="F9", metavar="KEY",
                     help="save a frame only when you press KEY (default F9) instead of automatically")

    ext = sub.add_parser("extract", help="transcribe captured frames with Claude")
    ext.add_argument("session", type=Path, help="session folder, e.g. sessions/shinchan/20261201_225645")
    ext.add_argument("--batch", action="store_true", help="submit all frames not yet done as one batch")
    ext.add_argument("--collect", action="store_true", help="store results of submitted batches")
    ext.add_argument("--wait", action="store_true", help="with --collect: poll until batches finish")
    ext.add_argument("--direct", type=_positive_int, metavar="N", help="send N frames now, one by one")
    ext.add_argument("--max-attempts", type=int, default=3)
    ext.add_argument("--key-file", type=Path, help="file holding the API key (default: $ANTHROPIC_API_KEY)")
    ext.add_argument("--errors", action="store_true", help="list frames that failed or are missing, with errors")

    lin = sub.add_parser("lines", help="export the de-duplicated lines of a session")
    lin.add_argument("session", type=Path)
    lin.add_argument("--out", type=Path, help="CSV path (default: <session>/lines.csv)")
    lin.add_argument("--all-screens", action="store_true",
                     help="include menus, HUD labels and frames without text (default: story screens only)")
    lin.add_argument("--drop-incomplete", action="store_true",
                     help="leave out lines captured mid-typing whose finished version was never captured "
                          "(by default they are exported with complete=0)")

    rep = sub.add_parser("replay", help="re-run the trigger over a session recorded with --record")
    rep.add_argument("session", type=Path)
    rep.add_argument("--set", action="append", default=[], metavar="SETTING=VALUE",
                     help="change a trigger setting (repeatable), e.g. --set pre_change=true")
    rep.add_argument("--blank", type=float, help="treat frames darker than this as blank, like capture does")
    rep.add_argument("--trigger", choices=("box", "stability"),
                     help="trigger to replay (default: the one the session was captured with)")
    rep.add_argument("--out", type=Path, help="write the capture times as JSON")

    args = parser.parse_args(argv)
    if args.command == "capture":
        profile_path = find_profile(args.game)
        if args.hotkey:
            if args.trace or args.record:
                parser.error("--trace and --record only apply to automatic capture, not --hotkey")
            from .hotkey import HotkeyError
            from .manual import run_hotkey_capture
            try:
                run_hotkey_capture(load_profile(profile_path), Path(args.out), args.hotkey,
                                   profile_path=profile_path.resolve())
            except HotkeyError as exc:
                sys.exit(f"Error: {exc}")
            return
        if args.box and args.stability:
            sys.exit("Error: --box and --stability are two different triggers; pick one")
        run_capture(load_profile(profile_path), Path(args.out), trace=args.trace, record=args.record,
                    quiet=args.quiet, profile_path=profile_path.resolve(), box=not args.stability)
    elif args.command == "extract":
        _extract(args)
    elif args.command == "lines":
        _lines(args)
    elif args.command == "replay":
        _replay(args)


def _extract(args) -> None:
    import anthropic

    from .extract import AccountError, collect_batch, run_direct, submit_batch
    from .session import session_profile
    from .store import Store

    store = Store(_session_dir(args.session))
    if store.bad_index_lines:
        print(f"Warning: skipped {store.bad_index_lines} unreadable line(s) in captures.jsonl", file=sys.stderr)
    if args.batch or args.collect or args.direct:
        if args.key_file:
            os.environ["ANTHROPIC_API_KEY"] = args.key_file.expanduser().read_text().strip()
        client = anthropic.Anthropic()
        profile = session_profile(args.session)
        try:
            if args.direct:
                run_direct(client, profile, store, store.todo(args.max_attempts, limit=args.direct))
            if args.batch:
                files = store.todo(args.max_attempts)
                if files:
                    print(f"Submitting {len(files)} frames...", flush=True)
                    try:
                        submit_batch(client, profile, store, files)
                    except anthropic.APIError as exc:
                        print(f"Batch submission failed: {type(exc).__name__}: {exc}\n"
                              "Batches already created above are recorded; the remaining frames stay "
                              "queued for the next --batch run.", file=sys.stderr)
                else:
                    print("Nothing to submit.")
            if args.collect:
                while True:
                    pending = []
                    for b in store.open_batches():
                        try:
                            if not collect_batch(client, store, b):
                                pending.append(b)
                        except (anthropic.APIConnectionError, anthropic.RateLimitError,
                                anthropic.InternalServerError) as exc:
                            print(f"  batch {b}: could not reach the API ({type(exc).__name__}); "
                                  "will try again", file=sys.stderr)
                            pending.append(b)
                    if not pending or not args.wait:
                        break
                    time.sleep(60)
        except AccountError as exc:
            print(f"Stopped: the API rejected the key or account, or it has no credit ({exc}). Frames were not counted as "
                  "failed attempts; fix the key and run again.", file=sys.stderr)
            _summary(store, args.max_attempts)
            sys.exit(1)
    _summary(store, args.max_attempts)
    if args.errors:
        for file, status, attempts, error in store.errors():
            print(f"  {file}  {status}  attempts={attempts}  {error}")


def _summary(store, max_attempts: int) -> None:
    from .extract import cost

    c = store.counts()
    print(f"Frames: {sum(c.values())} total | " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
    gave_up = store.gave_up(max_attempts)
    if gave_up:
        print(f"  gave up on {len(gave_up)} frame(s) after {max_attempts} attempts "
              "(see --errors; raise --max-attempts to retry)")
    if c.get("missing"):
        print(f"  {c['missing']} frame file(s) missing (see --errors)")
    for via, (n, i, o) in store.usage().items():
        print(f"  {via}: {n} results, {i:,} input / {o:,} output tokens")
    print(f"  cost so far: ${cost(store):.2f}")
    if store.open_batches():
        print(f"  open batches: {', '.join(store.open_batches())} (run with --collect)")


STORY_SCREENS = {"dialogue", "backlog", "narration", "tutorial", "title_card", "other_text"}


def _lines(args) -> None:
    from .dedup import session_lines
    from .store import Store

    lines = session_lines(Store(_session_dir(args.session), readonly=True),
                          None if args.all_screens else STORY_SCREENS, keep_incomplete=not args.drop_incomplete)
    out = args.out or args.session / "lines.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["t", "first_seen", "screen", "speaker", "japanese", "reading", "english",
                                          "complete", "frames", "variants", "file"], extrasaction="ignore")
        w.writeheader()
        w.writerows(lines)
    print(f"{len(lines)} lines -> {out}", file=sys.stderr)


def _replay(args) -> None:
    import dataclasses
    import json

    from .replay import recorded_box_params, recorded_params, recorded_trigger, replay_box, replay_many

    which = args.trigger or recorded_trigger(args.session)
    params = recorded_box_params(args.session) if which == "box" else recorded_params(args.session)
    names = {f.name for f in dataclasses.fields(params)}
    for item in args.set:
        key, eq, value = item.partition("=")
        if not eq or key not in names:
            sys.exit(f"Unknown {which} trigger setting '{key}'")
        cur = getattr(params, key)
        val = value.lower() in ("1", "true", "yes") if isinstance(cur, bool) else type(cur)(value)
        params = dataclasses.replace(params, **{key: val})
    if which == "box":
        r = replay_box(args.session, params)
        print(f"box trigger: {r['n_ticks']} ticks over {r['duration']:.0f} s: {len(r['fires'])} captures")
        if args.out:
            args.out.write_text(json.dumps({"trigger": "box", "params": dataclasses.asdict(params), **r}))
        return
    r = replay_many(args.session, {"replay": params}, blank_brightness=args.blank)["replay"]
    print(f"{r['n_ticks']} ticks over {r['duration']:.0f} s: {len(r['fires'])} captures "
          f"({len(r['pre_change'])} pre-change), {len(r['blank'])} blank")
    if args.out:
        args.out.write_text(json.dumps({"params": dataclasses.asdict(params), **{k: r[k] for k in
                                        ("fires", "pre_change", "blank", "n_ticks", "duration")}}))


if __name__ == "__main__":
    main()
