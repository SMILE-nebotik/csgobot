"""Offline navigator simulator - exercises movement/ without running the game.

The player is modelled on the navmesh itself: it may only stand where some
area is near in BOTH plan and height, so overlapping floors block each other
the way real geometry does. That matters because the radar the bot navigates
from is a flat top-down projection, and a simulator that ignores height makes
the vertical maps look far healthier than they really are.

Reported per map:
  u/s        effective travel speed (250 = flat out, no turning or blocking)
  wall-hits  frames where the intended step was refused by geometry
  false/all  recoveries that fired with nothing actually blocking us / total
  states     share of frames navigating / turning on the spot / recovering

Usage:  python tools/sim_navigator.py [map ...]
"""
import math
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging                                               # noqa: E402
logging.disable(logging.CRITICAL)

from config import create_default_config                     # noqa: E402
from movement.graph import WaypointGraph                     # noqa: E402
from movement.missions import build_mission                  # noqa: E402
from movement.navmesh import NavMesh                         # noqa: E402
from movement.navigator import MapNavigator                  # noqa: E402
from movement.radar_calib import RADAR_CALIB                 # noqa: E402

MAPS = ["de_cache", "de_dust2", "de_mirage", "de_inferno", "de_nuke",
        "de_ancient", "de_vertigo", "de_anubis", "de_overpass",
        "de_train", "cs_office"]


class FakeFov:
    """Only angle_to_mouse is used by the navigator."""
    def __init__(self, x360):
        self.ppd = x360 / 360.0

    def angle_to_mouse(self, ax, ay):
        return ax * self.ppd, ay * self.ppd


