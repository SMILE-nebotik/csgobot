"""
Minimap (radar) player-position reader - first step toward map movement.

This does NOT move anything yet. It just locates the local player's blip on
the CS2 radar so later navigation code has a position signal to work with.
The radar is a fixed corner of the HUD, so we crop that rectangle out of the
already-captured frame (no extra screen grab needed when capture_region is
the full window) and find the player's coloured arrow by HSV colour, taking
the largest matching blob's centroid.

Everything here is tuned against the preview overlay: the rectangle and the
HSV range almost certainly need adjusting for your resolution / radar
settings / HUD colour, and the preview draws both the search box and the
detected point so you can dial them in live.
"""

from typing import Optional, Tuple

import cv2
import numpy as np


class MinimapReader:
    """Finds the local player's blip on the radar.

    left_frac / top_frac: top-left corner of the radar, as fractions of the
        frame's width/height respectively.
    size_frac: side length of the (square) radar, as a fraction of the
        frame's HEIGHT. Using a single size for both axes - rather than
        independent width/height fractions - keeps the search box actually
        square in pixels regardless of the capture's aspect ratio; height is
        the reference axis since it doesn't change on ultrawide setups.
    hsv_low / hsv_high: inclusive HSV bounds of the player-arrow colour.
    min_area: ignore blobs smaller than this (px) - kills speckle noise.
    """

    def __init__(
        self,
        left_frac: float,
        top_frac: float,
        size_frac: float,
        hsv_low: Tuple[int, int, int],
        hsv_high: Tuple[int, int, int],
        min_area: float = 4.0,
    ):
        self.left_frac = left_frac
        self.top_frac = top_frac
        self.size_frac = size_frac
        self.hsv_low = np.array(hsv_low, dtype=np.uint8)
        self.hsv_high = np.array(hsv_high, dtype=np.uint8)
        self.min_area = min_area

    def rect_pixels(self, frame_w: int, frame_h: int) -> Tuple[int, int, int, int]:
        """The radar search rectangle in pixel coords (x0, y0, x1, y1) -
        always square (size_frac * frame_h on both axes)."""
        size_px = int(self.size_frac * frame_h)
        x0 = int(self.left_frac * frame_w)
        y0 = int(self.top_frac * frame_h)
        return x0, y0, x0 + size_px, y0 + size_px

    def to_radar_local(self, frame_frac: Optional[Tuple[float, float]],
                       frame_w: int, frame_h: int) -> Optional[Tuple[float, float]]:
        """Convert a whole-frame fraction (what read() returns) into a
        radar-local fraction (0..1 inside the radar box). This is the stable
        "where am I on the map" coordinate the navigator/waypoints use - it
        doesn't shift if the radar rect config changes. Returns None if the
        point is outside the radar box or input is None."""
        if frame_frac is None:
            return None
        x0, y0, x1, y1 = self.rect_pixels(frame_w, frame_h)
        w = x1 - x0
        h = y1 - y0
        if w <= 0 or h <= 0:
            return None
        px = frame_frac[0] * frame_w
        py = frame_frac[1] * frame_h
        lx = (px - x0) / w
        ly = (py - y0) / h
        if not (0.0 <= lx <= 1.0 and 0.0 <= ly <= 1.0):
            return None
        return (lx, ly)

    def read(self, frame: np.ndarray) -> Optional[Tuple[float, float]]:
        """Return the player blip position as (fx, fy) fractions of the WHOLE
        frame (0..1), or None if not found. Fractions keep it resolution- and
        display-size-independent, so the preview can place a marker directly.
        """
        if frame is None or frame.ndim != 3:
            return None
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = self.rect_pixels(w, h)
        if x1 <= x0 or y1 <= y0:
            return None

        crop = frame[y0:y1, x0:x1]
        if crop.size == 0:
            return None
        if crop.shape[2] == 4:  # BGRA -> BGR
            crop = crop[:, :, :3]

        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, self.hsv_low, self.hsv_high)

        contours, _ = cv2.findContours(
            mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None

        biggest = max(contours, key=cv2.contourArea)
        if cv2.contourArea(biggest) < self.min_area:
            return None

        m = cv2.moments(biggest)
        if m["m00"] == 0:
            return None
        local_x = m["m10"] / m["m00"]
        local_y = m["m01"] / m["m00"]

        fx = (x0 + local_x) / w
        fy = (y0 + local_y) / h
        return (fx, fy)
