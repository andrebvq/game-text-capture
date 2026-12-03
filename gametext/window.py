"""Find and grab a game window on X11.

Grabs the window's own contents with XGetImage, so captures stay clean even when
other windows overlap the game. (Wayland is not supported.)
"""
from __future__ import annotations

import os

import numpy as np
from Xlib import X, display, error


class WindowNotFound(RuntimeError):
    pass


class GameWindow:
    def __init__(self, title: str):
        if os.environ.get("XDG_SESSION_TYPE") == "wayland":
            raise RuntimeError("Wayland session detected: window capture needs an X11 session.")
        self.title = title
        self._display = display.Display()
        self._root = self._display.screen().root
        self._atoms = {
            name: self._display.intern_atom(name)
            for name in ("_NET_CLIENT_LIST", "_NET_WM_NAME", "UTF8_STRING")
        }
        self.window = None
        self.matched_title = None   # the full title of the window actually picked
        self.find()

    def _window_name(self, win) -> str:
        try:
            prop = win.get_full_property(self._atoms["_NET_WM_NAME"], self._atoms["UTF8_STRING"])
            if prop and prop.value:
                return prop.value.decode("utf-8", "replace")
            return win.get_wm_name() or ""
        except error.XError:
            return ""

    def find(self) -> None:
        """Pick the window whose title matches. Exact (case-insensitive) beats substring."""
        prop = self._root.get_full_property(self._atoms["_NET_CLIENT_LIST"], X.AnyPropertyType)
        wanted = self.title.casefold()
        exact, partial = [], []
        for wid in prop.value if prop else []:
            win = self._display.create_resource_object("window", wid)
            title = self._window_name(win)
            name = title.casefold()
            if name == wanted:
                exact.append((win, title))
            elif wanted in name:
                partial.append((win, title))
        matches = exact or partial
        if not matches:
            self.window = None
            raise WindowNotFound(f"No window titled '{self.title}'")
        self.window, self.matched_title = matches[0]

    def grab(self) -> np.ndarray:
        """Return the window contents as an HxWx3 RGB uint8 array."""
        if self.window is None:
            self.find()
        try:
            geom = self.window.get_geometry()
            raw = self.window.get_image(0, 0, geom.width, geom.height, X.ZPixmap, 0xFFFFFFFF)
        except (error.BadDrawable, error.BadWindow, error.BadMatch) as exc:
            self.window = None
            raise WindowNotFound(f"Window lost: {exc}") from exc
        bgrx = np.frombuffer(raw.data, dtype=np.uint8).reshape(geom.height, geom.width, 4)
        return bgrx[:, :, 2::-1]  # BGRX -> RGB (a view on this grab's own new buffer; safe to keep)


def crop_region(frame: np.ndarray, region: tuple[float, float, float, float]) -> np.ndarray:
    h, w = frame.shape[:2]
    left, top, right, bottom = region
    return frame[int(top * h):int(bottom * h), int(left * w):int(right * w)]
