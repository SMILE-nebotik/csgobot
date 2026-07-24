"""Capture the game window directly through X11, for Wayland sessions.

Under a wlroots compositor the X root window has no content - grabbing it (what
plain mss does) returns a solid black frame. CS2 is still an XWayland client
though, so its own window DOES hold real pixels, and X11 can read them.

Capture goes through mss pointed at the game window instead of at the root.
That matters a lot: mss talks XCB and uses MIT-SHM, so the pixels never cross
the X socket, while python-xlib is pure Python and copies everything. Measured
at 1920x1088 on the dev machine:

    python-xlib XGetImage    51.0 ms    20 FPS
    mss/XShmGetImage          5.8 ms   174 FPS

python-xlib is still used for the things that happen rarely - finding the
window and reading where it currently sits.

Regions arrive in root/screen coordinates (that is what xdotool reports), so
they are translated into window-local ones, and any part falling outside the
window is left black rather than resized: the caller's shape is a contract.

Note the returned array is reused between calls (allocating 8 MB per frame cost
more than the capture). SharedFrameBuffer.write copies it straight away, which
is the only consumer; anything holding on to a frame must copy it first.
"""
import logging
import time
from typing import Any, Dict, Optional

import numpy as np

from .base import BaseGrabber

logger = logging.getLogger(__name__)

# Frames between window-position re-reads (see _refresh_origin).
_ORIGIN_EVERY = 10
# Minimum gap between repeated "capture failed" warnings, so a persistent
# failure doesn't flood the log at frame rate.
_FAIL_LOG_EVERY_S = 2.0


