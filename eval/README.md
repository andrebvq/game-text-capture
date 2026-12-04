# Evaluation (development only)

Nothing in `gametext/` depends on this folder. The ground truth here is game-specific; the tool
itself stays game-agnostic.

## Older stability trigger: when to capture

This section is about the `--stability` trigger, the default before the text-box trigger. Three
fixes for it are available as profile settings, off by default:

```toml
[capture.trigger]
pre_change = true          # also save the frame just before a big change (text up too briefly to settle)
noise_reset_ticks = 3      # after a fade or scene change, forget what was "background noise"
fire_on_pending = false    # don't capture on the first frame of a change
```

On the Triangle Strategy recording they capture 123 of 201 lines complete instead of 100 (a timer
with the same number of captures gets 87–89), for about 17% more frames.

```bash
.venv/bin/python eval/run.py sessions/triangle_strategy/20261201_234633 --oracle triangle_strategy --defaults \
    --variant head --variant fixes:pre_change=1,noise_reset_ticks=3,fire_on_pending=0
```

- Replays a `capture --record` recording through each variant (one decoding pass for all).
- `oracles/triangle_strategy.py` derives line events (appeared, finished typing, cleared) from the
  speech bubble's ink; the events are cached in `data/`.
- Columns: captures; complete lines (captured at least once after typing finished); the same
  count for a fixed-interval timer with as many captures (mean of 6 start offsets); the lead over
  that timer; captures made mid-typing; lines never captured; lines whose finished text was up
  too briefly for any stability rule; latency after typing finished.
- `--blank 8` drops dark frames the way the live loop does; without it every capture counts.
- `oracles/shinchan.py` has only coarse 3-second labels: a same-count timer scores 51/51 there,
  so it can show a variant is worse than chance but cannot rank variants.
- `data/reference_fires.json` holds the b025d08 trigger's capture times on both recordings;
  `GAMETEXT_REPLAY_TESTS=1 pytest tests/test_replay_reference.py` checks replays still match.

Accept a trigger change only if complete lines rise faster than the timer's do for the extra captures.

## Dedup: merging lines

```bash
.venv/bin/python eval/dedup_eval.py -v
```

Scores the b025d08 merge and the current one against `data/dedup_triangle_strategy__*.json`,
hand-labelled from all 342 per-frame story lines (179 distinct lines; built by
`make_dedup_fixture.py`, which lists every judgement). Draft labels: spot-check before relying on them.

## Missed lines: still stretches with no save

```bash
.venv/bin/gametext replay sessions/fft/20261204_001551 --out /tmp/fires.json     # optional: a replay
.venv/bin/python eval/still_gaps.py sessions/fft/20261204_001551 [--fires /tmp/fires.json]
```

Lists every stretch of the recording where the screen held still for a second or more with no save
nearby (live saves, or a replay's with `--fires`), and draws them on a contact sheet. Bubbles on
that sheet are missed lines; the rest is usually title cards, credits, or text with no box.

All scripts open sessions read-only.
