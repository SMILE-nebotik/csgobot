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

import logging
import random
from collections import deque
from dataclasses import dataclass, field
from math import atan2, degrees, hypot
from typing import List, Optional, Set, Tuple

from .graph import WaypointGraph
from .missions import Mission

logger = logging.getLogger("Navigator")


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
    def __init__(self, graph: WaypointGraph, mission: Mission, fov_mouse, config,
                 navmesh=None):
        self.graph = graph
        self.mission = mission
        self.fov = fov_mouse
        self.cfg = config
        # Optional NavMesh (movement/navmesh.py): when present, BOTH the route
        # AND the patrol goals come from the real mesh - the hand-authored
        # coarse graph (movement/maps/*.json) had guessed, wrong coordinates
        # (e.g. t_spawn placed at the top when it's at the bottom), so we don't
        # trust it for goals when a mesh is available.
        self.navmesh = navmesh

        # Navmesh-derived patrol goals (correct walkable spots, ping-ponged).
        self._nav_patrol: List[Tuple[float, float]] = []
        self._patrol_i = 0
        self._patrol_dir = 1
        self._last_goal_pt: Optional[Tuple[float, float]] = None  # for random_goal
        if self.navmesh is not None:
            from .missions import PatrolMission
            if isinstance(self.mission, PatrolMission):
                self._nav_patrol = self.navmesh.patrol_points(
                    getattr(self.cfg, "patrol_points", 12))

        # Active route as a list of radar-local POINTS to walk through, plus
        # a label for the goal we're heading to (for the preview).
        self._route: List[Tuple[float, float]] = []
        self._route_i: int = 0
        self._goal_name: Optional[str] = None

        self._hist: deque = deque()          # (t, x, y)
        self._vel = (0.0, 0.0)               # EMA-smoothed radar velocity
        self._stuck_frames = 0
        self._recover_frames = 0
        self._recover_side = "d"             # alternates each recovery episode
        self._stuck_episodes = 0             # consecutive recoveries w/o a real route advance
        self._last_stuck_pos: Optional[Tuple[float, float]] = None
        self._wobble_frames_left = 0         # human-walk strafe drift (see _walk_keys)
        self._wobble_key: Optional[str] = None
        self._wobble_last_t: Optional[float] = None
        self._facing_ema: Optional[float] = None  # smoothed facing angle
        self._turning = False                # turn-in-place hysteresis state
        self._yaw_ema = 0.0                  # smoothed yaw output
        self._last_pos: Optional[Tuple[float, float]] = None  # for teleport detect
        self._no_progress_frames = 0         # frames since the last real route
                                              # advance, spans turn AND walk -
                                              # see _detect_stuck's docstring

    # ---- introspection for preview ----
    @property
    def target(self) -> Optional[str]:
        """Named callout we're heading to (for display)."""
        return self._goal_name

    def _cur_point(self) -> Optional[Tuple[float, float]]:
        if 0 <= self._route_i < len(self._route):
            return self._route[self._route_i]
        return None

    def route_points(self) -> List[Tuple[float, float]]:
        """Remaining route points (for the preview overlay)."""
        return self._route[self._route_i:]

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
        self._route = []
        self._route_i = 0
        self._goal_name = None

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

    def _smooth_yaw(self, yaw: float) -> int:
        """Low-pass the mouse yaw so turns ease in/out instead of snapping -
        the main source of the remaining jerkiness."""
        self._yaw_ema = (self.cfg.yaw_smooth * yaw
                         + (1 - self.cfg.yaw_smooth) * self._yaw_ema)
        return int(self._yaw_ema)

    def reset(self) -> None:
        """Public: forget everything and rebuild from scratch next frame
        (called on death/respawn from the main loop)."""
        self._full_reset()
        self._last_pos = None

    def _full_reset(self) -> None:
        """Drop all motion state (route, heading, velocity, yaw). Used on a
        detected teleport/respawn so nothing stale carries over."""
        self.reset_route()
        self._hist.clear()
        self._vel = (0.0, 0.0)
        self._facing_ema = None
        self._turning = False
        self._yaw_ema = 0.0
        self._stuck_frames = 0
        self._recover_frames = 0
        self._stuck_episodes = 0
        self._last_stuck_pos = None
        self._no_progress_frames = 0
        self._last_goal_pt = None
        self._wobble_frames_left = 0
        self._wobble_key = None
        self._wobble_last_t = None

    def _smooth_facing(self, facing: Optional[float]) -> Optional[float]:
        """Damp the (jumpy) cone-read facing: EMA on the angle, and reject
        one-frame ~flips (noise) so the character doesn't jerk. Keeps the last
        good value when facing is momentarily lost."""
        if facing is None:
            return self._facing_ema
        if self._facing_ema is None:
            self._facing_ema = facing
            return facing
        diff = _wrap180(facing - self._facing_ema)
        if abs(diff) > self.cfg.facing_flip_reject_deg:
            # implausible jump for one frame - damp hard instead of following
            diff *= 0.15
        self._facing_ema = _wrap180(self._facing_ema + self.cfg.facing_smooth * diff)
        return self._facing_ema

    def _ensure_route(self, pos):
        """Make sure there's a route to walk; pick a new goal when the route is
        empty/finished, and build the route to it."""
        if self._cur_point() is not None:
            return

        # Navmesh patrol: goals are real walkable areas from the mesh.
        if self._nav_patrol:
            if getattr(self.cfg, "patrol_random", False) and self.navmesh is not None:
                # Random reachable goal each time -> the route actually varies
                # instead of tracing the same fixed loop (the old ping-pong
                # tour only ever visited a handful of the sampled points).
                goal_pt = (self.navmesh.random_goal(pos, self._last_goal_pt)
                           or self._nav_patrol[self._patrol_i])
                self._goal_name = "area (random)"
            else:
                # Deterministic ping-pong over the sampled patrol points
                # (fallback when patrol_random is off).
                goal_pt = self._nav_patrol[self._patrol_i]
                self._goal_name = f"area {self._patrol_i + 1}/{len(self._nav_patrol)}"
                n = len(self._nav_patrol)
                self._patrol_i += self._patrol_dir
                if self._patrol_i >= n:
                    self._patrol_dir = -1
                    self._patrol_i = n - 2 if n >= 2 else 0
                elif self._patrol_i < 0:
                    self._patrol_dir = 1
                    self._patrol_i = 1 if n >= 2 else 0
            self._last_goal_pt = goal_pt
            self._route = self.navmesh.path_points(pos, goal_pt) or [goal_pt]
            self._route_i = 0
            logger.debug(f"new goal '{self._goal_name}' -> {len(self._route)} route points")
            return

        # Otherwise use the coarse graph for goal selection (waypoint mode, or
        # rush/hunt missions - those still need callout coords calibrated).
        start = self.graph.nearest_node(pos)
        goal = self.mission.next_goal(self.graph, start)
        if goal is None:
            self.reset_route()
            return
        self._goal_name = goal
        goal_pos = self.graph.pos(goal)
        if self.navmesh is not None:
            self._route = self.navmesh.path_points(pos, goal_pos) or [goal_pos]
        else:
            names = self.graph.shortest_path(start, goal) if start else [goal]
            self._route = [self.graph.pos(n) for n in (names or [goal])]
        self._route_i = 0
        logger.debug(f"new goal '{self._goal_name}' -> {len(self._route)} route points")

    def _advance_if_reached(self, pos):
        # skip past every point already within reach (navmesh points are dense)
        while self._cur_point() is not None:
            tx, ty = self._cur_point()
            if hypot(pos[0] - tx, pos[1] - ty) < self.cfg.waypoint_reach_frac:
                self._route_i += 1
                self._stuck_episodes = 0   # real progress - the current path isn't blocked
                self._no_progress_frames = 0
            else:
                break
        if self._cur_point() is None:      # finished this route -> new goal
            self.reset_route()
            self._ensure_route(pos)

    def _steer(self, pos, heading_deg: float) -> Tuple[int, float]:
        """Yaw (mouse dx) to rotate the view so 'forward' points at the target,
        plus the absolute heading error in degrees (so the caller can decide
        to turn in place instead of walking a curve into a wall/orbit).
        heading_deg is the player's current facing in radar space."""
        tgt = self._cur_point()
        if tgt is None:
            return 0, 0.0
        tx, ty = tgt
        dx, dy = tx - pos[0], ty - pos[1]
        dist = hypot(dx, dy)
        if dist < 1e-5:
            return 0, 0.0
        # Steering off a point we're about to reach amplifies ordinary radar-
        # position noise into huge frame-to-frame angle swings (atan2 of a
        # near-zero vector) - look ahead to a farther already-computed route
        # point instead so the direction vector stays long enough to be
        # numerically stable (this is what was causing the bot to stand
        # still, camera trembling/staring at a wall right as it approached a
        # point - unrelated to radar-position source, happens with a normal
        # minimap too).
        look_i = self._route_i
        while dist < self.cfg.steer_min_dist_frac and look_i + 1 < len(self._route):
            look_i += 1
            tx, ty = self._route[look_i]
            dx, dy = tx - pos[0], ty - pos[1]
            dist = hypot(dx, dy)
        desired = _angle_deg(dx, dy)
        err = _wrap180(desired - heading_deg)      # how far to rotate view
        if abs(err) < self.cfg.steer_deadzone_deg:
            return 0, abs(err)                     # good enough - don't jitter
        mouse_units, _ = self.fov.angle_to_mouse(self.cfg.turn_gain * err, 0.0)
        yaw = self.cfg.turn_sign * mouse_units
        cap = self.cfg.max_turn_per_frame
        yaw = max(-cap, min(cap, yaw))
        return int(yaw), abs(err)

    def _walk_keys(self, base_keys, now: float) -> set:
        """base_keys plus an occasional brief strafe drift while walking
        straight, so patrol doesn't look like a robot tracing a perfect line -
        real players drift a little. Only called from the plain "walking
        forward" branch (never during turn-in-place/recover/kickstart), and
        NEVER touches the mouse - aim stays exactly as precise as before."""
        if not getattr(self.cfg, "human_walk_wobble", False):
            return base_keys
        if self._wobble_last_t is None:
            self._wobble_last_t = now
        dt = max(0.0, now - self._wobble_last_t)
        self._wobble_last_t = now

        if self._wobble_frames_left > 0:
            self._wobble_frames_left -= 1
            return base_keys | {self._wobble_key}

        rate = getattr(self.cfg, "wobble_chance_per_sec", 0.0)
        if rate > 0 and random.random() < rate * dt:
            lo, hi = getattr(self.cfg, "wobble_duration_frames", (3, 7))
            self._wobble_frames_left = random.randint(lo, hi)
            self._wobble_key = random.choice(("a", "d"))
            return base_keys | {self._wobble_key}
        return base_keys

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

    def _reset_stuck(self, pos):
        """Clear the stall counter (used whenever we're deliberately not walking
        forward - turning in place / kickstart - so those don't look 'stuck')."""
        self._stuck_frames = 0
        self._last_stuck_pos = pos

    # ---- main ----
    def update(self, pos: Tuple[float, float], now: float,
               facing_deg: Optional[float] = None) -> NavCommand:
        """facing_deg: the player's true facing from the radar FOV cone
        (MinimapReader.read_facing). When available it's used directly for
        steering - far more reliable than inferring heading from blip motion,
        which was the root cause of the "moves randomly" behaviour. Velocity-
        derived heading stays as a fallback for frames where the cone isn't
        readable."""
        # Death / respawn / teleport: a big one-frame jump in radar position
        # means we've been moved (and the route is now stale + heading garbage).
        # Throw everything away so we rebuild fresh from the new position -
        # this is what fixes the "after death it keeps an old/second route".
        if (self._last_pos is not None
                and hypot(pos[0] - self._last_pos[0], pos[1] - self._last_pos[1])
                > self.cfg.reset_jump_frac):
            self._full_reset()
        self._last_pos = pos

        vel = self._update_velocity(pos, now)
        self._ensure_route(pos)
        self._advance_if_reached(pos)

        if self._cur_point() is None:
            return NavCommand(keys=set(), yaw=self._smooth_yaw(0), state="idle")

        base_keys = {"w"}
        if self.cfg.walk:
            base_keys.add("shift")

        def _recover_cmd():
            """JUMP + strafe (alternating side) + a gentle turn to peel off
            geometry. A jump frees the bot most of the time; the half-max turn
            shimmies off the wall instead of spinning."""
            keys = base_keys | {self._recover_side}
            if getattr(self.cfg, "recover_jump", True):
                keys.add("space")
            return NavCommand(
                keys=keys,
                yaw=self._smooth_yaw(self.cfg.turn_sign * self.cfg.max_turn_per_frame // 2),
                state="recover")

        # Already peeling off from a detected stall -> keep going a few frames.
        if self._recover_frames > 0:
            self._recover_frames -= 1
            return _recover_cmd()

        # Chronic-stuck check: frames since the last REAL route advance,
        # spanning both "turn" and "navigate" states (unlike _detect_stuck
        # below, which only counts frames actually spent walking and gets
        # wiped every time a turn interrupts it - see _reset_stuck). Without
        # this, a route point that needs an almost-full reversal to face
        # (e.g. a navmesh point close in 2D radar space but actually behind
        # geometry/on a different level - dust2 verticality) produces an
        # infinite turn->walk-a-few-frames->turn-back ping-pong: each walk
        # burst is short enough to never reach stuck_frames before the next
        # turn resets it, so the jump-recovery below never fires and the bot
        # visibly stands there flipping direction forever (2026-07-22, user
        # log: route_left unchanged for 4+ seconds while cycling turn/navigate
        # every ~0.6-1s). This is the escape valve: no real progress for long
        # enough OVERALL, regardless of which sub-state caused it -> force
        # the same jump+strafe recovery used for a walking stall.
        self._no_progress_frames += 1
        if self._no_progress_frames >= self.cfg.chronic_stuck_frames:
            self._no_progress_frames = 0
            self._turning = False
            self._recover_frames = self.cfg.recover_frames
            self._recover_side = "a" if self._recover_side == "d" else "d"
            self._stuck_episodes += 1
            logger.info(f"chronic stuck near '{self._goal_name}' (turn/walk cycling with no "
                        f"route progress) - recovery episode {self._stuck_episodes}/"
                        f"{self.cfg.stuck_reroute_after}")
            if self._stuck_episodes >= self.cfg.stuck_reroute_after:
                logger.info(f"rerouting - '{self._goal_name}' looked blocked")
                self.reset_route()
                self._stuck_episodes = 0
            return _recover_cmd()

        # Prefer true facing (from the FOV cone, smoothed); fall back to motion.
        heading = self._smooth_facing(facing_deg)
        state = "navigate"
        if heading is None:
            speed = hypot(vel[0], vel[1])
            if speed < self.cfg.heading_min_speed:
                # No facing AND not moving - kickstart forward. Standing here
                # is NOT being stuck, so don't let it accrue a false jump.
                self._reset_stuck(pos)
                return NavCommand(keys=base_keys, yaw=self._smooth_yaw(0), state="kickstart")
            heading = _angle_deg(vel[0], vel[1])
            state = "navigate(vel)"

        yaw, err = self._steer(pos, heading)
        yaw = self._smooth_yaw(yaw)   # ease turns so the view doesn't snap/jerk
        # Turn IN PLACE (release W) when the target is well off to the side,
        # with HYSTERESIS so the walk/turn decision doesn't flicker.
        if self._turning:
            if err < self.cfg.turn_in_place_deg - self.cfg.turn_hysteresis_deg:
                self._turning = False
                logger.debug(f"turn-in-place done (err={err:.1f}deg)")
        elif err > self.cfg.turn_in_place_deg:
            self._turning = True
            logger.debug(f"turn-in-place start (err={err:.1f}deg, heading={heading:.1f})")
        if self._turning:
            # Standing still to rotate is NOT being stuck - reset the stall
            # counter so a jump never fires just because we paused to turn.
            self._reset_stuck(pos)
            return NavCommand(keys=set(), yaw=yaw, state="turn")

        # Actually walking forward: only NOW judge "stuck". A genuine stall
        # (not moving while holding W for stuck_frames) starts a jump recovery -
        # so the jump only fires when the bot is really wedged, not on a timer.
        self._detect_stuck(pos)
        if self._stuck_frames >= self.cfg.stuck_frames:
            self._recover_frames = self.cfg.recover_frames
            self._stuck_frames = 0
            self._recover_side = "a" if self._recover_side == "d" else "d"
            self._stuck_episodes += 1
            logger.info(f"stuck near '{self._goal_name}' (pos={pos[0]:.3f},{pos[1]:.3f}) - "
                        f"recovery episode {self._stuck_episodes}/{self.cfg.stuck_reroute_after}")
            if self._stuck_episodes >= self.cfg.stuck_reroute_after:
                # Jump+strafe alone hasn't been getting anywhere for several
                # episodes in a row - the goal/path itself is probably the
                # problem, not just one bad step. Drop the route so a fresh
                # goal gets picked once this recovery pass finishes, instead
                # of walking straight back into the same wall.
                logger.info(f"rerouting - '{self._goal_name}' looked blocked")
                self.reset_route()
                self._stuck_episodes = 0
            return _recover_cmd()
        return NavCommand(keys=self._walk_keys(base_keys, now), yaw=yaw, state=state)
