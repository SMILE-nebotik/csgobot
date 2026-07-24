"""
CS2 AI START

"""

import logging
import multiprocessing
import os
import random
import shutil
import signal
import subprocess
import sys
import time
from math import hypot

import cv2
from controls.hotkeys import HotkeyListener

from config import (
    AppConfig,
    CaptureRegion,
    Team,
    create_default_config,
    adjust_region_to_multiple,
    derive_capture_roi,
)

from grabbers import get_grabber
from controls.mouse import get_mouse_controls
from controls.keyboard import get_keyboard_controls, list_keyboard_controls
from utils.fps import FPSCounter
from utils.window import get_window_rect_safe
from utils.shared_frame import (
    SharedFrameBuffer,
    SharedFrameHandle,
    create_shared_frame_handle,
    unlink_shared_frame_handle,
)

from vision.detectors import YOLOv8Detector
from aiming import FOVMouseMovement, TargetSelector, RecoilManager
from aiming.one_euro_filter import OneEuroFilter2D
from aiming.minimap import MinimapReader
from gsi import run_gsi_server
from gsi.weapon_map import mag_size
from movement.map_state import strip_map_prefix
from movement.radar_calib import world_to_radar_frac, world_forward_to_facing_deg

# Pixel jump in a target's aim point (frame to frame) large enough that we
# treat it as a different target rather than the same one moving/jittering -
# the position filter is reset so it doesn't smear the aim from the old
# target toward the new one.
TARGET_SWITCH_RESET_DISTANCE = 80.0

# Weapons with a loaded recoil pattern (patterns/<name>.csv), cycled through
# by the cycle_weapon hotkey. "none" disables recoil compensation entirely.
WEAPON_CYCLE = [
    "none", "ak47", "aug", "bizon", "cz75", "famas", "galil", "m249",
    "m4a1", "m4a4", "mac10", "mp5sd", "mp7", "mp9", "negev", "p90",
    "sg553", "ump45",
]

# Semi-auto pistols fire once per mouse-hold - need rapid press+release
# cycling instead of the burst-hold logic (see is_pistol branch). cz75
# excluded (CS2's one full-auto pistol, uses the hold-based path). r8
# excluded too - needs the button HELD ~0.2s before releasing, opposite of
# the others (see r8_charge_start below).
PISTOL_TAP_WEAPONS = {
    "glock", "p2000", "usp", "p250", "fiveseven", "tec9", "deagle", "elite",
}

# Opposite movement key, for counter-strafing (tap the opposite of the
# direction you're moving to stop dead - CS2 accuracy needs a full stop).
_OPPOSITE_KEY = {"w": "s", "s": "w", "a": "d", "d": "a"}


def _apply_keys(keyboard_ctl, held: set, desired: set) -> None:
    """Press keys newly wanted, release keys no longer wanted, so a held key
    stays held across frames (press once) instead of being re-pressed."""
    for k in desired - held:
        keyboard_ctl.press(k)
    for k in held - desired:
        keyboard_ctl.release(k)
    held.clear()
    held.update(desired)


def _release_all_keys(keyboard_ctl, held: set) -> None:
    for k in list(held):
        keyboard_ctl.release(k)
    held.clear()


def _counter_strafe(keyboard_ctl, moving_keys: set, hold_ms: float) -> None:
    """Briefly tap the opposite of each movement key to kill momentum."""
    for k in moving_keys:
        opp = _OPPOSITE_KEY.get(k)
        if opp:
            keyboard_ctl.tap(opp, hold_ms=hold_ms)


def _apply_nav_yaw(mouse, yaw: int, substeps: int, delay_s: float) -> None:
    """Deliver one nav-tick's already-decided yaw as several equal writes
    instead of one lump delta - the total is identical, only its timing
    within the tick changes (see nav_mouse_substeps in config.py). Straight
    equal steps, no curve/randomness - that's WindMouse's job for one-shot
    gestures, and stacking it here previously caused visible wobble.

    Actual step count is capped at abs(yaw): splitting e.g. yaw=2 into more
    than 2 integer pieces just makes most of them zero, which paid the full
    sleep cost while still dumping everything in the one non-zero step -
    defeating the point on exactly the small, steady-walking yaws this is
    most commonly asked to smooth.
    """
    if not yaw:
        return
    n = min(substeps, abs(yaw))
    if n <= 1:
        mouse.move_relative(int(yaw), 0)
        return
    base = yaw // n
    rem = yaw - base * n             # folded into the last step so the sum
    for i in range(n):               # still lands exactly on `yaw`, no drift
        step = base + (rem if i == n - 1 else 0)
        if step:
            mouse.move_relative(int(step), 0)
        if i < n - 1:
            time.sleep(delay_s)


