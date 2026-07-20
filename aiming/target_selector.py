"""
Target Selection and Prioritization module
"""

from dataclasses import dataclass
from math import sqrt, hypot
from typing import List, Dict, Any, Optional, Tuple

from config import AimConfig, CaptureRegion


@dataclass
class Target:
    """Represents a detected target."""
    # Class info
    class_name: str  # "c", "ch", "t", "th"
    class_id: int
    confidence: float

    # Bounding box (xyxy format)
    x1: float
    y1: float
    x2: float
    y2: float

    # Calculated aim point
    aim_x: float
    aim_y: float

    # Distance from crosshair (pixels)
    distance: float

    # Is it a head hitbox?
    is_head: bool

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1

    @property
    def center(self) -> Tuple[float, float]:
        return (
            self.x1 + self.width / 2,
            self.y1 + self.height / 2,
        )

    @property
    def xyxy(self) -> Tuple[float, float, float, float]:
        return (self.x1, self.y1, self.x2, self.y2)


class TargetSelector:
    """
    Selects the best target from a list of detections.

    Priority can be configured to prefer:
    - Nearest target (default)
    - Head shots
    - Highest confidence
    """

    # Head class identifiers
    HEAD_CLASSES = {"ch", "th"}  # CT head, T head
    HEAD_CLASS_IDS = {1, 3}

    def __init__(self, aim_config: AimConfig, screen: CaptureRegion):
        """
        Initialize target selector.

        Args:
            aim_config: Aim configuration
            screen: Screen dimensions for center calculation
        """
        self.config = aim_config
        self.screen = screen
        self._center_x = screen.width / 2
        self._center_y = screen.height / 2

        # Sticky lock state. `_last_target_center` is the enemy we're
        # currently committed to; `_lock_lost_frames` counts consecutive
        # frames we failed to re-match it (detection dropout / it moved /
        # died). We only give up the lock after lock_grace_frames misses -
        # that's what stops the aim from flip-flopping between several
        # on-screen enemies every time the current one blinks out for a
        # frame. See select_best_target.
        self._last_target_center: Optional[Tuple[float, float]] = None
        self._lock_lost_frames: int = 0
        # The actual Target object from the last successful match - held and
        # RE-RETURNED (not None) during a grace-period miss, so aim/shoot
        # continue smoothly through a 1-2 frame detection blip instead of
        # cutting the trigger and pausing tracking every single miss (see
        # _register_lock_miss - this was the real cause of the reported
        # tremor/"калашматить": normal YOLO frame-to-frame detection noise
        # was toggling is_shooting off/on and resetting recoil comp on
        # every blip, even though the LOCK itself correctly survived it).
        self._last_target: Optional[Target] = None
        # True when the Target select_best_target just returned is a HELD
        # (stale, from a previous frame) one, not a fresh match this frame.
        # The caller must NOT feed a held target's position into the mouse/
        # position-filter pipeline: the filter would read "velocity 0" while
        # frozen, then a huge spurious "velocity" the instant fresh data
        # resumes at wherever the enemy actually is by then, overshooting.
        # Only "still shooting/still locked" should survive a held frame,
        # not "still moving the mouse toward this exact stale point".
        self.last_pick_was_held: bool = False

        # Sticky head/body decision (same lifecycle as the lock above). A
        # target's angular head size naturally jitters frame to frame
        # (detection box noise) - checking it against head_min_angular_size
        # with a bare threshold flip-flops the aim point between the head and
        # body box every time it crosses, which looks like a tremor and never
        # lets the aim settle. See resolve_head_size().
        self._head_forced_body: bool = False

    def reset_lock(self) -> None:
        """Forget the current target lock (call when the aim key is released
        or the engagement is deliberately abandoned). Next select_best_target
        starts a fresh acquisition instead of trying to re-find the old
        enemy."""
        self._last_target_center = None
        self._lock_lost_frames = 0
        self._last_target = None
        self.last_pick_was_held = False
        self._head_forced_body = False

    def resolve_head_size(self, head_angle: float, min_angle: float, margin: float) -> bool:
        """Hysteretic version of `head_angle < min_angle`: once forced to
        body because the head read too small, stays forced until head_angle
        clears min_angle + margin (not just min_angle again) - so per-frame
        box-size noise near the boundary can't flip the decision every frame.
        Returns True = too small, aim the body instead."""
        if self._head_forced_body:
            if head_angle >= min_angle + margin:
                self._head_forced_body = False
        else:
            if head_angle < min_angle:
                self._head_forced_body = True
        return self._head_forced_body

    def _is_enemy(self, class_name: str) -> bool:
        """Check if a class is an enemy based on current team."""
        return class_name in self.config.enemy_classes

    def _is_head(self, class_name: str) -> bool:
        """Check if a class is a head hitbox."""
        return class_name in self.HEAD_CLASSES

    def _calculate_aim_point(self, bbox: Dict[str, Any]) -> Tuple[float, float]:
        """
        Calculate the aim point for a bounding box.

        For heads: aim at center
        For bodies: aim at upper portion (towards head area)

        Args:
            bbox: Detection bounding box dict with 'xyxy' key

        Returns:
            (x, y) aim coordinates
        """
        x1, y1, x2, y2 = bbox["xyxy"]
        width = x2 - x1
        height = y2 - y1

        center_x = x1 + width / 2

        # For bodies, aim higher (towards head area)
        if bbox.get("tcls", bbox.get("cls_name", "")) not in self.HEAD_CLASSES:
            # Aim at upper 1/3 of body
            center_y = y1 + height / 3
        else:
            # For heads, aim at center
            center_y = y1 + height / 2

        return center_x, center_y

    def _calculate_distance(self, x: float, y: float) -> float:
        """Calculate distance from screen center."""
        return sqrt((x - self._center_x)**2 + (y - self._center_y)**2)

    def _bbox_to_target(self, bbox: Dict[str, Any]) -> Target:
        """Convert a detection bbox dict to a Target object."""
        x1, y1, x2, y2 = bbox["xyxy"]
        class_name = bbox.get("tcls", bbox.get("cls_name", "unknown"))
        class_id = int(bbox.get("cls", 0))

        aim_x, aim_y = self._calculate_aim_point(bbox)
        distance = self._calculate_distance(aim_x, aim_y)

        return Target(
            class_name=class_name,
            class_id=class_id,
            confidence=float(bbox.get("conf", 0.0)),
            x1=x1, y1=y1, x2=x2, y2=y2,
            aim_x=aim_x,
            aim_y=aim_y,
            distance=distance,
            is_head=self._is_head(class_name),
        )

    def filter_enemies(self, detections: Dict[str, List[Dict]]) -> List[Target]:
        """
        Filter detections to only include enemies.

        Args:
            detections: Dict of class_name -> list of detection dicts

        Returns:
            List of enemy Target objects
        """
        enemies = []

        for class_name, boxes in detections.items():
            if self._is_enemy(class_name):
                for bbox in boxes:
                    bbox_copy = bbox.copy()
                    bbox_copy["tcls"] = class_name
                    target = self._bbox_to_target(bbox_copy)
                    enemies.append(target)

        return enemies

    def select_best_target(
        self,
        detections: Dict[str, List[Dict]],
        max_distance: Optional[float] = None,
        prefer_head: bool = True,
    ) -> Optional[Target]:
        """
        Select the best target from detections.

        Priority:
        1. Filter to enemies only
        2. Filter by max distance (if specified)
        3. If prioritize_heads and prefer_head: prefer heads within reasonable distance
        4. Select nearest target

        Args:
            detections: Dict of class_name -> list of detection dicts
            max_distance: Maximum distance from crosshair (pixels)
            prefer_head: Whether to prefer the head box for the engaged
                enemy right now. False forces the body box instead (e.g.
                mid-spray, once recoil/spread makes a head shot unlikely) -
                the sticky radius is wide enough to span the same enemy's
                body<->head boxes, so this switches within the same
                engagement rather than losing the lock.

        Returns:
            Best Target or None if no valid targets
        """
        enemies = self.filter_enemies(detections)

        if not enemies:
            # No enemy boxes at all this frame. Don't drop the lock instantly
            # (a single-frame detection dropout shouldn't count as "target
            # gone") - hold the last known target through the grace window
            # (see _register_lock_miss).
            return self._register_lock_miss()

        # Sticky lock: while we're committed to an enemy, stay on it. Match
        # this frame's detections against the locked center within
        # relock_radius (wide enough to also span that same enemy's separate
        # body<->head boxes, so prefer_head can still switch between them).
        if self._last_target_center is not None:
            last_x, last_y = self._last_target_center
            near = [
                t for t in enemies
                if hypot(t.center[0] - last_x, t.center[1] - last_y)
                < self.config.relock_radius
            ]
            # The locked enemy having walked out past max_distance counts as
            # losing it, same as a dropout - drop those matches so the lock
            # is released rather than dragging the aim to the far edge.
            if max_distance is not None:
                near = [t for t in near if t.distance <= max_distance]

            if near:
                chosen = self._pick_preferring_head(near, prefer_head)
                self._last_target_center = chosen.center
                self._lock_lost_frames = 0
                self._last_target = chosen
                self.last_pick_was_held = False
                return chosen

            # Locked enemy not matched this frame - hold it through grace.
            # This is the whole fix for "jumps between bots until one dies":
            # a closer enemy appearing does NOT steal an active lock.
            return self._register_lock_miss()

        # Fresh acquisition (no lock, or the old one was just released):
        # nearest in-range enemy, preferring the head when head-priority is on.
        candidates = enemies
        if max_distance is not None:
            candidates = [t for t in enemies if t.distance <= max_distance]
        if not candidates:
            return None

        chosen = self._pick_preferring_head(candidates, prefer_head)
        self._last_target_center = chosen.center
        self._lock_lost_frames = 0
        self._last_target = chosen
        self.last_pick_was_held = False
        return chosen

    def _register_lock_miss(self) -> Optional[Target]:
        """A frame where the locked enemy wasn't (re)matched (either no
        enemy boxes at all, or none within relock_radius). Within grace,
        RETURN the held target (self._last_target) instead of None, so
        aim/shoot continue smoothly through a brief detection blip - normal
        per-frame YOLO noise was previously toggling is_shooting off/on and
        resetting recoil compensation on every single missed frame, which is
        what the reported tremor/"калашматить" actually was. Past grace, the
        lock is released and None is returned (genuinely gone)."""
        if self._last_target_center is None:
            return None
        self._lock_lost_frames += 1
        if self._lock_lost_frames <= self.config.lock_grace_frames:
            self.last_pick_was_held = True
            return self._last_target
        self.reset_lock()
        return None

    def _pick_preferring_head(self, candidates: List[Target], prefer_head: bool = True) -> Target:
        """Pick the nearest head among candidates if head-priority is on
        and any head is present; if prefer_head is False, explicitly avoid
        the head and take the nearest body instead (not just "stop
        boosting the head" - a head box can still be geometrically closer
        to the crosshair than the body box, so merely removing the
        preference wouldn't reliably switch away from it)."""
        if prefer_head:
            if self.config.prioritize_heads:
                heads = [t for t in candidates if t.is_head]
                if heads:
                    return min(heads, key=lambda t: t.distance)
            return min(candidates, key=lambda t: t.distance)

        bodies = [t for t in candidates if not t.is_head]
        if bodies:
            return min(bodies, key=lambda t: t.distance)
        return min(candidates, key=lambda t: t.distance)  # only a head detected, no choice
