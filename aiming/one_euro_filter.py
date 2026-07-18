"""
One Euro Filter for target-position smoothing.

Reference: Casiez, Roussel, Vogel - "1€ Filter: A Simple Speed-based
Low-pass Filter for Noisy Input in Interactive Systems" (CHI 2012).
https://gery.casiez.net/1euro/

Why this instead of a plain low-pass / divide-by-constant smoothing:
it adapts its cutoff to the signal's speed, so slow jitter (a stationary
target whose YOLO bbox center wobbles a couple pixels frame to frame) gets
smoothed out, while a fast-moving target is tracked with low lag. A fixed
low-pass (or dividing the raw move by a constant, as the old
`smoothing_factor` does) has to trade one off against the other globally.
"""

import math
from typing import Optional, Tuple


class _LowPassFilter:
    """Exponential low-pass filter with an externally supplied alpha."""

    def __init__(self):
        self._y: Optional[float] = None

    def filter(self, value: float, alpha: float) -> float:
        if self._y is None:
            result = value
        else:
            result = alpha * value + (1.0 - alpha) * self._y
        self._y = result
        return result

    def reset(self) -> None:
        self._y = None

    @property
    def last_value(self) -> Optional[float]:
        return self._y


class OneEuroFilter:
    """
    Single-axis One Euro Filter.

    Args:
        min_cutoff: Minimum cutoff frequency (Hz). Lower = more smoothing
            of slow/stationary jitter, but more lag on the initial move.
        beta: Speed coefficient. Higher = cutoff opens up faster as the
            signal speeds up, i.e. less lag when the target moves fast.
        d_cutoff: Cutoff frequency used to smooth the derivative estimate
            itself (rarely needs tuning).
    """

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.0, d_cutoff: float = 1.0):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff

        self._x_filt = _LowPassFilter()
        self._dx_filt = _LowPassFilter()
        self._last_time: Optional[float] = None
        self._last_dx: float = 0.0

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def reset(self) -> None:
        self._x_filt.reset()
        self._dx_filt.reset()
        self._last_time = None
        self._last_dx = 0.0

    def __call__(self, x: float, t: Optional[float] = None) -> float:
        """
        Filter one sample.

        Args:
            x: Raw signal value.
            t: Timestamp (seconds, e.g. time.perf_counter()). If omitted,
               a fixed dt of 1/60s is assumed for the first call and the
               filter falls back to treating this as a fresh start.

        Returns:
            Filtered value.
        """
        if self._last_time is None or t is None:
            dt = 1.0 / 60.0
        else:
            dt = max(t - self._last_time, 1e-6)
        if t is not None:
            self._last_time = t

        prev_x = self._x_filt.last_value
        dx = 0.0 if prev_x is None else (x - prev_x) / dt

        edx = self._dx_filt.filter(dx, self._alpha(self.d_cutoff, dt))
        self._last_dx = edx

        cutoff = self.min_cutoff + self.beta * abs(edx)
        return self._x_filt.filter(x, self._alpha(cutoff, dt))

    @property
    def velocity(self) -> float:
        """Last filtered derivative estimate (signal units / second)."""
        return self._last_dx


class OneEuroFilter2D:
    """Convenience wrapper: one OneEuroFilter per axis, filtered together."""

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.0, d_cutoff: float = 1.0):
        self._fx = OneEuroFilter(min_cutoff, beta, d_cutoff)
        self._fy = OneEuroFilter(min_cutoff, beta, d_cutoff)

    def filter(self, x: float, y: float, t: Optional[float] = None) -> Tuple[float, float]:
        return self._fx(x, t), self._fy(y, t)

    def reset(self) -> None:
        self._fx.reset()
        self._fy.reset()

    @property
    def velocity(self) -> Tuple[float, float]:
        """Filtered (vx, vy) in signal units (pixels) per second."""
        return self._fx.velocity, self._fy.velocity
