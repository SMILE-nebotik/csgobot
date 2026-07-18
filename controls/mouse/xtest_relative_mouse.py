"""
True relative mouse motion via the X11 XTEST extension.

Both the pynput and pyautogui backends implement "relative move" by
reading the current ABSOLUTE cursor position, adding the requested delta,
and warping the cursor to that new absolute position. The X server clamps
any absolute position to the screen bounds - so once enough moves in one
direction have pinned the (invisible, XTest-driven) cursor against a
screen edge, every further move in that same direction becomes a no-op
(new_position = clamped_edge - delta, immediately re-clamped back to the
edge), while moves in the other direction keep working. That looks
exactly like "one direction stopped responding" during play or during
manual calibration nudging.

XTEST's MotionNotify fake-input event has an `is_relative` flag (the
`detail` field: 0 = absolute, 1 = relative) that pynput/pyautogui never
use. With detail=1, the emitted event is a genuine relative motion - the
game's raw-input path (CS2 with m_rawinput 1) reads it as the real,
un-clamped delta regardless of where the (invisible) cursor position
saturates. This sidesteps the edge-clamping bug entirely instead of
reading/writing an absolute position at all.
"""

from typing import Tuple

from Xlib import X, display
import Xlib.ext.xtest as xtest
from pynput.mouse import Button, Controller

from .base import BaseMouseControls


class XTestRelativeMouseControls(BaseMouseControls):

    _type = "xtest_relative"

    def __init__(self):
        self._display = display.Display()
        # Button press/release/click and absolute move don't have the
        # edge-clamping problem (no delta involved), so reuse pynput for
        # those instead of reimplementing them.
        self._pynput = Controller()

    def _get_button(self, button: str) -> Button:
        buttons = {
            "left": Button.left,
            "right": Button.right,
            "middle": Button.middle,
        }
        return buttons.get(button, Button.left)

    def move(self, x: int, y: int) -> None:
        self._pynput.position = (x, y)

    def move_relative(self, dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        xtest.fake_input(self._display, X.MotionNotify, detail=1, x=dx, y=dy)
        self._display.sync()

    def click(self, button: str = "left") -> None:
        self._pynput.click(self._get_button(button), 1)

    def get_position(self) -> Tuple[int, int]:
        return self._pynput.position

    def press(self, button: str = "left") -> None:
        self._pynput.press(self._get_button(button))

    def release(self, button: str = "left") -> None:
        self._pynput.release(self._get_button(button))
