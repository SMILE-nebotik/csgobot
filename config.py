import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List

# Optional overrides from gui.py; missing/broken file = no overrides.
GUI_CONFIG_PATH = Path(__file__).resolve().parent / "gui_config.json"

# AppConfig.cs2_install_dir's default - named so _apply_platform_profile can
# tell "untouched default" apart from a path the user actually set, without
# duplicating the literal string in two places.
_DEFAULT_LINUX_CS2_DIR = "~/.local/share/Steam/steamapps/common/Counter-Strike Global Offensive"


class Team(Enum):
    CT = "ct"
    T = "t"
    ALL = "all"  # Target everyone (FFA mode)


class DetectorType(Enum):
    YOLOV8 = "yolov8"


@dataclass
class CaptureRegion:
    """Screen capture region configuration."""
    left: int = 0
    top: int = 0
    width: int = 1920
    height: int = 1080

    def to_dict(self) -> Dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
        }

    def as_tuple(self) -> Tuple[int, int, int, int]:
        return (self.left, self.top, self.width, self.height)

    @property
    def center(self) -> Tuple[float, float]:
        return (self.width / 2, self.height / 2)


@dataclass
class OBSConfig:
    """OBS Virtual Camera grabber configuration."""
    device_index: int = -1
    device_name: str = "OBS Virtual Camera"


@dataclass
class FOVConfig:
    """Field of View and mouse sensitivity configuration."""
    horizontal: float = 106.26
    vertical: float = 73.74

    # Mouse units for a full 360deg turn - the only sensitivity value that
    # matters. Calibrated for in-game sensitivity 0.4; recalibrate
    # (tools/calibrate_x360.py --live) if you run a different sensitivity.
    x360: int = 16370

    # Empirical angle->mouse-units correction (tools/calibrate_sensitivity_curve.py).
    # None = unset - a fit made at one x360 doesn't carry over to another.
    correction_poly: Optional[List[float]] = None

    def __post_init__(self):
        if not (0.1 < self.horizontal < 179.9):
            raise ValueError(f"horizontal FOV must be between 0.1 and 179.9, got {self.horizontal}")
        if not (0.1 < self.vertical < 179.9):
            raise ValueError(f"vertical FOV must be between 0.1 and 179.9, got {self.vertical}")
        if self.x360 <= 0:
            raise ValueError(f"x360 must be positive, got {self.x360}")

    @property
    def pixels_per_degree(self) -> float:
        return self.x360 / 360.0


@dataclass
class DetectorConfig:
    """Object detection configuration."""
    type: DetectorType = DetectorType.YOLOV8

    # "auto" = pick the best model in vision/yolov8/ at startup (see
    # vision/models.py) - drop a new one in the folder and it gets used, no
    # config edit. Can also be an explicit path, which the GUI writes when a
    # model is chosen by hand; a stale path falls back to auto.
    weights_path: str = "auto"
    confidence_threshold: float = 0.7
    iou_threshold: float = 0.2

    # Class names in order of class index
    class_names: List[str] = field(default_factory=lambda: ["c", "ch", "t", "th"])

    # Colors for visualization (BGR format)
    class_colors: List[Tuple[int, int, int]] = field(default_factory=lambda: [
        (245, 185, 115),  # c  - CT body (light blue)
        (255, 50, 0),     # ch - CT head (red-ish)
        (0, 208, 247),    # t  - T body (yellow-ish)
        (0, 82, 247),     # th - T head (orange)
    ])


@dataclass
class RecoilConfig:
    """Recoil compensation configuration."""
    # Only actually compensates once a weapon is picked via cycle_weapon
    # (ctrl+g) - safe to default on.
    enabled: bool = True
    multiplier: float = 1.0  # Compensation strength (adjust for sensitivity)
    patterns_dir: str = "./patterns"


@dataclass
class AutoReloadConfig:
    """Automatic reload configuration (needs GSI for the real ammo count).

    Presses `key` once the clip drops below `reload_fraction` of the full
    magazine AND no enemy is on screen, so it never reloads mid-fight.
    `cooldown_s` prevents re-pressing while a reload is already playing.
    """
    enabled: bool = True
    reload_fraction: float = 0.5   # reload when clip < this * full magazine
    key: str = "r"
    cooldown_s: float = 2.5
    # Enemy must be out of sight this long (not just this exact frame)
    # before a reload is allowed - avoids reloading mid-peek.
    no_enemy_grace_s: float = 2.0


