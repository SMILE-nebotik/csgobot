"""Valve Game State Integration (GSI) listener.

CS2, when configured with a gamestate_integration_*.cfg (see
gsi/gamestate_integration_cs2bot.cfg), POSTs the current game state as JSON
to a local HTTP endpoint several times a second. This reads the ACTIVE
weapon and its ammo straight from that feed - exact, no computer vision, no
memory reading, fully offline. We use it to:
  - pick the right recoil pattern automatically (shared_state["weapon"]),
  - drive auto-reload (shared_state["ammo_clip"]/"ammo_reserve"),
  - show weapon/ammo in the preview overlay.

Runs as its own process (parse_and_store writes into the multiprocessing
Manager dict shared with the detection/preview processes).
"""

import json
import logging
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Tuple

from .weapon_map import gsi_weapon_to_name

logger = logging.getLogger("GSI")


def parse_active_weapon(payload: dict) -> Optional[Tuple[str, int, int, bool]]:
    """Extract (weapon_name, ammo_clip, ammo_reserve, reloading) for the
    weapon the player currently has out, or None if the payload has no
    usable weapon info (e.g. a heartbeat, or spectating with no data).
    weapon_name is the canonical short name for WHATEVER weapon is out
    (gsi_weapon_to_name covers every CS2 weapon, not just the ones with a
    recoil pattern) - callers check RecoilManager.has_pattern() separately.

    The active weapon is the one entry in player.weapons whose state is
    "active" or "reloading" (holstered weapons are ignored).
    """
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
                # Health (player_state) - drives the damage-scan reaction.
                ps = (payload.get("player") or {}).get("state") or {}
                hp = ps.get("health")
                if hp is not None:
                    shared_state["health"] = int(hp)
                # Player activity ("playing" in a game, "menu"/"textinput" in
                # menus) + current map name: the exact, game-authoritative
                # answer to "am I in a match, and which map?" - far more
                # reliable than reading it off the radar image. Set every packet
                # (CS2 sends full state) so they reflect the latest, including
                # None when the field is absent (e.g. map is absent in menus).
                player = payload.get("player") or {}
                shared_state["gsi_activity"] = player.get("activity")
                shared_state["gsi_map"] = (payload.get("map") or {}).get("name")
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
            httpd.handle_request()  # bounded by httpd.timeout, so stop_event is checked
    finally:
        httpd.server_close()
        logger.info("GSI stopped")