# Level comes from CS2BOT_DEBUG (set in main() before subprocess spawns) -
# forkserver children re-import this module fresh and don't share the
# parent's config object, but do inherit its environment.
logging.basicConfig(
    level=logging.DEBUG if os.environ.get("CS2BOT_DEBUG") == "1" else logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("CS2Bot")


class CS2Bot:
    """
    Main class.
    Manages the multiprocess architecture and coordinates all components.
    """

    def __init__(self, config: AppConfig):
        self.config = config

        # Multiprocessing primitives
        self.stop_event = multiprocessing.Event()
        self.activated = multiprocessing.Event()          # aim/shoot (CAPS)
        self.movement_activated = multiprocessing.Event()  # map movement (\\)

        # Zero-copy shared-memory hand-off for grab -> detection (the
        # FPS-critical hop); preview is not latency-sensitive so it keeps
        # using a plain Queue.
        frame_shape = (
            config.capture_region.height,
            config.capture_region.width,
            4,  # BGRA, matches mss's output format
        )
        self.frame_handle, self._frame_shms = create_shared_frame_handle(frame_shape)
        self.preview_queue = multiprocessing.Queue()

        # Shared state (using Manager for cross-process access)
        self.manager = multiprocessing.Manager()
        self.shared_state = self.manager.dict({
            "team": config.aim.current_team.value,
            "weapon": "none",
            "fps": 0.0,
            # Mirrors self.activated (a bare Event isn't readable from the
            # preview process) so the preview can show a clear bot-on/off
            # state instead of leaving it ambiguous.
            "activated": False,
            # Populated by the GSI process (gsi/server.py) when CS2 is
            # configured with the GSI cfg; -1 / False until the first packet.
            "gsi_alive": False,
            "ammo_clip": -1,
            "ammo_reserve": -1,
            "weapon_reloading": False,
            # True once a PRIMARY weapon (rifle/smg/shotgun/sniper/mg) is in
            # the loadout - not the always-present pistol. Default True so a
            # stale/absent GSI feed never falsely triggers auto-buy.
            "has_gun": True,
            # Exact "am I in a match" + current map, from GSI.
            "gsi_activity": None,   # "playing" | "menu" | "textinput" | None
            "gsi_map": None,        # e.g. "de_dust2", or None outside a match
            "gsi_mode": None,       # e.g. "deathmatch"/"competitive", or None
            "gsi_team": None,       # "CT" | "T" | None - live, tracks halftime swaps
            # Exact world position/facing from GSI's player_position
            # component (needs the cfg installed + CS2 restarted). None if
            # that component isn't enabled.
            "gsi_pos": None,        # (x, y, z) world coords
            "gsi_forward": None,    # (x, y, z) view direction, world space
            "health": None,        # from GSI; drives the damage-scan reaction
            "nav_scan": False,     # bot is sweeping to find an unseen attacker
            # Whether RecoilManager has a loaded spray pattern for the
            # current weapon (pistols/snipers/shotguns don't) - see
            # RecoilManager.set_weapon / has_pattern in aiming/recoil.py.
            "weapon_has_pattern": False,
            # Player position on the minimap (Phase 6), or None if not found.
            "minimap_pos": None,
            # Player facing angle (deg, radar space) from the FOV cone, or None.
            "facing_deg": None,
            # Map-movement state (separate toggle from aim, on '\\').
            "movement_activated": False,
            "nav_state": "idle",   # idle | navigate | kickstart | recover | turn | engage
            "nav_target": None,    # current goal callout name
            "nav_route": None,     # remaining route points (radar-local) for preview
            # Audio-orientation foundation (audio/capture.py, opt-in).
            "audio_bearing": None,  # -1 left .. +1 right, or None if too quiet
            "audio_level": 0.0,
            # Auto map detection (movement/map_detector.py).
            "current_map": config.movement.map_name,  # active navdata map
            "detected_map": None,   # last radar match (or None = unknown)
            # Default True: if auto_map/map_tracker is off this never
            # updates - False would then permanently block aim/movement.
            "in_match": True,
            "learn_map": False,     # hotkey request: save current radar as sig
            "launching": False,     # auto-launch in progress / armed
        })

        # Auto-activate: skip needing CAPS LOCK / '\' at all - both start ON.
        # Hotkeys still work on top (can still toggle off mid-game).
        if config.auto_activate_all:
            self.activated.set()
            self.movement_activated.set()
            self.shared_state["activated"] = True
            self.shared_state["movement_activated"] = True
            logger.info("Auto-activate: aim + movement ON from start")

        # Waypoint-record cursor (record-waypoint hotkey walks node names).
        self._record_nodes = None
        self._record_idx = 0
        self._hotkeys = None

        self.processes = []

    def _setup_hotkeys(self) -> None:
        """Set up keyboard hotkeys."""
        hk = self._hotkeys = HotkeyListener()
        hk.add_hotkey(
            self.config.hotkeys.activation,
            self._toggle_activation,
        )
        hk.add_hotkey(
            self.config.hotkeys.change_team,
            self._toggle_team,
        )
        hk.add_hotkey(
            self.config.hotkeys.cycle_weapon,
            self._cycle_weapon,
        )
        hk.add_hotkey(
            self.config.hotkeys.movement_activation,
            self._toggle_movement,
        )
        hk.add_hotkey(
            self.config.hotkeys.record_waypoint,
            self._record_waypoint,
        )
        hk.add_hotkey(
            self.config.hotkeys.learn_map,
            self._learn_map,
        )
        hk.add_hotkey(
            self.config.hotkeys.record_click,
            self._record_click,
        )
        hk.add_hotkey(
            self.config.hotkeys.reset_clicks,
            self._reset_clicks,
        )
        hk.add_hotkey(
            self.config.hotkeys.exit,
            self._shutdown,
        )
        hk.start()

    def _toggle_activation(self) -> None:
        """Toggle bot activation."""
        if self.activated.is_set():
            self.activated.clear()
            self.shared_state["activated"] = False
            logger.info("Bot DEACTIVATED")
        else:
            self.activated.set()
            self.shared_state["activated"] = True
            logger.info("Bot ACTIVATED")

    def _toggle_team(self) -> None:
        """Toggle between CT, T, and ALL teams."""
        current = self.shared_state["team"]
        if current == "ct":
            new_team = "t"
        elif current == "t":
            new_team = "all"
        else:  # all
            new_team = "ct"
        self.shared_state["team"] = new_team
        logger.info(f"Team changed to: {new_team.upper()}")

    def _cycle_weapon(self) -> None:
        """Manually cycle the active weapon (drives which recoil pattern is
        applied). This is a fallback for when GSI is off/unavailable - when
        GSI is live it sets the weapon automatically and will overwrite a
        manual pick on its next packet."""
        if self.shared_state.get("gsi_alive"):
            logger.info("GSI is live and setting the weapon automatically; "
                        "manual cycle will be overridden on the next GSI packet.")
        current = self.shared_state.get("weapon", "none")
        try:
            idx = WEAPON_CYCLE.index(current)
        except ValueError:
            idx = 0  # GSI may report a weapon that isn't in the manual cycle
        new_weapon = WEAPON_CYCLE[(idx + 1) % len(WEAPON_CYCLE)]
        self.shared_state["weapon"] = new_weapon
        logger.info(f"Weapon changed to: {new_weapon.upper()}")

    def _toggle_movement(self) -> None:
        """Toggle map movement (separate from aim). Requires
        config.movement.enabled to actually do anything in the loop."""
        if self.movement_activated.is_set():
            self.movement_activated.clear()
            self.shared_state["movement_activated"] = False
            logger.info("Movement DEACTIVATED")
        else:
            self.movement_activated.set()
            self.shared_state["movement_activated"] = True
            if not self.config.movement.enabled:
                logger.warning("Movement toggled ON but config.movement.enabled=False "
                               "- set it True to actually move.")
            else:
                logger.info("Movement ACTIVATED")

    def _record_waypoint(self) -> None:
        """Log the current radar-local position for calibrating the waypoint
        graph. It cycles through the active map's node NAMES in order, so you
        just walk the map node-by-node pressing this hotkey and get a ready-
        to-paste `"node": [x, y],` list in movement/maps/<map>_recorded.txt.
        The log tells you which node to walk to next."""
        pos = self.shared_state.get("minimap_pos")
        if pos is None:
            logger.warning("Record waypoint: no minimap position right now.")
            return
        mm = self.config.minimap
        w = self.config.capture_region.width
        h = self.config.capture_region.height
        size_px = int(mm.size_frac * h)
        if size_px <= 0:
            return
        lx = (pos[0] * w - int(mm.left_frac * w)) / size_px
        ly = (pos[1] * h - int(mm.top_frac * h)) / size_px

        # Node names for the active map (loaded once), so each press labels
        # the coordinate with the next expected callout.
        if self._record_nodes is None:
            self._record_nodes = []
            try:
                import json
                gp = os.path.join(self.config.movement.maps_dir,
                                  f"{self.config.movement.map_name}.json")
                self._record_nodes = list(
                    json.loads(open(gp, encoding="utf-8").read()).get("nodes", {}))
            except Exception:
                pass
        if self._record_nodes and self._record_idx < len(self._record_nodes):
            name = self._record_nodes[self._record_idx]
        else:
            name = f"node{self._record_idx}"
        self._record_idx += 1
        nxt = (self._record_nodes[self._record_idx]
               if self._record_nodes and self._record_idx < len(self._record_nodes)
               else "(done - all named nodes recorded)")

        path = os.path.join(self.config.movement.maps_dir,
                            f"{self.config.movement.map_name}_recorded.txt")
        try:
            os.makedirs(self.config.movement.maps_dir, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f'    "{name}": [{lx:.4f}, {ly:.4f}],\n')
            logger.info(f"Recorded '{name}' [{lx:.4f}, {ly:.4f}] -> {path}  |  next: {nxt}")
        except Exception as e:
            logger.error(f"Record waypoint failed: {e}")

    def _learn_map(self) -> None:
        """Request the detection process to save the current radar crop as the
        signature for the active map (so it's auto-recognised next time). The
        actual save happens in detection_process, which has the live frame."""
        self.shared_state["learn_map"] = True
        logger.info(f"Learn-map requested for '{self.shared_state.get('current_map')}' "
                    f"(saving current radar as its signature)")

    def _record_click(self) -> None:
        """Record the current mouse position as the NEXT launch-flow click
        point (fraction of the game window), one shared list for however many
        clicks your CS2 menu needs. Hover each button in order (Play, Practice,
        mode, GO, ...) and press this hotkey; the auto-launcher replays them
        in the order recorded. Press reset_click first if starting over."""
        try:
            from pynput.mouse import Controller
            x, y = Controller().position
        except Exception as e:
            logger.error(f"Record click failed (no pynput?): {e}")
            return
        gw = self.config.game_window_region
        if gw.width <= 0 or gw.height <= 0:
            return
        fx = (x - gw.left) / gw.width
        fy = (y - gw.top) / gw.height
        path = os.path.join(self.config.movement.maps_dir, "launch_clicks.txt")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{fx:.4f}, {fy:.4f}\n")
            n = sum(1 for _ in open(path, encoding="utf-8"))
            logger.info(f"Recorded launch click #{n} ({fx:.4f}, {fy:.4f}) -> {path}")
        except Exception as e:
            logger.error(f"Record click write failed: {e}")

    def _reset_clicks(self) -> None:
        """Clear the recorded launch-click list so you can start over."""
        path = os.path.join(self.config.movement.maps_dir, "launch_clicks.txt")
        try:
            if os.path.exists(path):
                os.remove(path)
            logger.info("Cleared recorded launch clicks - start recording again with ctrl+k.")
        except Exception as e:
            logger.error(f"Reset clicks failed: {e}")

    def _shutdown(self, *args) -> None:
        """Signal shutdown."""
        logger.info("Shutdown requested...")
        self.stop_event.set()

    def run(self) -> int:
        """
        Run the bot.

        Returns:
            Exit code (0 for success)
        """
        logger.info("Starting CS2 Bot...")

        # Setup
        self._setup_hotkeys()
        signal.signal(signal.SIGINT, self._shutdown)
        signal.signal(signal.SIGTERM, self._shutdown)

        # Start processes
        self.processes = [
            multiprocessing.Process(
                target=grab_process,
                args=(self.frame_handle, self.stop_event, self.config),
                name="GrabProcess",
            ),
            multiprocessing.Process(
                target=detection_process,
                args=(
                    self.frame_handle,
                    self.preview_queue,
                    self.stop_event,
                    self.activated,
                    self.movement_activated,
                    self.shared_state,
                    self.config,
                ),
                name="DetectionProcess",
            ),
        ]

        if self.config.gsi.enabled:
            self.processes.append(
                multiprocessing.Process(
                    target=run_gsi_server,
                    args=(self.shared_state, self.stop_event, self.config),
                    name="GSIProcess",
                )
            )

        if self.config.audio.enabled:
            from audio import run_audio_capture
            self.processes.append(
                multiprocessing.Process(
                    target=run_audio_capture,
                    args=(self.shared_state, self.stop_event, self.config),
                    name="AudioProcess",
                )
            )

        if self.config.preview.enabled:
            self.processes.append(
                multiprocessing.Process(
                    target=preview_process,
                    args=(
                        self.preview_queue,
                        self.stop_event,
                        self.shared_state,
                        self.config,
                    ),
                    name="PreviewProcess",
                )
            )

        for p in self.processes:
            p.daemon = True
            p.start()
            logger.info(f"Started {p.name}")

        # Main loop
        try:
            while not self.stop_event.is_set():
                # Check if any process died
                for p in self.processes:
                    if not p.is_alive():
                        # GSI is optional (e.g. its port was busy, or the cfg
                        # isn't installed) - its exit must not take the whole
                        # bot down. Drop it and keep aiming without GSI.
                        if p.name == "GSIProcess":
                            logger.warning(
                                "GSIProcess exited (GSI disabled for this run - "
                                "weapon/ammo will fall back to manual ctrl+g)"
                            )
                            self.processes.remove(p)
                            break
                        logger.error(f"{p.name} died unexpectedly")
                        self.stop_event.set()
                        break
                time.sleep(0.1)
        except KeyboardInterrupt:
            self.stop_event.set()

        # Cleanup
        logger.info("Stopping processes...")
        if getattr(self, "_hotkeys", None):
            self._hotkeys.stop()
        for p in self.processes:
            p.join(timeout=3)
            if p.is_alive():
                p.terminate()

        unlink_shared_frame_handle(self._frame_shms)

        logger.info("Shutdown complete")
        return 0


def grab_process(
    frame_handle: SharedFrameHandle,
    stop_event: multiprocessing.Event,
    config: AppConfig,
) -> None:
    """
    Screen capture process.
    """
    logger = logging.getLogger("GrabProcess")
    logger.info("Starting...")

    try:
        grabber = get_grabber(config.grabber_type, **config.grabber_options)
    except Exception as e:
        logger.error(f"Failed to initialize grabber: {e}")
        stop_event.set()
        return

    frame_buf = SharedFrameBuffer(frame_handle)
    grab_area = config.capture_region.to_dict()
    expected_shape = frame_handle.shape

    while not stop_event.is_set():
        try:
            img = grabber.get_image(grab_area)
            if img is None:
                continue

            if img.shape != expected_shape:
                logger.error(
                    f"Grabber returned shape {img.shape}, expected {expected_shape} "
                    f"(grabber_type={config.grabber_type!r} - only BGRA/mss-shaped output "
                    f"is supported by the shared frame buffer)"
                )
                stop_event.set()
                break

            frame_buf.write(img)

        except Exception as e:
            logger.error(f"Capture error: {e}")
            stop_event.set()
            break

    frame_buf.close()
    grabber.cleanup()
    logger.info("Stopped")


def detection_process(
    frame_handle: SharedFrameHandle,
    preview_queue: multiprocessing.Queue,
    stop_event: multiprocessing.Event,
    activated: multiprocessing.Event,
    movement_activated: multiprocessing.Event,
    shared_state: dict,
    config: AppConfig,
) -> None:
    """
    Detection and aiming process.

    - Receives frames from grab process
    - Runs YOLO inference
    - Calculates aim movement (hopefully with correct FOV math xD)
    - Moves mouse (for now, without windmouse, etc.)
    - Sends frames to preview (if enabled)
    """
    logger = logging.getLogger("DetectionProcess")
    logger.info("Starting...")

    # Initialize detector
    try:
        detector = YOLOv8Detector(
            class_names=config.detector.class_names,
            weights_path=config.detector.weights_path,
            confidence_threshold=config.detector.confidence_threshold,
            iou_threshold=config.detector.iou_threshold,
        )
        detector.set_colors(config.detector.class_colors)
    except Exception as e:
        logger.error(f"Failed to initialize detector: {e}")
        stop_event.set()
        return

    # fov_mouse spans the full game window; detector/target_selector use the
    # (possibly smaller) capture_region ROI - see offset_x/offset_y below.
    fov_mouse = FOVMouseMovement(
        screen=config.game_window_region,
        fov=config.fov,
    )

    target_selector = TargetSelector(
        aim_config=config.aim,
        screen=config.capture_region,
    )

    # Patterns load unconditionally; applied only when recoil.enabled and a weapon is set.
    recoil_manager = RecoilManager(patterns_dir=config.aim.recoil.patterns_dir)
    for weapon_name in WEAPON_CYCLE:
        if weapon_name != "none":
            recoil_manager.load_pattern(weapon_name, f"{weapon_name}.csv")
    recoil_manager.set_multiplier(config.aim.recoil.multiplier)
    current_weapon = "none"

    position_filter = OneEuroFilter2D(
        min_cutoff=config.aim.filter_min_cutoff,
        beta=config.aim.filter_beta,
        d_cutoff=config.aim.filter_dcutoff,
    )
    last_aim_point = None

    # Locates the player blip on the radar; reads the same captured frame as the detector.
    minimap_reader = None
    if config.minimap.enabled:
        minimap_reader = MinimapReader(
            left_frac=config.minimap.left_frac,
            top_frac=config.minimap.top_frac,
            size_frac=config.minimap.size_frac,
            hsv_low=config.minimap.player_hsv_low,
            hsv_high=config.minimap.player_hsv_high,
            min_area=config.minimap.min_area,
            cone_window_px=config.minimap.cone_window_px,
            cone_s_max=config.minimap.cone_s_max,
            cone_v_min=config.minimap.cone_v_min,
            cone_min_px=config.minimap.cone_min_px,
            facing_smooth=config.minimap.facing_smooth,
            facing_flip_reject_deg=config.minimap.facing_flip_reject_deg,
            track_max_jump_frac=config.minimap.track_max_jump_frac,
        )

    # capture_region -> game_window_region offset, from absolute top-left corners.
    offset_x = config.capture_region.left - config.game_window_region.left
    offset_y = config.capture_region.top - config.game_window_region.top

    # Clamp: a move bigger than the ROI's own half-width/half-height is
    # geometrically impossible from a real detection - clamp instead of
    # sending it to the mouse at full strength.
    max_angle_x, _ = fov_mouse.screen_to_angle(
        offset_x + config.capture_region.width, offset_y + config.capture_region.height / 2
    )
    _, max_angle_y = fov_mouse.screen_to_angle(
        offset_x + config.capture_region.width / 2, offset_y + config.capture_region.height
    )
    max_mouse_x, _ = fov_mouse.angle_to_mouse(abs(max_angle_x), 0.0)
    _, max_mouse_y = fov_mouse.angle_to_mouse(0.0, abs(max_angle_y))
    max_mouse_x *= 1.5  # headroom for smoothing/correction_poly scaling
    max_mouse_y *= 1.5

    # Order comes from the platform profile (platform_profiles.py): uinput on
    # Wayland, xtest_relative on X11 - both inject genuine relative motion,
    # unlike pynput/pyautogui which warp an absolute position that clamps at
    # screen edges.
    mouse_backend = None
    from controls.mouse import list_mouse_controls
    available = list_mouse_controls()
    preferred = list(getattr(config, "mouse_backends", None) or
                     ["xtest_relative", "pynput", "pyautogui", "win32"])

    for name in preferred:
        if name in available:
            mouse_backend = name
            break
    if mouse_backend is None:
        logger.error("No mouse control backend available!")
        stop_event.set()
        return

    try:
        mouse = get_mouse_controls(mouse_backend)
        logger.info(f"Using mouse backend: {mouse_backend}")
    except Exception as e:
        logger.error(f"Failed to initialize mouse control: {e}")
        stop_event.set()
        return

    # Human-like wrapper for NON-COMBAT camera turns (navigation + damage-scan
    # sweep). Aim uses the raw `mouse` (accuracy-critical); nav/scan use this.
    from utils.human_mouse import HumanMouse
    human_mouse = HumanMouse(
        mouse, enabled=config.movement.humanize_mouse,
        min_dist=config.movement.human_mouse_min_dist,
        max_substeps=config.movement.human_mouse_max_substeps)

    # Optional: if init fails (no X display/Xlib, no uinput), auto-reload just
    # stays off. Preference order again comes from the platform profile.
    keyboard_ctl = None
    kbd_available = list_keyboard_controls()
    for name in (getattr(config, "keyboard_backends", None) or ["xtest"]):
        if name not in kbd_available:
            continue
        try:
            keyboard_ctl = get_keyboard_controls(name)
            logger.info(f"Using keyboard backend: {name}")
            break
        except Exception as e:
            logger.warning(f"Keyboard backend {name} unavailable: {e}")
    if keyboard_ctl is None:
        logger.warning("No keyboard backend available (auto-reload off)")
    last_reload_time = 0.0
    last_buy_time = 0.0
    no_gun_since = None  # perf_counter() timestamp since has_gun went False, or None
    just_respawned = False  # set on the health 0->positive edge below, consumed by auto-buy
    movement_hold_until = 0.0  # perf_counter() timestamp; movement stays stopped until this passes
    last_bonus_grab_time = 0.0
    pending_weapon_select_at = None  # perf_counter() deadline to tap "1", or None
    # Last time an enemy was actually visible on screen (any frame, not just
    # while the reload gate itself is checked) - drives the reload grace below.
    last_enemy_seen_time = -1e9   # -inf sentinel: "never seen" doesn't block reload

    # Sweeps the view to find an unseen attacker on a GSI health drop (see AimConfig.damage_scan).
    prev_health = None
    scan_frames_left = 0
    scan_settle_left = 0
    last_scan_time = 0.0
    scan_yaw_per_frame = 0
    scan_abort_confirm = 0  # consecutive "engaging" frames seen mid-scan (see below)
    _ds = config.aim.damage_scan
    # Engage grace: keep aim in full control of the mouse for a few frames
    # after a target blinks out, so movement can't steal the camera mid-fight.
    engage_grace_left = 0

    # Needs a keyboard backend + config.movement.enabled. Wrapped in a builder
    # so the auto map detector can rebuild it for a different map at runtime.
    def build_navigator(map_name: str):
        from movement import WaypointGraph, MapNavigator, build_mission
        graph_path = os.path.join(config.movement.maps_dir, f"{map_name}.json")
        graph = WaypointGraph.from_json(graph_path)
        # Wall-aware navmesh (optional). map_name is like "dust2"; the navmesh
        # file uses the full "de_dust2" name.
        navmesh = None
        if config.movement.source == "navmesh":
            from movement.navmesh import NavMesh
            nm_name = map_name
            if not nm_name.startswith(("de_", "cs_", "ar_")):
                nm_name = "de_" + nm_name
            nm_path = os.path.join(config.movement.navdata_dir, f"{nm_name}_navmesh.json")
            if os.path.exists(nm_path):
                navmesh = NavMesh.from_json(nm_path)
            else:
                logger.warning(f"navmesh source set but {nm_path} missing - "
                               f"run tools/extract_nav.py --map {nm_name}; "
                               f"falling back to waypoint graph.")
        nav = MapNavigator(
            graph, build_mission(config.movement.mission), fov_mouse,
            config.movement, navmesh=navmesh)
        logger.info(
            f"Navigator built: map={map_name}, mission={config.movement.mission}, "
            f"source={'navmesh(%d areas)' % len(navmesh) if navmesh else 'waypoints'}")
        return nav

    navigator = None
    current_map = config.movement.map_name
    held_keys: set = set()
    was_navigating = False
    last_move_keys: set = set()
    if config.movement.enabled and keyboard_ctl is not None and minimap_reader is not None:
        try:
            navigator = build_navigator(current_map)
        except Exception as e:
            logger.error(f"Movement init failed (movement disabled): {e}")
            navigator = None
    elif config.movement.enabled and keyboard_ctl is None:
        logger.warning("config.movement.enabled=True but no keyboard backend - movement off.")
    elif config.movement.enabled:  # minimap_reader is None
        logger.warning("config.movement.enabled=True but config.minimap.enabled=False - "
                       "movement needs the minimap for position; movement off.")

    # Recognises the map from GSI/radar, switches navdata, auto-launches when
    # unknown too long. Debounce state machine lives in movement/map_state.py.
    map_detector = None
    map_tracker = None
    if config.movement.enabled and minimap_reader is not None and config.movement.auto_map:
        from movement.map_detector import MapDetector
        from movement.map_state import MapStateTracker
        map_detector = MapDetector(config.movement.map_sig_dir,
                                   navdata_dir=config.movement.navdata_dir,
                                   source=config.movement.auto_map_source,
                                   min_score=config.movement.auto_map_min_score)
        logger.info(f"Auto-map on (source={config.movement.auto_map_source}): "
                    f"{len(map_detector._sigs)} map signature(s) loaded "
                    f"[{', '.join(sorted(map_detector._sigs)) or 'none'}]")

        def _has_navdata(map_name: str) -> bool:
            return os.path.exists(os.path.join(config.movement.maps_dir, f"{map_name}.json"))

        map_tracker = MapStateTracker(
            cone_sticky_s=config.movement.cone_sticky_s,
            unknown_secs=config.movement.unknown_secs,
            relaunch_cooldown_s=config.movement.relaunch_cooldown_s,
            stable_frames=config.movement.auto_map_stable_frames,
            has_navdata=_has_navdata,
        )

    def _load_launch_clicks():
        """(x_frac, y_frac) click points: one shared recorded list
        (movement/maps/launch_clicks.txt, ctrl+k) overrides the config
        fallback if present - however many clicks your CS2 menu needs."""
        path = os.path.join(config.movement.maps_dir, "launch_clicks.txt")
        pts = []
        if os.path.exists(path):
            try:
                for line in open(path, encoding="utf-8"):
                    line = line.split("#", 1)[0].strip()
                    if not line:
                        continue
                    a, b = line.replace(",", " ").split()[:2]
                    pts.append((float(a), float(b)))
            except Exception as e:
                logger.warning(f"launch_clicks file parse failed: {e}")
        return pts or list(config.movement.launch_clicks)

    def _launch_by_clicks():
        """Drive the menu with real mouse clicks (Play ▶ Practice ▶ mode ▶
        GO). Uses absolute cursor positioning (works in the menu, unlike the
        in-game raw-input path). Screen frac -> absolute via the game window."""
        clicks = _load_launch_clicks()
        if not clicks:
            logger.warning("auto-launch(click): no click points - hover each "
                           "menu button in-game and press ctrl+k to record them.")
            return
        gw = config.game_window_region
        logger.info(f"Map unknown - auto-launching via {len(clicks)} menu clicks")
        for fx, fy in clicks:
            x = int(gw.left + fx * gw.width)
            y = int(gw.top + fy * gw.height)
            try:
                mouse.move(x, y)
                time.sleep(0.15)
                mouse.press("left")
                time.sleep(0.05)
                mouse.release("left")
            except Exception as e:
                logger.error(f"launch click ({x},{y}) failed: {e}")
                return
            time.sleep(config.movement.launch_click_delay_s)

    def _launch_by_console():
        if keyboard_ctl is None:
            return
        logger.info(f"Map unknown - auto-launching (console): "
                    f"{config.movement.practice_commands}")
        keyboard_ctl.tap(config.movement.console_key)
        time.sleep(0.2)
        for line in config.movement.practice_commands:
            keyboard_ctl.type_text(line)
            keyboard_ctl.tap("enter")
            time.sleep(0.1)
        keyboard_ctl.tap(config.movement.console_key)

    def _launch_practice():
        """Auto-start a bots match when the map is unknown (click the menu, or
        run the console cfg - MovementConfig.launch_method)."""
        if held_keys:
            _release_all_keys(keyboard_ctl, held_keys)
        if config.movement.launch_method == "console":
            _launch_by_console()
        else:
            _launch_by_clicks()

    frame_buf = SharedFrameBuffer(frame_handle)
    fps = FPSCounter()
    is_shooting = False  # Track if mouse button is currently pressed
    shot_burst_start = None  # perf_counter() when the current trigger-hold began
    burst_pause_until = None  # perf_counter() deadline of a forced burst_fire_ms cooldown
    last_pistol_tap_time = -1e9  # -inf sentinel: first pistol shot isn't delayed
    r8_charge_start = None       # perf_counter() since the button was pressed, or None if not charging
    r8_last_shot_time = -1e9     # -inf sentinel: first r8 shot isn't delayed by the cycle gap

    while not stop_event.is_set():
        img = frame_buf.read(timeout=0.01)
        if img is None:
            continue

        # shared_state is a Manager dict - IPC round-trip per get/set. Snapshot
        # once, batch writes, flush once at frame end.
        state = shared_state.copy()
        state_writes = {}

        was_shooting = is_shooting

        # Once a trigger-hold has run long enough that spread makes a head
        # shot unrealistic, switch aim to the body for the rest of it - see
        # AimConfig.tap_burst_ms.
        prefer_head_now = True
        if shot_burst_start is not None:
            burst_ms = (time.perf_counter() - shot_burst_start) * 1000.0
            prefer_head_now = burst_ms < config.aim.tap_burst_ms

        # Team filter for aim targeting - resolved every frame, cheap (a dict
        # read + an enum lookup), no extra capture/inference work involved.
        #
        # DM mixes everyone on one side against everyone else, so a team
        # filter would just mean ignoring half the lobby - always ALL there,
        # regardless of anything picked in the GUI or toggled with ctrl+t.
        #
        # In an actual team mode, prefer GSI's live player.team: it's the
        # game's own answer to "which side am I on right now" and follows a
        # halftime swap automatically, which a one-time GUI pick or a manual
        # ctrl+t toggle can't. Falls back to the manual pick only when GSI
        # hasn't reported a team yet (e.g. GSI cfg not installed).
        if config.movement.mission == "patrol":
            target_selector.config.current_team = Team.ALL
        else:
            gsi_team = state.get("gsi_team")
            if gsi_team in ("CT", "T"):
                target_selector.config.current_team = Team(gsi_team.lower())
            else:
                target_selector.config.current_team = Team(state.get("team", "ct"))

        # set_weapon() always updates the active weapon (even with no pattern)
        # so a previous weapon's recoil pattern can't linger; its return value
        # tells the preview whether a pattern actually exists.
        new_weapon = state.get("weapon", "none")
        if new_weapon != current_weapon:
            if new_weapon != "none":
                has_pattern = recoil_manager.set_weapon(new_weapon)
                state_writes["weapon_has_pattern"] = has_pattern
            else:
                state_writes["weapon_has_pattern"] = False
            current_weapon = new_weapon

        # Run detection
        detections = detector.detect(img, verbose=False)

        # Tracked unconditionally so reload stays blocked through a brief
        # duck-behind-cover dip, not just full disappearance.
        if target_selector.filter_enemies(detections):
            last_enemy_seen_time = time.perf_counter()

        # in_match gates aim/shoot off in the CS2 menu even with auto_activate_all.
        # Called even with empty detections so the sticky-lock grace logic sees
        # every frame, not just ones with a hit.
        if activated.is_set() and state.get("in_match", True):
            # select best target
            target = target_selector.select_best_target(
                detections,
                max_distance=config.aim.max_assist_distance,
                prefer_head=prefer_head_now,
            )
            # Head too small on screen (too far in-game) -> redo selection
            # forcing body; sticky radius keeps the same enemy locked.
            if target is not None and target.is_head and not target_selector.last_pick_was_held:
                head_angle = fov_mouse.angular_height(target.y1, target.y2)
                too_small = target_selector.resolve_head_size(
                    head_angle, config.aim.head_min_angular_size,
                    config.aim.head_size_hysteresis_deg,
                )
                if too_small:
                    target = target_selector.select_best_target(
                        detections,
                        max_distance=config.aim.max_assist_distance,
                        prefer_head=False,
                    )
            if target is not None:
                logger.debug(f"Target acquired: is_head={target.is_head}, confidence={target.confidence:.2f}, pos=({target.aim_x:.1f}, {target.aim_y:.1f})")
        else:
            # Aim key released - abandon the engagement entirely.
            target_selector.reset_lock()
            target = None
            last_aim_point = None
            position_filter.reset()
            # Release mouse button if was shooting
            if is_shooting:
                mouse.release()
                is_shooting = False
                logger.info("Stopped shooting (deactivated)")

        if target is not None and not target_selector.last_pick_was_held:
                # Big jump vs last frame = different target, not jitter -
                # reset filter to snap instead of ease.
                switched = last_aim_point is None or hypot(
                    target.aim_x - last_aim_point[0], target.aim_y - last_aim_point[1]
                ) > TARGET_SWITCH_RESET_DISTANCE
                if switched:
                    position_filter.reset()
                last_aim_point = (target.aim_x, target.aim_y)

                filtered_x, filtered_y = position_filter.filter(
                    target.aim_x, target.aim_y, time.perf_counter()
                )

                # Translate from capture ROI-local coordinates into the
                # full game-window coordinates fov_mouse expects.
                full_x = filtered_x + offset_x
                full_y = filtered_y + offset_y

                # Lead by filtered velocity to counter pipeline latency. Skip
                # right after a target switch (velocity estimate reads the
                # switch as huge speed); clamp so jitter can't fling aim sideways.
                active_prediction_lead_ms = config.aim.prediction_lead_ms
                if is_shooting and config.aim.shooting_prediction_lead_ms is not None:
                    active_prediction_lead_ms = config.aim.shooting_prediction_lead_ms

                if active_prediction_lead_ms > 0 and not switched:
                    vx, vy = position_filter.velocity
                    lead_s = active_prediction_lead_ms / 1000.0
                    cap = config.aim.max_prediction_px
                    full_x += max(-cap, min(cap, vx * lead_s))
                    full_y += max(-cap, min(cap, vy * lead_s))

                active_smoothing = config.aim.smoothing_factor
                if is_shooting and config.aim.shooting_smoothing_factor is not None:
                    active_smoothing = config.aim.shooting_smoothing_factor

                aim_result = fov_mouse.get_move(
                    full_x,
                    full_y,
                    smoothing=active_smoothing,
                )

                clamped_x = max(-max_mouse_x, min(max_mouse_x, aim_result.mouse_x))
                clamped_y = max(-max_mouse_y, min(max_mouse_y, aim_result.mouse_y))
                if clamped_x != aim_result.mouse_x or clamped_y != aim_result.mouse_y:
                    logger.warning(
                        f"Clamped implausible move ({aim_result.mouse_x},{aim_result.mouse_y}) "
                        f"-> ({int(clamped_x)},{int(clamped_y)})"
                    )
                    aim_result.mouse_x = int(clamped_x)
                    aim_result.mouse_y = int(clamped_y)

                # Raw per-frame mouse deltas from the pattern, added directly
                # (not through the FOV/angle model). Only while actually firing.
                comp_x, comp_y = 0.0, 0.0
                if config.aim.recoil.enabled and current_weapon != "none" and is_shooting:
                    comp_x, comp_y = recoil_manager.get_compensation()

                # only move if outside dead zone (or recoil comp is pushing us)
                if aim_result.pixel_distance > config.aim.dead_zone or comp_x or comp_y:
                    mouse.move_relative(int(aim_result.mouse_x + comp_x), int(aim_result.mouse_y + comp_y))
                    logger.debug(f"Aiming: distance={aim_result.pixel_distance:.1f}px, move=({aim_result.mouse_x:.1f}, {aim_result.mouse_y:.1f})")
                    # Note: Removed one_shot clear here so it tracks continuously
                    pass

                # Per-frame breakdown while shooting only, to trace a
                # reported "flies off target" to the exact term.
                if is_shooting:
                    logger.info(
                        f"SHOT-DBG raw=({target.aim_x:.1f},{target.aim_y:.1f}) "
                        f"filt=({filtered_x:.1f},{filtered_y:.1f}) "
                        f"comp=({comp_x:.1f},{comp_y:.1f}) "
                        f"move=({aim_result.mouse_x:.0f},{aim_result.mouse_y:.0f}) "
                        f"dist={aim_result.pixel_distance:.1f}px "
                        f"weapon={current_weapon} mult={recoil_manager._multiplier_for(current_weapon):.2f}"
                    )

                # Hysteresis: tight distance to start firing, looser to keep
                # firing - avoids start/stop spam on wobble.
                if config.aim.auto_shoot:
                    now = time.perf_counter()
                    is_pistol = current_weapon in PISTOL_TAP_WEAPONS
                    is_r8 = current_weapon == "r8"

                    if is_r8:
                        # Opposite of other pistols: HOLD for r8_charge_ms then
                        # release to fire (see PISTOL_TAP_WEAPONS above).
                        # Tracked across frames via r8_charge_start, non-blocking.
                        start_threshold = max(config.aim.dead_zone, config.aim.shoot_start_distance)
                        release_threshold = max(start_threshold, config.aim.shoot_release_distance)
                        active_threshold = release_threshold if is_shooting else start_threshold
                        if aim_result.pixel_distance <= active_threshold:
                            should_shoot = (
                                (target.is_head and target.confidence >= config.aim.head_confidence)
                                or (not target.is_head and target.confidence >= config.aim.body_confidence)
                            )
                            if should_shoot:
                                if not is_shooting:
                                    is_shooting = True
                                    logger.info(f"Started shooting (r8 charge)! Target: {'HEAD' if target.is_head else 'BODY'}, confidence={target.confidence:.2f}")
                                if r8_charge_start is None:
                                    if now - r8_last_shot_time >= config.aim.r8_cycle_gap_ms / 1000.0:
                                        mouse.press()
                                        r8_charge_start = now
                                elif now - r8_charge_start >= config.aim.r8_charge_ms / 1000.0:
                                    mouse.release()
                                    r8_last_shot_time = now
                                    r8_charge_start = None
                            else:
                                is_shooting = False
                                if r8_charge_start is not None:
                                    mouse.release()
                                    r8_charge_start = None
                        else:
                            is_shooting = False
                            if r8_charge_start is not None:
                                mouse.release()
                                r8_charge_start = None
                            logger.info(f"Stopped shooting (target too far: {aim_result.pixel_distance:.1f}px)")
                    elif is_pistol:
                        # Semi-auto: press+release cycling at pistol_tap_interval_ms
                        # (see PISTOL_TAP_WEAPONS). No burst-hold/pause - each click is one shot.
                        start_threshold = max(config.aim.dead_zone, config.aim.shoot_start_distance)
                        release_threshold = max(start_threshold, config.aim.shoot_release_distance)
                        active_threshold = release_threshold if is_shooting else start_threshold
                        if aim_result.pixel_distance <= active_threshold:
                            should_shoot = (
                                (target.is_head and target.confidence >= config.aim.head_confidence)
                                or (not target.is_head and target.confidence >= config.aim.body_confidence)
                            )
                            if should_shoot:
                                if not is_shooting:
                                    is_shooting = True
                                    logger.info(f"Started shooting (pistol tap-fire)! Target: {'HEAD' if target.is_head else 'BODY'}, confidence={target.confidence:.2f}")
                                if now - last_pistol_tap_time >= config.aim.pistol_tap_interval_ms / 1000.0:
                                    mouse.press()
                                    mouse.release()
                                    last_pistol_tap_time = now
                            elif is_shooting:
                                is_shooting = False
                        elif is_shooting:
                            is_shooting = False
                            logger.info(f"Stopped shooting (target too far: {aim_result.pixel_distance:.1f}px)")
                    else:
                        if burst_pause_until is not None and now >= burst_pause_until:
                            burst_pause_until = None
                        in_burst_pause = burst_pause_until is not None

                        # Cut trigger after burst_fire_ms even if still on
                        # target, hold off burst_pause_ms before resuming -
                        # mimics real burst control instead of relying purely
                        # on recoil.multiplier.
                        if (
                            is_shooting
                            and config.aim.burst_fire_ms is not None
                            and shot_burst_start is not None
                            and (now - shot_burst_start) * 1000.0 >= config.aim.burst_fire_ms
                        ):
                            mouse.release()
                            is_shooting = False
                            burst_pause_until = now + config.aim.burst_pause_ms / 1000.0
                            in_burst_pause = True
                            logger.info(f"Burst pause ({config.aim.burst_fire_ms:.0f}ms fired, {config.aim.burst_pause_ms:.0f}ms cooldown)")

                        start_threshold = max(config.aim.dead_zone, config.aim.shoot_start_distance)
                        release_threshold = max(start_threshold, config.aim.shoot_release_distance)
                        active_threshold = release_threshold if is_shooting else start_threshold
                        if aim_result.pixel_distance <= active_threshold and not in_burst_pause:
                            # Check confidence requirements
                            should_shoot = False
                            if target.is_head and target.confidence >= config.aim.head_confidence:
                                should_shoot = True
                            elif not target.is_head and target.confidence >= config.aim.body_confidence:
                                should_shoot = True

                            if should_shoot and not is_shooting:
                                mouse.press()
                                is_shooting = True
                                logger.info(f"Started shooting! Target: {'HEAD' if target.is_head else 'BODY'}, confidence={target.confidence:.2f}")
                        else:
                            # Too far (or in a forced burst pause), release if was shooting
                            if is_shooting:
                                mouse.release()
                                is_shooting = False
                                logger.info(f"Stopped shooting (target too far: {aim_result.pixel_distance:.1f}px)")
                else:
                    # Auto-shoot disabled, release if was shooting
                    if is_shooting:
                        mouse.release()
                        is_shooting = False
                        r8_charge_start = None
                        logger.info("Stopped shooting (auto-shoot disabled)")

                # draw aim point on preview (only valid when we have a target)
                if config.preview.enabled:
                    detector.draw_aim_point(
                        img,
                        target.aim_x,
                        target.aim_y,
                        color=(0, 255, 0),
                    )
        elif target is not None:
            # Held (stale) target during a brief blip - keep firing/lock as-is
            # but don't move the mouse or feed the filter (would spike
            # velocity and overshoot once fresh data resumes).
            pass
        else:
            # Genuinely no target, release if was shooting
            if is_shooting:
                mouse.release()
                is_shooting = False
                r8_charge_start = None
                logger.info("Stopped shooting (target lost)")

        # Track when the current trigger-hold started (for tap_burst_ms)
        if is_shooting and not was_shooting:
            shot_burst_start = time.perf_counter()
        elif not is_shooting:
            shot_burst_start = None

        # Mirror the same trigger-hold transitions for recoil compensation
        # timing (RecoilCompensator lerps its pattern from shot start).
        if config.aim.recoil.enabled and current_weapon != "none":
            if is_shooting and not was_shooting:
                recoil_manager.start_firing()
            elif not is_shooting and was_shooting:
                recoil_manager.stop_firing()

        # Reload when GSI reports low clip, spare ammo, no active fire, and
        # no enemy on screen. Cooldown + GSI's reloading state stop
        # re-presses during the reload animation.
        if (
            config.aim.auto_reload.enabled
            and keyboard_ctl is not None
            and activated.is_set()
            and state.get("gsi_alive")
            and not is_shooting
        ):
            ammo_clip = state.get("ammo_clip", -1)
            ammo_reserve = state.get("ammo_reserve", -1)
            reloading = state.get("weapon_reloading", False)
            now = time.perf_counter()
            # Grace period, not an instant per-frame check: an enemy has to
            # have been OUT of sight for a while, not just this one frame -
            # otherwise ducking behind a crate for 1-2s triggers an instant
            # reload right before they pop back out.
            no_enemies = (now - last_enemy_seen_time) >= config.aim.auto_reload.no_enemy_grace_s
            # Threshold = fraction of THIS weapon's full magazine (per-gun).
            threshold = max(1, int(mag_size(current_weapon)
                                   * config.aim.auto_reload.reload_fraction))
            if (
                ammo_clip is not None and ammo_clip >= 0
                and ammo_clip < threshold
                and ammo_reserve > 0
                and not reloading
                and no_enemies
                and now - last_reload_time >= config.aim.auto_reload.cooldown_s
            ):
                keyboard_ctl.tap(config.aim.auto_reload.key)
                last_reload_time = now
                logger.info(
                    f"Auto-reload {current_weapon} (clip {ammo_clip} < {threshold} "
                    f"= half of {mag_size(current_weapon)}, reserve {ammo_reserve})"
                )

        # On the map but GSI says no gun yet - press the buy sequence.
        # Cooldown lets it retry if the first press missed. no_gun_grace_s
        # debounces has_gun, but just_respawned short-circuits it since a
        # confirmed respawn is stronger evidence. Closes with B, not Esc
        # (Esc doesn't always close the buy submenu).
        if state.get("has_gun", True):
            no_gun_since = None
            just_respawned = False
            movement_hold_until = 0.0  # bought (or already armed) - no need to keep standing still
        elif no_gun_since is None:
            no_gun_since = time.perf_counter()
        if (
            config.aim.auto_buy.enabled
            and keyboard_ctl is not None
            and activated.is_set()
            and state.get("gsi_alive")
            and state.get("in_match", True)
            and no_gun_since is not None
            and (just_respawned or time.perf_counter() - no_gun_since >= config.aim.auto_buy.no_gun_grace_s)
            and time.perf_counter() - last_buy_time >= config.aim.auto_buy.cooldown_s
        ):
            last_buy_time = time.perf_counter()
            just_respawned = False
            logger.info("No weapon - auto-buying")
            for key in config.aim.auto_buy.buy_keys:
                keyboard_ctl.tap(key)
                time.sleep(config.aim.auto_buy.key_delay_ms / 1000.0)
            keyboard_ctl.tap("b")
            # Weapon slot 1 = primary, forces switch off the pistol after
            # buying. Scheduled via equip_delay_s, not a blocking sleep
            # (that would freeze the whole bot for 1-2s every buy).
            pending_weapon_select_at = time.perf_counter() + config.aim.auto_buy.equip_delay_s

        if (
            pending_weapon_select_at is not None
            and time.perf_counter() >= pending_weapon_select_at
            and keyboard_ctl is not None
        ):
            keyboard_ctl.tap("1")
            pending_weapon_select_at = None

        # No GSI signal for "bonus active" - presses on an interval instead.
        # Safe only because Deathmatch disables actually dropping your weapon
        # with this key; gated on gsi_mode=="deathmatch" so it never drops
        # your gun in competitive/casual.
        if (
            config.aim.dm_bonus_grab.enabled
            and keyboard_ctl is not None
            and activated.is_set()
            and state.get("in_match", True)
            and state.get("gsi_mode") == "deathmatch"
            and time.perf_counter() - last_bonus_grab_time >= config.aim.dm_bonus_grab.interval_s
        ):
            last_bonus_grab_time = time.perf_counter()
            keyboard_ctl.tap(config.aim.dm_bonus_grab.key)

        # Minimap: locate the player blip on the radar + read the FOV cone for
        # true facing (drives steering; without it the navigator only guessed
        # heading from motion, which moved erratically).
        minimap_pos = None
        facing_deg = None
        radar_crop = None
        if minimap_reader is not None:
            minimap_pos = minimap_reader.read(img)
            facing_deg = minimap_reader.read_facing(img, minimap_pos)
            state_writes["minimap_pos"] = minimap_pos
            state_writes["facing_deg"] = facing_deg
            h_mm, w_mm = img.shape[:2]
            rx0, ry0, rx1, ry1 = minimap_reader.rect_pixels(w_mm, h_mm)
            if rx1 > rx0 and ry1 > ry0:
                radar_crop = img[ry0:ry1, rx0:rx1]

        # --- Learn-map hotkey: save the current radar as this map's signature ---
        if state.get("learn_map") and map_detector is not None and radar_crop is not None:
            try:
                p = map_detector.save_signature(current_map, radar_crop)
                logger.info(f"Learned map signature for '{current_map}' -> {p}")
            except Exception as e:
                logger.error(f"Learn-map failed: {e}")
            state_writes["learn_map"] = False

        # --- Damage scan: shot from an unseen angle -> sweep to find them ---
        # On a GSI health drop with no enemy on screen, turn to look for the
        # attacker. Aborts instantly if a target appears. Owns the mouse while
        # sweeping so navigation yields.
        # While a target is seen (or within the grace window after) aim owns
        # the mouse and movement/scan yield.
        if activated.is_set() and target is not None:
            engage_grace_left = config.aim.engage_grace_frames
        elif engage_grace_left > 0:
            engage_grace_left -= 1
        engaging = activated.is_set() and (target is not None or engage_grace_left > 0)

        # --- "In a match?" + which map + auto-launch ---
        # Signal priority (debounce state machine lives in movement/map_state.py):
        #   1. GSI (exact): player.activity + map.name. Needs the GSI cfg
        #      installed and CS2 restarted - if map switching isn't working,
        #      check this first (DEBUG log below shows the active source).
        #   2. Fallback: match the radar to a navmesh silhouette.
        #   3. Neither available: assume in a match.
        now_m = time.perf_counter()
        gsi_activity = state.get("gsi_activity")
        gsi_map = state.get("gsi_map")
        det_map, det_score = None, 0.0
        map_source = "none"
        if state.get("gsi_alive") and gsi_activity is not None:
            map_source = "gsi"
            # gsi_map stays populated through death/observing (only absent in
            # the real menu) - a stronger signal than activity alone, needed
            # since Deathmatch respawns constantly.
            in_match_raw = (gsi_activity == "playing") or bool(gsi_map)
            if gsi_map:
                det_map = strip_map_prefix(gsi_map)
        elif map_detector is not None and radar_crop is not None:
            map_source = "navmesh"
            det_map, det_score = map_detector.detect(radar_crop)
            in_match_raw = det_map is not None
        else:
            in_match_raw = True
        logger.debug(f"map-detect source={map_source} activity={gsi_activity} "
                     f"gsi_map={gsi_map} det_map={det_map} in_match_raw={in_match_raw}")

        in_match = True
        if map_tracker is not None:
            decision = map_tracker.update(
                now_m, in_match_raw, det_map, current_map,
                engaging, config.movement.auto_launch and movement_activated.is_set())
            in_match = decision.in_match
            state_writes["in_match"] = in_match
            state_writes["detected_map"] = decision.detected_map

            if decision.should_launch:
                state_writes["launching"] = True
                shared_state.update(state_writes)   # show it before we block
                _launch_practice()
                state_writes["launching"] = False
            else:
                state_writes["launching"] = False

            if decision.should_switch_to is not None and navigator is not None:
                try:
                    navigator = build_navigator(decision.should_switch_to)
                    if held_keys:
                        _release_all_keys(keyboard_ctl, held_keys)
                    current_map = decision.should_switch_to
                    state_writes["current_map"] = current_map
                    logger.info(f"Auto-switched map -> {current_map}")
                except Exception as e:
                    logger.error(f"Auto map switch to {decision.should_switch_to} failed: {e}")

        hp = state.get("health")

        # Death/respawn: dump the stale route so navigation rebuilds fresh
        # (fixes "two routes after death"). Also arms just_respawned for
        # auto-buy - includes the process's first health reading too, so a
        # bot attached mid-round still gets the fast trigger.
        if hp is not None and hp > 0 and (prev_health is None or prev_health == 0):
            just_respawned = True
            movement_hold_until = time.perf_counter() + config.aim.auto_buy.movement_hold_s
        if hp is not None and prev_health is not None and navigator is not None:
            if (prev_health > 0 and hp == 0) or (prev_health == 0 and hp > 0):
                navigator.reset()
                if held_keys:
                    _release_all_keys(keyboard_ctl, held_keys)
                scan_frames_left = 0

        scanning = False
        if config.aim.damage_scan.enabled:
            now_s = time.perf_counter()
            if (activated.is_set() and not engaging and hp is not None
                    and prev_health is not None
                    and 0 < hp <= prev_health - config.aim.damage_scan.min_damage
                    and scan_frames_left == 0 and scan_settle_left == 0
                    and now_s - last_scan_time >= config.aim.damage_scan.cooldown_s):
                scan_frames_left = config.aim.damage_scan.turn_frames
                last_scan_time = now_s
                _turn_deg = random.uniform(config.aim.damage_scan.turn_degrees_min,
                                            config.aim.damage_scan.turn_degrees_max)
                scan_yaw_per_frame = int(
                    _turn_deg / 360.0 * config.fov.x360 / max(1, config.aim.damage_scan.turn_frames)
                ) * config.aim.damage_scan.direction
                logger.info(f"Damage {prev_health}->{hp}, no enemy visible - "
                            f"turning {_turn_deg:.0f} to look")
        if hp is not None:
            prev_health = hp
        # Turn phase: spin ~turn_degrees over turn_frames (humanized). Aborts
        # only after abort_confirm_frames CONSECUTIVE "engaging" frames, not
        # one - filters out a one-frame false/marginal detection (blood decal,
        # flashbang smoke) mid-sweep. Disengaging still aborts instantly.
        if scan_frames_left > 0:
            if not activated.is_set():
                scan_frames_left = 0
                scan_settle_left = 0
                scan_abort_confirm = 0
            elif engaging:
                scan_abort_confirm += 1
                if scan_abort_confirm >= config.aim.damage_scan.abort_confirm_frames:
                    scan_frames_left = 0    # confirmed - really found them
                    scan_settle_left = 0
                    scan_abort_confirm = 0
                else:
                    human_mouse.move_relative(scan_yaw_per_frame, 0)
                    scan_frames_left -= 1
                    scanning = True
                    if scan_frames_left == 0:
                        scan_settle_left = config.aim.damage_scan.settle_frames
            else:
                scan_abort_confirm = 0
                human_mouse.move_relative(scan_yaw_per_frame, 0)
                scan_frames_left -= 1
                scanning = True
                if scan_frames_left == 0:   # turn done -> settle and look
                    scan_settle_left = config.aim.damage_scan.settle_frames
        # Settle phase: hold still so the detector can lock the revealed enemy
        # before walking resumes. Same debounce as the turn phase.
        elif scan_settle_left > 0:
            if not activated.is_set():
                scan_settle_left = 0
                scan_abort_confirm = 0
            elif engaging:
                scan_abort_confirm += 1
                if scan_abort_confirm >= config.aim.damage_scan.abort_confirm_frames:
                    scan_settle_left = 0
                    scan_abort_confirm = 0
                else:
                    scan_settle_left -= 1
                    scanning = True
            else:
                scan_abort_confirm = 0
                scan_settle_left -= 1
                scanning = True
        state_writes["nav_scan"] = scanning

        # --- Map movement orchestration (state machine) ---
        # Mutually exclusive per frame: ENGAGE beats NAVIGATE, SCAN sits
        # between them and owns the mouse when triggered. On navigate->engage
        # we release WASD and counter-strafe to a dead stop for an accurate shot.
        nav_state = "scan" if scanning else "idle"
        nav_target = None
        nav_route = None
        if navigator is not None:
            h_img, w_img = img.shape[:2]
            radar_pos = minimap_reader.to_radar_local(minimap_pos, w_img, h_img)
            # Prefer GSI's exact world position over the radar-image guess when
            # available/fresh/calibrated - fixes areas that overlap on the flat
            # 2D radar but differ in height (GSI's position includes Z).
            gsi_pos = state.get("gsi_pos")
            gsi_fwd = state.get("gsi_forward")
            gsi_fresh = (time.time() - state.get("gsi_last_update", 0)) < 1.0
            # Height goes to the navigator separately: it tells apart navmesh
            # areas stacked on the same radar spot (different floors).
            world_z = gsi_pos[2] if (gsi_pos is not None and gsi_fresh) else None
            # Tells the navigator's stuck-detector whether radar_pos is an
            # exact GSI float or the noisier pixel-tracked blip - see
            # stuck_secs_image_mult in config.py.
            pos_is_exact = False
            if gsi_pos is not None and gsi_fresh:
                gsi_radar_pos = world_to_radar_frac(current_map, gsi_pos[0], gsi_pos[1])
                if gsi_radar_pos is not None:
                    radar_pos = gsi_radar_pos
                    pos_is_exact = True
                    if gsi_fwd is not None:
                        facing_deg = world_forward_to_facing_deg(gsi_fwd[0], gsi_fwd[1])
                    logger.debug(f"POS source=GSI map={current_map} radar_pos={radar_pos} facing={facing_deg}")
                else:
                    logger.debug(f"POS source=image (GSI fresh but no calib for map={current_map}) radar_pos={radar_pos}")
            else:
                logger.debug(f"POS source=image (gsi_pos={gsi_pos is not None} fresh={gsi_fresh}) radar_pos={radar_pos}")
            # engaging (with grace) computed above - aim owns the mouse then.
            move_on = movement_activated.is_set()

            # Stand still after respawn until auto-buy has had time to land
            # (or has_gun confirms it landed early).
            buying_hold = time.perf_counter() < movement_hold_until
            if not move_on or engaging or scanning or radar_pos is None or not in_match or buying_hold:
                if held_keys:
                    # Counter-strafe on walk->scan too, not just walk->engage -
                    # releasing WASD alone doesn't stop CS2's movement momentum.
                    if (engaging or scanning) and was_navigating and config.movement.counter_strafe:
                        _counter_strafe(keyboard_ctl, last_move_keys,
                                        config.movement.counter_strafe_ms)
                    _release_all_keys(keyboard_ctl, held_keys)
                navigator.stop()
                was_navigating = False
                nav_state = ("engage" if engaging else ("scan" if scanning
                             else ("buying" if buying_hold else
                             ("menu" if not in_match else "idle"))))
            else:
                cmd = navigator.update(radar_pos, time.perf_counter(),
                                       facing_deg=facing_deg, world_z=world_z,
                                       pos_is_exact=pos_is_exact)
                _apply_keys(keyboard_ctl, held_keys, cmd.keys)
                if cmd.yaw:
                    # RAW mouse, not human_mouse - this is a per-frame
                    # convergence signal already eased by yaw_smooth EMA.
                    # Routing it through WindMouse too caused two independent
                    # smoothers fighting each other (visible as camera wobble
                    # mid turn-in-place). human_mouse stays for the damage-scan
                    # sweep, a real one-shot gesture. _apply_nav_yaw only
                    # splits this same decided delta into equal writes so the
                    # view doesn't hold still for several rendered CS2 frames
                    # then jump - the total per tick (and so the navigator's
                    # own turn timing) is unchanged.
                    _apply_nav_yaw(mouse, int(cmd.yaw),
                                  config.movement.nav_mouse_substeps,
                                  config.movement.nav_mouse_substep_delay_s)
                last_move_keys = set(cmd.keys) & set(_OPPOSITE_KEY)
                was_navigating = True
                nav_state = cmd.state
                nav_target = navigator.target
                nav_route = navigator.route_points()

        state_writes["nav_state"] = nav_state
        state_writes["nav_target"] = nav_target
        state_writes["nav_route"] = nav_route
        if navigator is not None:
            logger.debug(
                f"NAV state={nav_state} target={nav_target} pos={radar_pos} "
                f"keys={sorted(held_keys)} stuck_ep={navigator._stuck_episodes} "
                f"route_left={len(nav_route) if nav_route else 0}"
            )

        # Update FPS
        current_fps = fps()
        state_writes["fps"] = current_fps

        # Flush all this frame's shared_state changes in a single IPC call.
        if state_writes:
            shared_state.update(state_writes)

        # Send to preview
        if config.preview.enabled:
            # Draw boxes
            if config.preview.paint_boxes:
                detector.draw_boxes(img, detections)

            while not preview_queue.empty():
                try:
                    preview_queue.get_nowait()
                except Exception:
                    break

            preview_queue.put_nowait(img)

    # Safety: never leave a movement key (e.g. W) stuck down on shutdown.
    if keyboard_ctl is not None and held_keys:
        _release_all_keys(keyboard_ctl, held_keys)
    if is_shooting:
        mouse.release()

    logger.info("Stopped")


def preview_process(
    queue: multiprocessing.Queue,
    stop_event: multiprocessing.Event,
    shared_state: dict,
    config: AppConfig,
) -> None:
    """
    Preview window process (for debug purpose).
    """
    logger = logging.getLogger("PreviewProcess")
    logger.info("Starting...")

    font = cv2.FONT_HERSHEY_SIMPLEX

    # Loaded independent of movement.enabled - useful to see the graph while
    # tuning even before movement is on. Wrapped so it can reload on map switch.
    def _load_overlay(map_name):
        graph_o = mesh_o = None
        try:
            from movement import WaypointGraph
            gp = os.path.join(config.movement.maps_dir, f"{map_name}.json")
            if os.path.exists(gp):
                graph_o = WaypointGraph.from_json(gp)
            from movement.navmesh import NavMesh
            nm = map_name
            if not nm.startswith(("de_", "cs_", "ar_")):
                nm = "de_" + nm
            np_ = os.path.join(config.movement.navdata_dir, f"{nm}_navmesh.json")
            if os.path.exists(np_):
                mesh_o = NavMesh.from_json(np_)
        except Exception as e:
            logger.warning(f"Could not load nav graph/mesh for overlay: {e}")
        return graph_o, mesh_o

    overlay_map = config.movement.map_name
    nav_graph, nav_mesh = _load_overlay(overlay_map)

    while not stop_event.is_set():
        try:
            img = queue.get(timeout=0.01)
        except Exception:
            continue

        # One snapshot per frame instead of ~13 Manager-dict IPC round-trips
        # (preview is read-only w.r.t. shared_state).
        state = shared_state.copy()

        # Reload the overlay if the auto map detector switched maps, so the
        # mesh/route drawn matches the map the navigator is now using.
        cur_map = state.get("current_map", overlay_map)
        if cur_map and cur_map != overlay_map:
            overlay_map = cur_map
            nav_graph, nav_mesh = _load_overlay(overlay_map)

        # Draw FPS
        if config.preview.show_fps:
            fps_text = f"FPS: {state.get('fps', 0):.1f}"
            cv2.putText(
                img, fps_text, (310, 50),
                font, 1.0, (0, 255, 0), 2, cv2.LINE_AA,
            )

        # Draw team indicator
        if config.preview.show_team:
            team = state.get("team", "ct").upper()
            color = (245, 185, 115) if team == "CT" else (0, 208, 247)
            cv2.putText(
                img, f"Team: {team}", (310, 90),
                font, 1.0, color, 2, cv2.LINE_AA,
            )

        # Leads with an explicit bot-active indicator; weapon/recoil detail
        # only shown once activated, to avoid implying it's "live" while off.
        if config.preview.show_weapon:
            is_active = bool(state.get("activated", False))

            if not is_active:
                cv2.putText(
                    img, "BOT: OFF (CAPS LOCK to activate)", (310, 130),
                    font, 1.0, (128, 128, 128), 2, cv2.LINE_AA,
                )
            else:
                weapon = state.get("weapon", "none").upper()
                has_pattern = state.get("weapon_has_pattern", False)
                if weapon == "NONE":
                    recoil_status, color = "no weapon detected", (128, 128, 128)
                elif not has_pattern:
                    # Most weapons never had a spray pattern to begin with -
                    # say so plainly instead of implying compensation is on.
                    recoil_status, color = "no recoil pattern for this weapon", (128, 128, 128)
                elif config.aim.recoil.enabled:
                    recoil_status, color = "compensation ACTIVE", (0, 255, 0)
                else:
                    recoil_status, color = "compensation DISABLED in config", (0, 165, 255)

                # Append the live ammo count when GSI is feeding it.
                ammo_str = ""
                if state.get("gsi_alive"):
                    clip = state.get("ammo_clip", -1)
                    reserve = state.get("ammo_reserve", -1)
                    if clip is not None and clip >= 0:
                        ammo_str = f" | Ammo: {clip}/{reserve}"

                cv2.putText(
                    img, f"BOT: ON | Weapon: {weapon}{ammo_str} - {recoil_status}",
                    (310, 130), font, 1.0, color, 2, cv2.LINE_AA,
                )

                # Reload indicator while GSI reports the weapon reloading.
                if state.get("weapon_reloading"):
                    cv2.putText(
                        img, "RELOAD", (310, 170),
                        font, 1.0, (0, 215, 255), 2, cv2.LINE_AA,
                    )

        # Movement status - separate toggle from aim, so it gets its own line.
        if config.preview.show_movement:
            if state.get("movement_activated"):
                nav_state = state.get("nav_state", "idle")
                nav_target = state.get("nav_target")
                tgt = f" -> {nav_target}" if nav_target else ""
                if not config.movement.enabled:
                    move_text, mcolor = "MOVE: ON but config.movement.enabled=False", (0, 165, 255)
                else:
                    move_text, mcolor = f"MOVE: ON [{nav_state}{tgt}]", (0, 255, 0)
            else:
                move_text, mcolor = "MOVE: OFF (\\ to activate)", (128, 128, 128)
            cv2.putText(img, move_text, (310, 210), font, 1.0, mcolor, 2, cv2.LINE_AA)

            # Auto-map line: honest state - launching / not in a match / the
            # map the radar is recognised as (not just the default navdata map).
            if config.movement.auto_map:
                cur = state.get("current_map", "?")
                det = state.get("detected_map")
                if state.get("launching"):
                    maptext, mcol2 = "MAP: not in match -> LAUNCHING dust2 (bots)...", (0, 0, 255)
                elif not state.get("in_match"):
                    maptext, mcol2 = "MAP: NOT IN A MATCH (\\ to auto-launch)", (0, 165, 255)
                elif det:
                    maptext, mcol2 = f"MAP: {det}" + (f" -> nav {cur}" if det != cur else ""), (0, 255, 0)
                else:
                    maptext, mcol2 = f"MAP: in match, recognising... (nav {cur})", (0, 165, 255)
                cv2.putText(img, maptext, (310, 290), font, 0.9, mcol2, 2, cv2.LINE_AA)

        # Shows which side sound is coming from and how loud - verifies
        # capture works and hints at an unseen enemy's direction.
        if config.preview.show_audio:
            b = state.get("audio_bearing")
            lvl = state.get("audio_level", 0.0) or 0.0
            if b is None:
                atext, acol = f"SOUND: -- (level {lvl:.2f})", (128, 128, 128)
            else:
                side = "RIGHT" if b > 0.15 else ("LEFT" if b < -0.15 else "center")
                arrow = ">>" if b > 0.15 else ("<<" if b < -0.15 else "||")
                atext = f"SOUND: {arrow} {side} ({b:+.2f}, level {lvl:.2f})"
                acol = (0, 255, 0) if lvl > 0.1 else (0, 165, 255)
            cv2.putText(img, atext, (310, 250), font, 1.0, acol, 2, cv2.LINE_AA)

        # Calibration overlay: the search box (tune rect_frac) and the
        # detected player blip (tune HSV until the marker sits on the arrow).
        if config.minimap.enabled:
            h, w = img.shape[:2]
            size_px = int(config.minimap.size_frac * h)
            x0 = int(config.minimap.left_frac * w)
            y0 = int(config.minimap.top_frac * h)
            cv2.rectangle(img, (x0, y0), (x0 + size_px, y0 + size_px), (255, 255, 0), 1)

            def _rl_to_px(p):
                return (int(x0 + p[0] * size_px), int(y0 + p[1] * size_px))

            if config.preview.show_movement:
                # Walkable areas as faint dots - aligned to the real radar,
                # unlike the coarse hand graph.
                if nav_mesh is not None:
                    for a in nav_mesh.areas:
                        cv2.circle(img, _rl_to_px(a), 1, (60, 160, 60), -1)

                # Live wall-aware route (magenta, thick) the bot is walking.
                route = state.get("nav_route")
                if route and len(route) >= 2:
                    for i in range(len(route) - 1):
                        cv2.line(img, _rl_to_px(route[i]), _rl_to_px(route[i + 1]),
                                 (255, 0, 255), 2, cv2.LINE_AA)

                # Waypoint-mode only - with a navmesh the hand-guessed callout
                # coords are wrong (e.g. t_spawn drawn at the top when it's
                # actually at the bottom), so they're skipped.
                if nav_graph is not None and nav_mesh is None:
                    tgt_name = state.get("nav_target")
                    for name, npos in nav_graph.nodes.items():
                        ppx = _rl_to_px(npos)
                        is_tgt = (name == tgt_name)
                        ncol = (0, 255, 255) if is_tgt else (0, 140, 255)
                        cv2.circle(img, ppx, 3 if is_tgt else 2, ncol, -1)
                        if is_tgt:
                            cv2.putText(img, name, (ppx[0] + 4, ppx[1] - 4),
                                        font, 0.4, ncol, 1, cv2.LINE_AA)

            pos = state.get("minimap_pos")
            if pos:
                px, py = int(pos[0] * w), int(pos[1] * h)
                cv2.circle(img, (px, py), 5, (0, 0, 255), 2)
                cv2.putText(img, "player", (px + 8, py + 4),
                            font, 0.6, (0, 0, 255), 1, cv2.LINE_AA)
                # Facing ray from the FOV cone - should point where the player
                # actually looks in-game (live check that facing is read right).
                facing = state.get("facing_deg")
                if facing is not None:
                    import math as _m
                    ex = int(px + 22 * _m.cos(_m.radians(facing)))
                    ey = int(py + 22 * _m.sin(_m.radians(facing)))
                    cv2.arrowedLine(img, (px, py), (ex, ey), (0, 255, 0), 2,
                                    cv2.LINE_AA, tipLength=0.35)

        # Convert color if needed
        if config.preview.convert_rgb_to_bgr:
            img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)

        # Resize for display
        display = cv2.resize(img, config.preview.size)

        cv2.imshow(config.preview.title, display)

        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            stop_event.set()

    cv2.destroyAllWindows()
    logger.info("Stopped")


