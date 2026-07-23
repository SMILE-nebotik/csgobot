"""Global hotkeys via evdev, so the bot does not have to run as root.

The `keyboard` package refuses to start unless euid is 0 - it checks the uid
itself rather than whether the input devices are actually readable. Being in
the `input` group is enough to read /dev/input/event*, so that check is the
only thing that forced sudo.

That mattered beyond tidiness: under sudo the process loses the user's
WAYLAND_DISPLAY/XAUTHORITY, so on a Wayland session Qt cannot open a display
and neither the GUI nor the X11 capture path works at all.

Devices are opened read-only and never grabbed exclusively - the game must keep
receiving the same keystrokes.
"""
import logging
import selectors
import threading
from typing import Callable, Dict, List, Optional, Set, Tuple

import evdev
from evdev import ecodes as e

logger = logging.getLogger(__name__)

_MODIFIERS = {
    "ctrl": {e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL},
    "control": {e.KEY_LEFTCTRL, e.KEY_RIGHTCTRL},
    "shift": {e.KEY_LEFTSHIFT, e.KEY_RIGHTSHIFT},
    "alt": {e.KEY_LEFTALT, e.KEY_RIGHTALT},
}
_ALL_MODIFIER_CODES = {c for codes in _MODIFIERS.values() for c in codes}

# Names whose evdev code isn't KEY_<UPPER>.
_NAMED = {
    "\\": e.KEY_BACKSLASH, "]": e.KEY_RIGHTBRACE, "[": e.KEY_LEFTBRACE,
    "/": e.KEY_SLASH, ";": e.KEY_SEMICOLON, "'": e.KEY_APOSTROPHE,
    ",": e.KEY_COMMA, ".": e.KEY_DOT, "-": e.KEY_MINUS, "=": e.KEY_EQUAL,
    "`": e.KEY_GRAVE, "space": e.KEY_SPACE, "enter": e.KEY_ENTER,
    "tab": e.KEY_TAB, "esc": e.KEY_ESC, "escape": e.KEY_ESC,
    "capslock": e.KEY_CAPSLOCK, "caps lock": e.KEY_CAPSLOCK,
}


def _key_code(name) -> int:
    """Accept an evdev code straight through - config uses 58 for CAPS LOCK,
    which is already the Linux input code."""
    if isinstance(name, int):
        return name
    k = name.strip().lower()
    if k in _NAMED:
        return _NAMED[k]
    code = getattr(e, f"KEY_{k.upper()}", None)
    if code is None:
        raise ValueError(f"Unknown hotkey key: {name!r}")
    return code


def parse(combo) -> Tuple[int, Set[str]]:
    """"ctrl+shift+k" -> (KEY_K, {"ctrl","shift"}). Ints pass through as keys."""
    if isinstance(combo, int):
        return _key_code(combo), set()
    parts = [p for p in str(combo).split("+") if p != ""] or [str(combo)]
    if len(parts) == 1:
        return _key_code(parts[0]), set()
    mods = set()
    for p in parts[:-1]:
        p = p.strip().lower()
        if p not in _MODIFIERS:
            raise ValueError(f"Unknown modifier: {p!r}")
        mods.add("ctrl" if p == "control" else p)
    return _key_code(parts[-1]), mods


class HotkeyListener:
    """Watches every keyboard device and fires callbacks on key-down."""

    def __init__(self):
        self._binds: Dict[Tuple[int, frozenset], List[Callable]] = {}
        self._held: Set[int] = set()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._devices: List[evdev.InputDevice] = []

    def add_hotkey(self, combo, callback: Callable) -> None:
        code, mods = parse(combo)
        self._binds.setdefault((code, frozenset(mods)), []).append(callback)

    # --- device handling -------------------------------------------------
    @staticmethod
    def _keyboards() -> List[evdev.InputDevice]:
        found = []
        for path in evdev.list_devices():          # only lists what we can open
            try:
                dev = evdev.InputDevice(path)
            except Exception:
                continue
            keys = dev.capabilities().get(e.EV_KEY, [])
            # A real keyboard has letter keys; this filters out mice, which
            # also report EV_KEY (their buttons).
            if e.KEY_A in keys and e.KEY_Z in keys:
                found.append(dev)
            else:
                dev.close()
        return found

    def start(self) -> bool:
        self._devices = self._keyboards()
        if not self._devices:
            logger.error("No readable keyboard devices - hotkeys are off. "
                         "Add your user to the 'input' group: "
                         "sudo usermod -aG input $USER  (then re-login)")
            return False
        logger.info(f"Hotkeys active on {len(self._devices)} keyboard device(s)")
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def _loop(self) -> None:
        sel = selectors.DefaultSelector()
        for dev in self._devices:
            try:
                sel.register(dev, selectors.EVENT_READ)
            except Exception:
                pass
        while not self._stop.is_set():
            try:
                for key, _mask in sel.select(timeout=0.2):
                    for event in key.fileobj.read():
                        if event.type == e.EV_KEY:
                            self._on_key(event)
            except OSError:
                # A device disappeared (unplug / suspend); drop it and go on.
                self._reopen(sel)
            except Exception as ex:
                logger.debug(f"hotkey loop: {ex}")

    def _reopen(self, sel) -> None:
        for dev in list(self._devices):
            try:
                dev.read_one()
            except Exception:
                try:
                    sel.unregister(dev)
                except Exception:
                    pass
                self._devices.remove(dev)

    def _on_key(self, event) -> None:
        code, value = event.code, event.value
        if code in _ALL_MODIFIER_CODES:
            if value == 1:
                self._held.add(code)
            elif value == 0:
                self._held.discard(code)
            return
        if value != 1:                 # 1 = press; ignore repeat(2)/release(0)
            return
        active = {name for name, codes in _MODIFIERS.items()
                  if name != "control" and codes & self._held}
        for callback in self._binds.get((code, frozenset(active)), []):
            try:
                callback()
            except Exception as ex:
                logger.error(f"hotkey callback failed: {ex}")

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        for dev in self._devices:
            try:
                dev.close()
            except Exception:
                pass
        self._devices = []
