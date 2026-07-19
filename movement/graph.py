"""
Waypoint graph for map navigation.

A tiny hand-placed graph of named nodes (callouts) on the radar, with edges
for "you can walk directly between these two". Coordinates are radar-local
normalized (0..1 inside the radar rectangle) so they're independent of
resolution and where the radar sits on screen - see MinimapReader.to_radar_local.

The graph is small (a dozen-ish nodes), so Dijkstra over it is instant; no
need for a real navmesh. Edges are undirected (walkable both ways).
"""

import heapq
import json
from math import hypot
from pathlib import Path
from typing import Dict, List, Optional, Tuple


class WaypointGraph:
    def __init__(self, nodes: Dict[str, Tuple[float, float]],
                 edges: List[Tuple[str, str]],
                 patrol: Optional[List[str]] = None):
        # name -> (x, y) in radar-local 0..1
        self.nodes: Dict[str, Tuple[float, float]] = {
            k: (float(v[0]), float(v[1])) for k, v in nodes.items()
        }
        # undirected adjacency: name -> set of neighbour names
        self.adj: Dict[str, set] = {k: set() for k in self.nodes}
        for a, b in edges:
            if a in self.nodes and b in self.nodes:
                self.adj[a].add(b)
                self.adj[b].add(a)
        # optional per-map patrol order (a geographic loop of callouts);
        # PatrolMission uses it if present. Only keep names that exist.
        self.patrol: List[str] = [n for n in (patrol or []) if n in self.nodes]

    @classmethod
    def from_json(cls, path: str) -> "WaypointGraph":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data.get("nodes", {}), data.get("edges", []),
                   data.get("patrol", []))

    def pos(self, name: str) -> Tuple[float, float]:
        return self.nodes[name]

    def nearest_node(self, point: Tuple[float, float]) -> Optional[str]:
        """Name of the node closest (euclidean, radar-local) to `point`."""
        if not self.nodes:
            return None
        px, py = point
        return min(self.nodes, key=lambda n: hypot(self.nodes[n][0] - px,
                                                    self.nodes[n][1] - py))

    def _edge_cost(self, a: str, b: str) -> float:
        ax, ay = self.nodes[a]
        bx, by = self.nodes[b]
        return hypot(ax - bx, ay - by)

    def shortest_path(self, start: str, goal: str) -> List[str]:
        """Dijkstra by euclidean edge length. Returns the node-name list from
        start to goal inclusive, or [] if unreachable / bad names."""
        if start not in self.nodes or goal not in self.nodes:
            return []
        if start == goal:
            return [start]

        dist = {start: 0.0}
        prev: Dict[str, str] = {}
        pq: List[Tuple[float, str]] = [(0.0, start)]
        visited = set()

        while pq:
            d, node = heapq.heappop(pq)
            if node in visited:
                continue
            visited.add(node)
            if node == goal:
                break
            for nb in self.adj[node]:
                nd = d + self._edge_cost(node, nb)
                if nd < dist.get(nb, float("inf")):
                    dist[nb] = nd
                    prev[nb] = node
                    heapq.heappush(pq, (nd, nb))

        if goal not in prev and goal != start:
            return []  # unreachable

        # reconstruct
        path = [goal]
        while path[-1] != start:
            path.append(prev[path[-1]])
        path.reverse()
        return path
