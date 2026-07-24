"""Global hotkeys, picking the right backend for this OS.

Linux needs evdev (reading /dev/input/event* directly - no root required, see
linux_hotkeys.py for why that replaced the `keyboard` package there). Windows
has no /dev/input at all, but the SAME `keyboard` package works fine there
without admin rights (SetWindowsHookEx-based low-level hooks don't need
elevation on Windows the way raw evdev access needed root on Linux) - so it's
the natural choice for win32_hotkeys.py instead.

Both backends expose the same HotkeyListener interface (add_hotkey/start/stop)
so main.py never needs a platform check.
"""
import sys

if sys.platform == "win32":
    from .win32_hotkeys import HotkeyListener
else:
    from .linux_hotkeys import HotkeyListener

__all__ = ["HotkeyListener"]
