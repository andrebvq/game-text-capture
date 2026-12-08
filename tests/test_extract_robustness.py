"""Batch size limits and failure handling in extraction, with a fake client (no network)."""
import json
import sqlite3

import anthropic
import pytest
from fakes import FakeBatches, FakeClient, api_error, errored, make_session, msg, succeeded

from gametext import cli
from gametext.config import find_profile, load_profile
from gametext.extract import AccountError, collect_batch, run_direct, submit_batch
from gametext.store import Store

PROFILE = load_profile(find_profile("triangle_strategy"))


def _request_bytes(tmp_path, size):
    """Encoded size of one batch request for a frame of `size` bytes."""
    from gametext.extract import request_params
    frame = tmp_path / "probe.jpg"
    frame.write_bytes(b"\xff\xd8" + bytes(size - 2))
    n = len(json.dumps({"custom_id": "f0", "params": request_params(PROFILE, frame)}).encode())
    frame.unlink()
    return n


# --- batch chunking (R4-01) ------------------------------------------------------------------
def test_batch_is_split_under_the_size_limit(tmp_path):
    """A session bigger than one batch allows goes out as several batches, each under the limit."""
    one = _request_bytes(tmp_path, 3000)
    s = Store(make_session(tmp_path, n=5, size=3000))
    limit = int(2.5 * one) + 100                  # the "API" accepts 2 frames per batch
    batches = FakeBatches(max_bytes=limit)
    client = FakeClient(batches=batches)
    ids = submit_batch(client, PROFILE, s, s.todo(), log=lambda *_: None, max_bytes=int(2.2 * one))
    assert len(ids) == 3
    sent = [cid for _, cids, _ in batches.created for cid in cids]
    assert sorted(sent) == [f"f{i}" for i in range(5)]          # every frame exactly once
    assert all(size <= limit for _, _, size in batches.created)
    assert s.open_batches() == ids
    for b in ids:
        assert collect_batch(client, s, b, log=lambda *_: None)
    assert s.counts() == {"done": 5}


def test_unsplit_batch_would_have_failed(tmp_path):
    """The same session as one request is over the limit (what HEAD did)."""
    one = _request_bytes(tmp_path, 3000)
    s = Store(make_session(tmp_path, n=5, size=3000))
    client = FakeClient(batches=FakeBatches(max_bytes=int(2.5 * one)))
    with pytest.raises(anthropic.ContentTooLargeError):
        submit_batch(client, PROFILE, s, s.todo(), log=lambda *_: None, max_bytes=10**9)
    assert s.todo() == [f"f{i}.jpg" for i in range(5)]         # nothing marked, nothing lost


def test_failure_on_a_later_chunk_keeps_earlier_batches(tmp_path):
    one = _request_bytes(tmp_path, 3000)
    s = Store(make_session(tmp_path, n=4, size=3000))
    batches = FakeBatches()
    calls = {"n": 0}
    real = batches.create

    def create(requests):
        calls["n"] += 1
        if calls["n"] == 2:
            raise api_error(anthropic.APIConnectionError)
        return real(requests)

    batches.create = create
    with pytest.raises(anthropic.APIConnectionError):
        submit_batch(FakeClient(batches=batches), PROFILE, s, s.todo(), log=lambda *_: None,
                     max_bytes=int(2.2 * one))
    assert len(s.open_batches()) == 1
    assert s.todo() == ["f2.jpg", "f3.jpg"]                    # the unsent chunk stays queued


def test_missing_frame_does_not_block_the_batch(tmp_path):
    sess = make_session(tmp_path, n=3)
    (sess / "frames" / "f1.jpg").unlink()
    s = Store(sess)
    client = FakeClient()
    submit_batch(client, PROFILE, s, s.todo(), log=lambda *_: None)
    assert client.messages.batches.created[0][1] == ["f0", "f2"]
    assert s.counts()["missing"] == 1
    assert s.todo() == []
    (sess / "frames" / "f1.jpg").write_bytes(b"\xff\xd8x")    # file comes back -> queued again
    assert Store(sess).todo() == ["f1.jpg"]


# --- direct runs (R4-04, R4-07) ----------------------------------------------------------------
def test_interrupted_direct_run_requeues_the_frame(tmp_path):
    s = Store(make_session(tmp_path, n=3))
    calls = {"n": 0}

    def behaviour(params):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return msg()

    with pytest.raises(KeyboardInterrupt):
        run_direct(FakeClient(behaviour=behaviour), PROFILE, s, s.todo(), log=lambda *_: None)
    assert Store(tmp_path).todo() == ["f1.jpg", "f2.jpg"]


