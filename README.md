# game-text-capture

Turn the text of a video game you are playing into a clean, study-ready list of lines:
speaker, original text, reading and English translation.

You just play. The tool watches the game window and saves a screenshot each time something new
appears on screen and then settles, such as a line of dialogue finishing typing out. Afterwards
Claude reads the screenshots, keeps the story text, throws away gameplay and menus, and merges
the duplicates into one list.

Nothing in the pipeline is tuned to a particular game: adding a game means writing a
three-line profile.

```
play the game ──► gametext capture ──► frames/*.jpg ──► gametext extract ──► gametext lines ──► lines.csv
                  (local, free)                         (Claude, ~$0.006 per frame)
```

## Requirements

- Linux with an **X11** session (Wayland is not supported for window capture)
- Python 3.10+
- An Anthropic API key, for the extract step only
- Optional: `ffmpeg`, only for `--record` (tuning), and `paplay` for the capture sound

## Install

```bash
git clone https://github.com/andrebvq/game-text-capture
cd game-text-capture
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

## Usage

### 1. Capture while you play

```bash
.venv/bin/gametext capture --game shinchan
```

Leave it running and play normally. You hear a shutter sound each time a frame is saved.
Stop with Ctrl+C. Frames go to `sessions/<game>/<date_time>/frames/`.

How it decides when to capture:

- A part of the screen counts as **changing** only if it looks unlike anything shown there in
  the last few seconds. Looping animations (idle breathing, blinking, a bobbing "next" arrow)
  repeat themselves, so they are ignored.
- Areas that never stop changing (water, rain, particles) are treated as background noise and
  only count when something clearly new appears over them, such as a speech bubble.
- A frame is saved once the screen has been still for about a third of a second, unless it
  looks the same as the previous capture.

Capture deliberately errs on the side of saving too much. Half-typed lines, repeats and junk
are cleaned up in the next steps.

### 2. Extract the text with Claude

```bash
export ANTHROPIC_API_KEY=...               # or pass --key-file path/to/key
.venv/bin/gametext extract sessions/shinchan/20261201_225645 --batch     # submit, half price
.venv/bin/gametext extract sessions/shinchan/20261201_225645 --collect --wait
.venv/bin/gametext extract sessions/shinchan/20261201_225645             # progress and cost
```

- `--batch` uses the Message Batches API: half price, and results usually arrive within an hour.
- `--direct N` sends N frames immediately at normal price, which is handy for a quick try.

For every frame, Claude returns:

- the kind of screen: dialogue, backlog, narration, tutorial, menu, title card, other text or no text
- each line's speaker, text, reading (hiragana) and English translation
- whether the line was fully displayed or still typing out

Results are stored in `extract.sqlite` inside the session folder. Runs can be resumed: frames
already done are never sent or paid for twice, and failed frames are retried on the next run.

### 3. Get the clean list of lines

```bash
.venv/bin/gametext lines sessions/shinchan/20261201_225645          # -> <session>/lines.csv
```

- Lines are merged across frames: a half-typed line is replaced by its finished version, and
  repeats are collapsed.
- Menus and screens without text are left out.
- Lines that were only ever seen half-typed are dropped. `--keep-incomplete` keeps them, and
  `--all-screens` keeps menu text too.

## Adding a game

Create `games/<name>.toml`:

```toml
name = "my_game"
title = "My Game"                 # given to Claude as context
language = "Japanese"
window_title = "MY GAME"          # part of the window title is enough

[capture]
region = [0.0, 0.04, 1.0, 1.0]    # part of the window to watch: [left, top, right, bottom]; here it skips the title bar
```

Every other setting has a generic default; see `games/shinchan.toml` for the full list.
Then run `gametext capture --game my_game`.

## Games

| Game | Profile | Notes |
|---|---|---|
| Crayon Shin-chan: Shiro and the Coal Town | `games/shinchan.toml` | Includes a dataset from the original version of this project, see below |
| Triangle Strategy | `games/triangle_strategy.toml` | Tested on the prologue and first battle |

### Shin-chan: Shiro and the Coal Town – text dump (2025)

This project started as a Shin-chan-specific tool for Windows. Its output is kept in
[`data/shinchan/shin_chan_coal_town_jp_text.csv`](data/shinchan/shin_chan_coal_town_jp_text.csv)
and in the [V1 release](https://github.com/andrebvq/game-text-capture/releases/tag/V1).

- Over 2,000 text extractions and about 4,500 speaker-tagged sentences, with romaji,
  translation and translation notes. UTF-8.
- It is not a complete dump of the game: text was captured while playing, so coverage is
  incomplete and can't be measured.
- The speaker "Dialogue" marks generic text boxes not tied to a character, such as
  interactions with objects or pop-up text.
- The original Windows tool, including the JLPT text analysis, is preserved at the
  [`legacy-v1`](https://github.com/andrebvq/game-text-capture/tree/legacy-v1) tag.

All rights to the game's text belong to its [developers](https://game.neoscorp.jp/shinchan_coaltown/index_en.html).

## Tuning capture (optional)

`gametext capture --trace --record` also saves:

- a per-frame log of change values
- a lossless low-resolution recording of the session

`gametext.replay` re-runs the capture logic on that recording with different settings and
reproduces the live behaviour exactly, so changes can be tested without playing again.

## Development

```bash
.venv/bin/python -m pytest
```

Project layout:

```
gametext/
  window.py    find and grab the game window (X11)
  trigger.py   decide when to capture (pure logic, unit-tested)
  capture.py   capture loop
  record.py    optional lossless recording for tuning; replay.py re-runs it offline
  extract.py   Claude request, structured output, batch submit/collect
  store.py     per-session SQLite store (resumable, never overwrites)
  dedup.py     merge per-frame lines into a clean list
  cli.py       gametext capture | extract | lines
games/         one profile per game
data/          datasets produced with earlier versions
tests/
```
