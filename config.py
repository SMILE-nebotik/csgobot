import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List

# Optional overrides written by gui.py (model/mission/map/preview) - not in
# git, missing/broken file just means no overrides.
GUI_CONFIG_PATH = Path(__file__).resolve().parent / "gui_config.json"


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

    # x360 = mouse units for a full 360 deg turn - the ONLY sensitivity value
    # that actually matters (nothing else reads a "sensitivity" field, so
    # there isn't one here anymore - don't re-add one, it'd just be another
    # lie waiting to happen). LIVE-CALIBRATED (2026-07-20, tools/
    # calibrate_x360.py --live) for in-game sensitivity 0.4 - ONE global
    # value, not per-account. The whole "tremors on my alt account" saga
    # was that account running sensitivity 1.0 instead. Keep every account
    # you run the bot on at sensitivity 0.4, or re-calibrate per account.
    x360: int = 16370

    # Empirical correction for the angle->mouse-units conversion (see
    # tools/calibrate_sensitivity_curve.py). None for now - the polynomial
    # previously measured here was fit at x360=40909 (sensitivity 0.4);
    # the actual raw-unit magnitude sent for a given angle scales with
    # x360, so that fit doesn't carry over to sensitivity 1.0. Re-run
    # calibration at the new x360 if you want this correction back:
    #   python tools/calibrate_sensitivity_curve.py --x360 16364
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

    # TensorRT engine (tools/export_tensorrt.py), fixed 640x640 FP16 input -
    # noticeably faster inference than the plain .pt (see TASKS.md,
    # 2026-07-19). Trade-off: a .pt model runs at the full captured frame's
    # own resolution (detectors/yolov8.py passes the real height/width as
    # imgsz), while this compiled engine has its input shape baked in at
    # export time, so ultralytics letterboxes/downscales the full capture
    # down to 640x640 before every inference - small/far targets get less
    # detail than a full-res .pt pass. If detection at range gets noticeably
    # worse, either fall back to `./yolov8/cs2_yolo11n_640.pt`, or pair this
    # with a real 640x640 AppConfig.capture_roi_size crop (see TASKS.md) so
    # the model actually sees native 640x640 content instead of a
    # downscaled 1920x1080 frame.
    #
    # Switched to cs2_yolo26n_640 (2026-07-20): newest architecture, trained
    # on the same 5528-image "prepared" dataset with an efficient recipe
    # (batch=32, cache=disk, cos_lr, patience=60). Best test-split result of
    # every model trained so far: mAP50=0.882, mAP50-95=0.585 (was
    # yolov8s_640 - untested here but the oldest/weakest of the three;
    # yolo11n_640 was 0.845/0.575). Per-class (test): c=0.936, t=0.941 (body,
    # strong), ch=0.787, th=0.864 (head, weaker as always - heads are
    # small/harder). Switched in (2026-07-20) after the user reported the
    # bot losing gunfights to CS2 bots ("тупить") - a more accurate detector
    # is the most direct, lowest-risk lever for that (doesn't touch any of
    # the aim smoothing/timing math). Exported via tools/export_tensorrt.py.
    # Tremor investigation (2026-07-20) briefly swapped this to yolo11n/
    # yolov8s to isolate model vs. pipeline - real cause found instead
    # (aiming/target_selector.py, lock-miss returned None instead of
    # holding the target - see TASKS.md), model was never the issue. Back
    # to the best-performing one.
    weights_path: str = "./yolov8/cs2_yolo26n_640.engine"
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
    # Safe to default on: compensation only actually fires once a weapon is
    # also picked via the cycle_weapon hotkey (ctrl+g, starts at "none") -
    # this just removes "forgot to flip a config flag" as a reason it's not
    # doing anything. Watch the preview overlay ("Weapon: ... (recoil ON)")
    # to confirm it's actually live.
    enabled: bool = True
    multiplier: float = 1.0  # Compensation strength (adjust for sensitivity)
    patterns_dir: str = "./patterns"


@dataclass
class AutoReloadConfig:
    """Automatic reload configuration (needs GSI for the real ammo count).

    When enabled and GSI is live, the bot presses `key` to reload once the
    clip drops below `reload_fraction` of the weapon's FULL magazine (so the
    threshold scales per gun - AK 30 -> ~15, M4A1-S 20 -> ~10) AND no enemy is
    currently on screen - so it never reloads mid-fight, only during a lull.
    `cooldown_s` prevents re-pressing while a reload animation is already
    playing (GSI's reloading state + the climbing clip also stop repeats).
    """
    enabled: bool = True
    reload_fraction: float = 0.5   # reload when clip < this * full magazine
    key: str = "r"
    cooldown_s: float = 2.5
    # An enemy must have been OUT OF SIGHT for at least this long before a
    # reload is allowed - not just "not on screen this exact frame" (2026-07-20,
    # user: ducking behind a crate for 1-2s was triggering an instant reload
    # right before they popped back out). Raise if it still reloads too eagerly
    # during brief peeks; lower if it now waits noticeably too long in a lull.
    no_enemy_grace_s: float = 2.0