def _set_dpi_aware() -> None:
    """Declare this process per-monitor DPI aware, once, before anything
    touches a window rect/cursor position/GDI capture.

    An un-declared process gets its GetWindowRect/GetCursorPos/BitBlt calls
    silently scaled by Windows' DPI virtualization shim, so on any display
    running above 100% scaling the capture region and absolute mouse
    coordinates would be off by exactly that factor - the same class of bug
    physical-vs-logical-pixel mismatch that took real debugging to track down
    on Linux/Hyprland this session (see platform_profiles.py's scale
    handling). Cheaper to just declare it upfront here than rediscover that
    the hard way on Windows.
    """
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()   # older Windows fallback
        except Exception as e:
            logger.warning(f"Could not set DPI awareness - capture/mouse "
                           f"coordinates may be off on a scaled display: {e}")


def _launch_steam_uri(uri: str) -> None:
    """Launch via the steam binary directly (xdg-open is unreliable across
    distros)."""
    if sys.platform == "win32":
        # No root/SUDO_USER concept on Windows - os.geteuid() doesn't even
        # exist there. Steam isn't normally on PATH either, so fall back to
        # the registry lookup (win32_steam.py) before giving up.
        steam_bin = shutil.which("steam") or shutil.which("steam.exe")
        if not steam_bin:
            try:
                import win32_steam
                steam_bin = win32_steam.find_steam_exe()
            except Exception:
                steam_bin = None
        if not steam_bin:
            logger.warning("Could not find steam.exe - is Steam installed?")
            return
        subprocess.Popen([steam_bin, uri])
        return

    # Linux: drop from root (needed for the keyboard hotkey lib) to
    # SUDO_USER via `sudo -u` since Steam runs as the desktop user.
    steam_bin = shutil.which("steam") or "/usr/bin/steam"
    cmd = [steam_bin, uri]
    if os.geteuid() == 0:
        target_user = os.environ.get("SUDO_USER")
        if not target_user:
            logger.warning("Running as root with no SUDO_USER set - can't "
                           "reach the desktop user's Steam session.")
            return
        cmd = ["sudo", "-u", target_user] + cmd
    subprocess.Popen(cmd)


