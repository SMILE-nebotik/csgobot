"""
Mission strategies: what the bot is trying to REACH on the map.

The navigator handles HOW to get somewhere; a Mission decides WHERE to go
next. Swappable with a single config line (MovementConfig.mission) via the
MISSIONS registry at the bottom.

Interface: `next_goal(graph, current_node) -> goal_node_name`. Called when
the bot needs a new destination (no path yet, or it just arrived at its
previous goal). `notify_contact(node)` lets combat-aware missions (Hunt)
remember where the last enemy was seen.
"""

from typing import List, Optional

from .graph import WaypointGraph


class Mission:
    def next_goal(self, graph: WaypointGraph, current_node: Optional[str]) -> Optional[str]:
        raise NotImplementedError

    def notify_contact(self, node: Optional[str]) -> None:
        """Optional hook: the aim side saw/engaged an enemy near `node`."""


class PatrolMission(Mission):
    """Roam a fixed loop of callouts forever. Default 'run around the map'.

    Pass an explicit `loop` (list of node names) or let it fall back to a
    sensible default order intersected with whatever nodes the graph has.
    """

    DEFAULT_LOOP = [
        "t_spawn", "upper_tunnels", "b_tunnels", "b_site", "mid_doors",
        "mid", "catwalk", "a_site", "ct_spawn", "long", "pit",
    ]

    def __init__(self, loop: Optional[List[str]] = None):
        self._loop = loop
        self._i = 0
        self._dir = 1   # +1 = forward lap, -1 = reverse lap (alternates)

    def _resolve_loop(self, graph: WaypointGraph) -> List[str]:
        if self._loop:
            return [n for n in self._loop if n in graph.nodes]
        # prefer the per-map patrol order baked into the map JSON
        if getattr(graph, "patrol", None):
            return list(graph.patrol)
        loop = [n for n in self.DEFAULT_LOOP if n in graph.nodes]
        # if the map uses different node names, just loop all nodes in a
        # stable order so patrol still does *something*.
        return loop or sorted(graph.nodes)

    def next_goal(self, graph, current_node):
        loop = self._resolve_loop(graph)
        if not loop:
            return None
        n = len(loop)
        self._i = max(0, min(n - 1, self._i))
        goal = loop[self._i]
        # Ping-pong along the loop: one lap in order, the next in reverse
        # ("один раз круг так, другий так"). Flip direction at each end.
        self._i += self._dir
        if self._i >= n:
            self._dir = -1
            self._i = n - 2 if n >= 2 else 0
        elif self._i < 0:
            self._dir = 1
            self._i = 1 if n >= 2 else 0
        return goal


class RushMission(Mission):
    """Head straight to one fixed node (a bombsite) and hold there."""

    def __init__(self, target_node: str):
        self.target_node = target_node

    def next_goal(self, graph, current_node):
        return self.target_node if self.target_node in graph.nodes else None


class HuntMission(Mission):
    """Move toward where an enemy was last seen; otherwise fall back to
    patrol. Simple v1: the aim side calls notify_contact() with the node
    nearest the player when it engages, and we head back toward that node
    to keep pressure on that area."""

    def __init__(self):
        self._last_contact: Optional[str] = None
        self._fallback = PatrolMission()

    def notify_contact(self, node):
        if node is not None:
            self._last_contact = node

    def next_goal(self, graph, current_node):
        if self._last_contact and self._last_contact in graph.nodes:
            # once we arrive at the contact area, clear it so we don't get
            # stuck circling an empty spot, and resume patrol.
            if self._last_contact == current_node:
                self._last_contact = None
            else:
                return self._last_contact
        return self._fallback.next_goal(graph, current_node)


# Swap the active behaviour with MovementConfig.mission. Values are either a
# key here, or "rush_a"/"rush_b" handled specially (they need the site node).
def build_mission(name: str) -> Mission:
    name = (name or "patrol").lower()
    if name == "patrol":
        return PatrolMission()
    if name == "rush_a":
        return RushMission("a_site")
    if name == "rush_b":
        return RushMission("b_site")
    if name == "hunt":
        return HuntMission()
    # unknown -> safe default
    return PatrolMission()
