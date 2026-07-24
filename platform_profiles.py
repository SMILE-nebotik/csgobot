"""Which capture/input backends to use for the session we're running under.

Everything the bot touches the OS with - screen capture, mouse, keyboard,
window geometry - has a different right answer on X11 vs a wlroots Wayland
compositor, so they are grouped into one named profile instead of being picked
independently by each subsystem.

Measured on this machine (Hyprland, 2560x1600@240, scale 1.25):

  capture, 640x640 region
    mss (X11 root)         0.6 ms  but the frame is ALL BLACK under Wayland -
                                   rootless XWayland has no root window content
    grim (wlroots)        42.0 ms  real picture, ~24 FPS - the fixed cost is
                                   process spawn, so even 64x64 takes ~30 ms
    XGetImage on window    8.8 ms  real picture, ~114 FPS  <- what hyprland uses

  mouse move_relative
    ydotool subprocess     ~ms      per call - far too slow to aim with
    evdev UInput          2.6 us    same kernel path, in-process

CS2 is an XWayland client even on Hyprland, so its window is a real X11 window:
XGetImage on that window returns actual pixels while capturing the X root does
not. Input goes the other way - it must enter below the compositor via
/dev/uinput, because XTEST only reaches X clients' own event queue and the
compositor owns the real pointer.
"""
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import List, Optional

LINUX_X11 = "linux_x11"
LINUX_HYPRLAND = "linux_hyprland"
WINDOWS = "windows"
AUTO = "auto"


@dataclass
class PlatformProfile:
    key: str
    label: str
    grabbers: List[str]       # tried in order, first that loads wins
    mice: List[str]
    keyboards: List[str]
    window_backend: str       # "xdotool" (X11/XWayland) or "win32"
    supported: bool = True
    requires: List[str] = field(default_factory=list)   # binaries that must exist


PROFILES = {
    LINUX_X11: PlatformProfile(
        key=LINUX_X11,
        label="Linux · X11",
        # mss reads the X root window - correct and fast on a real X11 session.
        grabbers=["mss"],
        # XTEST sends a genuine relative motion event; pynput/pyautogui warp an
        # absolute position that clamps at screen edges (see xtest_relative_mouse).
        mice=["xtest_relative", "pynput", "pyautogui"],
        keyboards=["xtest"],
        window_backend="xdotool",
        requires=["xdotool"],
    ),
    LINUX_HYPRLAND: PlatformProfile(
        key=LINUX_HYPRLAND,
        label="Linux · Hyprland (Wayland)",
        # Capture the CS2 XWayland window directly; grim is the slow fallback.
        grabbers=["xwayland_window", "wayland_grim"],
        # uinput is the only path that reaches a Wayland compositor at all.
        mice=["uinput", "xtest_relative"],
        keyboards=["uinput", "xtest"],
        window_backend="xdotool",
        requires=["xdotool"],
    ),
    WINDOWS: PlatformProfile(
        key=WINDOWS,
        label="Windows 10/11",
        # dxcam needs a real GPU/driver (DXGI desktop duplication) - falls
        # back to plain GDI (win32) then mss if it can't load or init.
        grabbers=["dxcam_capture", "dxcam", "win32", "mss"],
        mice=["win32", "pydirectinput", "pyautogui"],
        keyboards=["win32"],
        window_backend="win32",
        supported=True,
    ),
}

ORDER = [LINUX_X11, LINUX_HYPRLAND, WINDOWS]


def detect() -> str:
    """Best guess for the current session, used when the mode is "auto"."""
    if os.name == "nt":
        return WINDOWS
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    desktop = (os.environ.get("XDG_CURRENT_DESKTOP", "")
               + os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")).lower()
    if session == "wayland" or "hyprland" in desktop:
        return LINUX_HYPRLAND
    return LINUX_X11


def resolve(mode: Optional[str]) -> PlatformProfile:
    """Mode string (possibly "auto" or unknown) -> profile."""
    if not mode or mode == AUTO:
        mode = detect()
    return PROFILES.get(mode, PROFILES[detect()])


def missing_requirements(profile: PlatformProfile) -> List[str]:
    return [b for b in profile.requires if not shutil.which(b)]


def check(profile: PlatformProfile) -> List[str]:
    """Human-readable problems that would stop this profile working. Empty =
    looks fine. Cheap enough to call from the GUI on every switch."""
    problems = []
    if not profile.supported:
        return [f"{profile.label} — поки не реалізовано"]
    for b in missing_requirements(profile):
        problems.append(f"не встановлено: {b}")
    if profile.key == LINUX_HYPRLAND:
        if not os.path.exists("/dev/uinput"):
            problems.append("/dev/uinput не існує (модуль uinput не завантажений)")
        elif not os.access("/dev/uinput", os.W_OK):
            problems.append("нема доступу на запис у /dev/uinput "
                            "(треба бути в групі input або запускати від root)")
        if not os.environ.get("DISPLAY"):
            problems.append("DISPLAY не заданий — XWayland не працює, "
                            "захоплення вікна CS2 буде неможливе")
    if profile.key == LINUX_X11 and os.environ.get("XDG_SESSION_TYPE") == "wayland":
        problems.append("сесія насправді Wayland — захоплення екрана дасть "
                        "чорний кадр, обери профіль Hyprland")
    if profile.key == WINDOWS:
        for mod in ("win32api", "win32gui"):
            try:
                __import__(mod)
            except ImportError:
                problems.append(f"pywin32 не встановлено ({mod} не імпортується) - "
                                f"pip install pywin32")
                break
        try:
            import keyboard  # noqa: F401 - controls/hotkeys/win32_hotkeys.py needs this
        except ImportError:
            problems.append("пакет keyboard не встановлено - хоткеї працювати не будуть")
    return problems


def logical_desktop_size() -> tuple:
    """Desktop size in LOGICAL pixels - the space an absolute pointer moves in.

    A uinput ABS axis is mapped by the compositor onto the whole logical
    desktop, so declaring the axis range equal to this makes an axis value and
    a logical coordinate the same number. hyprctl's per-monitor x/y are already
    logical, its width/height are physical.
    """
    try:
        import json
        out = subprocess.run(["hyprctl", "monitors", "-j"],
                             capture_output=True, text=True, timeout=2).stdout
        mons = json.loads(out)
        if mons:
            w = max(int(m["x"] + m["width"] / (m.get("scale") or 1.0)) for m in mons)
            h = max(int(m["y"] + m["height"] / (m.get("scale") or 1.0)) for m in mons)
            if w > 0 and h > 0:
                return (w, h)
    except Exception:
        pass
    # X11 (or hyprctl missing): the root window is in physical pixels.
    try:
        from Xlib import display
        s = display.Display().screen()
        scale = screen_scale()
        return (int(s.width_in_pixels / scale), int(s.height_in_pixels / scale))
    except Exception:
        return (1920, 1080)


def screen_scale() -> float:
    """Compositor scale factor. Absolute pointer coords are in logical pixels
    while xdotool/XGetImage report physical ones, so clicks need dividing by
    this. 1.0 anywhere it can't be determined."""
    try:
        import json
        out = subprocess.run(["hyprctl", "monitors", "-j"],
                             capture_output=True, text=True, timeout=2).stdout
        mons = json.loads(out)
        for m in mons:
            if m.get("focused"):
                return float(m.get("scale") or 1.0)
        if mons:
            return float(mons[0].get("scale") or 1.0)
    except Exception:
        pass
    return 1.0
