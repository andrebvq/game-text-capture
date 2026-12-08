"""Extract on-screen text from captured frames with Claude (vision + structured output).

Claude decides what kind of screen it is (dialogue, narration, ...) and transcribes it, so junk
frames are filtered here rather than by game-specific heuristics during capture.

Two ways to send frames, both resumable through the session's Store:
  * direct  - one request at a time, for small trial runs
  * batch   - Message Batches API (half price, results within ~1 h); the batch id is saved, so
              `collect` can be run later, even after a restart
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import anthropic

from .config import GameProfile
from .store import Store

MODEL = "claude-opus-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000

SCREENS = ["dialogue", "backlog", "narration", "tutorial", "menu", "title_card", "other_text", "no_text"]

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "screen": {"type": "string", "enum": SCREENS},
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "speaker": {"type": "string"},
                    "japanese": {"type": "string"},
                    "reading": {"type": "string"},
                    "english": {"type": "string"},
                    "complete": {"type": "boolean"},
                },
                "required": ["speaker", "japanese", "reading", "english", "complete"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["screen", "lines"],
    "additionalProperties": False,
}


def system_prompt(profile: GameProfile) -> str:
    return f"""You transcribe {profile.language} text from screenshots of the video game "{profile.title}" \
for a language learner who will study the lines later.

Classify the screen:
- dialogue: a character's spoken line (speech bubble or text box, usually with a speaker name)
- backlog: the game's history/log screen listing earlier lines
- narration: story text with no speaker (prologue text, captions, chapter text)
- tutorial: help or explanation panels
- menu: menus, settings, status or battle UI, and any short interface text: button or action prompts \
(e.g. "talk", "examine"), item pickups and counts, measurements, HUD labels
- title_card: chapter or location titles, logos
- other_text: other story-relevant text in sentences (letters, signs, notes, quest descriptions)
- no_text: no readable game text (gameplay, loading, fades)

Transcribe the main text of the screen into `lines`, in reading order: one entry per speech bubble or \
text box, with all of its rows and sentences joined into one string (a backlog: one entry per logged line; \
narration: one entry per block of text). For dialogue screens transcribe only the dialogue box(es), not button hints or HUD labels. For menu screens \
transcribe only the highlighted or explanatory text, not every menu item. For no_text return an empty list.

For each line:
- speaker: the name label shown with the box, exactly as written; empty string if no name is shown. \
Never describe or guess a speaker from the picture.
- japanese: the text exactly as shown, keeping punctuation, all rows of the box in one string. \
If text is still typing out or cut off, transcribe only what is visible.
- reading: the whole line in hiragana (katakana words may stay katakana)
- english: a natural English translation faithful to the original
- complete: true if the line is fully displayed; false if it is still typing out or cut off \
(e.g. a dialogue box without its "next" indicator whose text stops mid-sentence)

