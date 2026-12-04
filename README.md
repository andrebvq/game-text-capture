# game-text-capture

Turn the text of a video game you are playing into a clean, study-ready list of lines:
speaker, original text, reading and English translation.

You just play. The tool watches the game window and saves a screenshot each time something new
appears on screen and then settles, such as a line of dialogue finishing typing out. Afterwards
Claude reads the screenshots, keeps the story text, throws away gameplay and menus, and merges
the duplicates into one list.

Nothing in the pipeline is tuned to a particular game: adding a game means writing a
short profile file.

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

**On demand (recommended):** press a key when a line or the game's backlog is on screen.

```bash
gametext capture --game triangle_strategy --hotkey        # F9; or --hotkey Pause, --hotkey Insert ...
```

The key is taken over while capture runs, so the game won't see it; pick one the game doesn't use.
Each press saves the game window and plays the capture sound. A press that would save the same
picture as the last one, or a black screen, is skipped. Pressing it on the backlog screen is the cheapest
way to get a whole scene: every line there is finished and has its speaker.

**Automatic:** without `--hotkey`, capture saves a frame whenever the screen settles. It needs no
input, but in games with a busy interface (battle menus, maps) it saves many frames without dialogue
and some half-typed lines.

```bash
.venv/bin/gametext capture --game shinchan
```

**Dialogue-box mode (experimental, best results so far):** add `--box` to save only when a text box
is on screen and its contents have stopped changing.

```bash
.venv/bin/gametext capture --game triangle_strategy --box
```

It looks for a flat block of similar colour covering at least 2% of the screen with text inside.
It doesn't rely on where the box is or what it looks like, so it should work in other games too.
A frame is saved once the box's text has been still for a second. A box that was already saved is
saved again only after new text is typed into it, so buttons that only light up don't trigger saves.
Looping animations inside the box, such as a blinking "next" arrow, are ignored: a change counts
only if the box looks unlike anything it showed in the last 2 seconds.
A line you skip within a second of it finishing is not saved.
In a 57-minute Triangle Strategy test, including a battle, it saved about 5 frames a minute.
About 85% were dialogue, choices or tutorials, and none showed gameplay without text.
In a 22-minute Final Fantasy Tactics test with the same settings, it missed one line (skipped
within a second) and 5 of 61 saves were junk (title, pause and battle screens).
Menus such as shops still get saved, because they are text boxes too. Text with no box around it
(narration on a textured background, chapter titles) is saved only when its background is flat.

Leave it running and play normally. You hear a shutter sound each time a frame is saved
(if `paplay` from pulseaudio-utils is installed). Stop with Ctrl+C. Frames go to
`sessions/<game>/<date_time>/frames/`.

- At start it prints the full title of the window it matched; check it's the game.
- Once a minute a status line shows the frame rate, grab time, captures, blank frames and
  window size, with a warning if frames are black, frozen or too slow.
- Problems (a failed grab, a full disk, the recorder or sound player dying) are logged to
  `capture.log` in the session folder and capture carries on. It stops only after 20 failures
  in a row.
- `session.json` records the profile, every capture setting and the code version, so the
  session can later be extracted and replayed with exactly the settings that captured it.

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
  Long sessions are split into several batches (each under 200 MB; the API's limit is 256 MB).
- `--direct N` sends N frames immediately at normal price, which is handy for a quick try.
  Stopping it with Ctrl+C is safe: the frame being sent goes back in the queue.
- A rejected API key stops the run without counting against any frame. Network, overload and
  rate-limit errors don't count either; a frame gives up only after 3 failures of its own
  (bad output, invalid request). The summary says how many gave up; `--errors` lists them.

For every frame, Claude returns:

- the kind of screen: dialogue, backlog, narration, tutorial, menu, title card, other text or no text
- each line's speaker, text, reading (hiragana) and English translation
- whether the line was fully displayed or still typing out

Results are stored in `extract.sqlite` inside the session folder. Runs can be resumed: frames
already done are never sent or paid for twice, and failed frames are retried on the next run.
The game profile is read from the session's `session.json` (older sessions: from the folder name).

### 3. Get the clean list of lines

```bash
.venv/bin/gametext lines sessions/shinchan/20261201_225645          # -> <session>/lines.csv
```

- Lines are merged across frames: a half-typed line is replaced by its finished version, and
  repeats (also in backlogs, any time later) are collapsed. Two lines on the same screen are
  never merged, and the same words from two different speakers stay two lines.
- When frames disagree on a line's text, the version most frames agree on wins.
- Menus and screens without text are left out; `--all-screens` keeps them.
- Lines only ever seen half-typed are kept with `complete` = 0; `--drop-incomplete` leaves
  them out.
- Columns: `t` and `file` (the frame the text was taken from), `first_seen`, `screen`,
  `speaker`, `japanese`, `reading`, `english`, `complete`, `frames` (how many frames showed
  it) and `variants` (how many different readings of it there were).
- `lines` only reads the session; it never changes `extract.sqlite`.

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

- a per-frame log of change values (`trace.csv`)
- a lossless low-resolution recording of the session (`record/`)

`gametext replay SESSION [--set setting=value ...]` re-runs the capture logic on that recording.
It feeds the trigger exactly what the live run saw and, by default, uses the settings stored in
`session.json`, so changes can be tested without playing again.

`eval/` scores replays against ground truth for each recorded line: was the line captured once
it had finished typing, how many captures came mid-typing, and how long after. Every score is
shown next to a timer that captures the same number of frames: a change is only worth having if
it beats that timer. See `eval/README.md`.

Three fixes are available as profile settings and off by default until they are tested live:

```toml
[capture.trigger]
pre_change = true          # also save the frame just before a big change (text up too briefly to settle)
noise_reset_ticks = 3      # after a fade or scene change, forget what was "background noise"
fire_on_pending = false    # don't capture on the first frame of a change
```

On the Triangle Strategy recording they capture 123 of 201 lines complete instead of 100
(a timer with the same number of captures gets 87–89), for about 17% more frames.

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
  session.py   session.json: profile, settings and code version of a session
  cli.py       gametext capture | extract | lines | replay
eval/          trigger and dedup evaluation against labelled ground truth (development only)
games/         one profile per game
data/          datasets produced with earlier versions
tests/
```