@dataclass
class AutoBuyConfig:
    """Auto-buy when GSI reports no gun yet - round start in competitive/
    casual, or a fresh Deathmatch respawn. Presses `buy_keys` in sequence
    (B = buy menu, 4 = rifle category, 2 = second item), then equips it.
    """
    enabled: bool = True
    buy_keys: List[str] = field(default_factory=lambda: ["b", "4", "2"])
    key_delay_ms: float = 150.0   # gap between each keypress
    cooldown_s: float = 3.0       # retry this often while still no gun
    # Gap between the buy menu closing and the weapon-select "1" tap -
    # non-blocking (scheduled via pending_weapon_select_at in main.py).
    equip_delay_s: float = 1.5
    # has_gun must stay False this long before acting - GSI briefly reports
    # no weapon for one frame right after respawn.
    no_gun_grace_s: float = 1.5
    # Movement stands still this long after respawn (or until has_gun
    # confirms the purchase) so the bot doesn't run off mid-buy.
    movement_hold_s: float = 2.0


@dataclass
class DMBonusGrabConfig:
    """Deathmatch's periodic bonus weapon is claimed by pressing `key`
    (drop) while it's active. No GSI signal for "is it active right now" -
    just presses periodically. Gated on gsi_mode=="deathmatch" in main.py,
    since pressing this on any other mode drops your real weapon.
    """
    enabled: bool = True
    key: str = "g"
    interval_s: float = 8.0  # bonus windows run ~30s - lands 3-4 attempts


@dataclass
class DamageScanConfig:
    """React to being shot from an unseen angle: on a GSI health drop with
    no enemy on screen, sweep the view to look for the attacker. Aborts
    instantly if a target is confirmed mid-sweep.
    """
    enabled: bool = True
    # Randomized (not a fixed 180) so it doesn't always land on the same
    # angle; degrees computed via x360 so it lands accurately at any sens.
    turn_degrees_min: float = 150.0
    turn_degrees_max: float = 200.0
    turn_frames: int = 5        # frames to complete the turn
    # Hold still after turning so the detector can catch the revealed
    # attacker before navigation resumes.
    settle_frames: int = 6
    direction: int = 1          # +1 turn right, -1 left
    cooldown_s: float = 1.0     # min gap between sweeps
    # Ignore drops smaller than this (fall/chip damage) - not worth a scan.
    min_damage: int = 12
    # Consecutive "engaging" frames required before a target is allowed to
    # cut the sweep short - filters a one-frame false detection (blood
    # decal, flashbang smoke) from aborting mid-turn.
    abort_confirm_frames: int = 2