Never invent text that is not visible. If a character is unreadable, write ? in its place."""


def _image_block(path: Path) -> dict:
    data = base64.standard_b64encode(path.read_bytes()).decode()
    media = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}


def request_params(profile: GameProfile, image: Path) -> dict:
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": system_prompt(profile),
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA}},
        "messages": [{"role": "user", "content": [
            _image_block(image),
            {"type": "text", "text": "Transcribe this screenshot."},
        ]}],
    }


LINE_FIELDS = ("speaker", "japanese", "reading", "english")


def parse_message(message) -> dict:
    """Validated output dict from a response, or raise ValueError with the reason."""
    if message.stop_reason == "refusal":
        raise ValueError(f"refused: {getattr(message.stop_details, 'category', None)}")
    if message.stop_reason == "max_tokens":
        raise ValueError("hit max_tokens")
    text = next((b.text for b in message.content if b.type == "text"), None)
    if text is None:
        raise ValueError(f"no text block (stop_reason={message.stop_reason})")
    data = json.loads(text)
    if data.get("screen") not in SCREENS or not isinstance(data.get("lines"), list):
        raise ValueError("output does not match schema")
    for ln in data["lines"]:
        if (not isinstance(ln, dict) or not all(isinstance(ln.get(k), str) for k in LINE_FIELDS)
                or not isinstance(ln.get("complete", True), bool)):
            raise ValueError(f"output line does not match schema: {str(ln)[:120]}")
    return data


# --- errors ----------------------------------------------------------------------------------
class AccountError(RuntimeError):
    """The API rejected the key or account (or it has no credit): every further request would fail too."""


# Not the frame's fault: recorded, but they don't use up the frame's retries.
TRANSIENT = (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError)
ACCOUNT = (anthropic.AuthenticationError, anthropic.PermissionDeniedError)


def _account_problem(exc: Exception) -> bool:
    """An error every request would get: bad key, no permission, or no credit left (the API reports
    the last as an ordinary 400, so it is recognised by its message)."""
    return isinstance(exc, ACCOUNT) or (
        isinstance(exc, anthropic.APIStatusError) and "credit balance" in str(exc).lower())


def _frame_path(store: Store, file: str) -> Path | None:
    path = store.session_dir / "frames" / file
    if path.exists():
        return path
    store.mark_missing(file)
    return None


# --- direct (trial) ---------------------------------------------------------------------------
def run_direct(client: anthropic.Anthropic, profile: GameProfile, store: Store, files: list[str],
               log=print) -> None:
    """Send frames one by one. Stops (raising AccountError) on a key, permission or credit error;
    if interrupted, the frame being sent goes back in the queue."""
    for file in files:
        path = _frame_path(store, file)
        if path is None:
            log(f"  {file}: MISSING frame file, skipped")
            continue
        store.mark_submitted([file], None)
        try:
            msg = client.messages.create(**request_params(profile, path))
            data = parse_message(msg)
        except TRANSIENT as exc:   # after the SDK's own retries
            store.save_failure(file, f"{type(exc).__name__}: {exc}", count_attempt=False)
            log(f"  {file}: API error, will retry next run ({type(exc).__name__})")
            continue
        except (anthropic.APIStatusError, ValueError, json.JSONDecodeError) as exc:
            if _account_problem(exc):
                store.save_failure(file, f"{type(exc).__name__}: {exc}", count_attempt=False)
                raise AccountError(f"{type(exc).__name__}: {exc}") from exc
            store.save_failure(file, f"{type(exc).__name__}: {exc}")
            log(f"  {file}: FAILED {exc}")
            continue
        except BaseException:      # Ctrl+C or an unexpected error: don't leave the frame stuck
            store.release(file)
            raise
        store.save_result(file, data, msg.model, "direct", msg.usage)
        log(f"  {file}: {data['screen']}, {len(data['lines'])} line(s)")


# --- batch -------------------------------------------------------------------------------------
# The Batch API takes at most 256 MB (and 100,000 requests) per batch. Frames are inlined as base64,
# so a long session is split into several batches, each well under the limit.
MAX_BATCH_BYTES = 200_000_000
MAX_BATCH_REQUESTS = 100_000


def _chunks(profile: GameProfile, store: Store, files: list[str], max_bytes: int, max_requests: int):
    """Yield (files, requests, size_bytes) chunks, built one at a time to bound memory."""
    chunk_files, chunk, size = [], [], 0
    for f in files:
        path = _frame_path(store, f)
        if path is None:
            continue
        req = {"custom_id": _custom_id(f), "params": request_params(profile, path)}
        n = len(json.dumps(req).encode())
        if chunk and (size + n > max_bytes or len(chunk) >= max_requests):
            yield chunk_files, chunk, size
            chunk_files, chunk, size = [], [], 0
        if n > max_bytes:
            raise ValueError(f"{f}: a single request is {n / 1e6:.0f} MB, over the batch limit")
        chunk_files.append(f)
        chunk.append(req)
        size += n
    if chunk:
        yield chunk_files, chunk, size


def submit_batch(client: anthropic.Anthropic, profile: GameProfile, store: Store, files: list[str],
                 log=print, max_bytes: int | None = None, max_requests: int | None = None) -> list[str]:
    """Submit frames as one or more batches (split by size). Returns the batch ids.
    Each batch is recorded as soon as it is created, so a failure on a later chunk keeps the earlier
    ones; frames of chunks not sent stay in the queue. Missing frame files are marked and skipped."""
    ids = []
    for chunk_files, requests, size in _chunks(profile, store, files, max_bytes or MAX_BATCH_BYTES,
                                               max_requests or MAX_BATCH_REQUESTS):
        try:
            batch = client.messages.batches.create(requests=requests)
        except anthropic.APIStatusError as exc:
            if _account_problem(exc):
                raise AccountError(f"{type(exc).__name__}: {exc}") from exc
            raise
        store.mark_submitted(chunk_files, batch.id)
        ids.append(batch.id)
        log(f"  batch {batch.id}: {len(chunk_files)} frames, {size / 1e6:.1f} MB")
    return ids


def collect_batch(client: anthropic.Anthropic, store: Store, batch_id: str, log=print) -> bool:
    """Store results of a finished batch. Returns False if it is still running."""
    try:
        batch = client.messages.batches.retrieve(batch_id)
    except anthropic.NotFoundError:
        n = store.drop_batch(batch_id)
        log(f"  batch {batch_id}: no longer exists on the API (expired?); its {n} frames are queued again")
        return True
    except ACCOUNT as exc:
        raise AccountError(f"{type(exc).__name__}: {exc}") from exc
    if batch.processing_status != "ended":
        c = batch.request_counts
        log(f"  batch {batch_id}: {batch.processing_status} "
            f"({c.succeeded} done, {c.processing} processing, {c.errored} errored)")
        return False
    ok = bad = 0
    by_id = {_custom_id(f): f for f in store.files_in_batch(batch_id)}
    for item in client.messages.batches.results(batch_id):
        file = by_id.get(item.custom_id)
        if file is None:
            continue
        if item.result.type == "succeeded":
            msg = item.result.message
            try:
                data = parse_message(msg)
            except (ValueError, json.JSONDecodeError) as exc:
                store.save_failure(file, f"{type(exc).__name__}: {exc}")
                bad += 1
                continue
            store.save_result(file, data, msg.model, "batch", msg.usage)
            ok += 1
        else:
            err = getattr(item.result, "error", None)
            inner = getattr(err, "error", err)
            kind = getattr(inner, "type", "") or ""
            # Only a request the API rejected as invalid is the frame's fault; server errors,
            # overload, expiry and cancellation are retried without using up attempts.
            counts = item.result.type == "errored" and kind == "invalid_request_error"
            store.save_failure(file, f"batch {item.result.type} {kind}: {getattr(inner, 'message', '')}",
                               count_attempt=counts)
            bad += 1
    store.close_batch(batch_id)
    log(f"  batch {batch_id}: collected {ok} results, {bad} failed (failed frames are retried next run)")
    return True


def _custom_id(file: str) -> str:
    return Path(file).stem          # custom_id allows [a-zA-Z0-9_-]{1,64}; frame names fit


# --- cost -------------------------------------------------------------------------------------
PRICE_PER_MTOK = {"input": 4.00, "output": 20.00}     # claude-opus-5-5, standard; batch is half


def cost(store: Store) -> float:
    total = 0.0
    for via, (_, inp, out) in store.usage().items():
        c = (inp * PRICE_PER_MTOK["input"] + out * PRICE_PER_MTOK["output"]) / 1e6
        total += c / 2 if via == "batch" else c
    return total
