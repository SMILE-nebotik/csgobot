from abc import ABC, abstractmethod


class BaseKeyboardControls(ABC):
    """Injects real key events into the focused window (the game).

    Keys are named by lowercase string: single characters ("r", "w", "a")
    or named keys ("space", "shift", "ctrl", "enter"). Backends map those
    to whatever their platform needs (X11 keysyms, virtual key codes, ...).
    """

    _type: str = "base"

    @property
    def type(self) -> str:
        return self._type

    @abstractmethod
    def press(self, key: str) -> None:
        """Press and hold a key (no release)."""

    @abstractmethod
    def release(self, key: str) -> None:
        """Release a previously pressed key."""

    def tap(self, key: str, hold_ms: float = 30.0) -> None:
        """Press, briefly hold, then release a key. A short hold (not an
        instant press+release) is what a game's input sampling reliably
        registers as one keystroke."""
        import time
        self.press(key)
        time.sleep(max(0.0, hold_ms) / 1000.0)
        self.release(key)

    def type_text(self, text: str, char_delay_ms: float = 12.0) -> None:
        """Type a literal string (used to send console commands). Default
        best-effort implementation taps each character by name; backends that
        can handle shifted symbols (e.g. '_') should override this."""
        import time
        for ch in text:
            key = "space" if ch == " " else ch
            try:
                self.tap(key)
            except Exception:
                pass
            time.sleep(max(0.0, char_delay_ms) / 1000.0)
