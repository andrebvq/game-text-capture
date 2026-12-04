"""Find moments a capture may have missed: stretches of a recording where the screen held still
for a while but nothing was saved. Look at the contact sheet to see which ones hold dialogue.

    python eval/still_gaps.py sessions/fft/20261204_171614                 # against the live saves
    gametext replay sessions/fft/20261204_171614 --out /tmp/r.json
    python eval/still_gaps.py sessions/fft/20261204_171614 --fires /tmp/r.json   # against a replay

Writes still_gaps_<session>.png in the current folder (or --out; the session itself is never
changed) and prints one line per gap. A gap that looks like the previous one (the same picture
held, broken up by a small movement) is listed once.
Needs a session captured with --record.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from gametext.replay import iter_recording  # noqa: E402

PIXEL = 25          # a pixel changed if it moved by this much
STILL = 30          # the screen is still while fewer pixels than this change per tick
MIN_STILL = 1.0     # seconds of stillness worth a look
NEAR = (0.3, 1.5)   # a save from this long before the stretch to this long after it covers it
SAME = 300          # a gap differing from the previous one in fewer pixels is the same picture
TILE = (402, 224)


def still_stretches(session: Path):
    """Yield (start, end, rgb, gray) for every stretch of at least MIN_STILL seconds."""
    start, prev, prev_rgb, t_prev = None, None, None, None
    for t, rgb in iter_recording(session):
        g = rgb.mean(2).astype(np.float32)
        still = prev is not None and prev.shape == g.shape and int((np.abs(g - prev) > PIXEL).sum()) < STILL
        if still and start is None:
            start = (t_prev, prev_rgb)
        elif not still:
            if start is not None and t_prev - start[0] >= MIN_STILL:
                yield start[0], t_prev, start[1], prev
            start = None
        prev, prev_rgb, t_prev = g, rgb, t
    if start is not None and t_prev - start[0] >= MIN_STILL:
        yield start[0], t_prev, start[1], prev


def gaps(session: Path, saves: list[float]) -> list[tuple]:
    out, last = [], None
    for a, b, rgb, g in still_stretches(session):
        if any(a - NEAR[0] <= s <= b + NEAR[1] for s in saves):
            last = g
            continue
        if last is not None and last.shape == g.shape and int((np.abs(g - last) > PIXEL).sum()) < SAME:
            continue
        out.append((a, b, rgb))
        last = g
    return out


def sheet(found: list[tuple], path: Path, cols: int = 5) -> None:
    w, h = TILE
    rows = max(1, (len(found) + cols - 1) // cols)
    im = Image.new("RGB", (cols * w, rows * h))
    d = ImageDraw.Draw(im)
    for k, (a, b, rgb) in enumerate(found):
        x, y = (k % cols) * w, (k // cols) * h
        im.paste(Image.fromarray(rgb).resize(TILE), (x, y))
        d.rectangle([x, y, x + 100, y + 12], fill="black")
        d.text((x + 2, y), f"{k}  {a:.0f}-{b:.0f}s", fill="yellow")
    im.save(path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("session", type=Path)
    ap.add_argument("--fires", type=Path, help="replay output (gametext replay --out) to check instead of the live saves")
    ap.add_argument("--out", type=Path, help="contact sheet path (default: ./still_gaps_<session>.png)")
    args = ap.parse_args()
    if args.fires:
        saves = json.loads(args.fires.read_text())["fires"]
    else:
        saves = [json.loads(line)["t"] for line in (args.session / "captures.jsonl").open() if line.strip()]
    found = gaps(args.session, saves)
    out = args.out or Path(f"still_gaps_{args.session.resolve().name}.png")
    sheet(found, out)
    for k, (a, b, _) in enumerate(found):
        print(f"{k:3d}  {a:7.1f} - {b:7.1f} s")
    print(f"{len(found)} still stretches with no save -> {out}")


if __name__ == "__main__":
    main()