class XWaylandWindowGrabber(BaseGrabber):

    _type = "xwayland_window"

    def initialize(self, window_title: str = "Counter-Strike 2",
                   window_class: str = "cs2", **kwargs: Any) -> None:
        import mss
        from Xlib import display

        self._display = display.Display()
        self._root = self._display.screen().root
        self._title = window_title
        self._class = window_class
        self._win = None
        self._origin = (0, 0)
        self._since_origin = 0
        self._out = None            # reused output buffer
        self._out_key = None        # (shape, overlap rect) it is valid for

        self._sct = mss.MSS()
        self._impl = self._sct._impl
        # Whatever xcb wrapper types the root drawable/visual use, so this
        # window's own values can be substituted in the same shape.
        self._drawable_type = type(self._impl.drawable)
        self._visualid_type = type(self._impl.drawable_visual_id)
        self._last_fail_log = 0.0

    # --- window lookup ---------------------------------------------------
    def _matches(self, win) -> bool:
        try:
            name = win.get_wm_name()
            if name and self._title.lower() in name.lower():
                return True
            cls = win.get_wm_class()
            if cls and any(self._class.lower() in c.lower() for c in cls):
                return True
        except Exception:
            pass
        return False

    def _find(self, win=None):
        win = win if win is not None else self._root
        try:
            children = win.query_tree().children
        except Exception:
            return None
        for c in children:
            try:
                if c.get_attributes().map_state and self._matches(c):
                    g = c.get_geometry()
                    if g.width > 1 and g.height > 1:
                        return c
            except Exception:
                pass
            found = self._find(c)
            if found is not None:
                return found
        return None

    def _ensure_window(self) -> bool:
        """Re-resolve the window when we have none or it went away (that
        happens on a CS2 restart, and on unmap)."""
        if self._win is not None:
            try:
                self._win.get_geometry()
                return True
            except Exception:
                self._win = None
        self._win = self._find()
        if self._win is None:
            return False
        self._impl.drawable = self._drawable_type(self._win.id)
        # mss/XShmGetImage rejects the reply unless depth+visual match what it
        # was told to expect - it reads those from the ROOT screen at MSS()
        # construction, and CS2's window (GL/Vulkan compositing surface) is
        # not guaranteed to share the root's visual. Without this every grab
        # on the substituted drawable raised and the code below caught it,
        # cleared self._win, and re-bound next frame - forever, never
        # actually returning a frame (looked like a capture-bound/retry loop
        # in the log with no visible error, since the exception only logged
        # at DEBUG).
        try:
            self._impl.drawable_depth = self._win.get_geometry().depth
            self._impl.drawable_visual_id = self._visualid_type(
                self._win.get_attributes().visual)
        except Exception as e:
            logger.warning(f"Could not read window depth/visual, capture "
                           f"will likely fail: {e}")
        self._refresh_origin()
        logger.info(f"XWayland capture bound to window 0x{self._win.id:x} "
                    f"at {self._origin} (depth={self._impl.drawable_depth})")
        return True

    def _refresh_origin(self) -> None:
        """Where the window currently sits on screen, so a windowed (or moved,
        or re-tiled) CS2 keeps being captured correctly instead of the capture
        staying pinned to wherever the window was at startup.

        This is a synchronous round-trip, so it is amortised over several
        frames; the position is at most ~0.1 s stale, which no aim decision can
        notice.
        """
        try:
            t = self._win.translate_coords(self._root, 0, 0)
            # translate_coords gives the offset OF the root IN the window, so
            # the window's own origin on screen is the negation.
            self._origin = (-t.x, -t.y)
        except Exception:
            pass

    # --- capture ---------------------------------------------------------
    def get_image(self, grab_area: Optional[Dict[str, int]] = None) -> Optional[np.ndarray]:
        if not self._ensure_window():
            return None
        try:
            self._since_origin += 1
            if self._since_origin >= _ORIGIN_EVERY:
                self._since_origin = 0
                self._refresh_origin()

            g = self._win.get_geometry()
            if grab_area:
                x = int(grab_area.get("left", 0)) - self._origin[0]
                y = int(grab_area.get("top", 0)) - self._origin[1]
                w = int(grab_area.get("width", g.width))
                h = int(grab_area.get("height", g.height))
            else:
                x = y = 0
                w, h = g.width, g.height
            if w <= 0 or h <= 0:
                return None

            # The shared frame buffer is allocated for exactly (h, w, 4) BGRA,
            # so the shape is fixed. capture_region is rounded up to a multiple
            # of 32, which routinely asks for a few rows past the bottom of a
            # 1080-tall window - read the overlap, leave the rest black.
            sx, sy = max(0, x), max(0, y)
            ex, ey = min(g.width, x + w), min(g.height, y + h)

            # Reuse the buffer: at 1920x1088 allocating and zeroing 8 MB every
            # frame cost more than the capture itself. Only the padding needs
            # to be zero, and it stays zero as long as the overlap is the same
            # rectangle, so re-zero solely when that changes.
            key = (h, w, sx - x, sy - y, ex - x, ey - y)
            if self._out is None or self._out_key != key:
                self._out = np.zeros((h, w, 4), dtype=np.uint8)
                self._out_key = key
            out = self._out

            if ex <= sx or ey <= sy:
                return out                      # region entirely off-window
            rw, rh = ex - sx, ey - sy

            shot = self._sct.grab({"left": sx, "top": sy, "width": rw, "height": rh})
            sub = np.frombuffer(shot.raw, dtype=np.uint8)
            if sub.size < rw * rh * 4:
                return None
            out[sy - y:ey - y, sx - x:ex - x] = sub[:rw * rh * 4].reshape(rh, rw, 4)
            return out
        except Exception as e:
            # Throttled to a real level: this used to be DEBUG-only, so a
            # capture that failed on every single frame produced no visible
            # error at all - just an endless stream of "bound" re-resolves.
            now = time.monotonic()
            if now - self._last_fail_log >= _FAIL_LOG_EVERY_S:
                self._last_fail_log = now
                logger.warning(f"XWayland window capture failed: {e}")
            self._win = None                    # force a re-resolve next frame
            return None

    def cleanup(self) -> None:
        for closer in (getattr(self, "_sct", None), getattr(self, "_display", None)):
            try:
                closer and closer.close()
            except Exception:
                pass