def _launch_cs2(config: AppConfig, uri: str) -> None:
    """Routes through the firejail sandbox (sandbox/launcher.py) when
    config.sandbox_enabled and we're on the linux_x11 profile; falls straight
    through to the plain launcher otherwise (Hyprland/Windows untouched)."""
    if config.sandbox_enabled:
        from sandbox.launcher import launch_cs2, is_applicable
        if is_applicable(config):
            launch_cs2(config, uri, _launch_steam_uri)
            return
    _launch_steam_uri(uri)


def _sync_gsi_cfg(config: AppConfig) -> None:
    """Copy gsi/gamestate_integration_cs2bot.cfg into CS2's cfg folder when it
    differs from what's deployed there, so edits here always reach the game.
    CS2 only reads GSI cfgs at startup - logs loudly if it's already running."""
    src = os.path.join(os.path.dirname(__file__), "gsi", "gamestate_integration_cs2bot.cfg")
    cfg_dir = os.path.join(
        os.path.expanduser(config.cs2_install_dir), "game", "csgo", "cfg")
    dst = os.path.join(cfg_dir, "gamestate_integration_cs2bot.cfg")
    try:
        with open(src, "r", encoding="utf-8") as f:
            src_text = f.read()
        dst_text = None
        if os.path.exists(dst):
            with open(dst, "r", encoding="utf-8") as f:
                dst_text = f.read()
        if src_text == dst_text:
            return
        os.makedirs(cfg_dir, exist_ok=True)
        with open(dst, "w", encoding="utf-8") as f:
            f.write(src_text)
        logger.warning(
            f"GSI cfg was out of date - redeployed to {dst}. "
            f"If CS2 is already running, RESTART IT (GSI cfgs are only read at startup)."
        )
    except Exception as e:
        logger.warning(f"Could not sync GSI cfg to {dst}: {e}")