@dataclass
class AimConfig:
    """Aiming behavior configuration."""
    # Team settings
    current_team: Team = Team.ALL

    # Target priority
    prioritize_heads: bool = True

    # Sticky-lock (aiming/target_selector.py): keep engaging the SAME enemy
    # instead of hopping to whoever's nearest. relock_radius (px) = how far
    # a detection can drift and still count as the same enemy;
    # lock_grace_frames = unmatched frames tolerated before the lock drops.
    relock_radius: float = 180.0
    lock_grace_frames: int = 6

    # Beyond this angular size (deg, not px - stays valid at any range),
    # always go for body over head.
    head_min_angular_size: float = 2.0
    # Hysteresis on the check above so head/body doesn't flip-flop near
    # the threshold. See TargetSelector.resolve_head_size.
    head_size_hysteresis_deg: float = 0.4

    # Max crosshair distance (px) to actively engage a target - farther
    # ones are still detected (shown in preview) but not engaged.
    max_assist_distance: int = 1000

    # Confidence thresholds for auto-shoot
    head_confidence: float = 0.8
    body_confidence: float = 0.7

    # 1.0 = reach the target in one frame (snappy, overshoots easily);
    # higher = geometric approach over several frames, still fast.
    smoothing_factor: float = 1.2

    # Smoothing while actively firing - lower than smoothing_factor would
    # try to close a big jump in one frame and overshoot the shoot-release
    # gate almost every burst.
    shooting_smoothing_factor: Optional[float] = 2.0

    # One Euro Filter on target position (aiming/one_euro_filter.py) -
    # removes detection jitter without lagging on fast target motion.
    # filter_min_cutoff: smoothness while near-stationary (lower=smoother,
    # laggier). filter_beta: how fast it tracks motion (higher=less lag,
    # more residual jitter).
    filter_min_cutoff: float = 1.0
    filter_beta: float = 0.5
    filter_dcutoff: float = 1.0

    # Lead compensation for capture+inference latency:
    # aim_point += filtered_velocity * prediction_lead_ms / 1000.
    # 0 = disabled. Amplifies detection jitter and can overshoot on a
    # velocity spike - only raise if aim clearly trails moving targets.
    prediction_lead_ms: float = 0.0

    # Same idea while actively firing - disabled because the position
    # filter's velocity is dominated by the camera's OWN recoil kick,
    # which recoil compensation already corrects for; combining both
    # double-corrects the same kick. None = use prediction_lead_ms (0).
    shooting_prediction_lead_ms: Optional[float] = None

    max_prediction_px: float = 25.0

    dead_zone: float = 0.0
    one_shot: bool = False

    # Ms into a continuous trigger-hold before aim switches from head to
    # body - spread widens the longer you hold fire, so a head shot is
    # only realistic for roughly the first bullet(s) of a burst.
    tap_burst_ms: float = 150.0

    # Force a release after this many ms of continuous fire (trigger
    # discipline), then pause burst_pause_ms before firing resumes.
    # None = hold until out of range/target lost.
    burst_fire_ms: Optional[float] = 250.0
    burst_pause_ms: float = 120.0

    # Semi-auto pistols fire once per press - main.py's PISTOL_TAP_WEAPONS
    # branch presses+releases every this many ms instead of holding.
    pistol_tap_interval_ms: float = 120.0

    # R8 revolver - opposite of the other pistols: needs the button HELD
    # for a real ~0.2s hammer charge before releasing, or the shot doesn't
    # land. r8_cycle_gap_ms is a short gap before the next charge can start.
    r8_charge_ms: float = 250.0
    r8_cycle_gap_ms: float = 100.0

    # Auto-shoot settings
    auto_shoot: bool = True

    # Auto-shoot hysteresis: start firing within shoot_start_distance, keep
    # firing until aim drifts past shoot_release_distance - the gap stops
    # start/stop flicker from aim wobbling right on a single threshold.
    shoot_start_distance: float = 15.0
    shoot_release_distance: float = 35.0

    # Recoil compensation
    recoil: RecoilConfig = field(default_factory=RecoilConfig)

    # Auto-reload (uses GSI ammo)
    auto_reload: AutoReloadConfig = field(default_factory=AutoReloadConfig)
    auto_buy: AutoBuyConfig = field(default_factory=AutoBuyConfig)
    dm_bonus_grab: DMBonusGrabConfig = field(default_factory=DMBonusGrabConfig)

    # Damage-scan: turn to look when shot by an unseen enemy (uses GSI health)
    damage_scan: DamageScanConfig = field(default_factory=DamageScanConfig)

    # Frames of grace after a target blinks out that aim keeps camera
    # control, so a 1-2 frame detection dropout doesn't hand it to nav.
    engage_grace_frames: int = 12

    @property
    def enemy_classes(self) -> Tuple[str, ...]:
        """Return enemy class names based on current team."""
        if self.current_team == Team.ALL:
            return ("c", "ch", "t", "th")  # Target everyone
        elif self.current_team == Team.CT:
            return ("t", "th")
        return ("c", "ch")

    @property
    def enemy_team(self) -> Team:
        if self.current_team == Team.ALL:
            return Team.ALL
        return Team.T if self.current_team == Team.CT else Team.CT


@dataclass
class PreviewConfig:
    """CV2 preview window configuration."""
    enabled: bool = True
    title: str = "CS2 AI Vision"
    size: Tuple[int, int] = (1280, 720)
    show_fps: bool = True
    show_team: bool = True
    show_weapon: bool = True
    show_movement: bool = True
    show_audio: bool = True
    paint_boxes: bool = True
    convert_rgb_to_bgr: bool = True


@dataclass
class AudioConfig:
    """Audio-orientation foundation (audio/capture.py, own process). Captures
    the sink monitor and publishes a coarse left/right bearing. Opt-in;
    not yet wired into aim/movement.

    If audio_level stays 0 in-game, set monitor_source explicitly from
    `pactl list sources short` (Bluetooth sink monitors often go silent)."""
    enabled: bool = False
    monitor_source: Optional[str] = None  # None = default sink's .monitor
    rate: int = 22050
    window_ms: float = 100.0
    level_ref: float = 6000.0   # RMS that maps to level 1.0
    gate: float = 0.02          # below this level, bearing is reported as None


@dataclass
class HotkeyConfig:
    """Hotkey configuration."""
    activation: int = 58  # CAPS LOCK - toggles aim/shoot
    movement_activation: str = "\\"  # backslash - toggles map movement (separate from aim)
    record_waypoint: str = "]"  # log current radar position (graph calibration)
    learn_map: str = "ctrl+p"   # save the current radar as this map's signature
    record_click: str = "ctrl+k"   # record the next launch-flow click point
    reset_clicks: str = "ctrl+shift+k"  # clear recorded launch clicks, start over
    change_team: str = "ctrl+t"
    cycle_weapon: str = "ctrl+g"
    exit: str = "ctrl+q"


