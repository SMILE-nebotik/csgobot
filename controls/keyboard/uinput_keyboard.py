"""Key injection through /dev/uinput, for Wayland sessions.

Same reasoning as the uinput mouse: XTEST never reaches a Wayland compositor,
a virtual kernel device reaches everything. Key names are the bot's own
lowercase ones (see BaseKeyboardControls), mapped to evdev KEY_* codes.
"""
import time
from typing import Dict

from evdev import UInput
from evdev import ecodes as e

from .base import BaseKeyboardControls

# Names whose evdev code isn't simply KEY_<UPPER>.
_SPECIAL: Dict[str, int] = {
    "space": e.KEY_SPACE, "enter": e.KEY_ENTER, "return": e.KEY_ENTER,
    "tab": e.KEY_TAB, "escape": e.KEY_ESC, "esc": e.KEY_ESC,
    "shift": e.KEY_LEFTSHIFT, "ctrl": e.KEY_LEFTCTRL, "control": e.KEY_LEFTCTRL,
    "alt": e.KEY_LEFTALT, "backspace": e.KEY_BACKSPACE, "delete": e.KEY_DELETE,
    "up": e.KEY_UP, "down": e.KEY_DOWN, "left": e.KEY_LEFT, "right": e.KEY_RIGHT,
    "-": e.KEY_MINUS, "=": e.KEY_EQUAL, ",": e.KEY_COMMA, ".": e.KEY_DOT,
    "/": e.KEY_SLASH, ";": e.KEY_SEMICOLON, "'": e.KEY_APOSTROPHE,
    "[": e.KEY_LEFTBRACE, "]": e.KEY_RIGHTBRACE, "\\": e.KEY_BACKSLASH,
    "`": e.KEY_GRAVE,
}
# Symbols that need shift held, as (unshifted key, shift).
_SHIFTED: Dict[str, int] = {
    "_": e.KEY_MINUS, "+": e.KEY_EQUAL, ":": e.KEY_SEMICOLON, '"': e.KEY_APOSTROPHE,
    "<": e.KEY_COMMA, ">": e.KEY_DOT, "?": e.KEY_SLASH, "~": e.KEY_GRAVE,
    "!": e.KEY_1, "@": e.KEY_2, "#": e.KEY_3, "$": e.KEY_4, "%": e.KEY_5,
    "^": e.KEY_6, "&": e.KEY_7, "*": e.KEY_8, "(": e.KEY_9, ")": e.KEY_0,
}
_SETTLE_S = 0.4


def _keycode(key: str) -> int:
    k = key.lower()
    if k in _SPECIAL:
        return _SPECIAL[k]
    code = getattr(e, f"KEY_{k.upper()}", None)
    if code is None:
        raise ValueError(f"Unknown key: {key}")
    return code


class UInputKeyboardControls(BaseKeyboardControls):

    _type = "uinput"

    def __init__(self):
        # Advertise every key we might send; a uinput device can only emit
        # codes it declared at creation time.
        codes = sorted({v for v in _SPECIAL.values()} |
                       {v for v in _SHIFTED.values()} |
                       {getattr(e, f"KEY_{c.upper()}") for c in
                        "abcdefghijklmnopqrstuvwxyz0123456789"} |
                       {e.KEY_LEFTSHIFT})
        self._ui = UInput({e.EV_KEY: codes}, name="cs2bot-virtual-kbd", version=1)
        time.sleep(_SETTLE_S)

    def press(self, key: str) -> None:
        self._ui.write(e.EV_KEY, _keycode(key), 1)
        self._ui.syn()

    def release(self, key: str) -> None:
        self._ui.write(e.EV_KEY, _keycode(key), 0)
        self._ui.syn()

    def type_text(self, text: str, char_delay_ms: float = 12.0) -> None:
        """Override: handles shifted symbols, which the base implementation
        cannot express (console commands contain '_')."""
        for ch in text:
            try:
                if ch in _SHIFTED:
                    self._ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1)
                    self._tap_code(_SHIFTED[ch])
                    self._ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0)
                    self._ui.syn()
                elif ch.isupper():
                    self._ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1)
                    self._tap_code(_keycode(ch))
                    self._ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0)
                    self._ui.syn()
                else:
                    self._tap_code(_keycode("space" if ch == " " else ch))
            except Exception:
                pass
            time.sleep(max(0.0, char_delay_ms) / 1000.0)

    def _tap_code(self, code: int, hold_ms: float = 20.0) -> None:
        self._ui.write(e.EV_KEY, code, 1)
        self._ui.syn()
        time.sleep(max(0.0, hold_ms) / 1000.0)
        self._ui.write(e.EV_KEY, code, 0)
        self._ui.syn()

    def cleanup(self) -> None:
        try:
            self._ui.close()
        except Exception:
            pass

    def __del__(self):
        self.cleanup()
