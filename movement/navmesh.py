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
    def __init__(self, areas: List[Tuple[float, float]], edges: List[Tuple[int, int]],
                 z: Optional[List[float]] = None):
        self.areas: List[Tuple[float, float]] = [(float(x), float(y)) for x, y in areas]
        # World-space height per area, or None for navmesh files written
        # before heights were kept. Everything that uses it degrades to the
        # flat behaviour when it's absent.
        self.z: Optional[List[float]] = (
            [float(v) for v in z] if z and len(z) == len(self.areas) else None)
        self.adj: Dict[int, list] = {i: [] for i in range(len(self.areas))}
        for a, b in edges:
            if 0 <= a < len(self.areas) and 0 <= b < len(self.areas):
                self.adj[a].append(b)
                self.adj[b].append(a)
        self._main_comp: Optional[List[int]] = None
        self._main_set: Optional[set] = None

    @classmethod
    def from_json(cls, path: str) -> "NavMesh":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data.get("areas", []), data.get("edges", []), data.get("z"))

    def __len__(self) -> int:
        return len(self.areas)

    def in_main_component(self, area: int) -> bool:
        """Is this area part of the mesh's main connected component? Areas
        outside it can be walked into but cannot be routed to or from."""
        if self._main_set is None:
            self._main_set = set(self._main_component())
        return area in self._main_set

    def nearest_reachable(self, point: Tuple[float, float],
                          world_z: Optional[float] = None) -> Optional[int]:
        """Nearest area that a route can actually use (main component only).

        The mesh has small islands the player can physically walk into - a
        ledge, a corner behind a bridged gap. Standing on one, no goal is
        reachable and the bot would just stop, so we plan from the nearest
        area that IS connected instead, which walks it back out.
        """
        comp = self._main_component()
        if not comp:
            return None
        px, py = point
        use_z = world_z is not None and self.z is not None
        best, bd = None, float("inf")
        for i in comp:
            x, y = self.areas[i]
            d = (x - px) ** 2 + (y - py) ** 2
            if use_z:
                dz = (self.z[i] - world_z) / 600.0
                d += dz * dz
            if d < bd:
                bd, best = d, i
        return best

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

    def block_edge(self, a: int, b: int) -> None:
        """Remove a walkable connection at runtime (this process only) - for
        an edge the navigator keeps failing to cross (e.g. a jump-only gap
        our WASD-only walk can't clear), so future routes avoid it instead
        of repeating the same stuck loop."""
        if b in self.adj.get(a, ()):
            self.adj[a].remove(b)
        if a in self.adj.get(b, ()):
            self.adj[b].remove(a)
        self._main_comp = None  # component membership may have changed
        self._main_set = None

    def nearest_area(self, point: Tuple[float, float],
                     world_z: Optional[float] = None,
                     z_weight: float = 1.0 / 600.0) -> Optional[int]:
        """Index of the area nearest `point` (radar-local).

        `world_z` is the player's world height when GSI provides it. The radar
        is a flat projection, so without height two areas on different floors
        can be equally near; adding a scaled height term breaks that tie
        towards our actual floor. z_weight converts world units to radar-local
        so the two terms are comparable.
        """
        if not self.areas:
            return None
        px, py = point
        use_z = world_z is not None and self.z is not None
        best, bd = None, float("inf")
        for i, (x, y) in enumerate(self.areas):
            d = (x - px) ** 2 + (y - py) ** 2
            if use_z:
                dz = (self.z[i] - world_z) * z_weight
                d += dz * dz
            if d < bd:
                bd, best = d, i
        return best

    def locate(self, point: Tuple[float, float], prev: Optional[int] = None,
               world_z: Optional[float] = None,
               max_local_frac: float = 0.05) -> Optional[int]:
        """Which area are we standing in, given we were in `prev` last frame?

        Searching the whole mesh every frame lets the fix jump between floors
        that overlap on the flat radar - the route is then planned from the
        wrong floor and the bot walks into a surface. Restricting the search
        to the area we were in and its neighbours keeps the fix on the floor
        we actually walked along. A genuine teleport (respawn) breaks that
        continuity, so if nothing nearby fits we fall back to a global search.
        """
        if not self.areas:
            return None
        if prev is None or not (0 <= prev < len(self.areas)):
            return self.nearest_area(point, world_z)
        cands = {prev}
        for n in self.adj[prev]:
            cands.add(n)
            cands.update(self.adj[n])          # 2 hops: survives a fast frame
        px, py = point
        use_z = world_z is not None and self.z is not None
        best, bd = None, float("inf")
        for i in cands:
            x, y = self.areas[i]
            d = (x - px) ** 2 + (y - py) ** 2
            if use_z:
                dz = (self.z[i] - world_z) / 600.0
                d += dz * dz
            if d < bd:
                bd, best = d, i
        if best is None or bd > max_local_frac ** 2:
            return self.nearest_area(point, world_z)   # teleported
        return best

    def _cost(self, a: int, b: int) -> float:
        ax, ay = self.areas[a]; bx, by = self.areas[b]
        return hypot(ax - bx, ay - by)

    def path_points(self, start: Tuple[float, float],
                    goal: Tuple[float, float],
                    start_area: Optional[int] = None) -> List[Tuple[float, float]]:
        """Radar-local waypoints from the area nearest `start` to the area
        nearest `goal` (inclusive of the goal point itself). [] if no path.

        Pass `start_area` (from locate()) so the route starts on the floor the
        bot is actually standing on rather than whichever overlapping area is
        nearest in flat radar space.
        """
        s = start_area if start_area is not None else self.nearest_area(start)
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