@dataclass
class MovementConfig:
    """Map navigation / movement (movement/ package, orchestrated in
    detection_process). Opt-in: off by default so the aimbot is untouched
    until enabled.

    REQUIRES an in-game radar that is whole-map and NOT rotating:
    cl_radar_rotate 0  and  cl_radar_always_centered 0.

    Behaviour is a swappable 'mission' (movement/missions.py): "patrol"
    (roam a loop), "rush_a"/"rush_b" (go hold a bombsite), or "hunt".
    """
    enabled: bool = True
    map_name: str = "dust2"            # loads movement/maps/<map_name>.json
    maps_dir: str = "./movement/maps"
    mission: str = "patrol"           # patrol | rush_a | rush_b | hunt

    # --- steering (all empirical - tune in-game via preview + logs) ---
    turn_gain: float = 0.35  # fraction of heading error corrected per frame
    # Flip to -1 if the bot steers AWAY from the waypoint (depends on radar
    # orientation, can't be known without testing in-game).
    turn_sign: int = 1
    max_turn_per_frame: int = 400  # caps turn speed so it can't spin

    # --- heading estimation (from radar motion, not the arrow icon) ---
    heading_baseline_s: float = 0.15   # window over which to measure velocity
    heading_smooth: float = 0.6        # EMA factor on the velocity vector
    heading_min_speed: float = 0.02    # below this, heading is unreliable -> kickstart (hold W)

    # --- waypoints / route ---
    # Radar-distance = "arrived" at a route point - must sit below the
    # navmesh's own point spacing, or _advance_if_reached skips several
    # real path points at once and cuts corners into walls.
    waypoint_reach_frac: float = 0.008
    # Pure-pursuit look-ahead: how far ALONG the route the steering aim point
    # sits ahead of the bot (_carrot). Too small and atan2 noise makes the
    # view tremble; too large and the bot cuts corners into walls. Tuned by
    # sweep over 7 maps with walls + radar noise.
    steer_min_dist_frac: float = 0.016
    walk: bool = False                  # hold shift (walk) instead of run
    # True = pick a random reachable navmesh area each goal (route varies);
    # False = deterministic ping-pong over sampled patrol points.
    patrol_random: bool = True
    # If the heading error exceeds this, turn IN PLACE first instead of
    # curving toward it - prevents orbiting or curving into a wall. Kept high:
    # stopping dead for anything milder just throws away speed, since the bot
    # steers onto the route perfectly well while walking.
    turn_in_place_deg: float = 125.0
    # Light EMA on top of the minimap reader's own facing smoothing
    # (MinimapConfig.facing_smooth) - deliberately light so the two don't
    # stack into visible lag.
    facing_smooth: float = 0.6
    facing_flip_reject_deg: float = 110.0  # ignore one-frame ~flips bigger than this
    steer_deadzone_deg: float = 7.0  # |error| below this -> no yaw (kills jitter)
    turn_hysteresis_deg: float = 18.0  # exit turn-in-place this far below the enter threshold
    # EMA on mouse yaw -> smooth (non-jerky) turns. Tried twice to make this
    # smoother without touching the tight-corner maps: a lower fixed value
    # (0.45 -> 0.35/0.40/0.42/0.43) and an adaptive blend that went easy on
    # small corrections and snappy on big ones (scaled by |yaw| vs.
    # max_turn_per_frame, two saturation points tried). Every variant helped
    # some maps (cache/mirage/dust2/cs_office) but made ancient/vertigo/train
    # measurably worse (wall-hits +20-170%) - a higher gain doesn't just turn
    # faster there, it also amplifies noise/overshoot in the steer signal
    # near corners (the route "carrot" jumping between points). Reverted to
    # the flat, validated value rather than ship a plausible-looking config
    # that demonstrably scrapes walls on the maps that most need to avoid it.
    yaw_smooth: float = 0.45
    # Big one-frame radar-position jump = death/respawn/teleport -> throw
    # away the stale route and rebuild from the new spot.
    reset_jump_frac: float = 0.15
    # "navmesh" = CS2's real nav mesh (wall-aware routing); "waypoints" =
    # the coarse hand graph with straight edges.
    source: str = "navmesh"
    navdata_dir: str = "./movement/navdata"

    # --- stuck recovery ---
    # Stall detection is in SECONDS, not frames - the same frame count means a
    # different real duration at 40fps vs 144fps, and the blip only moves in
    # whole radar pixels, so a frame-based threshold low enough to react
    # promptly also fired while the bot was walking perfectly well.
    # stuck_move_frac must stay comfortably ABOVE one radar pixel (~0.0035 at
    # the default minimap size) or ordinary quantisation reads as "frozen".
    stuck_move_frac: float = 0.008      # ~2 radar px; below this = "not moving"
    stuck_secs: float = 0.60            # that still, this long -> jump+strafe
    # Multiplies stuck_secs ONLY when pos came from the pixel-tracked minimap
    # blip instead of GSI's exact world position (Navigator.update's
    # pos_is_exact=False). That path's precision is capped by how many pixels
    # the minimap spans in the capture, which shrinks with the capture window.
    # Measured on a live de_dust2 session at a reduced window: genuine,
    # uninterrupted forward walking covered only ~0.0071 radar-frac/s, under
    # stuck_move_frac/stuck_secs's implied 0.0133/s - flagged "stuck" and
    # rerouted while actually moving fine. Widening stuck_secs globally was
    # tried and measured WORSE on every map in tools/sim_navigator.py (a
    # longer fuse also means genuine wall-stuck sits unrecovered longer) - the
    # simulator feeds exact positions, so it never hits this path and its
    # numbers are unaffected by this multiplier.
    stuck_secs_image_mult: float = 2.0
    recover_secs: float = 0.30          # how long a recovery attempt lasts
    # Recovery attempts (since the last real route advance) that skip the jump
    # and only strafe. 0 = jump immediately, which measured best: delaying it
    # cost vertigo a third of its travel (201 -> 174 -> 105 u/s at 0/1/2).
    # Raise it if the bot still looks like it hops around more than it should.
    recover_jump_after_episodes: int = 0
    recover_jump: bool = True           # add jump (space) - frees the bot more reliably than strafing alone
    # Consecutive stuck-recoveries without a real route advance before
    # rerouting to a fresh goal instead of retrying the same blocked path.
    stuck_reroute_after: int = 1
    # Time without the route's remaining distance shrinking, spanning BOTH
    # "turn" and "navigate" (unlike stuck_secs, which only counts time spent
    # walking and is reset by every turn-in-place). Catches a turn<->walk
    # ping-pong that stall detection alone can't see.
    chronic_stuck_secs: float = 2.0
    # Remaining-distance drop that counts as real progress. Below this, radar
    # noise alone would keep resetting the chronic-stuck counter.
    progress_epsilon_frac: float = 0.002
    # Goals to try before giving up for a frame when pathfinding returns no
    # route (unreachable island, or an edge blocked after getting stuck).
    goal_pick_attempts: int = 8

    # --- combat handoff ---
    counter_strafe: bool = True         # tap opposite key to stop dead before shooting
    counter_strafe_ms: float = 60.0

    # Route big NON-COMBAT camera turns (nav steering + damage-scan sweep)
    # through a curved WindMouse path. Aim tracking stays precise/unhumanized.
    humanize_mouse: bool = True
    # Below this many mouse units, send the turn as one raw instant delta
    # instead of curving it (not worth curving a tiny nudge).
    human_mouse_min_dist: float = 60.0
    human_mouse_max_substeps: int = 14

    # Splits each navigation tick's already-decided yaw into several equal,
    # straight-line mouse writes instead of one lump delta - purely about
    # HOW that same total gets delivered, not what gets decided. The bot's
    # decision loop (~10-25ms/tick depending on capture size) is usually
    # slower than CS2's own render rate, so one instant delta per tick holds
    # the view still for several rendered frames then jumps - substepping
    # spreads it so each rendered frame gets a proportional slice instead.
    # Deliberately NOT curved/randomized like HumanMouse/WindMouse above -
    # that's for one-shot gestures (damage-scan) and stacking it onto a
    # per-frame convergence signal caused visible wobble in testing. This
    # only splits a number into equal pieces; the total per tick, and so the
    # navigator's own turn timing, is unchanged.
    nav_mouse_substeps: int = 3       # 1 = disabled (old single-write behaviour)
    nav_mouse_substep_delay_s: float = 0.0015
    # Occasional brief strafe drift while walking straight, so the path
    # isn't a perfect line - keyboard only, never touches the mouse.
    human_walk_wobble: bool = True
    wobble_chance_per_sec: float = 0.12    # avg one wobble episode every ~8s
    wobble_duration_frames: Tuple[int, int] = (3, 7)  # ~0.06-0.14s @ 50fps

    # --- auto map detect + auto-launch (movement/map_detector.py) ---
    # Recognise the current map from the radar; must stay matched for
    # auto_map_stable_frames before actually switching (debounce).
    auto_map: bool = True
    # "navmesh" compares the radar to each map's walkable-area silhouette
    # (zero setup); "learned" matches thumbnails from the learn-map hotkey.
    auto_map_source: str = "navmesh"
    auto_map_min_score: float = 0.35     # match confidence below this = unknown
    auto_map_stable_frames: int = 20
    map_sig_dir: str = "./movement/navdata/radar_sigs"
    # If the map stays UNKNOWN this long while movement is on, auto-start
    # a bots match. relaunch_cooldown_s stops it firing repeatedly.
    auto_launch: bool = True
    unknown_secs: float = 2.5
    # Keep "in a match" sticky this long after the last positive signal,
    # so a one-frame dropout doesn't stop the bot walking.
    cone_sticky_s: float = 1.0
    relaunch_cooldown_s: float = 40.0

    # "click" drives the menu with real mouse clicks; "console" opens the
    # dev console and runs practice_commands (needs cfg/cs2bot_practice.cfg).
    launch_method: str = "click"
    # Ordered (x_frac, y_frac) screen click positions: Play -> Practice ->
    # mode -> map -> GO. Fallback only - movement/maps/launch_clicks.txt
    # (recorded via ctrl+k) always wins once it exists.
    launch_clicks: List[Tuple[float, float]] = field(default_factory=lambda: [
        (0.6266, 0.5643),
        (0.5234, 0.0230),
        (0.4370, 0.0855),
        (0.4922, 0.1204),
        (0.2583, 0.4292),
        (0.8380, 0.9632),
    ])
    launch_click_delay_s: float = 0.8
    # console fallback (launch_method="console")
    console_key: str = "grave"           # CS2 dev-console toggle (the ` key)
    practice_commands: List[str] = field(
        default_factory=lambda: ["exec cs2bot_practice"])