class Geometry:
    """Standing test against the mesh, in plan AND height."""

    def __init__(self, nm, cell=0.02):
        self.cell = cell
        self.areas = nm.areas
        self.z = nm.z
        self.g = {}
        for i, (x, y) in enumerate(nm.areas):
            self.g.setdefault((int(x // cell), int(y // cell)), []).append(i)

    def support(self, p, world_z, max_dz):
        """Nearest area within the height band -> (dist, its z)."""
        cx, cy = int(p[0] // self.cell), int(p[1] // self.cell)
        bd, bz = float("inf"), None
        for gx in range(cx - 2, cx + 3):
            for gy in range(cy - 2, cy + 3):
                for i in self.g.get((gx, gy), ()):
                    if self.z is not None and world_z is not None:
                        if abs(self.z[i] - world_z) > max_dz:
                            continue
                    x, y = self.areas[i]
                    d = (x - p[0]) ** 2 + (y - p[1]) ** 2
                    if d < bd:
                        bd, bz = d, (self.z[i] if self.z else None)
        return (math.sqrt(bd) if bd < float("inf") else bd), bz


def run(map_name, frames=4000, fps=50.0, seed=1, speed_u=250.0,
        noise_px=1.0, radar_px=220.0, facing_drop=0.2, clearance=0.016,
        max_dz=70.0, give_gsi_z=False, cfg_patch=None):
    random.seed(seed)
    cfg = create_default_config()
    mv = cfg.movement
    if cfg_patch:
        for k, v in cfg_patch.items():
            setattr(mv, k, v)

    scale = RADAR_CALIB[map_name][2]
    wpr = 1024.0 * scale                      # world units per radar unit
    speed = speed_u / wpr
    nm = NavMesh.from_json(f"movement/navdata/{map_name}_navmesh.json")
    graph = WaypointGraph.from_json(
        f"movement/maps/{map_name.split('_', 1)[1]}.json")
    nav = MapNavigator(graph, build_mission("patrol"), FakeFov(cfg.fov.x360),
                       mv, navmesh=nm)
    geo = Geometry(nm)

    comp = nm._main_component()
    start = comp[len(comp) // 2]
    pos = list(nm.areas[start])
    world_z = nm.z[start] if nm.z else None
    facing = random.uniform(-180, 180)
    dt = 1.0 / fps
    t = 0.0
    st = {}
    travelled = 0.0
    blocked = 0
    # A recovery that starts when nothing has actually been blocking us is a
    # false alarm - that is the bot "jumping around for no reason".
    recov_starts = 0
    recov_false = 0
    prev_recovering = False
    since_blocked = 10 ** 9

    for _ in range(frames):
        seen = (pos[0], pos[1])
        if noise_px:                          # radar pixel quantisation + jitter
            q = 1.0 / radar_px
            seen = (round(pos[0] / q) * q + random.gauss(0, noise_px * q * 0.3),
                    round(pos[1] / q) * q + random.gauss(0, noise_px * q * 0.3))
        fac = None if random.random() < facing_drop else facing
        cmd = nav.update(seen, t, facing_deg=fac,
                         world_z=world_z if give_gsi_z else None)
        st[cmd.state] = st.get(cmd.state, 0) + 1
        recovering = cmd.state == "recover"
        if recovering and not prev_recovering:
            recov_starts += 1
            if since_blocked > fps * 0.6:     # nothing blocked us recently
                recov_false += 1
        prev_recovering = recovering
        since_blocked += 1

        facing = (facing + (cmd.yaw / mv.turn_sign) / nav.fov.ppd + 180) % 360 - 180
        vx = vy = 0.0
        r = math.radians(facing)
        if "w" in cmd.keys: vx += math.cos(r); vy += math.sin(r)
        if "s" in cmd.keys: vx -= math.cos(r); vy -= math.sin(r)
        if "d" in cmd.keys: vx += math.cos(r + math.pi/2); vy += math.sin(r + math.pi/2)
        if "a" in cmd.keys: vx -= math.cos(r + math.pi/2); vy -= math.sin(r + math.pi/2)
        n = math.hypot(vx, vy)
        if n == 0:
            t += dt
            continue

        step = speed * dt
        nx, ny = pos[0] + vx / n * step, pos[1] + vy / n * step
        # A jump lets us change level; otherwise we stay on this floor.
        dz_allow = max_dz if "space" in cmd.keys else max_dz * 0.45
        d, z_at = geo.support((nx, ny), world_z, dz_allow)
        if d <= clearance:
            pos[0], pos[1] = nx, ny
            if z_at is not None:
                world_z = z_at
            travelled += step
        else:                                  # slide along one axis, like a wall
            dx_, zx = geo.support((nx, pos[1]), world_z, dz_allow)
            dy_, zy = geo.support((pos[0], ny), world_z, dz_allow)
            if dx_ <= clearance:
                pos[0] = nx
                if zx is not None: world_z = zx
                travelled += abs(vx / n * step)
            elif dy_ <= clearance:
                pos[1] = ny
                if zy is not None: world_z = zy
                travelled += abs(vy / n * step)
            else:
                blocked += 1
                since_blocked = 0
        t += dt

    tot = sum(st.values()) or 1
    return {"st": st, "tot": tot, "dist": travelled * wpr,
            "secs": frames / fps, "blocked": blocked,
            "recov": recov_starts, "recov_false": recov_false}


def main(maps):
    print(f"{'map':<14}{'u/s':>6}{'wall-hits':>11}{'false/all':>12}   states")
    for m in maps:
        agg = {"st": {}, "tot": 0, "dist": 0.0, "secs": 0.0, "blocked": 0,
               "recov": 0, "recov_false": 0}
        for s in (1, 2, 3):
            r = run(m, seed=s)
            for k, v in r["st"].items():
                agg["st"][k] = agg["st"].get(k, 0) + v
            for k in ("tot", "dist", "secs", "blocked", "recov", "recov_false"):
                agg[k] += r[k]
        order = sorted(agg["st"].items(), key=lambda kv: -kv[1])
        fp = f"{agg['recov_false']}/{agg['recov']}"
        print(f"{m:<14}{agg['dist']/agg['secs']:>6.0f}{agg['blocked']:>11}{fp:>12}   "
              + " ".join(f"{k}={100*v/agg['tot']:.0f}%" for k, v in order))


if __name__ == "__main__":
    main(sys.argv[1:] or MAPS)
