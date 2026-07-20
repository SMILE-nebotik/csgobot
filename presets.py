"""Aim aggressiveness presets - bundles the AimConfig knobs tuned across many
rounds of real in-game testing (see TASKS.md) into 3 selectable levels, so
tuning is a GUI dropdown instead of hand-editing config.py.

"medium" = the exact values validated in-game this session (the safe
default). "calm"/"aggressive" are reasoned extrapolations in either
direction, not separately battle-tested - if "aggressive" overshoots, that's
expected, it's the experimental end on purpose.

NOTE: shooting_prediction_lead_ms is deliberately NOT part of any preset
(always left at its config.py default, None) - it was found to double-
correct with recoil compensation (both react to the same camera-kick
signal), a real bug-shaped interaction, not a style choice to dial.
"""

AGGRESSION_PRESETS = {
    "calm": {
        "smoothing_factor": 2.5,
        "shooting_smoothing_factor": 3.0,
        "filter_min_cutoff": 0.8,
        "filter_beta": 0.3,
        "shoot_start_distance": 10.0,
        "shoot_release_distance": 25.0,
        "burst_fire_ms": 180.0,
        "burst_pause_ms": 220.0,
        "tap_burst_ms": 100.0,
        "lock_grace_frames": 6,
        "relock_radius": 180.0,
        "head_min_angular_size": 2.0,
    },
    "medium": {
        "smoothing_factor": 1.2,
        "shooting_smoothing_factor": 2.0,
        "filter_min_cutoff": 1.0,
        "filter_beta": 0.5,
        "shoot_start_distance": 15.0,
        "shoot_release_distance": 35.0,
        "burst_fire_ms": 250.0,
        "burst_pause_ms": 120.0,
        "tap_burst_ms": 150.0,
        "lock_grace_frames": 6,
        "relock_radius": 180.0,
        "head_min_angular_size": 2.0,
    },
    "aggressive": {
        "smoothing_factor": 1.05,
        "shooting_smoothing_factor": 1.2,
        "filter_min_cutoff": 1.5,
        "filter_beta": 1.0,
        "shoot_start_distance": 22.0,
        "shoot_release_distance": 45.0,
        "burst_fire_ms": 400.0,
        "burst_pause_ms": 80.0,
        "tap_burst_ms": 220.0,
        "lock_grace_frames": 10,
        "relock_radius": 220.0,
        "head_min_angular_size": 1.5,
    },
}

PRESET_LABELS = {
    "calm": "Спокійний",
    "medium": "Середній",
    "aggressive": "Агресивний",
}


def apply_preset(aim_config, name: str) -> bool:
    """Apply a named preset's values onto an AimConfig instance in place.
    Returns False (no-op) for an unknown name."""
    preset = AGGRESSION_PRESETS.get(name)
    if preset is None:
        return False
    for field, value in preset.items():
        setattr(aim_config, field, value)
    return True