@dataclass
class MinimapConfig:
    """Radar/minimap player-position reader (aiming/minimap.py). Locates the
    player blip on the radar. Defaults measured off a real 1920x1080 CS2
    screenshot (Dust2, default HUD radar scale/position) via pixel analysis
    - retune via the preview overlay if your HUD/resolution differs.
    """
    enabled: bool = True
    # Top-left corner of the radar, as fractions of the frame.
    left_frac: float = 5 / 1920
    top_frac: float = 5 / 1080
    # Radar is square on screen - a single size_frac (of frame HEIGHT) sets
    # both dimensions. Measured: 289x289px in a 1920x1080 capture.
    size_frac: float = 289 / 1080
    # HSV bounds for the player's arrow - deliberately HUE-INDEPENDENT
    # (HUD colour is user-customizable in CS2). The marker is far more
    # saturated/bright than the muted radar terrain, so S/V alone isolate
    # it cleanly without a hue lock.
    player_hsv_low: Tuple[int, int, int] = (0, 200, 150)
    player_hsv_high: Tuple[int, int, int] = (179, 255, 255)
    min_area: float = 4.0
    # Facing detection from the white FOV cone next to the player dot
    # (MinimapReader.read_facing).
    cone_window_px: int = 20
    cone_s_max: int = 70
    cone_v_min: int = 180
    cone_min_px: int = 3
    # Temporal stability - fixes a jittering facing arrow and occasional
    # jumps onto an enemy red dot when the cone isn't readable for a frame.
    # facing_smooth: EMA on the cone-facing angle (primary smoothing - the
    # navigator's own EMA is light on top). facing_flip_reject_deg: ignore
    # one-frame jumps bigger than this. track_max_jump_frac: blip move
    # above which we treat it as a teleport/respawn.
    facing_smooth: float = 0.4
    facing_flip_reject_deg: float = 100.0
    track_max_jump_frac: float = 0.15


