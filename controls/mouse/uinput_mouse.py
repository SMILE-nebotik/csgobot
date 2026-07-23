"""Mouse injection through /dev/uinput - the only path that works on Wayland.

XTEST puts events into an X client's queue; on a Wayland session the compositor
owns the real pointer and never sees them. A uinput device is a kernel-level
virtual mouse, so libinput picks it up exactly like real hardware and every
client - XWayland ones included - reacts to it. This is what ydotool does
internally, minus the per-call process spawn (2.6 us here vs milliseconds).

Two devices are created because one cannot sensibly do both jobs: a relative
one for aiming (what the game's raw input reads) and an absolute one for
clicking menu buttons at a known screen position.

Absolute coordinates are LOGICAL pixels while xdotool and XGetImage report
PHYSICAL ones, so incoming positions are divided by the compositor scale
(measured: asking for x=500 on a scale-1.25 screen lands the cursor at 399).
"""
import time
from typing import Tuple

from evdev import AbsInfo, UInput
from evdev import ecodes as e

from .base import BaseMouseControls

_BUTTONS = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}
# Compositors need a moment to notice a new input device; without this the
# first events after startup are dropped.
_SETTLE_S = 0.4


class UInputMouseControls(BaseMouseControls):

    _type = "uinput"

    def __init__(self):
        self._rel = UInput(
            {e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL],
             e.EV_KEY: list(_BUTTONS.values())},
            name="cs2bot-virtual-mouse", version=1)

        from platform_profiles import logical_desktop_size, screen_scale
        self._scale = screen_scale() or 1.0
        # Axis range == logical desktop size, so an axis value IS a logical
        # coordinate. Declaring anything else silently rescales every click.
        self._w, self._h = logical_desktop_size()
        self._abs = UInput(
            {e.EV_ABS: [(e.ABS_X, AbsInfo(0, 0, self._w, 0, 0, 0)),
                        (e.ABS_Y, AbsInfo(0, 0, self._h, 0, 0, 0))],
             e.EV_KEY: list(_BUTTONS.values()) + [e.BTN_TOUCH]},
            name="cs2bot-virtual-abs", version=1)
        self._pos = (0, 0)
        time.sleep(_SETTLE_S)

    # --- motion ----------------------------------------------------------
    def move_relative(self, dx: int, dy: int) -> None:
        dx, dy = int(dx), int(dy)
        if dx == 0 and dy == 0:
            return
        if dx:
            self._rel.write(e.EV_REL, e.REL_X, dx)
        if dy:
            self._rel.write(e.EV_REL, e.REL_Y, dy)
        self._rel.syn()

    def move(self, x: int, y: int) -> None:
        """Absolute move, in the same (physical) coordinates xdotool reports."""
        lx = int(x / self._scale)
        ly = int(y / self._scale)
        self._abs.write(e.EV_ABS, e.ABS_X, max(0, min(lx, self._w)))
        self._abs.write(e.EV_ABS, e.ABS_Y, max(0, min(ly, self._h)))
        self._abs.syn()
        self._pos = (int(x), int(y))

    def get_position(self) -> Tuple[int, int]:
        """Compositors do not expose the cursor to clients, so this is only the
        last position we asked for - fine for the click flow, which always
        moves before it reads."""
        return self._pos

    # --- buttons ---------------------------------------------------------
    def _btn(self, button: str) -> int:
        return _BUTTONS.get(button, e.BTN_LEFT)

    def press(self, button: str = "left") -> None:
        self._rel.write(e.EV_KEY, self._btn(button), 1)
        self._rel.syn()

    def release(self, button: str = "left") -> None:
        self._rel.write(e.EV_KEY, self._btn(button), 0)
        self._rel.syn()

    def click(self, button: str = "left") -> None:
        self.press(button)
        time.sleep(0.02)      # games sample input per frame; an instant
        self.release(button)  # press+release can fall between two samples

    def cleanup(self) -> None:
        for dev in (getattr(self, "_rel", None), getattr(self, "_abs", None)):
            try:
                dev and dev.close()
            except Exception:
                pass

    def __del__(self):
        self.cleanup()