def test_frame_left_submitted_by_a_killed_direct_run_is_recovered(tmp_path):
    s = Store(make_session(tmp_path, n=2))
    s.mark_submitted(["f0.jpg"], None)                         # as if the process was killed here
    s.db.close()
    assert Store(tmp_path).todo() == ["f0.jpg", "f1.jpg"]


def test_auth_error_stops_and_does_not_use_up_retries(tmp_path):
    s = Store(make_session(tmp_path, n=2))
    bad_key = FakeClient(behaviour=lambda p: (_ for _ in ()).throw(api_error(anthropic.AuthenticationError, 401)))
    for _ in range(3):
        with pytest.raises(AccountError):
            run_direct(bad_key, PROFILE, s, s.todo(), log=lambda *_: None)
        assert len(bad_key.messages.calls) <= 3                # stops at the first frame each run
    assert s.todo() == ["f0.jpg", "f1.jpg"]                    # HEAD: [] and "Nothing to submit."
    assert s.gave_up() == []


def test_network_errors_do_not_use_up_retries_but_bad_output_does(tmp_path):
    s = Store(make_session(tmp_path, n=2))
    def behaviour(params):
        raise api_error(anthropic.APIConnectionError)
    for _ in range(5):
        run_direct(FakeClient(behaviour=behaviour), PROFILE, s, s.todo(), log=lambda *_: None)
    assert s.todo() == ["f0.jpg", "f1.jpg"]
    garbage = FakeClient(behaviour=lambda p: msg({"screen": "bogus", "lines": []}))
    for _ in range(3):
        run_direct(garbage, PROFILE, s, s.todo(), log=lambda *_: None)
    assert s.todo() == []
    assert [f for f, _ in s.gave_up()] == ["f0.jpg", "f1.jpg"]


def test_batch_item_errors_count_only_invalid_requests(tmp_path):
    s = Store(make_session(tmp_path, n=3))
    batches = FakeBatches(results_factory=lambda ids: [
        errored(ids[0], "invalid_request_error"), errored(ids[1], "overloaded_error"),
        errored(ids[2], "", rtype="expired")])
    client = FakeClient(batches=batches)
    for b in submit_batch(client, PROFILE, s, s.todo(), log=lambda *_: None):
        collect_batch(client, s, b, log=lambda *_: None)
    att = dict(s.db.execute("SELECT file, attempts FROM frames").fetchall())
    assert att == {"f0.jpg": 1, "f1.jpg": 0, "f2.jpg": 0}


# --- broken inputs (R4-05, R4-09, R4-14) -------------------------------------------------------
def test_cut_off_index_line_is_skipped(tmp_path):
    sess = make_session(tmp_path, n=2)
    with (sess / "captures.jsonl").open("a") as f:
        f.write('{"file": "f9.jpg", "t": 9')                   # hard stop mid-write
    s = Store(sess)
    assert s.todo() == ["f0.jpg", "f1.jpg"] and s.bad_index_lines == 1


def test_extract_refuses_a_folder_that_is_not_a_session(tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["extract", str(tmp_path)])
    assert not (tmp_path / "extract.sqlite").exists()


@pytest.mark.parametrize("n", ["0", "-1"])
def test_direct_needs_a_positive_count(n, tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["extract", str(make_session(tmp_path)), "--direct", n])
    with pytest.raises(ValueError):
        Store(tmp_path).todo(limit=-1)


def test_cli_reports_frames_that_gave_up(tmp_path, capsys, monkeypatch):
    sess = make_session(tmp_path / "sessions" / "triangle_strategy" / "20260101_000000", n=1)
    s = Store(sess)
    for _ in range(3):
        s.save_failure("f0.jpg", "ValueError: hit max_tokens")
    cli.main(["extract", str(sess), "--errors"])
    out = capsys.readouterr().out
    assert "gave up on 1 frame" in out and "hit max_tokens" in out


def test_cli_auth_error_exits_with_a_message(tmp_path, capsys, monkeypatch):
    sess = make_session(tmp_path / "sessions" / "triangle_strategy" / "20260101_000000", n=2)
    client = FakeClient(behaviour=lambda p: (_ for _ in ()).throw(api_error(anthropic.AuthenticationError, 401)))
    monkeypatch.setattr(anthropic, "Anthropic", lambda *a, **k: client)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    with pytest.raises(SystemExit) as exc:
        cli.main(["extract", str(sess), "--direct", "5"])
    assert exc.value.code == 1
    assert "rejected the key or account" in capsys.readouterr().err
    assert Store(sess).todo() == ["f0.jpg", "f1.jpg"]