@dataclass
class GSIConfig:
    """Valve Game State Integration listener (gsi/server.py). CS2 POSTs the
    live game state (active weapon + exact ammo) to a local HTTP server, so
    recoil pattern and auto-reload get exact data with no computer vision.
    Requires installing gsi/gamestate_integration_cs2bot.cfg into CS2's cfg
    folder; port must match the cfg's "uri".
    """
    enabled: bool = True
    host: str = "127.0.0.1"
    port: int = 3200
    token: str = ""  # optional shared secret; must match the cfg's auth.token


@dataclass
class AppConfig:
    """Main application configuration."""
    window_title: str = "Counter-Strike 2"
    # Used to auto-sync gsi/gamestate_integration_cs2bot.cfg into CS2's own
    # cfg folder on startup (main.py::_sync_gsi_cfg), so an edit here always
    # actually reaches the game.
    cs2_install_dir: str = _DEFAULT_LINUX_CS2_DIR

    # GUI checkbox "Показувати всі логи (debug)". False = INFO+ only
    # (activation, shots, buys, map switches). True = DEBUG too (per-frame
    # nav state, target-selection reasoning, map-detect candidacy).
    # Propagated to forkserver-spawned subprocesses via CS2BOT_DEBUG env var
    # since they don't inherit live config.
    debug_logging: bool = False

    # Auto-launch CS2 via Steam if the window isn't found at startup
    # (main.py::_ensure_cs2_running, Linux only).
    cs2_launch_timeout_s: float = 90.0
    cs2_launch_poll_s: float = 5.0
    # Extra settle time after a FRESH launch (window can appear before CS2
    # finishes rendering its UI) - not needed if CS2 was already running.
    cs2_launch_settle_s: float = 10.0

    # Run CS2 (via a firejailed Steam client) in an OS-level sandbox instead
    # of directly on the host - contains bugs in the game or the bot, not an
    # anti-cheat workaround. Only wired up for the linux_x11 platform profile
    # (sandbox/launcher.py::is_applicable) - Hyprland/Windows are untouched.
    # Off by default: opt in once you've verified it live (see TASKS.md).
    sandbox_enabled: bool = False
    sandbox_tool: str = "firejail"

    # If True, aim + movement are ON from bot start - no need to press
    # CAPS LOCK / '\' first. Hotkeys still work on top.
    auto_activate_all: bool = False

    # Which session we're running under - decides capture/mouse/keyboard
    # backends together (platform_profiles.py). "auto" sniffs the environment;
    # the GUI writes an explicit "linux_x11" / "linux_hyprland" here.
    platform_mode: str = "auto"

    # Grabber settings. Normally left alone: applying the platform profile
    # overwrites grabber_type with the first backend that actually loads.
    # Options: "mss" (X11), "xwayland_window"/"wayland_grim" (Wayland),
    # "obs_vc", "dxcam"/"dxcam_capture"/"win32" (Windows only).
    grabber_type: str = "mss"
    grabber_options: Dict[str, Any] = field(default_factory=dict)
    # Filled in by _apply_platform_profile; main.py picks backends from these
    # instead of hardcoding a preference order.
    mouse_backends: List[str] = field(default_factory=list)
    keyboard_backends: List[str] = field(default_factory=list)

    # Sub-configurations
    capture_region: CaptureRegion = field(default_factory=CaptureRegion)

    # Border to strip off the raw window rect: (left, top, right, bottom).
    # (0,0,0,0) is correct for CS2 fullscreen/borderless on Linux. If the
    # crosshair isn't centered in the preview, adjust these.
    border_offsets: Tuple[int, int, int, int] = (0, 0, 0, 0)

    # Full CS2 window rect, used only for FOV focal-length/center math.
    # `capture_region` is what's actually grabbed - may be a smaller ROI
    # centered inside this window (see derive_capture_roi()).
    game_window_region: CaptureRegion = field(default_factory=CaptureRegion)

    # Crop centered inside game_window_region. None = capture the full
    # window. Set a fixed (w, h) to trade field of view for more FPS.
    capture_roi_size: Optional[Tuple[int, int]] = None

    obs: Optional[OBSConfig] = field(default_factory=OBSConfig)
    fov: FOVConfig = field(default_factory=FOVConfig)
    detector: DetectorConfig = field(default_factory=DetectorConfig)
    aim: AimConfig = field(default_factory=AimConfig)
    preview: PreviewConfig = field(default_factory=PreviewConfig)
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    gsi: GSIConfig = field(default_factory=GSIConfig)
    minimap: MinimapConfig = field(default_factory=MinimapConfig)
    movement: MovementConfig = field(default_factory=MovementConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)

    # Performance
    exit_on_error: bool = True


