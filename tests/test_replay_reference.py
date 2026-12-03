"""Replays of the real recordings still make exactly the decisions recorded at b025d08 when the new
trigger settings are off. Slow (decodes a recording) and needs the local sessions, so it only runs
with GAMETEXT_REPLAY_TESTS=1."""
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from gametext.replay import replay_many
from gametext.trigger import TriggerParams

ROOT = Path(__file__).resolve().parent.parent
REF = json.loads((ROOT / "eval" / "data" / "reference_fires.json").read_text())


@pytest.mark.skipif(os.environ.get("GAMETEXT_REPLAY_TESTS") != "1", reason="set GAMETEXT_REPLAY_TESTS=1")
@pytest.mark.parametrize("session", ["shinchan/20261201_225645", "triangle_strategy/20261201_234633"])
def test_replay_matches_reference(session):
    path = ROOT / "sessions" / session
    if not (path / "record").exists():
        pytest.skip(f"recording {session} not available")
    res = replay_many(path, {"default": TriggerParams(),
                             "noise_fraction=1.01": replace(TriggerParams(), noise_fraction=1.01)})
    for name, fires in REF[session].items():
        got = res[name]["fires"]
        assert len(got) == len(fires)
        assert max(abs(a - b) for a, b in zip(got, fires)) < 1e-9
