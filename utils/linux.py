"""
Linux window management utilities.
Alternative to win32.py for Linux systems.
"""
from typing import Tuple, Optional
import subprocess
import logging

logger = logging.getLogger(__name__)


def get_window_rect(
    window_title: str,
    border_offsets: Tuple[int, int, int, int] = (0, 0, 0, 0),
) -> Tuple[int, int, int, int]:
    """
    Get window rectangle using xdotool (requires xdotool to be installed).

    Args:
        window_title: Window title to search for
        border_offsets: (left, top, right, bottom) border offsets

    Returns:
        Tuple of (left, top, width, height)
    """
    if not window_title:
        raise ValueError("Window title cannot be empty")

    try:
        # Try searching by class first (more reliable for CS2)
        window_id = None
        if "Counter-Strike" in window_title or "cs2" in window_title.lower():
            result = subprocess.run(
                ["xdotool", "search", "--class", "cs2"],
                capture_output=True,
                text=True,
                check=False
            )
            window_ids = result.stdout.strip().split('\n')
            if window_ids and window_ids[0]:
                window_id = window_ids[0]

        # Fallback to name search
        if not window_id:
            result = subprocess.run(
                ["xdotool", "search", "--name", window_title],
                capture_output=True,
                text=True,
                check=True
            )

            window_ids = result.stdout.strip().split('\n')
            if not window_ids or not window_ids[0]:
                raise ValueError(f"Window not found: {window_title}")

            # Use first matching window
            window_id = window_ids[0]

        # Get window geometry
        result = subprocess.run(
            ["xdotool", "getwindowgeometry", "--shell", window_id],
            capture_output=True,
            text=True,
            check=True
        )

        # Parse output
        geometry = {}
        for line in result.stdout.strip().split('\n'):
            if '=' in line:
                key, value = line.split('=', 1)
                geometry[key] = int(value)

        left = geometry.get('X', 0)
        top = geometry.get('Y', 0)
        width = geometry.get('WIDTH', 0)
        height = geometry.get('HEIGHT', 0)

        # Apply border offsets
        left += border_offsets[0]
        top += border_offsets[1]
        width -= border_offsets[0] + border_offsets[2]
        height -= border_offsets[1] + border_offsets[3]

        return (left, top, width, height)

    except subprocess.CalledProcessError as e:
        logger.error(f"xdotool command failed: {e}")
        raise ValueError(f"Failed to get window rect for: {window_title}")
    except FileNotFoundError:
        logger.error("xdotool not found. Install it: sudo pacman -S xdotool")
        raise ValueError("xdotool is not installed")


def find_window(title: str) -> Optional[int]:
    """
    Find window by title.

    Args:
        title: Window title to search for

    Returns:
        Window ID or None if not found
    """
    try:
        result = subprocess.run(
            ["xdotool", "search", "--name", title],
            capture_output=True,
            text=True,
            check=False
        )

        window_ids = result.stdout.strip().split('\n')
        if window_ids and window_ids[0]:
            return int(window_ids[0])
        return None

    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        return None


def get_foreground_window_title() -> str:
    """
    Get title of the currently active window.

    Returns:
        Window title string
    """
    try:
        # Get active window ID
        result = subprocess.run(
            ["xdotool", "getactivewindow"],
            capture_output=True,
            text=True,
            check=True
        )
        window_id = result.stdout.strip()

        # Get window title
        result = subprocess.run(
            ["xdotool", "getwindowname", window_id],
            capture_output=True,
            text=True,
            check=True
        )
        return result.stdout.strip()

    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def get_screen_size() -> Tuple[int, int]:
    """
    Get primary screen size using xdpyinfo.

    Returns:
        Tuple of (width, height)
    """
    try:
        result = subprocess.run(
            ["xdpyinfo"],
            capture_output=True,
            text=True,
            check=True
        )

        for line in result.stdout.split('\n'):
            if 'dimensions:' in line:
                # Example: "  dimensions:    1920x1080 pixels (508x285 millimeters)"
                dims = line.split()[1]  # "1920x1080"
                width, height = dims.split('x')
                return (int(width), int(height))

    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        pass

    # xdpyinfo is often not installed; ask the X server directly rather than
    # returning a guess that silently misplaces every absolute click.
    try:
        from Xlib import display
        screen = display.Display().screen()
        return (screen.width_in_pixels, screen.height_in_pixels)
    except Exception:
        logger.warning("Could not determine screen size - assuming 1920x1080")
        return (1920, 1080)
