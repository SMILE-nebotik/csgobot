"""Global hotkeys on Windows via the `keyboard` package.

`keyboard`'s hotkey strings ("ctrl+shift+k", "\\", "]", ...) already match
config.py's HotkeyConfig values directly - no parsing needed here, unlike
linux_hotkeys.py which has to build combos itself out of raw evdev key codes.
The one exception is HotkeyConfig.activation, which is an int (58) left over
from evdev's KEY_CAPSLOCK numbering; `keyboard` wants a name, not a code.

Registering with `keyboard.add_hotkey` installs its hook immediately and runs
it on a background thread the library manages itself - there is no separate
"start listening" step the way there is for the evdev backend, which has to
open device files and run its own poll loop. `start()`/`stop()` are still
implemented that way here purely so main.py's call pattern
(add_hotkey * N, then start(), then stop() on shutdown) doesn't need a
platform check.
"""
import logging
from typing import Callable, List, Tuple

logger = logging.getLogger(__name__)

# HotkeyConfig.activation=58 is evdev's KEY_CAPSLOCK - the only place a raw
# code reaches this backend instead of an already-`keyboard`-shaped string.
_EVDEV_CODE_NAMES = {58: "caps lock"}


def _combo_str(combo) -> str:
    if isinstance(combo, int):
        name = _EVDEV_CODE_NAMES.get(combo)
        if name is None:
            raise ValueError(f"Unknown raw key code for the Windows hotkey "
                             f"backend: {combo} (only CAPS LOCK/58 is mapped)")
        return name
    return str(combo)


class HotkeyListener:
    def __init__(self):
        self._combos: List[Tuple[str, Callable]] = []
        self._started = False

    def add_hotkey(self, combo, callback: Callable) -> None:
        self._combos.append((_combo_str(combo), callback))

    def start(self) -> bool:
        import keyboard
        ok = True
        for combo, callback in self._combos:
            try:
                keyboard.add_hotkey(combo, callback)
            except Exception as e:
                logger.error(f"Could not register hotkey '{combo}': {e}")
                ok = False
        self._started = True
        logger.info(f"Hotkeys active ({len(self._combos)} bound)")
        return ok

    def stop(self) -> None:
        if not self._started:
            return
        try:
            import keyboard
            keyboard.unhook_all()
        except Exception as e:
            logger.debug(f"unhook_all failed (probably already unhooked): {e}")
        self._started = False