def _ensure_cs2_running(config: AppConfig) -> None:
    """If the CS2 window isn't found, launch it via Steam and wait for it (up
    to cs2_launch_timeout_s) instead of silently capturing a blank fallback
    region. Timing knobs live in config.py (AppConfig)."""
    timeout_s = config.cs2_launch_timeout_s
    poll_s = config.cs2_launch_poll_s
    try:
        get_window_rect_safe(config.window_title, config.border_offsets)
        return
    except Exception:
        pass
    logger.info("CS2 not running - launching via Steam...")
    try:
        _launch_cs2(config, "steam://rungameid/730")
    except Exception as e:
        logger.warning(f"Could not launch Steam: {e}")
        return
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            get_window_rect_safe(config.window_title, config.border_offsets)
            logger.info(
                f"CS2 window found - waiting {config.cs2_launch_settle_s:.0f}s "
                f"for it to actually finish loading before doing anything."
            )
            time.sleep(config.cs2_launch_settle_s)
            return
        except Exception:
            time.sleep(poll_s)
    logger.warning(f"CS2 still not found after {timeout_s:.0f}s - continuing anyway.")


def main() -> int:
    """
    Main entry point. All settings live in config.py (create_default_config())
    - edit AimConfig/FOVConfig/DetectorConfig/AppConfig there, not here.
    """
    config = create_default_config()
    # Must happen before any Process.start() - forkserver children re-import
    # this module fresh and only pick up the level via this env var.
    os.environ["CS2BOT_DEBUG"] = "1" if config.debug_logging else "0"
    logging.getLogger().setLevel(logging.DEBUG if config.debug_logging else logging.INFO)
    if sys.platform.startswith("linux"):
        _sync_gsi_cfg(config)
        _ensure_cs2_running(config)
    elif sys.platform == "win32":
        _set_dpi_aware()
        # Both reused as-is: _sync_gsi_cfg is just path joins (cs2_install_dir
        # is resolved per-OS in config.py::_apply_platform_profile), and
        # _ensure_cs2_running only calls the already-cross-platform
        # get_window_rect_safe/_launch_steam_uri - nothing Linux-specific in
        # either despite the names.
        _sync_gsi_cfg(config)
        _ensure_cs2_running(config)

    # get_window_rect_safe auto-picks the backend for this OS (xdotool/win32gui)
    # and falls back to a sane default instead of raising.
    try:
        rect = get_window_rect_safe(
            config.window_title,
            config.border_offsets,
            fallback_region=(0, 0, 1920, 1080),
        )
        config.game_window_region = adjust_region_to_multiple(
            CaptureRegion(left=rect[0], top=rect[1], width=rect[2], height=rect[3]),
            32,
        )
    except Exception as e:
        logger.warning(f"Could not get window rect: {e}")
        logger.info("Using default 1920x1080 game window region")
        config.game_window_region = CaptureRegion()

    config.capture_region = adjust_region_to_multiple(
        derive_capture_roi(config.game_window_region, config.capture_roi_size),
        32,
    )
    logger.info(f"Game window region: {config.game_window_region}")
    logger.info(f"Capture region: {config.capture_region}")

    logger.info("=" * 50)
    logger.info("CS2 Bot Starting")
    logger.info("=" * 50)
    logger.info(f"Grabber: {config.grabber_type}")
    logger.info(f"Weights: {config.detector.weights_path}")
    logger.info(f"FOV: {config.fov.horizontal}° x {config.fov.vertical}°, x360: {config.fov.x360}")
    logger.info(f"Team: {config.aim.current_team.value.upper()}")
    logger.info("=" * 50)

    bot = CS2Bot(config)
    return bot.run()


if __name__ == "__main__":
    sys.exit(main())
