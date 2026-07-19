"""
Extract + parse a CS2 Source 2 .nav mesh out of a map .vpk, project it to
radar-local coordinates, and save a compact navmesh graph the bot uses for
wall-aware pathfinding (movement/navmesh.py).

Why the scan approach: CS2 .nav is version 36 (magic 0xFEEDFACE) with a
variable-size header that public parsers (awpy ≤35) don't cover. But the
polygon section - a corner-vertex cloud (world x,y,z) followed by polygons
(walkable areas as corner-index lists) - is self-describing, so we LOCATE it
by scanning for the first offset whose u32 count is followed by that many
plausible in-bounds float triples. That skips the unknown header entirely and
works across maps/versions. From the polygons we get walkable-area centres +
adjacency (areas sharing an edge = you can walk between them).

Usage:
    python tools/extract_nav.py --map de_dust2
    python tools/extract_nav.py --map de_mirage --pos-x -3230 --pos-y 1713 --scale 5.0

Output: movement/navdata/<map>_navmesh.json
"""

import argparse
import json
import math
import os
import struct
from collections import defaultdict
from pathlib import Path

CS2 = os.path.expanduser(
    "~/.local/share/Steam/steamapps/common/Counter-Strike Global Offensive")

# Standard CS2 radar calibration (resource/overviews/<map>.txt: pos_x, pos_y,
# scale) for the common maps. world->overview-pixel: px=(wx-pos_x)/scale,
# py=(pos_y-wy)/scale; overview image is 1024px. dust2 verified against a real
# screenshot (nav areas land on walkable radar regions). Others are the
# well-known community values - verify/adjust with the preview overlay.
RADAR_CALIB = {
    "de_dust2":   (-2476.0, 3239.0, 4.4),
    "de_mirage":  (-3230.0, 1713.0, 5.0),
    "de_inferno": (-2087.0, 3870.0, 4.9),
    "de_nuke":    (-3453.0, 2887.0, 7.0),
    "de_ancient": (-2953.0, 2164.0, 5.0),
    "de_vertigo": (-3168.0, 1762.0, 4.0),
    "de_anubis":  (-2796.0, 3328.0, 5.22),
    "de_overpass": (-4831.0, 1781.0, 5.2),
    "de_train":   (-2308.0, 2078.0, 4.082),
}


def find_corner_cloud(data: bytes):
    """Return (count_offset, corner_count) for the polygon-section vertex
    cloud, found by scanning for a u32 count followed by that many plausible
    world-coord float triples."""
    n = len(data)

    def ok(off, count, xy_hi=9000, z_hi=60000):
        # Horizontal coords are always map-sized (~±5000); vertical (z) can be
        # huge on skyscraper maps like Vertigo (~11500), so it gets a far
        # looser bound. Both must be finite.
        if off + count * 12 > n:
            return False
        for i in range(0, min(count, 200)):
            x, y, z = struct.unpack_from("<fff", data, off + i * 12)
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                return False
            if abs(x) > xy_hi or abs(y) > xy_hi or abs(z) > z_hi:
                return False
        return True

    for off in range(12, 2048):
        cnt = struct.unpack_from("<I", data, off)[0]
        if 100 <= cnt <= 400000 and ok(off + 4, cnt):
            return off, cnt
    raise RuntimeError("could not locate nav corner cloud")


def parse_nav(data: bytes):
    """-> (centers[list[(x,y)] world], adjacency[dict[int,set[int]]])."""
    coff0, cnt = find_corner_cloud(data)
    coff = coff0 + 4
    corners = [struct.unpack_from("<fff", data, coff + i * 12) for i in range(cnt)]
    poff = coff + cnt * 12
    pcnt = struct.unpack_from("<I", data, poff)[0]
    o = poff + 4
    polys = []
    for _ in range(pcnt):
        cc = data[o]; o += 1
        idx = struct.unpack_from("<%dI" % cc, data, o); o += cc * 4
        o += 4  # v35+ per-polygon skip
        polys.append(idx)

    centers = []
    for idx in polys:
        pts = [corners[i] for i in idx]
        centers.append((sum(p[0] for p in pts) / len(pts),
                        sum(p[1] for p in pts) / len(pts)))

    # adjacency: areas sharing >=1 corner are walkable neighbours. (CS2 also
    # stores explicit per-edge connections we skip, so this alone leaves a few
    # islands - bridged below.)
    corner_to_polys = defaultdict(list)
    for pi, idx in enumerate(polys):
        for c in idx:
            corner_to_polys[c].append(pi)
    adj = defaultdict(set)
    for plist in corner_to_polys.values():
        for i in range(len(plist)):
            for j in range(i + 1, len(plist)):
                a, b = plist[i], plist[j]
                if set(polys[a]) & set(polys[b]):
                    adj[a].add(b); adj[b].add(a)

    _bridge_components(centers, adj)
    return centers, adj