@dataclass
class AutoBuyConfig:
    """Auto-buy when GSI reports no gun in the loadout yet - round start
    (freezetime, before the player bought) in competitive/casual, or a fresh
    Deathmatch respawn without one. Presses `buy_keys` in sequence (default
    B = open buy menu, 4 = rifle category, 2 = second item), then B again to
    close. Needs GSI (has_gun comes from player.weapons in the state feed).
    Deathmatch relies on `just_respawned` (main.py) to fire right on the
    respawn edge instead of waiting out `no_gun_grace_s` - see main.py.
    """
    enabled: bool = True
    buy_keys: List[str] = field(default_factory=lambda: ["b", "4", "2"])
    key_delay_ms: float = 150.0   # gap between each keypress
    cooldown_s: float = 3.0       # retry this often while still no gun (e.g. not enough money)
    # Gap between the buy menu closing (final "b") and the weapon-select "1"
    # tap that follows it - needs to be much longer than key_delay_ms (the
    # menu-close/equip transition needs time to actually settle), but must
    # NOT be a blocking sleep (2026-07-21, user asked for ~1-2s here - a
    # literal time.sleep() that long would freeze the whole bot, including
    # aim, mid-buy). Scheduled via pending_weapon_select_at in main.py instead.
    equip_delay_s: float = 1.5
    # has_gun must stay False this long before acting - the one frame right
    # after death/respawn where GSI briefly reports no weapon (before the new
    # loadout lands) isn't "really" no gun.
    no_gun_grace_s: float = 1.5
    # Movement stands still for this long after a respawn (or until has_gun
    # actually goes True, whichever is first - main.py clears the hold early)
    # so the bot isn't already running off while the buy sequence is still
    # mid-menu (2026-07-21, user: it started moving before the purchase
    # actually landed). Covers the tap sequence itself (~0.6s) plus a buffer
    # for the game to process the purchase.
    movement_hold_s: float = 2.0


@dataclass
class DMBonusGrabConfig:
    """Deathmatch's periodic bonus weapon (HUD: "current period's bonus
    weapon, remaining time, bonus points" - extra points for kills with it)
    is claimed by pressing `key` (drop) while it's active. GSI has no signal
    for "is a bonus active right now", and detecting the HUD reliably needs
    a reference screenshot we don't have yet - so instead this just presses
    the key periodically. Safe specifically BECAUSE Deathmatch disables
    actually dropping your current weapon with it (confirmed by the user) -
    on any OTHER mode this would drop your weapon on the ground, so it's
    gated on gsi_mode == "deathmatch" in main.py, not just enabled here.
    """
    enabled: bool = True
    key: str = "g"
    # 2026-07-21: raised from 3.0 - user flagged 3s as needlessly spammy.
    # Bonus windows run ~30s, so 8s still lands 3-4 attempts inside one.
    interval_s: float = 8.0


@dataclass
class DamageScanConfig:
    """React to being shot from an unseen angle. When GSI reports the player's
    health DROP while the bot is active and NO enemy is on screen, sweep the
    view horizontally to look for the attacker (usually behind). If an enemy
    comes into view mid-sweep, normal aim takes over instantly. Needs GSI for
    health. Complements audio orientation - whichever spots the threat first.
    """
    # Re-enabled 2026-07-21 (backlog #23, "нормально впровадити розворот при
    # уроні") with the better trigger condition the old TEMP-disabled note
    # asked for: min_damage below stops it firing on trivial chip/fall
    # damage that isn't worth a 180 for. The movement-yield mechanism
    # (nav_scan gates the navigator off entirely during turn+settle, see
    # main.py) was already structurally sound - it just never got tuned
    # past that, since it was switched off before anyone could tell.
    enabled: bool = True
    # A real ~180 turn to look behind, computed from the sensitivity (x360) so
    # it always lands ~turn_degrees regardless of sens - the old fixed
    # yaw_per_frame*frames only reached ~126 and felt sluggish. Randomized
    # per-turn (not a fixed 180.0) - a real person snapping around when shot
    # in the back doesn't measure out an exact 180, and always landing on
    # the same angle looked robotic (2026-07-21, user).
    turn_degrees_min: float = 150.0
    turn_degrees_max: float = 200.0
    # Frames to complete the turn - fewer = faster. Lowered from 10 (2026-07-21,
    # user: should snap around quick, like a startled person, not a slow pan).
    turn_frames: int = 5
    # After turning, hold still this many frames so the detector can actually
    # catch the now-revealed attacker BEFORE navigation resumes - this is what
    # stops the scan and the walker fighting over the camera ("вони борються").
    settle_frames: int = 6
    direction: int = 1          # +1 turn right, -1 left (flip if it feels wrong)
    cooldown_s: float = 1.0     # min gap between sweeps (avoid re-triggering)
    # Ignore health drops smaller than this (fall damage, grenade splash from
    # a nade you can SEE land, chip damage) - not worth a full 180 for, and
    # was spamming the scan on noise instead of real gunfire from an unseen
    # angle. 2026-07-21, "better trigger condition" per the old disable note.
    min_damage: int = 12
    # Consecutive frames a target must stay "engaging" before it's allowed to
    # cut the sweep short. 2026-07-22: a single-frame false/marginal detection
    # mid-sweep (fast turn crossing lots of geometry - blood decal, flashbang
    # smoke, see backlog #17) was aborting the turn at a random halfway point
    # and immediately handing the camera back to navigation. A real target
    # stays visible far longer than this, so raising it costs ~1 frame
    # (~15-20ms) of reaction on a genuine engage while filtering the blips out
    # entirely.
    abort_confirm_frames: int = 2


