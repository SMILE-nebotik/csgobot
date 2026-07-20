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


def _wrap180(a: float) -> float:
    """Wrap an angle (deg) to [-180, 180]."""
    while a > 180.0:
        a -= 360.0
    while a < -180.0:
        a += 360.0
    return a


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
        cone_window_px: int = 20,
        cone_s_max: int = 70,
        cone_v_min: int = 180,
        cone_min_px: int = 3,
        facing_smooth: float = 0.4,
        facing_flip_reject_deg: float = 100.0,
        track_max_jump_frac: float = 0.15,
    ):
        self.left_frac = left_frac
        self.top_frac = top_frac
        self.size_frac = size_frac
        self.hsv_low = np.array(hsv_low, dtype=np.uint8)
        self.hsv_high = np.array(hsv_high, dtype=np.uint8)
        self.min_area = min_area
        # Facing-cone detection (read_facing): the local player marker is a
        # cyan dot PLUS a white translucent FOV wedge pointing where the
        # player looks. The wedge is low-saturation/high-value, distinct from
        # the high-saturation dot - so near the dot we grab (S<cone_s_max,
        # V>cone_v_min) pixels and take their centroid direction.
        self.cone_window_px = cone_window_px
        self.cone_s_max = cone_s_max
        self.cone_v_min = cone_v_min
        self.cone_min_px = cone_min_px

        # --- Temporal stability (fixes "arrow jitters" + "enemy red dot read
        # as the player") ---
        # facing_smooth: EMA factor on the (noisy, few-pixel) cone facing angle,
        #   applied HERE at the sensor so preview + navigator both get a stable
        #   angle. facing_flip_reject_deg: damp one-frame ~flips (noise).
        # track_max_jump_frac: if the player blip jumps farther than this in one
        #   frame it's a teleport/respawn, so drop the temporal anchor instead
        #   of dragging it across the map.
        self.facing_smooth = facing_smooth
        self.facing_flip_reject_deg = facing_flip_reject_deg
        self.track_max_jump_frac = track_max_jump_frac
        self._last_pos: Optional[Tuple[float, float]] = None  # last player (frame-frac)
        self._facing_ema: Optional[float] = None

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

    def read_facing(self, frame: np.ndarray,
                    dot_frame_frac: Optional[Tuple[float, float]]) -> Optional[float]:
        """Return the player's facing angle in degrees (radar/screen space:
        0 = +x/east/right, +90 = +y/down/south - the SAME convention the
        navigator uses for headings), or None if the FOV cone can't be found.

        The white FOV wedge sits right next to the cyan position dot and
        points where the player looks. We search a small window centred on the
        already-detected dot for low-saturation/high-value (whitish) pixels,
        exclude the high-saturation dot itself, and take the direction from the
        dot to the cone-pixel centroid. Anchoring to the dot is what makes this
        robust - we never confuse the cone with HUD text or the radar border.
        """
        if frame is None or frame.ndim != 3 or dot_frame_frac is None:
            return None
        h, w = frame.shape[:2]
        cx = int(dot_frame_frac[0] * w)
        cy = int(dot_frame_frac[1] * h)
        r = self.cone_window_px
        x0, y0 = max(0, cx - r), max(0, cy - r)
        x1, y1 = min(w, cx + r), min(h, cy + r)
        if x1 <= x0 or y1 <= y0:
            return None

        crop = frame[y0:y1, x0:x1]
        if crop.shape[2] == 4:
            crop = crop[:, :, :3]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        s = hsv[:, :, 1]
        v = hsv[:, :, 2]
        # whitish cone pixels, excluding the saturated position dot
        cone = (s < self.cone_s_max) & (v > self.cone_v_min) & \
               ~((s > self.hsv_low[1]) & (v > self.hsv_low[2]))
        ys, xs = np.where(cone)
        if len(xs) < self.cone_min_px:
            return None
        # centroid relative to the dot (window is centred on it, minus the
        # clamped-edge offset)
        dx = (xs.mean() + x0) - cx
        dy = (ys.mean() + y0) - cy
        if abs(dx) < 1e-6 and abs(dy) < 1e-6:
            return self._facing_ema
        raw = float(np.degrees(np.arctan2(dy, dx)))
        return self._smooth_facing(raw)

    def _smooth_facing(self, facing: float) -> float:
        """EMA the raw cone-facing angle with one-frame flip rejection, so the
        preview arrow and the navigator both get a steady heading instead of a
        jittering one (the cone is only a few pixels, so the raw centroid
        direction is noisy)."""
        if self._facing_ema is None:
            self._facing_ema = facing
            return facing
        diff = _wrap180(facing - self._facing_ema)
        if abs(diff) > self.facing_flip_reject_deg:
            diff *= 0.15   # implausible one-frame flip -> damp hard, don't follow
        self._facing_ema = _wrap180(self._facing_ema + self.facing_smooth * diff)
        return self._facing_ema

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
        cands = [c for c in contours if cv2.contourArea(c) >= self.min_area]
        if not cands:
            return None

        # The bright/saturated mask catches BOTH the local player AND enemy
        # dots (red on the radar) - picking "largest blob" would sometimes
        # grab an enemy and wreck position/facing. Disambiguation, in order:
        #   1. Only the LOCAL PLAYER has a white FOV cone next to its dot, so
        #      prefer the candidate with the most whitish cone pixels around it.
        #   2. If NO candidate has a cone this frame, pick the one NEAREST last
        #      frame's player position (temporal continuity) rather than the
        #      largest blob - that's what stops a momentary jump onto an enemy
        #      red dot when the cone briefly isn't readable.
        #   3. Only with no cone AND no history do we fall back to largest area.
        s = hsv[:, :, 1]
        v = hsv[:, :, 2]
        cone_mask = (s < self.cone_s_max) & (v > self.cone_v_min)
        ch, cw = mask.shape
        r = self.cone_window_px

        cands_info = []   # (cone_score, area, fx, fy)
        for c in cands:
            m = cv2.moments(c)
            if m["m00"] == 0:
                continue
            cx = m["m10"] / m["m00"]
            cy = m["m01"] / m["m00"]
            xa, ya = max(0, int(cx - r)), max(0, int(cy - r))
            xb, yb = min(cw, int(cx + r)), min(ch, int(cy + r))
            cone_score = int(cone_mask[ya:yb, xa:xb].sum())
            area = cv2.contourArea(c)
            fx = (x0 + cx) / w
            fy = (y0 + cy) / h
            cands_info.append((cone_score, area, fx, fy))

        if not cands_info:
            return None

        with_cone = [c for c in cands_info if c[0] >= self.cone_min_px]
        if with_cone:                                  # (1) real player cone
            chosen = max(with_cone, key=lambda c: (c[0], c[1]))
        elif self._last_pos is not None:               # (2) temporal continuity
            lx, ly = self._last_pos
            chosen = min(cands_info,
                         key=lambda c: (c[2] - lx) ** 2 + (c[3] - ly) ** 2)
        else:                                          # (3) cold start
            chosen = max(cands_info, key=lambda c: c[1])

        pos = (chosen[2], chosen[3])
        # Teleport/respawn: a huge one-frame jump means the old anchor is stale;
        # accept the new position but reset facing history so it re-learns.
        if (self._last_pos is not None
                and ((pos[0] - self._last_pos[0]) ** 2
                     + (pos[1] - self._last_pos[1]) ** 2) ** 0.5
                > self.track_max_jump_frac):
            self._facing_ema = None
        self._last_pos = pos
        return pos
