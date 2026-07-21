"""
MapStateTracker - "am I in a match, and which map" decision logic, pulled out
of the giant per-frame detection loop into its own small, directly
unit-testable state machine.

Signal priority (decided by the caller, this class just tracks timing/
debounce once given a raw signal per frame):
  1. GSI (exact, from the game itself): player.activity ("playing"/"menu")
     + map.name. Needs gamestate_integration_cs2bot.cfg to request "map"
     and CS2 to be RESTARTED after installing it - if map switching still
     doesn't happen, that's the first thing to check.
  2. Fallback (no GSI): radar-vs-navmesh-silhouette match.
  3. Neither available: assume "in a match" (don't block movement on a
     missing signal).

update() is called once per frame with the raw (unfiltered, possibly noisy)
signal for that frame, and returns a MapDecision with:
  - in_match: sticky "am I actually in a game right now" (a one-frame signal
    dropout doesn't flip this, so movement doesn't stutter and a false
    auto-launch doesn't arm on a single missed GSI packet).
  - detected_map: what the radar/GSI says right now (None if not in a match
    or genuinely unrecognised).
  - should_switch_to: set for exactly the one frame a map switch should
    happen (the caller is expected to act on it immediately - it's not
    re-emitted).
  - should_launch: set for exactly the one frame an auto-launch should fire.
"""

from dataclasses import dataclass
from typing import Callable, Optional


def strip_map_prefix(name: Optional[str]) -> Optional[str]:
    """'de_dust2' -> 'dust2' (also 'cs_'/'ar_' prefixes). None/'' -> as-is."""
    if not name:
        return name
    for pre in ("de_", "cs_", "ar_"):
        if name.startswith(pre):
            return name[len(pre):]
    return name


@dataclass
class MapDecision:
    in_match: bool
    detected_map: Optional[str]
    should_switch_to: Optional[str] = None
    should_launch: bool = False


class MapStateTracker:
    def __init__(self, cone_sticky_s: float, unknown_secs: float,
                 relaunch_cooldown_s: float, stable_frames: int,
                 has_navdata: Callable[[str], bool]):
        self.cone_sticky_s = cone_sticky_s
        self.unknown_secs = unknown_secs
        self.relaunch_cooldown_s = relaunch_cooldown_s
        self.stable_frames = stable_frames
        self.has_navdata = has_navdata

        self._last_match_time = -1e9   # -inf sentinel: "never seen" -> not in a match yet
        self._last_launch_time = -1e9  # -inf sentinel: first launch isn't blocked by cooldown
        self._cand_map: Optional[str] = None
        self._cand_frames = 0

    def update(self, now: float, in_match_raw: bool, detected_map: Optional[str],
               current_map: str, engaging: bool, auto_launch_enabled: bool) -> MapDecision:
        if in_match_raw:
            self._last_match_time = now
        secs_since_match = now - self._last_match_time
        in_match = secs_since_match < self.cone_sticky_s

        decision = MapDecision(
            in_match=in_match,
            detected_map=detected_map if in_match_raw else None,
        )

        if not in_match:
            self._cand_map, self._cand_frames = None, 0
            if (auto_launch_enabled and not engaging
                    and secs_since_match >= self.unknown_secs
                    and now - self._last_launch_time >= self.relaunch_cooldown_s):
                decision.should_launch = True
                self._last_launch_time = now
            return decision

        # In a match: accumulate stability toward switching navdata. The
        # navmesh-silhouette match score dips below min_score on plenty of
        # otherwise-correct frames (radar rotates with the player, HUD
        # overlap, edge noise) - detected_map is None on those, NOT a vote
        # for the wrong map. Treating None as "reset progress" (2026-07-21
        # bug: it did) meant a single noisy frame anywhere in the streak
        # threw away the whole count, so a real, correctly-detected map
        # switch (visible in the log/overlay as e.g. "MAP: mirage -> nav
        # dust2") could take forever to actually apply, or never happen.
        # Only a CONFIDENT vote for a different map resets the candidate;
        # an ambiguous (None) frame just doesn't add to it.
        if detected_map is not None and detected_map != current_map:
            if detected_map == self._cand_map:
                self._cand_frames += 1
            else:
                self._cand_map, self._cand_frames = detected_map, 1
            if self._cand_frames >= self.stable_frames and self.has_navdata(detected_map):
                decision.should_switch_to = detected_map
                self._cand_frames = 0
        elif detected_map == current_map:
            # Already on the right navdata - no pending candidacy needed.
            self._cand_map, self._cand_frames = None, 0
        # else: detected_map is None this frame - leave candidacy as-is.

        return decision
