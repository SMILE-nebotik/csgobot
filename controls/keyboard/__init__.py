from typing import Dict, Type

from .base import BaseKeyboardControls

_CONTROLS: Dict[str, Type[BaseKeyboardControls]] = {}
_LOAD_ERRORS: Dict[str, str] = {}


def get_keyboard_controls(name: str) -> BaseKeyboardControls:
    _ensure_controls_loaded()

    if name not in _CONTROLS:
        available = list(_CONTROLS.keys())
        error_msg = f"Unknown keyboard control: {name}. Available: {available}"
        if name in _LOAD_ERRORS:
            error_msg += f"\nLoad error for '{name}': {_LOAD_ERRORS[name]}"
        raise ValueError(error_msg)

    return _CONTROLS[name]()


def list_keyboard_controls() -> list:
    _ensure_controls_loaded()
    return list(_CONTROLS.keys())


def _try_load(name: str, module: str, class_name: str) -> None:
    try:
        mod = __import__(module, fromlist=[class_name])
        _CONTROLS[name] = getattr(mod, class_name)
    except Exception as e:
        _LOAD_ERRORS[name] = f"{type(e).__name__}: {e}"


def _ensure_controls_loaded():
    if _CONTROLS:
        return

    _try_load("xtest", "controls.keyboard.xtest_keyboard", "XTestKeyboardControls")
    _try_load("uinput", "controls.keyboard.uinput_keyboard", "UInputKeyboardControls")
    _try_load("win32", "controls.keyboard.win32_keyboard", "Win32KeyboardControls")


__all__ = [
    "BaseKeyboardControls",
    "get_keyboard_controls",
    "list_keyboard_controls",
]
