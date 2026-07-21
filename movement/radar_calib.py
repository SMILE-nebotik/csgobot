"""World (Source engine) <-> radar-local (0..1) coordinate conversion.

Calibration values (pos_x, pos_y, scale) are read straight out of each map's
resource/overviews/<map>.txt inside CS2's own game files (exact, not
community-guessed) - see tools/extract_nav.py for how they were extracted
(the `vpk` package against pak01_dir.vpk). Single source of truth: both
extract_nav.py (building navmesh files offline) and gsi/server.py (turning
GSI's exact player.position into a radar-local coordinate at runtime) import
RADAR_CALIB from here instead of keeping their own copy.
"""

import math
from typing import Optional, Tuple

# "pos_x"/"pos_y" = the world coordinate of the overview image's UPPER-LEFT
# corner; "scale" = world units per overview pixel. The overview image
# itself is always 1024x1024. cs_italy is deliberately not here - its
# overview file has "rotate 1", which this simple affine transform doesn't
# account for. de_boulder/de_debris/de_eldorado/de_fachwerk/de_poseidon/
# cs_shelter ship no resource/overviews/*.txt client-side at all (checked
# via the vpk package against both pak01_dir.vpk and each map's own .vpk).
RADAR_CALIB = {
    "de_dust2":    (-2476.0, 3239.0, 4.4),
    "de_mirage":   (-3230.0, 1713.0, 5.0),
    "de_inferno":  (-2087.0, 3870.0, 4.9),
    "de_nuke":     (-3453.0, 2887.0, 7.0),
    "de_ancient":  (-2953.0, 2164.0, 5.0),
    "de_vertigo":  (-3168.0, 1762.0, 4.0),
    "de_anubis":   (-2796.0, 3328.0, 5.22),
    "de_overpass": (-4831.0, 1781.0, 5.2),
    "de_train":    (-2308.0, 2078.0, 4.082),
    "de_cache":    (-2000.0, 3250.0, 5.5),
    "cs_office":   (-1838.0, 1858.0, 4.1),
}
OVERVIEW_PX = 1024.0


def calib_for(map_name: str) -> Optional[Tuple[float, float, float]]:
    """map_name like "dust2"/"de_dust2"/"cache" -> (pos_x, pos_y, scale), or
    None if this map has no calibration on file."""
    if map_name in RADAR_CALIB:
        return RADAR_CALIB[map_name]
    for prefix in ("de_", "cs_", "ar_"):
        candidate = map_name if map_name.startswith(prefix) else prefix + map_name
        if candidate in RADAR_CALIB:
            return RADAR_CALIB[candidate]
    return None


def world_to_radar_frac(map_name: str, wx: float, wy: float) -> Optional[Tuple[float, float]]:
    """(world x, world y) -> radar-local (0..1, 0..1) fraction, in the SAME
    convention as MinimapReader.to_radar_local (x=left->right, y=top->bottom).
    None if this map has no calibration."""
    calib = calib_for(map_name)
    if calib is None:
        return None
    pos_x, pos_y, scale = calib
    fx = (wx - pos_x) / scale / OVERVIEW_PX
    fy = (pos_y - wy) / scale / OVERVIEW_PX
    return (fx, fy)


def world_forward_to_facing_deg(fx: float, fy: float) -> float:
    """World forward vector (x,y component) -> facing degrees in the SAME
    convention as MinimapReader.read_facing (0 = +x/east/right,
    +90 = +y/down/south) - y is inverted to match world_to_radar_frac."""
    return math.degrees(math.atan2(-fy, fx))
