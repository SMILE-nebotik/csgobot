"""
NavMesh - wall-aware pathfinding over the CS2 navigation mesh.

Loads the compact navmesh produced by tools/extract_nav.py (walkable area
centres + adjacency, already in radar-local 0..1 coords) and finds a path
between two radar-local points as a list of area centres to walk through.
Because edges only exist between areas that are actually connected in-game,
paths follow corridors and never cut through walls - unlike the old
straight-line waypoint edges.

The navigator keeps using the human-named callouts (movement/maps/<map>.json)
as GOALS; this just replaces "straight line to the goal" with "wall-aware
multi-hop route to the goal".
"""

import heapq
import json
import random
from math import hypot
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class NavMesh:
    def __init__(self, areas: List[Tuple[float, float]], edges: List[Tuple[int, int]]):
        self.areas: List[Tuple[float, float]] = [(float(x), float(y)) for x, y in areas]
        self.adj: Dict[int, list] = {i: [] for i in range(len(self.areas))}
        for a, b in edges:
            if 0 <= a < len(self.areas) and 0 <= b < len(self.areas):
                self.adj[a].append(b)
                self.adj[b].append(a)

    @classmethod
    def from_json(cls, path: str) -> "NavMesh":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data.get("areas", []), data.get("edges", []))

    def __len__(self) -> int:
        return len(self.areas)

    def _main_component(self) -> List[int]:
        """Area indices of the largest connected component (cached). Patrol
        goals are sampled only from here so every goal is actually reachable -
        otherwise a goal in an isolated island would have no path and the bot
        would try to walk straight to it (through walls)."""
        if getattr(self, "_main_comp", None) is not None:
            return self._main_comp
        seen = set()
        best: List[int] = []
        for s in range(len(self.areas)):
            if s in seen:
                continue
            stack = [s]; comp = []
            while stack:
                u = stack.pop()
                if u in seen:
                    continue
                seen.add(u); comp.append(u)
                stack.extend(self.adj[u])
            if len(comp) > len(best):
                best = comp
        self._main_comp = best
        return best

    def patrol_points(self, n: int = 12) -> List[Tuple[float, float]]:
        """Pick n well-spread REACHABLE walkable areas (farthest-point sampling
        over the main connected component) ordered into a nearest-neighbour
        loop. Real walkable spots straight from the game's nav mesh - unlike
        the old hand-guessed callouts."""
        comp = self._main_component()
        if not comp:
            return []
        n = min(n, len(comp))
        start = comp[0]
        chosen = [start]
        dist = {i: (self.areas[i][0] - self.areas[start][0]) ** 2
                 + (self.areas[i][1] - self.areas[start][1]) ** 2 for i in comp}
        while len(chosen) < n:
            far = max(comp, key=lambda i: dist[i])
            chosen.append(far)
            fx, fy = self.areas[far]
            for i in comp:
                d = (self.areas[i][0] - fx) ** 2 + (self.areas[i][1] - fy) ** 2
                if d < dist[i]:
                    dist[i] = d
        pts = [self.areas[i] for i in chosen]
        # nearest-neighbour tour so patrol walks a sensible loop, not a zigzag
        tour = [pts.pop(0)]
        while pts:
            lx, ly = tour[-1]
            j = min(range(len(pts)), key=lambda k: (pts[k][0]-lx)**2 + (pts[k][1]-ly)**2)
            tour.append(pts.pop(j))
        return tour

    def random_goal(self, cur: Optional[Tuple[float, float]] = None,
                    last: Optional[Tuple[float, float]] = None,
                    min_sep: float = 0.18) -> Optional[Tuple[float, float]]:
        """Pick a RANDOM reachable walkable area (from the main connected
        component) as the next patrol goal - so the route varies every time
        instead of tracing the same fixed loop (the old ping-pong tour only
        ever visited a handful of points).

        Areas closer than `min_sep` (radar-local) to `cur` or `last` are
        avoided, so it doesn't pick a spot right under our feet or immediately
        double back on the goal we just came from. If nothing clears that bar
        (tight mesh / small component) the filter is relaxed so we always
        return *some* reachable goal rather than None."""
        comp = self._main_component()
        if not comp:
            return None

        def far_enough(i: int) -> bool:
            x, y = self.areas[i]
            if cur is not None and hypot(x - cur[0], y - cur[1]) < min_sep:
                return False
            if last is not None and hypot(x - last[0], y - last[1]) < min_sep:
                return False
            return True

        candidates = [i for i in comp if far_enough(i)]
        if not candidates:                       # relax: drop the `last` guard
            candidates = [i for i in comp
                          if cur is None
                          or hypot(self.areas[i][0] - cur[0],
                                   self.areas[i][1] - cur[1]) >= min_sep]
        if not candidates:                       # still nothing -> any area
            candidates = comp
        return self.areas[random.choice(candidates)]

    def nearest_area(self, point: Tuple[float, float]) -> Optional[int]:
        if not self.areas:
            return None
        px, py = point
        best, bd = None, float("inf")
        for i, (x, y) in enumerate(self.areas):
            d = (x - px) ** 2 + (y - py) ** 2
            if d < bd:
                bd, best = d, i
        return best

    def _cost(self, a: int, b: int) -> float:
        ax, ay = self.areas[a]; bx, by = self.areas[b]
        return hypot(ax - bx, ay - by)

    def path_points(self, start: Tuple[float, float],
                    goal: Tuple[float, float]) -> List[Tuple[float, float]]:
        """Radar-local waypoints from the area nearest `start` to the area
        nearest `goal` (inclusive of the goal point itself). [] if no path."""
        s = self.nearest_area(start)
        g = self.nearest_area(goal)
        if s is None or g is None:
            return []
        if s == g:
            return [self.areas[g], goal]

        dist = {s: 0.0}
        prev: Dict[int, int] = {}
        pq = [(0.0, s)]
        seen = set()
        while pq:
            d, u = heapq.heappop(pq)
            if u in seen:
                continue
            seen.add(u)
            if u == g:
                break
            for v in self.adj[u]:
                nd = d + self._cost(u, v)
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        if g not in prev and g != s:
            return []
        chain = [g]
        while chain[-1] != s:
            chain.append(prev[chain[-1]])
        chain.reverse()
        pts = [self.areas[i] for i in chain]
        pts.append(goal)  # finish exactly on the requested goal
        return pts

    def largest_component_size(self) -> int:
        """Diagnostic: size of the biggest connected component (should cover
        almost all areas; a fragmented mesh means bad pathfinding)."""
        seen = set()
        best = 0
        for start in range(len(self.areas)):
            if start in seen:
                continue
            stack = [start]; comp = 0
            while stack:
                u = stack.pop()
                if u in seen:
                    continue
                seen.add(u); comp += 1
                stack.extend(self.adj[u])
            best = max(best, comp)
        return best
