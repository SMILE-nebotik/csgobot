"""Human-like mouse motion wrapper (WindMouse).

Wraps a mouse-control backend so a single LARGE relative move - a discrete,
one-shot camera TURN (currently: the damage-scan "look behind" sweep) - is
emitted as a short, slightly curved and jittered path via
utils.windmouse.wind_mouse instead of one rigid teleport-delta. Small moves
pass straight through unchanged.

Deliberately NOT used for aim tracking (accuracy-critical, already smoothed
frame-by-frame - WindMouse wander would only hurt precision) NOR for
navigation steering (2026-07-21: also a frame-by-frame signal, already eased
by the navigator's own yaw_smooth EMA - routing that through WindMouse too
meant two independent smoothers fighting the same converging correction,
which could visibly wobble left/right instead of settling, worst while
standing still turning in place). Only genuinely one-shot camera gestures
belong here. Everything other than move_relative (press/release/move/...) is
delegated straight to the wrapped backend.
"""

from math import hypot

from .windmouse import wind_mouse


class HumanMouse:
    def __init__(self, mouse, enabled: bool = True, min_dist: float = 120.0,
                 max_substeps: int = 14):
        # Plain assignment; __getattr__ below only fires for names NOT set here,
        # so these never recurse.
        self._mouse = mouse
        self.enabled = enabled
        self.min_dist = min_dist
        self.max_substeps = max_substeps

    def move_relative(self, dx: int, dy: int = 0) -> None:
        dx = int(dx)
        dy = int(dy)
        dist = hypot(dx, dy)
        # Small correction, or humanizing disabled -> send as-is (precise).
        if not self.enabled or dist <= self.min_dist:
            if dx or dy:
                self._mouse.move_relative(dx, dy)
            return

        # Build a full WindMouse path (curved + jittered), then SUBSAMPLE it to
        # at most max_substeps points. WindMouse naturally emits hundreds-to-
        # thousands of ~1px steps (and oscillates around the target), which
        # would flood XTest if sent verbatim; subsampling keeps the human shape
        # while bounding the number of real mouse events per turn.
        pts = [(0, 0)]

        def cb(x: int, y: int) -> None:
            pts.append((x, y))

        wind_mouse(0, 0, dx, dy, move_callback=cb)
        # Force the path to end exactly on the requested delta (WindMouse stops
        # within ~1px), so repeated turns don't accumulate drift.
        if pts[-1] != (dx, dy):
            pts.append((dx, dy))

        # Pick <= max_substeps evenly-spaced path points (always incl. the last).
        n = len(pts)
        k = min(self.max_substeps, n - 1)
        if k <= 0:
            return
        idxs = [round(i * (n - 1) / k) for i in range(1, k + 1)]
        prev = (0, 0)
        for i in idxs:
            x, y = pts[i]
            ddx, ddy = x - prev[0], y - prev[1]
            prev = (x, y)
            if ddx or ddy:
                self._mouse.move_relative(int(ddx), int(ddy))

    def __getattr__(self, name):
        # Delegate press/release/move/etc. to the wrapped backend. Only called
        # for attributes not set in __init__, so no recursion on _mouse.
        return getattr(self._mouse, name)
