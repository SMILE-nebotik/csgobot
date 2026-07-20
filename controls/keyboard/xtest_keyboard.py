"""Real key injection via the X11 XTEST extension.

Same rationale as controls/mouse/xtest_relative_mouse.py: XTEST emits a
genuine hardware-like input event that a raw-input game (CS2) reads
correctly, rather than trying to stuff characters into a focused widget.
Used for auto-reload (R) and, later, movement (WASD).
"""

from Xlib import X, XK, display
import Xlib.ext.xtest as xtest

from .base import BaseKeyboardControls


# Friendly names -> X11 keysym names for keys whose keysym name differs from
# the friendly name. Single printable characters ("r", "w", "1") are looked
# up directly, so they don't need an entry here.
_KEYSYM_NAMES = {
    "space": "space",
    "enter": "Return",
    "return": "Return",
    "tab": "Tab",
    "esc": "Escape",
    "escape": "Escape",
    "shift": "Shift_L",
    "ctrl": "Control_L",
    "control": "Control_L",
    "alt": "Alt_L",
    "backspace": "BackSpace",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
}


class XTestKeyboardControls(BaseKeyboardControls):

    _type = "xtest"

    def __init__(self):
        self._display = display.Display()
        self._keycode_cache: dict = {}

    def _keycode(self, key: str) -> int:
        key = key.lower()
        if key in self._keycode_cache:
            return self._keycode_cache[key]

        keysym_name = _KEYSYM_NAMES.get(key, key)
        keysym = XK.string_to_keysym(keysym_name)
        if keysym == 0:
            raise ValueError(f"Unknown key name: {key!r}")

        keycode = self._display.keysym_to_keycode(keysym)
        if keycode == 0:
            raise ValueError(f"No keycode on this layout for key: {key!r}")

        self._keycode_cache[key] = keycode
        return keycode

    def press(self, key: str) -> None:
        xtest.fake_input(self._display, X.KeyPress, self._keycode(key))
        self._display.sync()

    def release(self, key: str) -> None:
        xtest.fake_input(self._display, X.KeyRelease, self._keycode(key))
        self._display.sync()

    def type_text(self, text: str, char_delay_ms: float = 12.0) -> None:
        """Type a literal string, handling shifted characters (uppercase, '_',
        ':' ...). For each character we use its Latin-1 codepoint as the X
        keysym, find the physical key that produces it, and check whether that
        key yields the char at its base (unshifted) level - if not, we hold
        Shift. This covers everything a console command needs (letters, digits,
        space, '_', ';', '.', '-', '/') without a hand-maintained table."""
        import time
        shift_kc = self._keycode("shift")
        for ch in text:
            ks = ord(ch)
            kc = self._display.keysym_to_keycode(ks)
            if kc == 0:
                continue
            base = self._display.keycode_to_keysym(kc, 0)  # unshifted level
            need_shift = (base != ks)
            if need_shift:
                xtest.fake_input(self._display, X.KeyPress, shift_kc)
            xtest.fake_input(self._display, X.KeyPress, kc)
            xtest.fake_input(self._display, X.KeyRelease, kc)
            if need_shift:
                xtest.fake_input(self._display, X.KeyRelease, shift_kc)
            self._display.sync()
            time.sleep(max(0.0, char_delay_ms) / 1000.0)