# --- read-only store -----------------------------------------------------------------------------
def test_readonly_store_never_writes(tmp_path):
    sess = make_session(tmp_path, n=2)
    db = sqlite3.connect(sess / "extract.sqlite")            # an old database without `complete`
    db.executescript("""CREATE TABLE frames (file TEXT PRIMARY KEY, t REAL, captured_at TEXT,
        status TEXT NOT NULL DEFAULT 'pending', batch_id TEXT, attempts INTEGER NOT NULL DEFAULT 0, error TEXT);
        CREATE TABLE results (file TEXT PRIMARY KEY, screen TEXT NOT NULL, raw_json TEXT NOT NULL, model TEXT,
        via TEXT, input_tokens INTEGER, output_tokens INTEGER, extracted_at TEXT NOT NULL);
        CREATE TABLE lines (file TEXT NOT NULL, idx INTEGER NOT NULL, speaker TEXT NOT NULL, japanese TEXT NOT NULL,
        reading TEXT NOT NULL, english TEXT NOT NULL, PRIMARY KEY (file, idx));
        CREATE TABLE batches (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, n_requests INTEGER NOT NULL,
        status TEXT NOT NULL);
        INSERT INTO frames (file, t, status) VALUES ('f0.jpg', 0, 'done');
        INSERT INTO results VALUES ('f0.jpg', 'dialogue', '{}', 'm', 'batch', 1, 1, 'x');
        INSERT INTO lines VALUES ('f0.jpg', 0, 'A', 'あ', 'あ', 'a');""")
    db.commit(); db.close()
    before = (sess / "extract.sqlite").read_bytes()
    s = Store(sess, readonly=True)
    rows = list(s.ordered_results())
    assert rows[0][3][0]["complete"] == 1
    with pytest.raises(sqlite3.OperationalError):
        s.db.execute("UPDATE frames SET status = 'x'")
    assert (sess / "extract.sqlite").read_bytes() == before


def test_malformed_line_in_a_batch_result_fails_that_frame_only(tmp_path):
    """A result whose line breaks the schema used to crash every --collect, leaving the batch open."""
    s = Store(make_session(tmp_path, n=2))
    bad = {"screen": "dialogue", "lines": [{"speaker": None, "japanese": "x", "reading": "", "english": "",
                                           "complete": True}]}
    batches = FakeBatches(results_factory=lambda ids: [succeeded(ids[0], bad), succeeded(ids[1])])
    client = FakeClient(batches=batches)
    for b in submit_batch(client, PROFILE, s, s.todo(), log=lambda *_: None):
        assert collect_batch(client, s, b, log=lambda *_: None)
    assert s.open_batches() == []
    assert s.counts() == {"done": 1, "failed": 1}


def test_no_credit_stops_the_run_without_using_up_retries(tmp_path):
    s = Store(make_session(tmp_path, n=2))
    broke = FakeClient(behaviour=lambda p: (_ for _ in ()).throw(api_error(
        anthropic.BadRequestError, 400, "Your credit balance is too low to access the Anthropic API.")))
    with pytest.raises(AccountError):
        run_direct(broke, PROFILE, s, s.todo(), log=lambda *_: None)
    assert len(broke.messages.calls) == 1 and s.todo() == ["f0.jpg", "f1.jpg"]


def test_checking_progress_does_not_requeue_the_frame_a_direct_run_is_sending(tmp_path):
    sess = make_session(tmp_path, n=2)
    running = Store(sess)
    running.mark_submitted(["f0.jpg"], None)                   # being sent right now
    Store(sess).counts()                                       # `gametext extract SESSION` elsewhere
    assert running.db.execute("SELECT status FROM frames WHERE file = 'f0.jpg'").fetchone()[0] == "submitted"


def test_an_expired_batch_requeues_its_frames_and_does_not_block_the_others(tmp_path):
    s = Store(make_session(tmp_path, n=2))
    client = FakeClient()
    submit_batch(client, PROFILE, s, ["f0.jpg"], log=lambda *_: None)
    submit_batch(client, PROFILE, s, ["f1.jpg"], log=lambda *_: None)
    gone, alive = s.open_batches()
    real_retrieve = client.messages.batches.retrieve

    def retrieve(batch_id):
        if batch_id == gone:
            raise api_error(anthropic.NotFoundError, 404)
        return real_retrieve(batch_id)
    client.messages.batches.retrieve = retrieve
    for b in s.open_batches():
        assert collect_batch(client, s, b, log=lambda *_: None)
    assert s.open_batches() == [] and s.todo() == ["f0.jpg"] and s.gave_up() == []
