"""The evaluation metric itself: it must rank a trigger that captures each finished line above a
fixed-interval timer with the same number of captures (the old hit-window metric gave the timer
a perfect score, assessment R1-03)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
from score import interval_hits, interval_timer, score, timer_baseline  # noqa: E402

# 30 lines: each types for 1 s, then stays complete for 1.5 s, 4 s apart.
EVENTS = [{"start": 4.0 * i, "complete": 4.0 * i + 1.0, "end": 4.0 * i + 2.5} for i in range(30)]
DURATION = 120.0


def test_good_trigger_beats_same_count_timer():
    good = [e["complete"] + 0.4 for e in EVENTS]               # one capture per finished line
    s = score(EVENTS, good)
    assert s["complete"] == 30 and s["partial_fires"] == 0
    assert timer_baseline(EVENTS, len(good), DURATION) < 25


def test_mid_typing_captures_are_counted_not_rewarded():
    early = [e["start"] + 0.5 for e in EVENTS]
    s = score(EVENTS, early)
    assert s["complete"] == 0 and s["partial_fires"] == 30 and s["partial_only"] == 30


def test_lines_up_too_briefly_are_reported_separately():
    short = [{"start": 0.0, "complete": 1.0, "end": 1.2}]
    assert score(short, [])["too_short"] == 1 and score(short, [])["never"] == 0


def test_old_hit_window_metric_saturates_for_a_timer():
    intervals = [(e["start"], e["end"]) for e in EVENTS]
    assert interval_timer(intervals, 30, DURATION, before=6, after=3.5) == 30     # perfect, means nothing
    assert interval_hits(intervals, np.array([]), before=6, after=3.5) == 0
