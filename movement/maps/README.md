# Waypoint maps

Each `<map>.json` is a small navigation graph the bot walks. Pick a map with
`MovementConfig.map_name` in `config.py` (e.g. `map_name = "mirage"`).

## Required in-game radar settings

Fixed waypoint coordinates only work with a **whole-map, non-rotating** radar:

```
cl_radar_rotate 0
cl_radar_always_centered 0
```

(Set in the console or an autoexec.) With a rotating/centered radar the map
spins around the player and the coordinates below become meaningless.

## File format

```json
{
  "nodes": { "t_spawn": [x, y], "mid": [x, y], ... },
  "edges": [ ["t_spawn", "mid"], ... ],
  "patrol": ["t_spawn", "mid", ...]
}
```

- **nodes** — callout name → `[x, y]` in **radar-local** coordinates: `0..1`
  inside the radar box (`x` = left→right, `y` = top→bottom). Resolution- and
  position-independent.
- **edges** — undirected "you can walk directly between these". Pathfinding
  (Dijkstra) routes along them.
- **patrol** — optional geographic loop of node names for `PatrolMission`
  (falls back to alphabetical if omitted). Doesn't need adjacent nodes;
  the bot routes between consecutive patrol nodes through the graph.

## Coordinates are approximate — calibrate them

The shipped coordinates are **starter estimates** (the topology/edges are
correct, the exact positions are eyeballed). Calibrate them in-game:

1. Enable the bot, load the map you want to calibrate as `map_name`.
2. Walk to each callout in the order the nodes appear in the JSON.
3. At each spot press the **record-waypoint hotkey** (`]` by default). Each
   press appends `"node": [x, y],` to `<map>_recorded.txt` and logs which
   node to walk to next.
4. Paste the recorded coordinates back into the map's `nodes`.

## Adding a new map

Copy any existing file, rename to `<map>.json`, replace nodes/edges/patrol,
set `map_name` to it. No code changes needed. Keep the graph connected
(every node reachable) or pathfinding to isolated nodes returns empty.

## Shipped maps

dust2, mirage, inferno, nuke, ancient, vertigo, anubis, overpass, train.