def round_to_multiple(number: int, multiple: int) -> int:
    """Round a number to the nearest multiple."""
    return multiple * round(number / multiple)


def adjust_region_to_multiple(region: CaptureRegion, multiple: int = 32) -> CaptureRegion:
    """Adjust capture region dimensions to be multiples of a value (for YOLO)."""
    return CaptureRegion(
        left=region.left,
        top=region.top,
        width=round_to_multiple(region.width, multiple),
        height=round_to_multiple(region.height, multiple),
    )


def derive_capture_roi(
    window_region: CaptureRegion,
    roi_size: Optional[Tuple[int, int]],
) -> CaptureRegion:
    """
    Derive the region to actually capture: a crop of `roi_size` centered
    inside `window_region` (in absolute screen coordinates), or the full
    window region unchanged if `roi_size` is None.

    Centered on the same point as the window itself (where CS2's crosshair
    sits by default), so FOVMouseMovement's math built from `window_region`
    stays valid.
    """
    if roi_size is None:
        return window_region

    roi_w, roi_h = roi_size
    offset_x = (window_region.width - roi_w) / 2
    offset_y = (window_region.height - roi_h) / 2

    return CaptureRegion(
        left=int(window_region.left + offset_x),
        top=int(window_region.top + offset_y),
        width=roi_w,
        height=roi_h,
    )


