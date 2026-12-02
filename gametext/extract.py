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

Transcribe the main text of the screen into `lines`, one entry per sentence or speech unit, in reading order. \
For dialogue screens transcribe only the dialogue box(es), not button hints or HUD labels. For menu screens \
transcribe only the highlighted or explanatory text, not every menu item. For no_text return an empty list.

For each line:
- speaker: the name shown with the line, exactly as written; empty string if none
- japanese: the text exactly as shown, keeping punctuation; join a sentence that wraps across \
box lines into one string. If text is still typing out or cut off, transcribe only what is visible.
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
    return data


# --- direct (trial) ---------------------------------------------------------------------------
def run_direct(client: anthropic.Anthropic, profile: GameProfile, store: Store, files: list[str],
               log=print) -> None:
    for file in files:
        store.mark_submitted([file], None)
        try:
            msg = client.messages.create(**request_params(profile, store.session_dir / "frames" / file))
            data = parse_message(msg)
        except (anthropic.BadRequestError, ValueError, json.JSONDecodeError) as exc:
            store.save_failure(file, f"{type(exc).__name__}: {exc}")
            log(f"  {file}: FAILED {exc}")
            continue
        except anthropic.APIError as exc:  # rate limit / server / connection, after SDK retries
            store.save_failure(file, f"{type(exc).__name__}: {exc}")
            log(f"  {file}: API error, will retry next run ({type(exc).__name__})")
            continue
        store.save_result(file, data, msg.model, "direct", msg.usage)
        log(f"  {file}: {data['screen']}, {len(data['lines'])} line(s)")


# --- batch -------------------------------------------------------------------------------------
def submit_batch(client: anthropic.Anthropic, profile: GameProfile, store: Store, files: list[str]) -> str:
    requests = [{"custom_id": _custom_id(f), "params": request_params(profile, store.session_dir / "frames" / f)}
                for f in files]
    batch = client.messages.batches.create(requests=requests)
    store.mark_submitted(files, batch.id)
    return batch.id


def collect_batch(client: anthropic.Anthropic, store: Store, batch_id: str, log=print) -> bool:
    """Store results of a finished batch. Returns False if it is still running."""
    batch = client.messages.batches.retrieve(batch_id)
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
            store.save_failure(file, f"batch {item.result.type}: {getattr(getattr(err, 'error', err), 'message', '')}")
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
