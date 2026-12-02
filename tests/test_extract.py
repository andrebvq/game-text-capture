import json
from types import SimpleNamespace as NS

import pytest

from gametext.config import find_profile, load_profile
from gametext.dedup import merge_lines
from gametext.extract import parse_message, request_params
from gametext.store import Store


def _session(tmp_path, n=3):
    (tmp_path / "frames").mkdir()
    with (tmp_path / "captures.jsonl").open("w") as f:
        for i in range(n):
            name = f"f{i}.jpg"
            (tmp_path / "frames" / name).write_bytes(b"\xff\xd8fakejpeg")
            f.write(json.dumps({"file": name, "t": float(i), "captured_at": "x"}) + "\n")
    return tmp_path


def _msg(data, stop="end_turn"):
    return NS(stop_reason=stop, stop_details=None, model="m",
              content=[NS(type="text", text=json.dumps(data, ensure_ascii=False))],
              usage=NS(input_tokens=10, output_tokens=5))


LINE = {"speaker": "A", "japanese": "こんにちは", "reading": "こんにちは", "english": "Hello", "complete": True}


def test_store_resumes_and_never_overwrites(tmp_path):
    s = Store(_session(tmp_path))
    assert s.todo() == ["f0.jpg", "f1.jpg", "f2.jpg"]
    assert s.save_result("f0.jpg", {"screen": "dialogue", "lines": [LINE]}, "m", "direct", None)
    assert not s.save_result("f0.jpg", {"screen": "no_text", "lines": []}, "m", "direct", None)
    s.mark_submitted(["f1.jpg"], "batch_1")
    s.close_batch("batch_1")                       # f1 got no result -> back in the queue
    assert Store(tmp_path).todo() == ["f1.jpg", "f2.jpg"]    # reopening keeps state
    assert [r[2] for r in s.ordered_results()] == ["dialogue"]


def test_attempts_limit(tmp_path):
    s = Store(_session(tmp_path, 1))
    for _ in range(3):
        s.mark_submitted(["f0.jpg"], None)
        s.save_failure("f0.jpg", "boom")
    assert s.todo(max_attempts=3) == []


def test_parse_message():
    assert parse_message(_msg({"screen": "dialogue", "lines": [LINE]}))["lines"][0]["english"] == "Hello"
    with pytest.raises(ValueError):
        parse_message(_msg({}, stop="refusal"))
    with pytest.raises(ValueError):
        parse_message(_msg({"screen": "bogus", "lines": []}))


def test_request_params_has_image_and_schema(tmp_path):
    _session(tmp_path, 1)
    p = request_params(load_profile(find_profile("triangle_strategy")), tmp_path / "frames" / "f0.jpg")
    assert p["messages"][0]["content"][0]["type"] == "image"
    assert p["output_config"]["format"]["type"] == "json_schema"
    assert "Triangle Strategy" in p["system"]


def _e(t, jp, speaker="A", complete=1):
    return {"t": t, "file": f"{t}.jpg", "screen": "dialogue", "speaker": speaker,
            "japanese": jp, "reading": "", "english": "", "complete": complete}


def test_merge_keeps_longest_of_typing_line():
    out = merge_lines([_e(1, "今日は"), _e(2, "今日はいい天気"), _e(3, "今日はいい天気ですね。")])
    assert [o["japanese"] for o in out] == ["今日はいい天気ですね。"]
    assert out[0]["t"] == 1 and out[0]["frames"] == 3


def test_merge_drops_repeats_keeps_distinct_lines_in_order():
    out = merge_lines([_e(1, "はい。"), _e(2, "行こう！"), _e(3, "はい。"), _e(4, "行こう!"), _e(5, "待って")])
    assert [o["japanese"] for o in out] == ["はい。", "行こう！", "待って"]


def test_merge_near_identical_readings():
    out = merge_lines([_e(1, "ノーゼリアの未来のために戦う"), _e(2, "ノーゼリアの末来のために戦う")])
    assert len(out) == 1


def test_typing_fragment_takes_completeness_of_finished_line():
    out = merge_lines([_e(1, "今日は", complete=0), _e(2, "今日はいい天気ですね。", complete=1)])
    assert out[0]["complete"] == 1


def test_orphan_fragment_dropped_unless_kept(tmp_path):
    s = Store(_session(tmp_path, 2))
    s.save_result("f0.jpg", {"screen": "dialogue", "lines": [{**LINE, "japanese": "では、港に向かいましょ",
                                                                "complete": False}]}, "m", "batch", None)
    s.save_result("f1.jpg", {"screen": "dialogue", "lines": [LINE]}, "m", "batch", None)
    from gametext.dedup import session_lines
    assert [l["japanese"] for l in session_lines(s)] == ["こんにちは"]
    assert len(session_lines(s, keep_incomplete=True)) == 2


def test_old_database_gets_complete_column(tmp_path):
    import sqlite3
    _session(tmp_path, 1)
    db = sqlite3.connect(tmp_path / "extract.sqlite")
    db.execute("CREATE TABLE lines (file TEXT, idx INTEGER, speaker TEXT, japanese TEXT, reading TEXT, english TEXT)")
    db.commit(); db.close()
    s = Store(tmp_path)
    assert "complete" in {r["name"] for r in s.db.execute("PRAGMA table_info(lines)")}
