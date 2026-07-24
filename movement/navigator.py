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
        # When present, both route AND patrol goals come from the mesh - the
        # hand-authored graph (movement/maps/*.json) had guessed, wrong coords.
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
        self._stuck_since: Optional[float] = None   # when we last really moved
        self._recover_until: float = 0.0            # recovery runs until this time
        self._recover_side = "d"             # alternates each recovery episode
        self._stuck_episodes = 0             # consecutive recoveries w/o a real route advance
        self._recover_attempts = 0           # recovery tries since the last real advance
        self._last_stuck_pos: Optional[Tuple[float, float]] = None
        self._wobble_frames_left = 0         # human-walk strafe drift (see _walk_keys)
        self._wobble_key: Optional[str] = None
        self._wobble_last_t: Optional[float] = None
        self._facing_ema: Optional[float] = None  # smoothed facing angle
        self._turning = False                # turn-in-place hysteresis state
        self._yaw_ema = 0.0                  # smoothed yaw output
        self._last_pos: Optional[Tuple[float, float]] = None  # for teleport detect
        self._progress_since: Optional[float] = None  # when remaining-dist last shrank
        self._best_remaining = float("inf")  # best remaining arc length so far
        self._cur_area: Optional[int] = None  # tracked navmesh area we're on
        self._world_z: Optional[float] = None  # player height, when GSI has it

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
        self._stuck_since = None
        self._recover_until = 0.0
        # Progress/turn state must not carry across the pause either: a
        # gunfight is not lack of progress, and resuming mid-turn with a
        # saturated yaw EMA threw the first frames of steering off.
        self._progress_since = None
        self._best_remaining = float("inf")
        self._turning = False
        self._yaw_ema = 0.0
        return NavCommand(keys=set(), yaw=0, state="idle")

    def reset_route(self) -> None:
        self._route = []
        self._route_i = 0
        self._goal_name = None
        self._best_remaining = float("inf")   # new route -> new progress baseline
        self._progress_since = None

    def _block_stuck_edge(self, pos) -> None:
        """Blacklist the mesh connection we just failed to cross (e.g. a
        jump-only gap our WASD-only walk can't clear - cache's box/crate
        clutter hits this a lot) so the next reroute doesn't pick the same
        edge again."""
        if self.navmesh is None:
            return
        tgt = self._cur_point()
        if tgt is None:
            return
        a = self._cur_area if self._cur_area is not None else \
            self.navmesh.nearest_area(pos, self._world_z)
        b = self.navmesh.nearest_area(tgt, self._world_z)
        if a is not None and b is not None and a != b:
            self.navmesh.block_edge(a, b)
            logger.info(f"blocked navmesh edge {a}<->{b} near '{self._goal_name}' "
                        f"(repeated stuck crossing it)")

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
        self._stuck_since = None
        self._recover_until = 0.0
        self._stuck_episodes = 0
        self._recover_attempts = 0
        self._last_stuck_pos = None
        self._progress_since = None
        self._last_goal_pt = None
        self._wobble_frames_left = 0
        self._wobble_key = None
        self._wobble_last_t = None
        self._cur_area = None      # teleported: re-acquire the floor globally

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
            # Retry a few goals: path_points returns [] when the goal is
            # unreachable (an island, or an edge we blocked after getting
            # stuck on it). Walking straight at an unreachable goal just
            # means walking into a wall, so pick a different one instead.
            for _ in range(self.cfg.goal_pick_attempts):
                if getattr(self.cfg, "patrol_random", False) and self.navmesh is not None:
                    # Random reachable goal each time -> the route actually
                    # varies instead of tracing the same fixed loop.
                    goal_pt = (self.navmesh.random_goal(pos, self._last_goal_pt)
                               or self._nav_patrol[self._patrol_i])
                    name = "area (random)"
                else:
                    # Deterministic ping-pong over the sampled patrol points
                    # (fallback when patrol_random is off).
                    goal_pt = self._nav_patrol[self._patrol_i]
                    name = f"area {self._patrol_i + 1}/{len(self._nav_patrol)}"
                    n = len(self._nav_patrol)
                    self._patrol_i += self._patrol_dir
                    if self._patrol_i >= n:
                        self._patrol_dir = -1
                        self._patrol_i = n - 2 if n >= 2 else 0
                    elif self._patrol_i < 0:
                        self._patrol_dir = 1
                        self._patrol_i = 1 if n >= 2 else 0
                route = self.navmesh.path_points(pos, goal_pt, self._cur_area)
                if route:
                    self._goal_name = name
                    self._last_goal_pt = goal_pt
                    self._route = route
                    self._route_i = 0
                    logger.debug(f"new goal '{name}' -> {len(route)} route points")
                    return
            logger.warning("no reachable patrol goal found - staying put this frame")
            self.reset_route()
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
            self._route = self.navmesh.path_points(
                pos, goal_pos, self._cur_area) or [goal_pos]
        else:
            names = self.graph.shortest_path(start, goal) if start else [goal]
            self._route = [self.graph.pos(n) for n in (names or [goal])]
        self._route_i = 0
        logger.debug(f"new goal '{self._goal_name}' -> {len(self._route)} route points")

    def _advance_if_reached(self, pos):
        n = len(self._route)
        advanced = False

        # Passed-point test: while the NEXT route point is closer than the
        # current one, the current one is behind us - count it done even if
        # we never came within waypoint_reach_frac of it. Without this,
        # cutting a corner (which _steer's look-ahead does by design) left
        # the point permanently unreached, and once we drew far enough away
        # _steer swung ~180deg back to it - the turn/walk ping-pong that
        # showed up as "chronic stuck" with no route progress.
        while self._route_i + 1 < n:
            cx, cy = self._route[self._route_i]
            nx, ny = self._route[self._route_i + 1]
            if hypot(pos[0] - nx, pos[1] - ny) <= hypot(pos[0] - cx, pos[1] - cy):
                self._route_i += 1
                advanced = True
            else:
                break

        # Plain reach check (also retires the final point, which has no next).
        while self._cur_point() is not None:
            tx, ty = self._cur_point()
            if hypot(pos[0] - tx, pos[1] - ty) < self.cfg.waypoint_reach_frac:
                self._route_i += 1
                advanced = True
            else:
                break

        if advanced:                       # real progress - path isn't blocked
            self._stuck_episodes = 0
            self._recover_attempts = 0
        if self._cur_point() is None:      # finished this route -> new goal
            self.reset_route()
            self._ensure_route(pos)

    def _remaining_dist(self, pos) -> float:
        """Arc length still to walk: pos -> current point -> ... -> route end."""
        if not self._route or self._route_i >= len(self._route):
            return 0.0
        cx, cy = self._route[self._route_i]
        d = hypot(pos[0] - cx, pos[1] - cy)
        for i in range(self._route_i, len(self._route) - 1):
            ax, ay = self._route[i]
            bx, by = self._route[i + 1]
            d += hypot(bx - ax, by - ay)
        return d

    def _track_progress(self, pos, now: float) -> bool:
        """True once the route's remaining arc length has failed to shrink for
        chronic_stuck_secs.

        Counting retired waypoints instead would depend on how densely the
        mesh happens to be sampled: on long straight runs the bot can walk for
        seconds without retiring one, which read as "stuck" mid-stride.
        """
        rem = self._remaining_dist(pos)
        if rem < self._best_remaining - self.cfg.progress_epsilon_frac:
            self._best_remaining = rem
            self._progress_since = now
            return False
        if self._progress_since is None:
            self._progress_since = now
            return False
        return (now - self._progress_since) >= self.cfg.chronic_stuck_secs

    def _carrot(self, pos) -> Optional[Tuple[float, float]]:
        """Pure-pursuit aim point: walk steer_min_dist_frac ALONG the route
        from where we stand and interpolate inside whatever segment that
        lands in.

        Following arc length matters. Picking "the first route node farther
        than X as the crow flies" instead makes the aim point jump several
        nodes at once whenever our distance crosses X - on a dense mesh that
        flipped the steering target ~180deg on alternate frames and the bot
        just oscillated on the spot. A carrot slides smoothly and stays on
        the path, so it never aims across a bend either.
        """
        if not self._route:
            return None
        remaining = self.cfg.steer_min_dist_frac
        prev = pos
        for i in range(self._route_i, len(self._route)):
            px, py = self._route[i]
            seg = hypot(px - prev[0], py - prev[1])
            if seg >= remaining:
                if seg < 1e-9:
                    return (px, py)
                f = remaining / seg
                return (prev[0] + (px - prev[0]) * f,
                        prev[1] + (py - prev[1]) * f)
            remaining -= seg
            prev = (px, py)
        return self._route[-1]

    def _steer(self, pos, heading_deg: float) -> Tuple[int, float]:
        """Yaw (mouse dx) to rotate the view so 'forward' points at the target,
        plus the absolute heading error in degrees (so the caller can decide
        to turn in place instead of walking a curve into a wall/orbit).
        heading_deg is the player's current facing in radar space."""
        tgt = self._carrot(pos)
        if tgt is None:
            return 0, 0.0
        dx, dy = tgt[0] - pos[0], tgt[1] - pos[1]
        if hypot(dx, dy) < 1e-5:
            return 0, 0.0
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

    def _detect_stuck(self, pos, now: float) -> bool:
        """True once we've failed to cover stuck_move_frac for stuck_secs.

        Measured in SECONDS, not frames, and against a threshold of a few
        radar pixels. Counting frames made this depend on frame rate, and the
        blip position only moves in whole radar pixels: walking normally at
        50fps the counter already climbed to 3-4 between pixel steps, and at
        144fps it reaches ~9 - so a frame threshold low enough to react
        promptly also fired constantly while the bot was walking perfectly
        well, which is what made it jump around for no reason.
        """
        if self._last_stuck_pos is None or self._stuck_since is None:
            self._last_stuck_pos = pos
            self._stuck_since = now
            return False
        moved = hypot(pos[0] - self._last_stuck_pos[0], pos[1] - self._last_stuck_pos[1])
        if moved >= self.cfg.stuck_move_frac:
            self._last_stuck_pos = pos
            self._stuck_since = now
            return False
        budget = self.cfg.stuck_secs
        if not getattr(self, "_pos_is_exact", True):
            budget *= self.cfg.stuck_secs_image_mult
        return (now - self._stuck_since) >= budget

    def _reset_stuck(self, pos, now: float):
        """Clear the stall timer (used whenever we're deliberately not walking
        forward - turning in place / kickstart - so those don't look 'stuck')."""
        self._last_stuck_pos = pos
        self._stuck_since = now

    # ---- main ----
    def update(self, pos: Tuple[float, float], now: float,
               facing_deg: Optional[float] = None,
               world_z: Optional[float] = None,
               pos_is_exact: bool = True) -> NavCommand:
        """facing_deg: the player's true facing from the radar FOV cone
        (MinimapReader.read_facing). When available it's used directly for
        steering - far more reliable than inferring heading from blip motion,
        which was the root cause of the "moves randomly" behaviour. Velocity-
        derived heading stays as a fallback for frames where the cone isn't
        readable.

        world_z: player height from GSI, used to tell apart mesh areas that
        overlap on the flat radar. Optional - area tracking already handles
        most of it, this just makes it exact.

        pos_is_exact: False when pos came from the pixel-tracked minimap blip
        instead of GSI's exact world position (GSI missing/stale, or the map
        has no radar calibration). That path's precision is capped by how many
        physical pixels the minimap spans in the capture, which shrinks with
        the capture window - measured on a live de_dust2 session at a reduced
        window size: genuine, uninterrupted forward walking only covered
        ~0.0071 radar-frac/s, well under stuck_move_frac/stuck_secs's implied
        0.0133/s, so it was flagged "stuck" and rerouted while actually moving
        fine. stuck_secs_image_mult widens the time budget only on this noisy
        path; GSI-fed positions (exact floats, this project's simulator
        included) are untouched, so nothing already validated there changes.
        """
        self._world_z = world_z
        self._pos_is_exact = pos_is_exact
        # Death / respawn / teleport: a big one-frame jump in radar position
        # means we've been moved (and the route is now stale + heading garbage).
        # Throw everything away so we rebuild fresh from the new position -
        # this is what fixes the "after death it keeps an old/second route".
        if (self._last_pos is not None
                and hypot(pos[0] - self._last_pos[0], pos[1] - self._last_pos[1])
                > self.cfg.reset_jump_frac):
            self._full_reset()
        self._last_pos = pos

        # Track which mesh area we're standing on before anything uses it -
        # routes must be planned from the floor we're actually on. If that
        # area sits on an isolated island of the mesh, nothing is reachable
        # from it, so plan from the nearest connected area instead - that
        # walks us back out rather than leaving us stopped.
        if self.navmesh is not None:
            self._cur_area = self.navmesh.locate(pos, self._cur_area, world_z)
            if (self._cur_area is not None
                    and not self.navmesh.in_main_component(self._cur_area)):
                self._cur_area = self.navmesh.nearest_reachable(pos, world_z)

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
            shimmies off the wall instead of spinning. The turn follows the
            strafe side, so the view goes where the body is going - a fixed
            turn direction fought the strafe on every other episode.

            Forward pressure is what unstuck it from a low crate lip in
            testing, but it's exactly wrong for a corner: pushing "w" into a
            wall that's dead ahead just re-jams the same collision every
            recovery frame, which is why a bot cornered between two walls sat
            ping-ponging strafe-left/strafe-right for seconds without moving.
            So once forward+strafe+jump has already failed once (attempts
            keep climbing = no real progress happened), stop pushing into
            whatever is ahead and back away from it instead.
            """
            keys = base_keys | {self._recover_side}
            if self._recover_attempts >= 2:
                keys = (keys - {"w"}) | {"s"}
            if (getattr(self.cfg, "recover_jump", True)
                    and self._recover_attempts
                    > getattr(self.cfg, "recover_jump_after_episodes", 0)):
                keys.add("space")
            side = 1 if self._recover_side == "d" else -1
            return NavCommand(
                keys=keys,
                yaw=self._smooth_yaw(
                    side * self.cfg.turn_sign * self.cfg.max_turn_per_frame // 2),
                state="recover")

        # Already peeling off from a detected stall -> keep going a few frames.
        if now < self._recover_until:
            return _recover_cmd()

        # Frames since the route's remaining distance last shrank, spanning
        # both "turn" and "navigate" - unlike _detect_stuck below, which only
        # counts walking frames and gets wiped every time a turn interrupts
        # it. Escape valve for a turn<->walk ping-pong that never makes
        # ground: force the same jump+strafe recovery.
        if self._track_progress(pos, now):
            self._progress_since = now
            self._turning = False
            self._recover_until = now + self.cfg.recover_secs
            self._recover_attempts += 1
            self._recover_side = "a" if self._recover_side == "d" else "d"
            self._stuck_episodes += 1
            logger.info(f"chronic stuck near '{self._goal_name}' (turn/walk cycling with no "
                        f"route progress) - recovery episode {self._stuck_episodes}/"
                        f"{self.cfg.stuck_reroute_after}")
            if self._stuck_episodes >= self.cfg.stuck_reroute_after:
                logger.info(f"rerouting - '{self._goal_name}' looked blocked")
                self._block_stuck_edge(pos)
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
                self._reset_stuck(pos, now)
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
            self._reset_stuck(pos, now)
            return NavCommand(keys=set(), yaw=yaw, state="turn")

        # Actually walking forward: only NOW judge "stuck". A genuine stall
        # (not moving while holding W for stuck_frames) starts a jump recovery -
        # so the jump only fires when the bot is really wedged, not on a timer.
        if self._detect_stuck(pos, now):
            self._recover_until = now + self.cfg.recover_secs
            self._recover_attempts += 1
            self._reset_stuck(pos, now)
            self._recover_side = "a" if self._recover_side == "d" else "d"
            self._stuck_episodes += 1
            logger.info(f"stuck near '{self._goal_name}' (pos={pos[0]:.3f},{pos[1]:.3f}) - "
                        f"recovery episode {self._stuck_episodes}/{self.cfg.stuck_reroute_after}")
            if self._stuck_episodes >= self.cfg.stuck_reroute_after:
                # Several episodes with no progress - the goal/path is
                # probably the problem, not one bad step. Drop the route so
                # a fresh goal gets picked once recovery finishes.
                logger.info(f"rerouting - '{self._goal_name}' looked blocked")
                self._block_stuck_edge(pos)
                self.reset_route()
                self._stuck_episodes = 0
            return _recover_cmd()
        return NavCommand(keys=self._walk_keys(base_keys, now), yaw=yaw, state=state)