def create_default_config() -> AppConfig:
    """Create a default configuration for CS2."""
    config = AppConfig()

    # Only OBS Virtual Camera needs these - harmless to build regardless.
    if config.grabber_type == "obs_vc":
        config.grabber_options = {
            "device_index": config.obs.device_index,
            "device_name": config.obs.device_name,
        }

    _apply_gui_overrides(config)
    _apply_platform_profile(config)   # after GUI overrides: they set platform_mode
    _resolve_weights(config)
    return config


MODELS_DIR = Path(__file__).resolve().parent / "vision" / "yolov8"


def _resolve_weights(config: AppConfig) -> None:
    """Turn "auto" (and any dead path) into a real model file.

    "auto" means "use the best model present", so dropping a new one into
    vision/yolov8/ is enough to start using it - nothing to register. A path
    that no longer exists falls back the same way instead of failing at
    startup, which is what used to happen when models were moved.
    """
    want = config.detector.weights_path
    if want != "auto" and (MODELS_DIR.parent.parent / want.lstrip("./")).exists():
        return
    try:
        from vision.models import pick_best
        best = pick_best(MODELS_DIR, config.detector.class_names,
                         root=Path(__file__).resolve().parent)
    except Exception:
        best = None
    if best:
        config.detector.weights_path = best
    elif want == "auto":
        raise RuntimeError(
            f"No usable detector model in {MODELS_DIR} - a model must have "
            f"classes {config.detector.class_names}.")


def _apply_gui_overrides(config: AppConfig) -> None:
    """gui.py's saved selection, if any - missing/broken file = no-op."""
    try:
        data = json.loads(GUI_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return
    if "weights_path" in data:
        config.detector.weights_path = data["weights_path"]
    if "mission" in data:
        config.movement.mission = data["mission"]
    if "map_name" in data:
        config.movement.map_name = data["map_name"]
    if "preview_enabled" in data:
        config.preview.enabled = bool(data["preview_enabled"])
    if "auto_activate_all" in data:
        config.auto_activate_all = bool(data["auto_activate_all"])
    if "sandbox_enabled" in data:
        config.sandbox_enabled = bool(data["sandbox_enabled"])
    if "auto_buy_enabled" in data:
        config.aim.auto_buy.enabled = bool(data["auto_buy_enabled"])
    if "debug_logging" in data:
        config.debug_logging = bool(data["debug_logging"])
    if "platform_mode" in data:
        config.platform_mode = data["platform_mode"]
    from presets import apply_preset
    apply_preset(config.aim, data.get("aggression", "medium"))


def _apply_platform_profile(config: AppConfig) -> None:
    """Point capture/mouse/keyboard at the backends this session can use.

    Only the grabber is committed here (it has to be a single name); the mouse
    and keyboard lists stay as preferences for main.py, which knows which ones
    actually constructed. An explicitly configured non-default grabber_type is
    left alone so a manual override still wins.
    """
    import platform_profiles
    from platform_profiles import resolve

    profile = resolve(config.platform_mode)
    config.mouse_backends = list(profile.mice)
    config.keyboard_backends = list(profile.keyboards)

    if config.grabber_type not in ("mss", "", None):
        return                       # user picked something specific - respect it
    from grabbers import list_grabbers
    available = list_grabbers()
    for name in profile.grabbers:
        if name in available:
            config.grabber_type = name
            break
    if config.grabber_type == "xwayland_window":
        # The grabber has to find the game window itself to read from it.
        config.grabber_options.setdefault("window_title", config.window_title)

    # cs2_install_dir defaults to the Linux Steam path - useless as-is on
    # Windows, and unlike Linux there's no single fixed location (Steam
    # itself moves, and CS2 may live in a different library on another
    # drive). Only overridden when it's still the untouched default, so a
    # manually-set path is never clobbered.
    if profile.key == platform_profiles.WINDOWS and config.cs2_install_dir == _DEFAULT_LINUX_CS2_DIR:
        try:
            import win32_steam
            found = win32_steam.find_cs2_install_dir()
            if found:
                config.cs2_install_dir = found
        except Exception:
            pass  # _sync_gsi_cfg/steam launch just skip gracefully if this stays wrong
