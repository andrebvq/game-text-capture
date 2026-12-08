# game-text-capture

Turn the text of a video game you are playing into a clean, study-ready list of lines:
speaker, original text, reading and English translation.

You just play. The tool watches the game window and saves a screenshot each time a text box
on screen finishes showing its text. Afterwards Claude reads the screenshots, keeps the story
text, leaves out gameplay and menus, and merges the duplicates into one list.

Nothing in the pipeline is tuned to a particular game: adding a game means writing a short
profile file. Tested on Triangle Strategy, Final Fantasy Tactics and Tactics Ogre: Reborn with
the same settings.

```
play the game ──► gametext capture ──► frames/*.jpg ──► gametext extract ──► gametext lines ──► lines.csv
                  (local, free)                         (Claude, ~$0.015 per frame,
                                                         half that with --batch)
```

## Ready-made dataset: Shin-chan: Shiro and the Coal Town (2025)

<img src="https://github.com/user-attachments/assets/53180745-574d-4ce1-a2e5-ed75a089483d" align="left" width="107" alt="Shin-chan" />

This project started as a Shin-chan-specific tool for Windows. Its Japanese text dump is kept in
[`data/shinchan/shin_chan_coal_town_jp_text.csv`](data/shinchan/shin_chan_coal_town_jp_text.csv)
and in the [V1 release](https://github.com/andrebvq/game-text-capture/releases/tag/V1):
over 2,000 text extractions and about 4,500 speaker-tagged sentences, with romaji, translation
and translation notes (UTF-8).

<br clear="left"/>

- It is not a complete dump of the game: text was captured while playing, so coverage is
  incomplete and can't be measured.
- The speaker "Dialogue" marks generic text boxes not tied to a character, such as
  interactions with objects or pop-up text.
- The original Windows tool, including the JLPT text analysis, is preserved at the
  [`legacy-v1`](https://github.com/andrebvq/game-text-capture/tree/legacy-v1) tag.

All rights to the game's text belong to its [developers](https://game.neoscorp.jp/shinchan_coaltown/index_en.html).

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
.venv/bin/gametext capture --game triangle_strategy
```

Leave it running and play normally. You hear a shutter sound each time a frame is saved (if
`paplay` from pulseaudio-utils is installed). Stop with Ctrl+C. Frames go to
`sessions/<game>/<date_time>/frames/`.

How it decides when to save:

- A **text box** is a flat block of similar colour covering at least 2% of the screen, with text
  inside. It doesn't rely on where the box is or what it looks like.
- A frame is saved once the box's text has been still for a second. A line you skip within a
  second of it finishing is not saved.
- Looping animations inside a box, such as a blinking "next" arrow, are ignored: a change counts
  only if the box looks unlike anything it showed in the last 2 seconds.
- A box that was already saved is saved again only when new text appears in it, typed out or
  shown all at once (games set to instant text). A button that only lights up or dims doesn't
  count.
- When two boxes are on screen, a finished one waits up to 2 seconds for the other, so both
  usually land in one save.
- A save whose boxes all look like those of one of the last 20 saves is skipped (a profile card
  or a line shown again).

Menus such as shops still get saved, because they are text boxes too; extraction labels them as
menus and `gametext lines` leaves them out. Text with no box around it (narration on a textured
background, chapter titles) is saved only when its background is flat. Black screens (loading,
fades) are skipped, but a line of text on a black screen is kept.

While it runs:

- At start it prints the full title of the window it matched; check it's the game.
- Once a minute a status line shows the frame rate, grab time, captures, blank frames and
  window size, with a warning if frames are black, frozen or too slow.
- Problems (a failed grab, a full disk, the recorder or sound player dying) are logged to
  `capture.log` in the session folder and capture carries on. It stops only after 20 failures
  in a row.
- `session.json` records the profile, every capture setting, the trigger and the code version,
  so the session can later be extracted and replayed with exactly the settings that captured it.

Other ways to capture:

- `--hotkey [KEY]` saves the game window only when you press a key (default F9). The key is taken
  over while capture runs, so pick one the game doesn't use. A press that would save the same
  picture as the last one, or a black screen, is skipped. Pressing it on the game's backlog
  screen is a cheap way to get a whole scene.
- `--stability` uses the older trigger, which saves whenever the whole screen settles, text box or
  not. In games with a busy interface (battle menus, maps) it saves many frames without dialogue
  and some half-typed lines.

### 2. Extract the text with Claude

```bash
export ANTHROPIC_API_KEY=...               # or pass --key-file path/to/key
.venv/bin/gametext extract sessions/fft/20261204_171614 --batch           # submit, half price
.venv/bin/gametext extract sessions/fft/20261204_171614 --collect --wait
.venv/bin/gametext extract sessions/fft/20261204_171614                   # progress and cost
```

- `--batch` uses the Message Batches API: half price, and results usually arrive within an hour.
  Long sessions are split into several batches (each under 200 MB; the API's limit is 256 MB).
- `--direct N` sends N frames immediately at normal price, which is handy for a quick try.
  Stopping it with Ctrl+C is safe: the frame being sent goes back in the queue.
- A rejected API key or an account with no credit left stops the run without counting against
  any frame. Network, overload and
  rate-limit errors don't count either; a frame gives up only after 3 failures of its own
  (bad output, invalid request). The summary says how many gave up; `--errors` lists them.
- A batch that no longer exists on the API (results are kept for 29 days) is skipped and its
  frames go back in the queue.
- Running `gametext extract SESSION` to check progress is safe while another run is sending.

For every frame, Claude returns:

- the kind of screen: dialogue, backlog, narration, tutorial, menu, title card, other text or no text
- one entry per speech bubble or text box: speaker (the name label, if one is shown), text,
  reading (hiragana) and English translation
- whether the text was fully displayed or still typing out

Results are stored in `extract.sqlite` inside the session folder. Runs can be resumed: frames
already done are never sent or paid for twice, and failed frames are retried on the next run.
The game profile is read from the session's `session.json` (older sessions: from the folder name).

### 3. Get the clean list of lines

```bash
.venv/bin/gametext lines sessions/fft/20261204_171614          # -> <session>/lines.csv
```

- Lines are merged across frames: a half-typed line is replaced by its finished version, and
  repeats (also in backlogs, any time later) are collapsed. Two lines on the same screen are
  never merged, and the same words from two different speakers stay two lines.
- A sentence that appears inside a longer line of the same speaker a few seconds apart (a
  bubble read in pieces on one frame and whole on another) is merged into the longer line.
- When frames disagree on a line's text, the version most frames agree on wins.
- Menus and screens without text are left out; `--all-screens` keeps them.
- Lines only ever seen half-typed are kept with `complete` = 0; `--drop-incomplete` leaves
  them out.
- Columns: `t` and `file` (the frame the text was taken from), `first_seen`, `screen`,
  `speaker`, `japanese`, `reading`, `english`, `complete`, `frames` (how many frames showed
  it) and `variants` (how many different readings of it there were).
- `lines` only reads the session; it never changes `extract.sqlite`.

### 4. Optional: tune capture on a recording

`--record` also saves a low-resolution recording of the session (`record/`, needs `ffmpeg`), so
capture changes can be tested later without playing again. `--trace` also logs the trigger's
per-frame values to `trace.csv`.

```bash
.venv/bin/gametext capture --game fft --record
.venv/bin/gametext replay sessions/fft/20261204_171614 --out /tmp/fires.json     # re-run the trigger
.venv/bin/python eval/still_gaps.py sessions/fft/20261204_171614                 # find missed lines
```

- `gametext replay SESSION [--set setting=value ...]` re-runs the trigger the session was
  captured with, using the settings recorded in its `session.json` (`--trigger box|stability`
  to choose another), and prints how many frames it would save. Try a setting with e.g.
  `--set still_time=0.8`; to keep it for a game, put it in the profile (see below).
- `eval/still_gaps.py SESSION [--fires fires.json]` lists the moments where the screen held
  still for a second or more but nothing was saved, against the live saves or a replay, and draws
  them on a contact sheet (`still_gaps_<session>.png`). Bubbles on that sheet are missed lines.
- `eval/` also scores the older trigger and the line merging against hand-labelled ground truth;
  see [`eval/README.md`](eval/README.md).

## Games

| Game | Profile | Live test |
|---|---|---|
| Triangle Strategy | `games/triangle_strategy.toml` | 57 min, 272 saves, about 85% useful |
| Final Fantasy Tactics: The Ivalice Chronicles | `games/fft.toml` | 22 min, 61 saves, 1 line missed (skipped within a second), extracted end to end |
| Tactics Ogre: Reborn | `games/tactics_ogre.toml` | 18 min, 39 saves, no missed lines found |
| Crayon Shin-chan: Shiro and the Coal Town | `games/shinchan.toml` | Tested with the older trigger; see the dataset above |

The Triangle Strategy and Tactics Ogre tests ran before the last two capture rules (one save per
pair of bubbles, skip repeats); replaying their recordings with them removes 17 and 2 saves,
all repeats.

### Adding a game

Create `games/<name>.toml`:

```toml
name = "my_game"
title = "My Game"                 # given to Claude as context
language = "Japanese"
window_title = "MY GAME"          # part of the window title is enough, any capitals

[capture]
region = [0.0, 0.04, 1.0, 1.0]    # part of the window to watch: [left, top, right, bottom]; here it skips the title bar
```

Every other setting has a generic default; see `games/shinchan.toml` for the full list. To
change how the text-box trigger behaves for one game, add a `[capture.box]` section, for example:

```toml
[capture.box]
still_time = 0.8                  # save sooner after a line finishes (for fast readers)
```

The settings are the fields of `BoxParams` in `gametext/boxtrigger.py`; each session records the
ones it used. Then run `gametext capture --game my_game`.

## Development

```bash
.venv/bin/python -m pytest
```

Ideas worth revisiting later are in [`BACKLOG.md`](BACKLOG.md).

Project layout:

```
gametext/
  window.py      find and grab the game window (X11)
  boxtrigger.py  decide when to capture: the text-box trigger (default)
  trigger.py     the older whole-screen stability trigger
  hotkey.py      global hotkey; manual.py captures on key presses
  capture.py     capture loop; filters.py skips black screens
  record.py      optional low-resolution recording; replay.py re-runs a trigger on it
  extract.py     Claude request, structured output, batch submit/collect
  store.py       per-session SQLite store (resumable, never overwrites)
  dedup.py       merge per-frame lines into a clean list
  session.py     session.json: profile, settings and code version of a session
  cli.py         gametext capture | extract | lines | replay
eval/            replay checks and evaluation against labelled ground truth (development only)
games/           one profile per game
data/            datasets produced with earlier versions
tests/
```
