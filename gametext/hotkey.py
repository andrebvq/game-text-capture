"""A global hotkey on X11: the key is grabbed on the root window, so it works while the game has focus
(and the game doesn't see it). Pick a key the game doesn't use; F9 by default."""
from __future__ import annotations

import select

from Xlib import X, XK, display, error

# Grab the key with every combination of the lock modifiers, or it fails while NumLock is on.
_LOCKS = (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask)


class HotkeyError(RuntimeError):
    pass


class Hotkey:
    def __init__(self, key: str = "F9"):
        self.key = key
        self._display = display.Display()
        self._root = self._display.screen().root
        keysym = XK.string_to_keysym(key)
        if not keysym:
            raise HotkeyError(f"Unknown key name '{key}' (use X key names such as F9, Pause, Insert)")
        self._keycode = self._display.keysym_to_keycode(keysym)
        if not self._keycode:
            raise HotkeyError(f"Key '{key}' is not on this keyboard")
        failed = []
        self._display.set_error_handler(lambda err, *_: failed.append(err))
        for mods in _LOCKS:
            self._root.grab_key(self._keycode, mods, True, X.GrabModeAsync, X.GrabModeAsync)
        self._display.sync()
        self._display.set_error_handler(None)
        if failed:
            raise HotkeyError(f"Could not grab {key}: another program already uses it as a global hotkey")

    def wait(self, timeout: float) -> int:
        """Wait up to `timeout` seconds; return how many times the key was pressed."""
        presses = 0
        if not self._display.pending_events():
            ready, _, _ = select.select([self._display.fileno()], [], [], timeout)
            if not ready:
                return 0
        while self._display.pending_events():
            ev = self._display.next_event()
            if ev.type == X.KeyPress and ev.detail == self._keycode:
                presses += 1
        return presses

    def close(self) -> None:
        try:
            for mods in _LOCKS:
                self._root.ungrab_key(self._keycode, mods)
            self._display.sync()
            self._display.close()
        except error.XError:
            pass
