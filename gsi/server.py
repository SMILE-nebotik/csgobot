import json
import logging
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Tuple

from .weapon_map import gsi_weapon_to_name

logger = logging.getLogger("GSI")
_missing_pos_logged = False  # one-shot diagnostic flag, see parse_player_position


def parse_active_weapon(payload: dict) -> Optional[Tuple[str, int, int, bool]]:
    player = payload.get("player")
    if not isinstance(player, dict):
        return None
    weapons = player.get("weapons")
    if not isinstance(weapons, dict):
        return None

    for w in weapons.values():
        if not isinstance(w, dict):
            continue
        state = w.get("state")
        if state not in ("active", "reloading"):
            continue

        weapon_name = gsi_weapon_to_name(w.get("name", ""))
        # ammo_clip/reserve are absent for knives/grenades - treat as unknown
        ammo_clip = w.get("ammo_clip")
        ammo_reserve = w.get("ammo_reserve")
        reloading = state == "reloading"
        return (
            weapon_name,
            int(ammo_clip) if ammo_clip is not None else -1,
            int(ammo_reserve) if ammo_reserve is not None else -1,
            reloading,
        )
    return None


# Deliberately excludes "Pistol" - everyone has a starting pistol, so
# counting it would make auto-buy think a rifle round is already sorted.
_PRIMARY_TYPES = {"Rifle", "SniperRifle", "Submachine Gun", "Shotgun", "Machine Gun"}


def player_has_primary(payload: dict) -> Optional[bool]:
    player = payload.get("player")
    if not isinstance(player, dict):
        return None
    weapons = player.get("weapons")
    if not isinstance(weapons, dict):
        return None
    return any(
        isinstance(w, dict) and w.get("type") in _PRIMARY_TYPES
        for w in weapons.values()
    )


def parse_player_position(payload: dict) -> Optional[Tuple[float, float, float, float, float, float]]:
    player = payload.get("player")
    if not isinstance(player, dict):
        return None
    pos_s = player.get("position")
    fwd_s = player.get("forward")
    if not pos_s or not fwd_s:
        # One-shot diagnostic dump of what CS2 actually sent under "player"
        # when position/forward never showed up despite GSI being alive.
        global _missing_pos_logged
        if not _missing_pos_logged:
            _missing_pos_logged = True
            logger.warning(
                f"player_position expected but missing - player dict keys: "
                f"{sorted(player.keys())}"
            )
        return None
    try:
        x, y, z = (float(v) for v in pos_s.split(","))
        fx, fy, fz = (float(v) for v in fwd_s.split(","))
    except (ValueError, TypeError):
        return None
    return (x, y, z, fx, fy, fz)


def _store(shared_state: dict, parsed: Optional[Tuple[str, int, int, bool]]) -> None:
    """Write a parsed weapon tuple into shared_state, marking GSI alive."""
    shared_state["gsi_alive"] = True
    shared_state["gsi_last_update"] = time.time()
    if parsed is None:
        return
    pattern, ammo_clip, ammo_reserve, reloading = parsed
    shared_state["weapon"] = pattern
    shared_state["ammo_clip"] = ammo_clip
    shared_state["ammo_reserve"] = ammo_reserve
    shared_state["weapon_reloading"] = reloading


def run_gsi_server(shared_state: dict, stop_event, config) -> None:
    """Process entry point: serve the GSI HTTP endpoint until stop_event."""
    host = config.gsi.host
    port = config.gsi.port
    token = config.gsi.token

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b""
            # Always answer 200 quickly so CS2 doesn't back off / queue.
            self.send_response(200)
            self.end_headers()
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                return
            # Optional shared-secret check (auth.token in the cfg).
            if token:
                auth = payload.get("auth") or {}
                if auth.get("token") != token:
                    return
            try:
                _store(shared_state, parse_active_weapon(payload))
                has_primary = player_has_primary(payload)
                if has_primary is not None:
                    shared_state["has_gun"] = has_primary
                pos = parse_player_position(payload)
                if pos is not None:
                    if "gsi_pos" not in shared_state:
                        logger.info(
                            "player_position is live - exact GSI position/facing "
                            "active (not the radar-image guess)."
                        )
                    shared_state["gsi_pos"] = pos[:3]
                    shared_state["gsi_forward"] = pos[3:]
                # Health (player_state) - drives the damage-scan reaction.
                ps = (payload.get("player") or {}).get("state") or {}
                hp = ps.get("health")
                if hp is not None:
                    shared_state["health"] = int(hp)
                # Player activity (idle, running, etc) - drives the "is the player moving" logic.
                player = payload.get("player") or {}
                activity = player.get("activity")
                if activity is not None:
                    shared_state["gsi_activity"] = activity

                team = player.get("team")
                if team is not None:
                    shared_state["gsi_team"] = team
                map_obj = payload.get("map") or {}
                shared_state["gsi_map"] = map_obj.get("name")
                # Drives the DM bonus-weapon key press (main.py) - gated on
                shared_state["gsi_mode"] = map_obj.get("mode")
            except Exception as e:  # never let one bad packet kill the server
                logger.debug(f"GSI parse error: {e}")

        def log_message(self, *args):  # silence per-request logging
            pass

    try:
        httpd = ThreadingHTTPServer((host, port), Handler)
    except Exception as e:
        logger.error(f"Could not bind GSI server on {host}:{port}: {e}")
        return

    httpd.timeout = 0.5
    logger.info(f"GSI listening on http://{host}:{port}")
    shared_state["gsi_alive"] = False
    try:
        while not stop_event.is_set():
            httpd.handle_request()
    finally:
        httpd.server_close()
        logger.info("GSI stopped")
