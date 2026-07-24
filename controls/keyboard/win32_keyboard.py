"""Key injection on Windows via keybd_event (win32api) - the low-level
technique win32_mouse.py already uses for the mouse (mouse_event), so both
stay consistent and neither needs admin rights.

VK_A..VK_Z / VK_0..VK_9 are just ord('A')..ord('Z') / ord('0')..ord('9') per
the Win32 API itself (documented, stable since Windows 2000) - only the named
and punctuation keys need an explicit table.
"""
import time
from typing import Dict

import win32api
import win32con

from .base import BaseKeyboardControls

KEYEVENTF_KEYUP = 0x0002

_SPECIAL: Dict[str, int] = {
    "space": win32con.VK_SPACE, "enter": win32con.VK_RETURN, "return": win32con.VK_RETURN,
    "tab": win32con.VK_TAB, "escape": win32con.VK_ESCAPE, "esc": win32con.VK_ESCAPE,
    "shift": win32con.VK_SHIFT, "ctrl": win32con.VK_CONTROL, "control": win32con.VK_CONTROL,
    "alt": win32con.VK_MENU, "backspace": win32con.VK_BACK, "delete": win32con.VK_DELETE,
    "up": win32con.VK_UP, "down": win32con.VK_DOWN, "left": win32con.VK_LEFT, "right": win32con.VK_RIGHT,
    "capslock": win32con.VK_CAPITAL, "caps lock": win32con.VK_CAPITAL,
    "-": win32con.VK_OEM_MINUS, "=": win32con.VK_OEM_PLUS, ",": win32con.VK_OEM_COMMA,
    ".": win32con.VK_OEM_PERIOD, "/": win32con.VK_OEM_2, ";": win32con.VK_OEM_1,
    "'": win32con.VK_OEM_7, "[": win32con.VK_OEM_4, "]": win32con.VK_OEM_6,
    "\\": win32con.VK_OEM_5, "`": win32con.VK_OEM_3,
}
# Shifted symbol -> the unshifted key name that produces it (US layout, same
# assumption uinput_keyboard.py makes on Linux).
_SHIFTED: Dict[str, str] = {
    "_": "-", "+": "=", ":": ";", '"': "'", "<": ",", ">": ".", "?": "/", "~": "`",
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0",
}


def _keycode(key: str) -> int:
    k = key.lower()
    if k in _SPECIAL:
        return _SPECIAL[k]
    if len(k) == 1 and (k.isalpha() or k.isdigit()):
        return ord(k.upper())
    raise ValueError(f"Unknown key: {key!r}")


class Win32KeyboardControls(BaseKeyboardControls):

    _type = "win32"

    def press(self, key: str) -> None:
        win32api.keybd_event(_keycode(key), 0, 0, 0)

    def release(self, key: str) -> None:
        win32api.keybd_event(_keycode(key), 0, KEYEVENTF_KEYUP, 0)

    def type_text(self, text: str, char_delay_ms: float = 12.0) -> None:
        """Override: handles shifted symbols, which the base implementation
        cannot express (console commands contain '_')."""
        for ch in text:
            try:
                if ch in _SHIFTED:
                    self.press("shift"); self._tap_code(_keycode(_SHIFTED[ch])); self.release("shift")
                elif ch.isupper():
                    self.press("shift"); self._tap_code(_keycode(ch)); self.release("shift")
                else:
                    self._tap_code(_keycode("space" if ch == " " else ch))
            except Exception:
                pass
            time.sleep(max(0.0, char_delay_ms) / 1000.0)

    def _tap_code(self, code: int, hold_ms: float = 20.0) -> None:
        win32api.keybd_event(code, 0, 0, 0)
        time.sleep(max(0.0, hold_ms) / 1000.0)
        win32api.keybd_event(code, 0, KEYEVENTF_KEYUP, 0)