def _components(n: int, adj) -> List[List[int]]:
    seen = set(); comps = []
    for s in range(n):
        if s in seen:
            continue
        stack = [s]; comp = []
        while stack:
            u = stack.pop()
            if u in seen:
                continue
            seen.add(u); comp.append(u)
            stack.extend(adj.get(u, ()))
        comps.append(comp)
    return comps


def _bridge_components(centers, adj, max_bridge=200.0):
    """Connect each disconnected island to the main mesh via the shortest
    cross-component area pair (only where genuinely close, so we never link
    across the map). Guarantees near-full connectivity without parsing the
    hard explicit-connection records, and adds far fewer spurious edges than
    blanket proximity linking."""
    n = len(centers)
    comps = _components(n, adj)
    if len(comps) <= 1:
        return
    comps.sort(key=len, reverse=True)
    main = set(comps[0])
    main_list = comps[0]
    for comp in comps[1:]:
        best = None
        for a in comp:
            ax, ay = centers[a]
            for b in main_list:
                bx, by = centers[b]
                d = (ax - bx) ** 2 + (ay - by) ** 2
                if best is None or d < best[0]:
                    best = (d, a, b)
        if best and best[0] ** 0.5 <= max_bridge:
            _, a, b = best
            adj[a].add(b); adj[b].add(a)
            main.update(comp); main_list.extend(comp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", required=True, help="map name, e.g. de_dust2")
    ap.add_argument("--pos-x", type=float, default=None)
    ap.add_argument("--pos-y", type=float, default=None)
    ap.add_argument("--scale", type=float, default=None)
    args = ap.parse_args()

    m = args.map
    calib = RADAR_CALIB.get(m)
    pos_x = args.pos_x if args.pos_x is not None else (calib[0] if calib else None)
    pos_y = args.pos_y if args.pos_y is not None else (calib[1] if calib else None)
    scale = args.scale if args.scale is not None else (calib[2] if calib else None)
    if None in (pos_x, pos_y, scale):
        raise SystemExit(f"No radar calibration for {m}; pass --pos-x/--pos-y/--scale "
                         f"(from resource/overviews/{m}.txt).")

    import vpk
    vpk_path = f"{CS2}/game/csgo/maps/{m}.vpk"
    pak = vpk.open(vpk_path)
    nav_bytes = pak[f"maps/{m}.nav"].read()
    print(f"{m}: extracted {len(nav_bytes)} nav bytes")

    centers, adj = parse_nav(nav_bytes)
    print(f"  {len(centers)} areas, {sum(len(v) for v in adj.values())//2} links")

    # world -> radar-local (0..1 within the radar box)
    def to_local(wx, wy):
        return (((wx - pos_x) / scale) / 1024.0, ((pos_y - wy) / scale) / 1024.0)
    areas = [list(to_local(x, y)) for (x, y) in centers]
    edges = sorted({(min(a, b), max(a, b)) for a, nbrs in adj.items() for b in nbrs})

    out_dir = Path(__file__).resolve().parent.parent / "movement" / "navdata"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{m}_navmesh.json"
    out.write_text(json.dumps({
        "map": m,
        "calib": {"pos_x": pos_x, "pos_y": pos_y, "scale": scale},
        "areas": [[round(x, 5), round(y, 5)] for x, y in areas],
        "edges": [[a, b] for a, b in edges],
    }))
    print(f"  wrote {out} ({out.stat().st_size//1024} KB)")


if __name__ == "__main__":
    main()
