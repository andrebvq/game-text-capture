# Evaluation (development only)

Nothing in `gametext/` depends on this folder. The ground truth here is game-specific; the tool
itself stays game-agnostic.

## Trigger: when to capture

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

Both scripts open sessions read-only.
