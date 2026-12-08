# Backlog

Ideas worth revisiting, roughly in order of value. None is needed for the tool to work today.
Each entry says why it matters, what to try, and how to tell whether it worked.

## Capture

### Lines skipped within a second of finishing
**Why:** the only missed line in the FFT test was one the player skipped before the box had been
still for a second (`still_time`). Fast readers will hit this more often.
**Try:** when a box that has been still for a shorter time (e.g. 0.3 s) changes or disappears
before it was saved, save the frame from just before the change. The older trigger already does
this (`pre_change`); the capture loop keeps the previous frame for it.
**Check:** replay the FFT recordings and run `eval/still_gaps.py` on the result. The skipped
bubble should now be saved, and the number of saves should not rise much.

### Desktop notification when capture breaks
**Why:** in fullscreen you can't see the terminal, so a lost window, black frames or a stopped
recording go unnoticed until the session is over.
**Try:** send the existing status warnings through `notify-send` as well, at most one a minute.
**Check:** minimise the game while capturing; a notification should appear.

### Replays that see exactly what live capture saw
**Why:** recordings keep every 4th pixel, while live capture averages blocks of pixels down to
320 px wide. Thin text can look slightly different, so a replay may save a frame live capture
didn't, or the other way round. Today the difference is small (FFT: 60 saves on replay, 61 live).
**Try:** record the frame already reduced the way the trigger reduces it, or store the reduced
frame next to the recording.
**Check:** replaying a fresh recording gives exactly the live saves.

### Wayland
**Why:** capture and the hotkey need an X11 session. Most desktops now default to Wayland.
**Try:** a second capture backend using the screen-cast portal (PipeWire) for window capture and
the global-shortcuts portal for the hotkey, behind the same small interface as `window.py`.
**Check:** a full session on a Wayland desktop with the same results as on X11.

## Extraction

### Cheaper extraction
**Why:** every frame goes to the most capable model at medium effort, about $0.015 per frame
($0.92 for the 61-frame FFT session). Most frames are plain dialogue boxes.
**Try:** re-extract the already extracted FFT session (`sessions/fft/20261204_171614`) into a
copy of the session with a cheaper model or lower effort, made a setting (`--model`, `--effort`).
Costs about $0.50–$1 per try.
**Check:** compare `gametext lines` output with the current 74 lines: same text, readings and
speakers, and no menus let through. Adopt only if the lines match.

### Sending only the text boxes
**Why:** a full 1600-pixel frame costs far more input than the box with the text in it.
**Try:** crop each frame to the boxes the trigger found, plus a margin.
**Risk:** speaker names often sit outside the box, and the screen type (menu, backlog) is
judged from the whole screen. Needs the same line-for-line comparison as above.

## Output

### Study exports
**Why:** the goal is study-ready lines, and most people study with flashcards.
**Try:** `gametext lines --anki` writing a deck (or a TSV Anki can import) with the Japanese,
reading, English, speaker, and a crop of the frame the line came from.
**Check:** import into Anki; each card shows the line and its picture.

### Line merging edge cases
**Why:** rare, but they lose or truncate a line:
- when frames disagree on a line, the most common reading wins, so a line seen twice while
  half-typed and once finished can keep the half-typed text;
- a short complete line can be merged into a longer line that is still half-typed, and
  `--drop-incomplete` then drops both.

**Try:** prefer finished readings over half-typed ones when choosing, and only merge a short line
into a finished longer one.
**Check:** `eval/dedup_eval.py` must not get worse; add a test for each case.

### Other languages
**Why:** the profile has a `language` setting, but the output columns (`japanese`, hiragana
`reading`) and the line merging (Japanese punctuation) assume Japanese.
**Try:** generic `text` and `reading` columns, with the reading's script chosen per language.
Only worth doing for a real game in another language.

## Sharing the tool

### Installing without a clone
**Why:** game profiles are found next to the source code, so `pip install` from a built package
finds none, and every command needs the X11 library even when only extracting.
**Try:** ship the profiles inside the package (plus a user folder such as
`~/.config/gametext/games/`), and load the X11 code only for `capture`.
**Check:** `pip install .` into a fresh environment, then `gametext extract` on a session copied
from another machine.