@dataclass
class AimConfig:
    """Aiming behavior configuration."""
    # Team settings
    current_team: Team = Team.ALL

    # Target priority
    prioritize_heads: bool = True

    # Sticky-lock persistence (see aiming/target_selector.py). Once the bot
    # commits to an enemy it keeps engaging THAT enemy until it's actually
    # gone, instead of hopping to whoever is momentarily nearest - which is
    # what made it "harass" several on-screen bots without finishing any.
    # - relock_radius: how far (px) a detection can be from last frame's
    #   locked center to still count as the same enemy. Wide enough to also
    #   span that enemy's separate body<->head boxes (so head/body switching
    #   still works within the lock). Too large and two enemies brushing
    #   past each other can hand the lock over; too small and a fast-moving
    #   target slips the lock every frame.
    # - lock_grace_frames: how many consecutive frames the locked enemy may
    #   go unmatched (detection dropout, briefly occluded, mid-death) before
    #   the lock is released and a new target may be acquired. Higher =
    #   stickier (rides out longer dropouts, but also lingers on a target
    #   that just died before moving on); lower = lets go sooner.
    relock_radius: float = 180.0
    lock_grace_frames: int = 6

    # Beyond this, always go for the body instead of the head, regardless of
    # tap_burst_ms/burst timing. Angular (degrees), not flat pixels - a head
    # hitbox subtends a smaller angle the farther the target really is
    # in-game, independent of where it sits on screen (unlike distance-
    # from-crosshair, which only measures how far the mouse has to travel).
    # 2.0 is a rough starting point - tune by observing logged angular
    # height at ranges where a headshot starts feeling unreliable.
    head_min_angular_size: float = 2.0
    # Hysteresis band on the check above (2026-07-20: fixes a real tremor bug
    # - head_angle jitters frame-to-frame near the threshold, flip-flopping
    # the aim point between head and body box every frame with no margin).
    # Once forced to body, head_angle must clear min+this before switching
    # back. See TargetSelector.resolve_head_size.
    head_size_hysteresis_deg: float = 0.4

    # Max pixel distance (from crosshair, in the captured region) to a
    # target the bot will actively engage. This is the main guard against
    # "flies across the screen": too high and it will lock onto ANY
    # detected bot anywhere in view, so the moment your close target is
    # gone it turns to whatever's nearest - possibly far to one side. Bots
    # farther than this still get DETECTED (you'll see a box on them in
    # the preview) - they just won't be engaged. Now that capture is full-
    # screen, x360/smoothing/the mouse backend are all fixed, raised this
    # from 250 so it actually goes for what it can already see further
    # out; raise further if it's still ignoring visible, farther bots.
    max_assist_distance: int = 1000

    # Confidence thresholds for auto-shoot
    head_confidence: float = 0.8
    body_confidence: float = 0.7

    # Smoothing (1.0 = try to reach the target in a single frame - snappy
    # but flings on any sensitivity error or mouse acceleration; higher =
    # approach over several frames, each moving 1/smoothing_factor of the
    # remaining distance - still a fast geometric convergence, not a slow
    # crawl, just gentler). RETRY at 1.2 (2026-07-20): earlier attempts at
    # 1.2/1.3 were reverted for "overshoot", but x360 turned out to be
    # miscalibrated for whatever account was being tested on at the time
    # (see FOVConfig.x360 - fixed same day). Worth a genuine retest now that
    # x360 is actually correct - the earlier overshoot may have been the
    # hardware mismatch, not this value. If it overshoots AGAIN now, back to
    # 1.5 and this really is the ceiling on this setup.
    smoothing_factor: float = 1.2

    # Smoothing to use instead of smoothing_factor while actively firing.
    # RAISED 1.1->2.0 (2026-07-20): SHOT-DBG logs showed it - 1.1 means each
    # frame moves ~91% of the remaining distance, so any big raw jump
    # (target genuinely moved, or a >TARGET_SWITCH_RESET_DISTANCE switch
    # reset) produced single-frame moves of hundreds of mouse units
    # (move=(-480,-77) for one logged frame), which almost always overshoots
    # shoot_release_distance in that same frame - "Started/Stopped shooting
    # (target too far)" cycling on nearly every burst. 2.0 (~50%/frame) still
    # reacts fast to real recoil kicks but doesn't try to close a big jump in
    # one frame. If it now lags behind during a spray, raise back toward 1.3;
    # if the overshoot cycling returns, raise further (not lower).
    shooting_smoothing_factor: Optional[float] = 2.0

    # One Euro Filter on target position (applied before angle/mouse
    # conversion) to remove detection-noise jitter without adding lag on
    # fast target motion. See aiming/one_euro_filter.py.
    # - filter_min_cutoff: lower = smoother on a near-stationary target,
    #   but more initial lag. Raise if aim feels "stuck"/sluggish overall.
    # - filter_beta: higher = tracks a moving target with less lag (a bit
    #   more residual jitter). Raise if the crosshair trails behind/next
    #   to moving targets instead of landing on them, especially at range
    #   where the hitbox is small enough that any lag misses it. REVERTED
    #   (2026-07-20): raised to 0.7 same day, but combined with the
    #   smoothing_factor/prediction_lead_ms changes made the same day it
    #   caused overshoot ("перелітає ціль") - back to the known-good value.
    #   Change this one alone next time if it still feels laggy.
    filter_min_cutoff: float = 1.0
    filter_beta: float = 0.5
    filter_dcutoff: float = 1.0

    # Optional lead compensation for capture+inference pipeline latency:
    # aim_point += filtered_velocity * prediction_lead_ms / 1000.
    # 0 = disabled (no prediction, just filtered position). It amplifies
    # detection jitter into sideways aim error and can overshoot on a
    # velocity spike, so only turn it on (try 10-20) if the aim clearly
    # trails moving targets - max_prediction_px bounds how far it can ever
    # shove the aim in one frame. REVERTED to 0 (2026-07-20): briefly turned
    # on at 8 the same day, but this is literally an "aim ahead of where the
    # target IS right now" mechanism - the single most likely cause of
    # "перелітає ціль" (flies past target) the user then reported, especially
    # right after a fresh lock where the position filter's velocity estimate
    # is still settling from the reset and can read artificially high. Leave
    # at 0 during acquisition; if it's genuinely lagging on fast-moving
    # targets, raise this ALONE (not together with smoothing_factor/
    # filter_beta) so a regression stays isolable.
    prediction_lead_ms: float = 0.0

    # DISABLED (2026-07-20): was 15.0. This lead used the position filter's
    # velocity estimate to aim ahead during a spray - but that velocity is
    # dominated by the CAMERA's own recoil kick (a stationary enemy's screen
    # position jumps every shot purely from the view rotating, not real
    # target motion), which recoil_manager.get_compensation() ALREADY
    # corrects for using the actual weapon pattern. Having both active meant
    # double-correcting the same kick - user reported aim reliably flying
    # off-target (35-70px, "target too far") within a few shots of every
    # burst. Recoil compensation alone is the right tool for this; this
    # naive velocity-based lead was fighting it. None = use
    # prediction_lead_ms (0, off) while shooting too.
    shooting_prediction_lead_ms: Optional[float] = None

    max_prediction_px: float = 25.0

    dead_zone: float = 0.0
    one_shot: bool = False

    # How long (ms) into a continuous trigger-hold to keep aiming at the
    # head. Weapon spread grows the longer you hold fire, so a head shot
    # is realistic only for roughly the first bullet(s) of a burst -
    # holding fire longer while still aiming at the head just whiffs past
    # the small hitbox as spread widens. Past this many ms since the mouse
    # went down, aim switches to the body (much more forgiving hitbox)
    # for the rest of that hold; releasing and re-engaging resets it, so
    # a fresh tap/burst again gets the head first. Lower this if it's
    # still whiffing past the head early in a burst; raise it for weapons
    # you control well.
    tap_burst_ms: float = 150.0

    # Controlled burst fire: past this many ms of continuous holding, force
    # a release for burst_pause_ms before allowing fire to resume - the same
    # trigger discipline a real player uses to control spray, instead of
    # relying entirely on recoil.multiplier being tuned exactly right. None
    # = old behavior, hold until out of range/target lost.
    # Lowered from 400 (2026-07-19): held the trigger noticeably too long
    # before the forced pause / second burst attempt - shorter bursts spray
    # fewer bullets before recoil accumulates too far off-target anyway.
    burst_fire_ms: Optional[float] = 250.0
    # REVERTED (2026-07-20): raised 120->200 same day to give the aim more
    # time to settle between bursts, but this made the shooting-mouse jerk
    # MORE noticeable, not less. Root cause is in aiming/recoil.py
    # (RecoilCompensator, marked "experimental" in its own docstring): every
    # start_firing() hard-resets _applied_x/_applied_y to 0 and comp_x/comp_y
    # snaps straight to 0 the instant is_shooting goes False - so each burst
    # stop/restart is a visible pull-then-release-then-repull, and a LONGER
    # pause just gives more time to actually perceive that snap. Reverted to
    # 120 (the pre-round-5 value) since it's the lever I moved this session;
    # actually smoothing that reset is a separate, bigger task in recoil.py
    # if it's still bothersome after this revert.
    burst_pause_ms: float = 120.0

    # Semi-auto pistols only fire once per press - held-hold+burst logic
    # above wastes burst_fire_ms doing nothing after that first shot.
    # main.py's PISTOL_TAP_WEAPONS branch presses+releases every this many
    # ms instead. Fast on purpose (fastest common pistol RPM territory) -
    # over-clicking is harmless (the game's own fire-rate cap just ignores
    # the excess), under-clicking wastes DPS the gun could actually deliver.
    pistol_tap_interval_ms: float = 120.0

    # R8 revolver - the OPPOSITE of the other pistols: primary fire needs the
    # button held for a real ~0.2s "hammer charge" before releasing, or the
    # shot doesn't land properly (tapping it like the other pistols is what
    # was breaking IT specifically - 2026-07-21, user). r8_charge_ms is a bit
    # above the documented 0.2s to be reliably safe; r8_cycle_gap_ms is a
    # short gap after releasing before the next charge is allowed to start,
    # so it doesn't immediately re-press mid-recoil/recovery.
    r8_charge_ms: float = 250.0
    r8_cycle_gap_ms: float = 100.0

    # Auto-shoot settings
    auto_shoot: bool = True

    # Auto-shoot hysteresis: start firing once the aim is within
    # shoot_start_distance of the target, and keep firing until it drifts
    # past shoot_release_distance. The gap stops the rapid start/stop
    # flicker you get from a single threshold when the aim wobbles right
    # around it on a moving target. REVERTED to 15/35 (2026-07-20): raised to
    # 20/40 to make the first shot come sooner, but that meant it started
    # firing (and recoil-compensating) well before the crosshair looked
    # actually on target - "навіть коли наводить калашматить". Back to the
    # tighter gate; don't loosen this again.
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

    # When a target is seen, aim gets FULL camera control and movement yields.
    # This many frames of grace after the target blinks out keep aim in control
    # (so a 1-2 frame detection dropout doesn't let navigation grab the mouse
    # mid-fight). ~12 frames ≈ 0.2-0.3s.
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
    the sink monitor and publishes a coarse left/right bearing from the L/R
    energy balance. Opt-in; only a foundation - not yet wired into aim/movement.

    If audio_level stays 0 in-game, set monitor_source explicitly from
    `pactl list sources short` (Bluetooth sink monitors often deliver silence)."""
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
    record_waypoint: str = "]"  # log current radar position (graph calibration, Phase D)
    learn_map: str = "ctrl+p"   # save the current radar as this map's signature
                                # (learned-mode auto-recognition)
    record_click: str = "ctrl+k"   # record the next launch-flow click point
    reset_clicks: str = "ctrl+shift+k"  # clear recorded launch clicks, start over
    change_team: str = "ctrl+t"
    cycle_weapon: str = "ctrl+g"
    exit: str = "ctrl+q"


@dataclass
class MovementConfig:
    """Map navigation / movement (movement/ package, orchestrated in
    detection_process). Opt-in: off by default so the working aimbot is
    untouched until you enable it.

    REQUIRES an in-game radar that is whole-map and NOT rotating, so fixed
    waypoint coordinates stay valid:  cl_radar_rotate 0  and
    cl_radar_always_centered 0  (set in console / autoexec).

    Behaviour is a swappable 'mission' (see movement/missions.py): change
    `mission` to "patrol" (roam a loop), "rush_a"/"rush_b" (go hold a
    bombsite), or "hunt" (head toward last enemy contact).
    """
    enabled: bool = True
    map_name: str = "dust2"            # loads movement/maps/<map_name>.json
    maps_dir: str = "./movement/maps"
    mission: str = "patrol"           # patrol | rush_a | rush_b | hunt

    # --- steering (all empirical - tune in-game via preview + logs) ---
    # turn_gain: fraction of the heading error corrected per frame (0..1-ish).
    turn_gain: float = 0.35
    # turn_sign: flip to -1 if the bot steers AWAY from the waypoint (the
    # mapping between mouse-yaw direction and radar rotation depends on the
    # radar orientation and can't be known without trying it in-game).
    turn_sign: int = 1
    # max mouse units of yaw per frame - caps turn speed so it can't spin.
    max_turn_per_frame: int = 400

    # --- heading estimation (from radar motion, not the arrow icon) ---
    heading_baseline_s: float = 0.15   # window over which to measure velocity
    heading_smooth: float = 0.6        # EMA factor on the velocity vector
    heading_min_speed: float = 0.02    # radar-units/s below which heading is
                                       # unreliable -> kickstart (hold W) instead

    # --- waypoints / route ---
    # radar-local distance = "arrived at this route point". 2026-07-21: was
    # 0.045 - measured the actual navmesh point spacing (dust2: median
    # nearest-neighbor 0.0056, p75 0.0103) and found this was 4-8x BIGGER
    # than the gap between consecutive path points. _advance_if_reached's
    # "skip past every point already within reach" loop was skipping several
    # real path points at once on almost every step, collapsing the dense,
    # wall-hugging navmesh route into much coarser straight segments -
    # exactly what cuts corners into walls. Lowered to sit below the p75
    # spacing so a normal step only advances one point at a time.
    waypoint_reach_frac: float = 0.008
    # Minimum radar-distance to the steering target before _steer() looks
    # AHEAD to a farther route point instead of the immediate one. 2026-07-22:
    # root cause of the bot standing still and trembling/staring at a wall -
    # atan2() of a near-zero vector (target almost reached) is extremely
    # sensitive to ordinary radar-position noise (~1px quantization even with
    # a perfectly normal minimap), so the "desired heading" swings wildly
    # frame to frame right as a point is about to be reached, keeping
    # turn-in-place's error above its exit threshold forever. Must stay
    # bigger than waypoint_reach_frac (below that a point counts as reached
    # and this never even triggers).
    steer_min_dist_frac: float = 0.03
    walk: bool = False                  # hold shift (walk) instead of run
    # Patrol goal selection: True = pick a RANDOM reachable navmesh area each
    # time (route varies every goal - fixes "only ever walks the same 3
    # spots"); False = deterministic ping-pong over sampled patrol points.
    patrol_random: bool = True
    # If the heading error to the next point exceeds this, turn IN PLACE first
    # (stop walking) instead of curving toward it - prevents orbiting a nearby
    # point or curving into a wall. Higher = walks-and-turns for moderate
    # errors (smoother), only stops to turn for sharp ones.
    turn_in_place_deg: float = 70.0
    # Facing/steering stability. NOTE: the primary facing smoothing now lives
    # in the minimap reader (MinimapConfig.facing_smooth) - this navigator EMA
    # is deliberately LIGHT (high factor) on top so the two don't stack into
    # visible lag; it only takes the edge off between-frame steering.
    facing_smooth: float = 0.6       # EMA on facing angle (higher = lighter here)
    facing_flip_reject_deg: float = 110.0  # ignore one-frame ~flips bigger than this
    steer_deadzone_deg: float = 7.0  # |error| below this -> no yaw (kills jitter)
    turn_hysteresis_deg: float = 18.0  # exit turn-in-place this far below the enter threshold
    yaw_smooth: float = 0.45         # EMA on mouse yaw -> smooth (non-jerky) turns
    # Big one-frame jump in the player's radar position = death/respawn/teleport
    # -> throw away the stale route and rebuild from the new spot.
    reset_jump_frac: float = 0.15
    # Path source: "navmesh" uses the CS2 nav mesh (movement/navdata/<map>_
    # navmesh.json via tools/extract_nav.py) for wall-aware routing; "waypoints"
    # uses the coarse hand graph (movement/maps/<map>.json) with straight edges.
    source: str = "navmesh"
    navdata_dir: str = "./movement/navdata"

    # --- stuck recovery ---
    stuck_move_frac: float = 0.004      # per-frame move below this = "not moving"
    # Consecutive stuck frames before recovery (jump+strafe) fires. Was 40,
    # dropped to 12 same day (2026-07-21) to react faster to real stalls -
    # OVERCORRECTED, started jumping constantly with no real stall (12
    # frames = ~250-300ms at this bot's 35-50fps, way inside normal noise:
    # a brief pause turning a corner, or waiting on a navmesh point
    # transition, isn't "stuck"). Settled at 30 (~700-750ms) - still
    # noticeably faster than the original 40, but past a lone hiccup frame.
    # `stuck_reroute_after` (below) is what actually needed to be aggressive
    # - it's fine at 1, this is the one that was too sensitive.
    stuck_frames: int = 30
    recover_frames: int = 15            # frames of jump+strafe to peel off
    recover_jump: bool = True           # add jump (space) to recovery - a jump
                                        # frees the bot far more often than
                                        # strafing alone ("вирішується пробілом").
                                        # Only fires on a GENUINE stall while
                                        # walking forward (not on turns/timer).
    # If jump+strafe recovery fires this many times in a row WITHOUT a real
    # route advance in between, the current goal/path is probably genuinely
    # blocked (bad navmesh edge, a ledge, geometry the jump can't clear) -
    # stop retrying the same route and pick a fresh goal instead (2026-07-21,
    # user: "щоб не втикати в стіну поки його не вб'ють" - don't keep
    # headbutting the same wall until killed). Reset to 0 on any real advance.
    # Lowered to 1 (was 2, same follow-up message): reroute on the FIRST
    # stuck episode, no "second chance" on the same path - "краще декілька
    # разів міняти зря ніж не буде міняти коли треба" (better to reroute
    # needlessly a few times than fail to when it actually matters).
    stuck_reroute_after: int = 1
    # Frames since the last REAL route advance before forcing jump+strafe
    # recovery, counted across BOTH "turn" and "navigate" states (unlike
    # stuck_frames above, which only counts frames spent actually walking and
    # gets wiped every time a turn-in-place interrupts it). 2026-07-22: fixes
    # an infinite turn<->walk-a-few-frames<->turn-back ping-pong near a route
    # point that needs an almost-full reversal to face (2D-radar-close but
    # actually blocked/behind geometry) - each walk burst was too short to
    # ever reach stuck_frames before the next turn reset it, so the jump
    # recovery never fired. ~100 frames (~1.5-2s @ 50-70fps) comfortably
    # survives ONE normal turn-then-walk cycle but catches a second cycle in
    # a row with zero route progress.
    chronic_stuck_frames: int = 100

    # --- combat handoff ---
    counter_strafe: bool = True         # tap opposite key to stop dead before shooting
    counter_strafe_ms: float = 60.0

    # Human-like mouse motion (utils/human_mouse.py, WindMouse): route the big
    # NON-COMBAT camera turns (navigation steering + the damage-scan sweep)
    # through a curved/jittered WindMouse path instead of one rigid delta. Aim
    # tracking is intentionally left precise (not humanized).
    humanize_mouse: bool = True
    # Below this many mouse units, a nav turn is sent as one raw instant
    # delta instead of a WindMouse curve (not worth curving a tiny nudge).
    # 2026-07-21: lowered from HumanMouse's old hardcoded 120 - most normal
    # per-frame steering corrections while already walking/turning fall
    # under 120, so they were bypassing humanization entirely and only the
    # big turn-in-place corrections got the human curve - a visible mix of
    # "sometimes curvy, sometimes instant-snap" instead of consistently
    # human. Aim is untouched either way (separate path, see humanize_mouse).
    human_mouse_min_dist: float = 60.0
    human_mouse_max_substeps: int = 14
    # Human-like WALK drift: while walking straight toward a waypoint (never
    # during turn-in-place/recover/kickstart, and NEVER touching the mouse -
    # aim stays exactly as precise), occasionally strafe a few frames to one
    # side so the path isn't a perfectly straight robotic line. Pure keyboard,
    # self-corrects via the next steering frame.
    human_walk_wobble: bool = True
    wobble_chance_per_sec: float = 0.12    # avg one wobble episode every ~8s
    wobble_duration_frames: Tuple[int, int] = (3, 7)  # ~0.06-0.14s @ 50fps

    # --- auto map detect + auto-launch (movement/map_detector.py) ---
    # auto_map: recognise the current map from the radar (matched against the
    # signatures you capture with the "learn map" hotkey, ctrl+p) and switch
    # the navdata to match. A newly-matched map must stay matched for
    # auto_map_stable_frames before we actually switch (debounce).
    auto_map: bool = True
    # Detection source: "navmesh" compares the radar to each map's walkable
    # navmesh SILHOUETTE (zero setup - uses the meshes in navdata_dir);
    # "learned" matches thumbnails captured with the learn-map hotkey (ctrl+p).
    auto_map_source: str = "navmesh"
    auto_map_min_score: float = 0.35     # match confidence below this = unknown
    auto_map_stable_frames: int = 20
    map_sig_dir: str = "./movement/navdata/radar_sigs"
    # auto_launch: if the map stays UNKNOWN for unknown_secs while movement is
    # on (and you're not in a fight), auto-start a bots match. relaunch_
    # cooldown_s stops it firing repeatedly.
    auto_launch: bool = True
    # "In a match?" comes from GSI (player.activity), or falls back to matching
    # the radar to a navmesh silhouette. If we've been OUT of a match for this
    # long while movement is on, we're in the menu -> auto-launch. Short so it
    # reacts almost immediately to pressing '\' in the menu; long enough not to
    # fire on a brief signal dropout. relaunch_cooldown_s covers the map-load
    # time so it doesn't re-fire while the launched match is still loading.
    unknown_secs: float = 2.5
    # Keep "in a match" sticky for this long after the last positive signal, so
    # a one-frame dropout doesn't stop the bot walking (navigation gate).
    cone_sticky_s: float = 1.0
    relaunch_cooldown_s: float = 40.0

    # How to auto-launch: "click" drives the menu with real mouse clicks (no
    # dev console / cfg needed); "console" opens the console and runs
    # practice_commands (needs the dev console + cfg/cs2bot_practice.cfg).
    launch_method: str = "click"
    # Click flow (launch_method="click"): ordered (x_frac, y_frac) SCREEN
    # positions to left-click through - Play ▶ Practice ▶ mode ▶ map ▶ GO.
    # Fallback defaults, used only when movement/maps/launch_clicks.txt
    # doesn't exist yet (ctrl+k always wins once you've recorded your own -
    # see main.py::_load_launch_clicks). 2026-07-21: replaced the old
    # guessed values with the user's own verified DM recording - the old
    # ones were wrong. DM-specific for now; 5v5/2v2 auto-launch isn't wired
    # up yet.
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
    """Radar/minimap player-position reader (aiming/minimap.py).

    First step toward map movement - only LOCATES the player blip on the
    radar (no movement yet). Defaults below were measured directly off a
    real 1920x1080 CS2 screenshot (Dust2, default HUD radar scale/position,
    2026-07-19) via pixel-level analysis - not guessed placeholders. If your
    HUD scale/resolution/radar settings differ, re-tune against the preview
    overlay (it draws both the search box and the detected point live).
    """
    enabled: bool = True
    # Top-left corner of the radar, as fractions of the frame (left_frac of
    # width, top_frac of height). Measured: CS2's default radar starts at
    # pixel (5, 5) in a 1920x1080 capture, not (0, 0.02*1080=22) like the
    # first guess - that earlier offset put the search box's top edge below
    # the radar's real top edge, clipping it.
    left_frac: float = 5 / 1920
    top_frac: float = 5 / 1080
    # The radar is square on screen - a single size_frac (of the frame's
    # HEIGHT, so it stays square in pixels regardless of the capture's
    # aspect ratio) sets both width and height, instead of independent
    # width/height fractions that drifted apart from the actual (non-16:9)
    # per-axis pixel scale and drew a rectangle instead of a square.
    # Measured: the radar is exactly 289x289px in a 1920x1080 capture - the
    # first guess (0.20 -> 216px) was noticeably smaller than the real
    # radar, cropping off its outer edge.
    size_frac: float = 289 / 1080
    # HSV bounds for the local player's arrow - deliberately HUE-INDEPENDENT
    # (H spans the full 0-179 range). CS2 lets you customize HUD/player
    # colour in settings, and the marker's exact hue isn't guaranteed to
    # stay the same forever - hardcoding one hue (an earlier version of this
    # used cyan, H~95) would silently break the moment that colour changes.
    # What DOES reliably hold, verified against a real screenshot: the
    # marker is far more SATURATED and BRIGHT than the muted, low-contrast
    # radar terrain underneath it (the whole point of a UI marker is to
    # stand out) - S>200 & V>150 isolated exactly one blob (the player,
    # ~58px) with zero false positives from the terrain, the radar's own
    # border, the green bombsite outlines, or the yellow site letters (all
    # of those topped out under S=185). If this ever misfires (e.g. a very
    # washed-out custom HUD colour), tighten S/V a bit further via the
    # preview overlay rather than reintroducing a hue lock.
    player_hsv_low: Tuple[int, int, int] = (0, 200, 150)
    player_hsv_high: Tuple[int, int, int] = (179, 255, 255)
    min_area: float = 4.0
    # Facing detection from the white FOV cone next to the player dot
    # (MinimapReader.read_facing). Measured on a real screenshot: the cone is
    # low-saturation/high-value (S<70, V>180) and sits within ~20px of the
    # dot; facing came out -5.7deg (east), matching the visual. Tune via the
    # preview's green facing-ray if it points wrong.
    cone_window_px: int = 20
    cone_s_max: int = 70
    cone_v_min: int = 180
    cone_min_px: int = 3
    # Temporal stability (aiming/minimap.py) - fixes the jittering facing arrow
    # and the occasional jump onto an enemy red dot when the cone isn't
    # readable for a frame:
    # - facing_smooth: EMA factor on the cone-facing angle, applied at the
    #   sensor so BOTH the preview arrow and the navigator get a steady heading
    #   (lower = smoother/laggier). This is now the primary facing smoothing;
    #   the navigator's own EMA is light on top.
    # - facing_flip_reject_deg: ignore one-frame facing jumps bigger than this.
    # - track_max_jump_frac: player-blip move (radar-frac) above which we treat
    #   it as a teleport/respawn and drop the temporal anchor.
    facing_smooth: float = 0.4
    facing_flip_reject_deg: float = 100.0
    track_max_jump_frac: float = 0.15


@dataclass
class GSIConfig:
    """Valve Game State Integration listener (gsi/server.py).

    When enabled, cs2bot runs a tiny local HTTP server that CS2 POSTs the
    live game state to (active weapon + exact ammo), so the recoil pattern
    is picked automatically and auto-reload knows the real ammo count - no
    computer vision, fully offline. Requires installing
    gsi/gamestate_integration_cs2bot.cfg into CS2's cfg folder (see that
    file's header). port must match the "uri" in that cfg.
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
    # cfg folder on startup (main.py::_sync_gsi_cfg) - so an edit to that
    # file here always actually reaches the game, instead of silently going
    # stale (2026-07-21: a 3-days-outdated deployed copy, missing "map" and
    # "player_position", made 2 separate fixes look like they didn't work).
    cs2_install_dir: str = "~/.local/share/Steam/steamapps/common/Counter-Strike Global Offensive"

    # GUI checkbox "Показувати всі логи (debug)" (backlog #18). False = only
    # INFO+ (bot activated/deactivated, shots started/stopped, map switches,
    # auto-buy, etc - normal signal). True = DEBUG too - every per-frame
    # navigation state, target-selection reasoning, map-detect candidacy,
    # aim math breakdown. Propagated to the detection/grab/preview
    # subprocesses via the CS2BOT_DEBUG env var (main.py) since they're
    # separate forkserver-spawned processes, not inherited memory.
    debug_logging: bool = False

    # Auto-launch CS2 via Steam if the window isn't found at startup
    # (main.py::_ensure_cs2_running, Linux only). cs2_launch_timeout_s = max
    # total wait for the window to appear; cs2_launch_poll_s = gap between
    # checks. Cold-start CS2 easily takes 30-60s+, hence the generous timeout.
    cs2_launch_timeout_s: float = 90.0
    cs2_launch_poll_s: float = 5.0
    # The window can appear (get_window_rect_safe succeeds) well before CS2
    # has actually finished rendering its UI - clicking the auto-launch combo
    # right then lands on nothing. Extra settle time ONLY after a fresh
    # launch (not when CS2 was already running - no need to wait then).
    cs2_launch_settle_s: float = 10.0

    # If True, aim + movement are ON from the moment the bot starts - no need
    # to press CAPS LOCK / '\' first. Hotkeys still work on top (can still
    # toggle off mid-game if needed).
    auto_activate_all: bool = False

    # Grabber settings.
    # Options: "mss" (cross-platform, what we use here), "obs_vc" (OBS
    # Virtual Camera, needs OBS set up), "dxcam"/"dxcam_capture"/"win32"
    # (Windows only).
    grabber_type: str = "mss"
    grabber_options: Dict[str, Any] = field(default_factory=dict)

    # Sub-configurations
    capture_region: CaptureRegion = field(default_factory=CaptureRegion)

    # Border to strip off the raw window rect: (left, top, right, bottom).
    # (0,0,0,0) is correct for CS2 running fullscreen/borderless on Linux -
    # xdotool already reports exactly the game's rendered surface with no
    # window-manager chrome to strip. Nonzero, asymmetric values (like the
    # (8,30,16,39) sized for a *windowed* game on Windows) shift the
    # assumed screen center away from where the crosshair actually
    # renders - a small, constant error that a close/big target's hitbox
    # absorbs but a small/far one doesn't, which looks exactly like "aim
    # never quite finishes" (as opposed to noise, which the position
    # filter already handles). To check: enable the preview window and
    # see if CS2's own crosshair sits exactly in the center of the
    # captured frame; if it's off in the direction aim tends to miss,
    # adjust these numbers.
    border_offsets: Tuple[int, int, int, int] = (0, 0, 0, 0)

    # Full CS2 window rect, used only for FOV focal-length/center math
    # (FOVMouseMovement). `capture_region` is what's actually grabbed and
    # fed to the detector/target selector, and may be a smaller ROI
    # centered inside this window - see derive_capture_roi().
    game_window_region: CaptureRegion = field(default_factory=CaptureRegion)

    # Size of the region actually captured/detected on, centered inside
    # game_window_region. None = capture the full window - with a light
    # enough model (see DetectorConfig) this covers the whole screen while
    # staying well above the ~23-30fps this project started at. Set to a
    # fixed (w, h) tuple instead if you'd rather trade field of view for
    # more FPS headroom.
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

    The crop is centered on the same point as the window itself, which is
    where CS2's crosshair sits by default - so the FOV math in
    FOVMouseMovement (built from `window_region`) stays valid: a target's
    local coordinates in the cropped capture just need
    `(window_region.width - roi.width) / 2` (and same for y) added back
    to land in the window's own coordinate space.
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

    # Only OBS Virtual Camera needs these; passing them regardless of
    # grabber_type used to work by accident (MSSGrabber.initialize(**kwargs)
    # silently ignores unknown kwargs) but was misleading and would break
    # against a grabber that validates its kwargs.
    if config.grabber_type == "obs_vc":
        config.grabber_options = {
            "device_index": config.obs.device_index,
            "device_name": config.obs.device_name,
        }

    _apply_gui_overrides(config)
    return config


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
    if "auto_buy_enabled" in data:
        config.aim.auto_buy.enabled = bool(data["auto_buy_enabled"])
    if "debug_logging" in data:
        config.debug_logging = bool(data["debug_logging"])
    from presets import apply_preset
    apply_preset(config.aim, data.get("aggression", "medium"))
