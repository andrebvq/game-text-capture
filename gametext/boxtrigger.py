"""Game-agnostic text-box trigger: the default capture trigger.

A text box is a mass of near-identical pixels, anywhere on screen, that
  1. comes and goes: a flat region that stays put with unchanging contents for a long time is
     interface (HUD bar, frame border), learned while running, no per-game setting;
  2. contains text: small sharp marks that a median filter removes;
  3. finishes: its contents stop changing (typing done; looping animations ignored) -> save once.
Works on frames ~320 px wide; the live loop resizes each frame to that width."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage as ndi


@dataclass
class BoxParams:
    width: int = 320          # analysis width
    median: int = 5           # erases text strokes, keeps flat panels flat
    flat_grad: float = 8.0    # max neighbour difference inside a flat area (after the median)
    min_area: float = 0.02    # a box covers at least this fraction of the screen
    min_fill: float = 0.75    # filled area / bounding box: compact, not a sprawling background
    max_std: float = 15.0     # colour spread inside the flat area: rejects textured skies, walls
    ink_diff: float = 40.0    # a pixel is ink if it differs from the median-filtered image by this
    min_ink: int = 20         # ink pixels needed to count as text (empty boxes, flat skies have none)
    pixel_diff: float = 25.0  # a pixel changed if it moved by this much
    still_pixels: int = 4     # the box is still while fewer pixels than this change per tick
    still_time: float = 1.0   # seconds the box must stay still before saving (games pause mid-line)
    typing_ticks: int = 3     # a box seen before is saved again only after changing this many ticks in a row
    new_pixels: int = 10      # box content must differ from the last save in this many pixels
    ui_time: float = 30.0     # a region whose contents never change for this long is interface
    loop_time: float = 2.0    # a change that matches anything shown in the box this recently is a
                              # looping animation (blinking "next" arrow), not new text
    wait_others: float = 2.0  # a finished box waits up to this long for other boxes still changing
                              # (two bubbles that finish a moment apart give one save, not two)
    recent_saves: int = 20    # skip a save whose boxes all look like those of one of the last N saves


@dataclass
class Box:
    bbox: tuple                 # x0, y0, x1, y1 in analysis pixels
    mask: np.ndarray
    ink: int


@dataclass
class _Track:
    bbox: tuple
    content: np.ndarray
    first: float
    last_change: float
    still_since: float | None
    saved_content: np.ndarray | None = None
    last_seen: float = 0.0
    run: int = 0              # consecutive ticks with changing contents
    typed: bool = True        # new box, or contents typed since the last save
    history: list = field(default_factory=list)   # (t, content) seen in the last loop_time seconds


def find_boxes(frame: np.ndarray, p: BoxParams) -> list[Box]:
    a = frame.astype(np.float32)
    if a.shape[1] != p.width:
        from PIL import Image
        h = round(a.shape[0] * p.width / a.shape[1])
        a = np.asarray(Image.fromarray(frame).resize((p.width, h), Image.BOX), dtype=np.float32)
    m = ndi.median_filter(a, size=(p.median, p.median, 1))
    g = np.zeros(a.shape[:2], np.float32)
    g[:, :-1] = np.abs(np.diff(m, axis=1)).max(2)
    g[:-1] = np.maximum(g[:-1], np.abs(np.diff(m, axis=0)).max(2))
    flat = g < p.flat_grad
    lab, n = ndi.label(flat)
    if not n:
        return []
    sizes = ndi.sum(flat, lab, range(1, n + 1))
    ink_all = np.abs(a - m).max(2) > p.ink_diff
    boxes = []
    for k in np.nonzero(sizes >= p.min_area * flat.size)[0]:
        comp = lab == k + 1
        filled = ndi.binary_fill_holes(ndi.binary_closing(comp, iterations=1))
        ys, xs = np.nonzero(filled)
        bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
        if filled.sum() / ((bbox[2] - bbox[0]) * (bbox[3] - bbox[1])) < p.min_fill:
            continue
        if m[comp].std(0).max() > p.max_std:
            continue
        ink = int((ink_all & filled & ~comp).sum())
        if ink < p.min_ink:
            continue
        boxes.append(Box(bbox, filled, ink))
    return boxes


def _changed(a: np.ndarray, b: np.ndarray, p: BoxParams) -> int:
    return int((np.abs(a - b) > p.pixel_diff).sum())


def _iou(a, b) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


class BoxTrigger:
    def __init__(self, p: BoxParams | None = None):
        self.p = p or BoxParams()
        self.tracks: list[_Track] = []
        self.saved: list[list[tuple]] = []      # (bbox, content) of the boxes in each recent save

    def update(self, frame: np.ndarray, t: float) -> dict:
        """Returns {"fire": bool, "boxes": n, "ui": n}."""
        p = self.p
        gray = frame.astype(np.float32).mean(2)
        if gray.shape[1] != p.width:
            from PIL import Image
            h = round(gray.shape[0] * p.width / gray.shape[1])
            gray = np.asarray(Image.fromarray(gray).resize((p.width, h), Image.BOX))
        boxes = find_boxes(frame, p)
        new_tracks, ready, ui = [], [], 0
        for b in boxes:
            tr = next((tr for tr in self.tracks if _iou(tr.bbox, b.bbox) > 0.6), None)
            if tr is None:
                x0, y0, x1, y1 = b.bbox
                tr = _Track(b.bbox, gray[y0:y1, x0:x1], t, t, None)
            else:
                x0, y0, x1, y1 = tr.bbox            # compare the same area every frame
                content = gray[y0:y1, x0:x1]
                tr.history = [(ht, h) for ht, h in tr.history if t - ht <= p.loop_time]
                if all(_changed(content, h, p) >= p.still_pixels for _, h in tr.history):
                    tr.last_change, tr.still_since = t, None
                    tr.run += 1
                    if tr.run >= p.typing_ticks:
                        tr.typed = True         # text being typed, not an interface label flipping
                else:
                    tr.run = 0
                    if tr.still_since is None:
                        tr.still_since = t
                tr.content = content
            if not tr.history or tr.history[-1][0] != t:
                tr.history.append((t, tr.content))
            if tr in new_tracks:
                continue
            content = tr.content
            tr.last_seen = t
            new_tracks.append(tr)
            if t - tr.last_change > p.ui_time:          # unchanged for long: interface, not dialogue
                ui += 1
                continue
            if tr.still_since is not None and t - tr.still_since >= p.still_time and tr.typed:
                if tr.saved_content is None or tr.saved_content.shape != content.shape or \
                        _changed(content, tr.saved_content, p) >= p.new_pixels:
                    ready.append(tr)
        live = [tr for tr in new_tracks if t - tr.last_change <= p.ui_time]
        fire = False
        if ready:
            busy = any(tr.still_since is None for tr in live)
            waited = t - min(tr.still_since for tr in ready) - p.still_time
            if not busy or waited >= p.wait_others:
                sig = [(tr.bbox, tr.content.copy()) for tr in live]
                fire = not any(self._same(sig, old) for old in self.saved)
                if fire and p.recent_saves > 0:
                    self.saved = (self.saved + [sig])[-p.recent_saves:]
                for tr in ready:
                    tr.saved_content = tr.content.copy()
                    tr.typed = False
        # a box missed for a moment (detector flicker) keeps its state for a second
        self.tracks = new_tracks + [tr for tr in self.tracks if tr not in new_tracks and t - tr.last_seen < 1.0]
        return {"fire": fire, "boxes": len(boxes), "ui": ui}

    def _same(self, sig: list[tuple], old: list[tuple]) -> bool:
        """Every box now on screen shows what a box of an earlier save showed."""
        return bool(sig) and all(
            any(_iou(b, ob) > 0.6 and c.shape == oc.shape and _changed(c, oc, self.p) < self.p.new_pixels
                for ob, oc in old)
            for b, c in sig)


class LiveBoxTrigger:
    """Adapter for the capture loop: takes the full-resolution frame, returns a TickResult."""

    def __init__(self, p: BoxParams | None = None):
        self.trig = BoxTrigger(p)
        self.last = None

    def update_frame(self, frame: np.ndarray, t: float):
        from PIL import Image

        from .trigger import TickResult
        w = self.trig.p.width
        small = np.asarray(Image.fromarray(np.ascontiguousarray(frame)).resize(
            (w, round(frame.shape[0] * w / frame.shape[1])), Image.BOX))
        r = self.trig.update(small, t)
        return TickResult(diff=float(r["boxes"]), novel_cells=r["boxes"], looping_cells=r["ui"],
                          moving=False, fire=r["fire"], skipped_same=False)

    def discard_capture(self) -> None:
        pass
