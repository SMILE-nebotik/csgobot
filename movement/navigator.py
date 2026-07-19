"""
MapNavigator - turns "I'm here on the radar, I want to reach node X" into
per-frame movement commands (which WASD keys to hold + how much to turn the
mouse), by steering the player's heading toward the next waypoint.

Heading is inferred from how the player blip actually MOVES on the radar over
the last fraction of a second (not from the tiny arrow icon, which is too
small to read reliably). That makes it robust: we don't need to know facing,
only observe motion and correct it. When standing still there's no motion to
read, so we "kickstart" (hold W briefly) until a heading appears.

All positions are radar-local normalized (0..1). Turning uses the same
FOVMouseMovement.angle_to_mouse x360 calibration as the aimbot, so a degree
of steering is the same magnitude a degree of aiming would be.
"""

from collections import deque
from dataclasses import dataclass, field
from math import atan2, degrees, hypot
from typing import List, Optional, Set, Tuple

from .graph import WaypointGraph
from .missions import Mission


@dataclass
class NavCommand:
    keys: Set[str] = field(default_factory=set)  # WASD (+ maybe 'shift') to HOLD
    yaw: int = 0                                  # horizontal mouse delta this frame
    state: str = "idle"                           # for preview/telemetry


def _angle_deg(vx: float, vy: float) -> float:
    """Direction of a radar-space vector, degrees. Radar y is DOWN, but both
    heading and desired directions live in the same space so it cancels."""
    return degrees(atan2(vy, vx))


def _wrap180(a: float) -> float:
    """Wrap an angle (deg) to [-180, 180]."""
    while a > 180.0:
        a -= 360.0
    while a < -180.0:
        a += 360.0
    return a


class MapNavigator:
    def __init__(self, graph: WaypointGraph, mission: Mission, fov_mouse, config):
        self.graph = graph
        self.mission = mission
        self.fov = fov_mouse
        self.cfg = config

        self.path: List[str] = []
        self.path_i: int = 0

        self._hist: deque = deque()          # (t, x, y)
        self._vel = (0.0, 0.0)               # EMA-smoothed radar velocity
        self._stuck_frames = 0
        self._recover_frames = 0
        self._last_stuck_pos: Optional[Tuple[float, float]] = None

    # ---- introspection for preview ----
    @property
    def target(self) -> Optional[str]:
        if 0 <= self.path_i < len(self.path):
            return self.path[self.path_i]
        return None

    # ---- lifecycle ----
    def stop(self) -> NavCommand:
        """Called when navigation is suspended (engaging / disabled). Drops
        movement so the loop releases all keys, and clears motion history so
        heading is re-learned fresh on resume."""
        self._hist.clear()
        self._vel = (0.0, 0.0)
        self._stuck_frames = 0
        self._recover_frames = 0
        return NavCommand(keys=set(), yaw=0, state="idle")

    def reset_route(self) -> None:
        self.path = []
        self.path_i = 0

    # ---- helpers ----
    def _update_velocity(self, pos, now):
        self._hist.append((now, pos[0], pos[1]))
        baseline = self.cfg.heading_baseline_s
        # drop samples older than the baseline window (keep at least 2)
        while len(self._hist) > 2 and (now - self._hist[0][0]) > baseline:
            self._hist.popleft()
        t0, x0, y0 = self._hist[0]
        dt = now - t0
        if dt <= 1e-4:
            raw = (0.0, 0.0)
        else:
            raw = ((pos[0] - x0) / dt, (pos[1] - y0) / dt)
        # light EMA so a single noisy frame doesn't jerk the heading
        a = self.cfg.heading_smooth
        self._vel = (a * raw[0] + (1 - a) * self._vel[0],
                     a * raw[1] + (1 - a) * self._vel[1])
        return self._vel

    def _ensure_path(self, pos):
        """Make sure self.target is a valid node to walk toward; pick a new
        goal from the mission when the route is empty/finished."""
        if self.target is not None:
            return
        start = self.graph.nearest_node(pos)
        goal = self.mission.next_goal(self.graph, start)
        if goal is None or start is None:
            self.path, self.path_i = [], 0
            return
        self.path = self.graph.shortest_path(start, goal) or [goal]
        self.path_i = 0

    def _advance_if_reached(self, pos):
        tgt = self.target
        if tgt is None:
            return
        tx, ty = self.graph.pos(tgt)
        if hypot(pos[0] - tx, pos[1] - ty) < self.cfg.waypoint_reach_frac:
            self.path_i += 1
            if self.target is None:      # finished this route -> new goal
                self.reset_route()
                self._ensure_path(pos)

    def _steer(self, pos, vel) -> int:
        tgt = self.target
        if tgt is None:
            return 0
        tx, ty = self.graph.pos(tgt)
        dx, dy = tx - pos[0], ty - pos[1]
        if hypot(dx, dy) < 1e-5:
            return 0
        desired = _angle_deg(dx, dy)
        heading = _angle_deg(vel[0], vel[1])
        err = _wrap180(desired - heading)          # how far to rotate view
        mouse_units, _ = self.fov.angle_to_mouse(self.cfg.turn_gain * err, 0.0)
        yaw = self.cfg.turn_sign * mouse_units
        cap = self.cfg.max_turn_per_frame
        yaw = max(-cap, min(cap, yaw))
        return int(yaw)

    def _detect_stuck(self, pos):
        if self._last_stuck_pos is None:
            self._last_stuck_pos = pos
            self._stuck_frames = 0
            return
        moved = hypot(pos[0] - self._last_stuck_pos[0], pos[1] - self._last_stuck_pos[1])
        if moved < self.cfg.stuck_move_frac:
            self._stuck_frames += 1
        else:
            self._stuck_frames = 0
            self._last_stuck_pos = pos

    # ---- main ----
    def update(self, pos: Tuple[float, float], now: float) -> NavCommand:
        vel = self._update_velocity(pos, now)
        self._ensure_path(pos)
        self._advance_if_reached(pos)

        if self.target is None:
            return NavCommand(keys=set(), yaw=0, state="idle")

        base_keys = {"w"}
        if self.cfg.walk:
            base_keys.add("shift")

        # Stuck recovery: hard turn + strafe for a few frames to peel off geometry.
        self._detect_stuck(pos)
        if self._recover_frames > 0 or self._stuck_frames >= self.cfg.stuck_frames:
            if self._stuck_frames >= self.cfg.stuck_frames and self._recover_frames == 0:
                self._recover_frames = self.cfg.recover_frames
                self._stuck_frames = 0
            self._recover_frames -= 1
            return NavCommand(keys=base_keys | {"d"},
                              yaw=int(self.cfg.turn_sign * self.cfg.max_turn_per_frame),
                              state="recover")

        speed = hypot(vel[0], vel[1])
        if speed < self.cfg.heading_min_speed:
            # No reliable heading yet - kickstart: just move forward until the
            # blip starts moving, then steering kicks in next frames.
            return NavCommand(keys=base_keys, yaw=0, state="kickstart")

        yaw = self._steer(pos, vel)
        return NavCommand(keys=base_keys, yaw=yaw, state="navigate")
