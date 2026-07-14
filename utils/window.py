"""
Cross-platform window management utilities.
Automatically selects the correct backend for the current OS.
"""
import sys
import logging
from typing import Tuple, Optional

logger = logging.getLogger(__name__)

# Determine platform and import appropriate module
if sys.platform == "win32":
    try:
        from .win32 import get_window_rect, find_window, get_foreground_window_title
        BACKEND = "win32"
    except ImportError as e:
        logger.warning(f"Failed to import win32 utilities: {e}")
        BACKEND = None
elif sys.platform in ("linux", "linux2"):
    try:
        from .linux import get_window_rect, find_window, get_foreground_window_title, get_screen_size
        BACKEND = "linux"
    except ImportError as e:
        logger.warning(f"Failed to import linux utilities: {e}")
        BACKEND = None
else:
    logger.warning(f"Unsupported platform: {sys.platform}")
    BACKEND = None


def get_window_rect_safe(
    window_title: str,
    border_offsets: Tuple[int, int, int, int] = (0, 0, 0, 0),
    fallback_region: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[int, int, int, int]:
    """
    Get window rectangle with fallback to manual region.

    Args:
        window_title: Window title to search for
        border_offsets: (left, top, right, bottom) border offsets
        fallback_region: Manual region to use if window not found (left, top, width, height)

    Returns:
        Tuple of (left, top, width, height)
    """
    if BACKEND is None:
        if fallback_region:
            logger.info(f"No window backend available, using fallback region: {fallback_region}")
            return fallback_region
        raise RuntimeError(f"No window management backend available for platform: {sys.platform}")

    try:
        return get_window_rect(window_title, border_offsets)
    except Exception as e:
        logger.warning(f"Failed to get window rect: {e}")
        if fallback_region:
            logger.info(f"Using fallback region: {fallback_region}")
            return fallback_region
        raise


def is_window_backend_available() -> bool:
    """Check if window management backend is available."""
    return BACKEND is not None


def get_backend_name() -> str:
    """Get the name of the current backend."""
    return BACKEND or "none"


__all__ = [
    "get_window_rect",
    "find_window",
    "get_foreground_window_title",
    "get_window_rect_safe",
    "is_window_backend_available",
    "get_backend_name",
]
