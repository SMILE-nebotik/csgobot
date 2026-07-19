"""Map CS2 Game State Integration weapon names -> a short display/pattern name.

GSI reports the active weapon by its internal name ("weapon_ak47"). This
maps EVERY weapon CS2 can report to a short canonical name, so the bot
always shows the real weapon that's out - not just the ones that happen to
have a recoil pattern. Whether a given name actually HAS a loaded spray
pattern is a separate question, answered by RecoilManager.has_pattern() (see
aiming/recoil.py) - patterns/*.csv only exists for the full-auto rifles/
SMGs/LMGs (see patterns/ dir), since pistols (single/semi-auto, except the
already-covered CZ75-Auto), bolt-action snipers, and pump/semi shotguns
don't have a meaningful continuous spray to compensate.

"none" is reserved for: no GSI data yet, or a genuinely unrecognized
internal name (safety net if Valve adds a weapon this map doesn't know
about yet) - NOT for "no recoil pattern", which the caller should check
separately via RecoilManager.has_pattern().

Note the two rifles that don't match their in-game display name: CS2's
internal name for the M4A4 is "weapon_m4a1", and the M4A1-S is
"weapon_m4a1_silencer".
"""

# GSI internal name -> our short canonical name. Grouped by category;
# weapons with a recoil pattern in patterns/*.csv are marked inline.
GSI_WEAPON_MAP = {
    # Pistols
    "weapon_glock": "glock",
    "weapon_hkp2000": "p2000",
    "weapon_usp_silencer": "usp",
    "weapon_p250": "p250",
    "weapon_fiveseven": "fiveseven",
    "weapon_tec9": "tec9",
    "weapon_cz75a": "cz75",       # has pattern
    "weapon_deagle": "deagle",
    "weapon_elite": "elite",       # dual berettas
    "weapon_revolver": "r8",

    # SMGs (all have patterns)
    "weapon_bizon": "bizon",
    "weapon_mac10": "mac10",
    "weapon_mp7": "mp7",
    "weapon_mp9": "mp9",
    "weapon_mp5sd": "mp5sd",
    "weapon_p90": "p90",
    "weapon_ump45": "ump45",

    # Rifles (all have patterns)
    "weapon_ak47": "ak47",
    "weapon_m4a1": "m4a4",
    "weapon_m4a1_silencer": "m4a1",
    "weapon_aug": "aug",
    "weapon_sg556": "sg553",
    "weapon_galilar": "galil",
    "weapon_famas": "famas",

    # Snipers (bolt-action/no meaningful spray, except the two auto ones -
    # no CSV pattern for any of these yet)
    "weapon_ssg08": "ssg08",
    "weapon_awp": "awp",
    "weapon_g3sg1": "g3sg1",
    "weapon_scar20": "scar20",

    # Heavy (shotguns are pump/semi-auto - no continuous spray to compensate)
    "weapon_nova": "nova",
    "weapon_xm1014": "xm1014",
    "weapon_mag7": "mag7",
    "weapon_sawedoff": "sawedoff",
    "weapon_m249": "m249",         # has pattern
    "weapon_negev": "negev",       # has pattern

    # Equipment / utility
    "weapon_taser": "zeus",
    "weapon_c4": "c4",
    "weapon_hegrenade": "he_grenade",
    "weapon_flashbang": "flashbang",
    "weapon_smokegrenade": "smoke",
    "weapon_incgrenade": "incendiary",
    "weapon_molotov": "molotov",
    "weapon_decoy": "decoy",
    "weapon_healthshot": "healthshot",
}

# Any internal name starting with one of these is some knife skin variant
# ("weapon_knife", "weapon_bayonet", "weapon_knife_karambit", ...) - there
# are dozens of skin-specific names and Valve adds more with every knife
# case, so match by prefix instead of enumerating every one.
_KNIFE_PREFIXES = ("weapon_knife", "weapon_bayonet")


# Magazine (clip) size per canonical weapon name - used to reload at a
# FRACTION of the mag (e.g. half) instead of a fixed round count, so the
# threshold scales with the gun (AK 30 -> reload under ~15; M4A1-S 20 -> ~10).
MAG_SIZE = {
    # pistols
    "glock": 20, "p2000": 13, "usp": 12, "p250": 13, "fiveseven": 20,
    "tec9": 18, "cz75": 12, "deagle": 7, "elite": 30, "r8": 8,
    # smgs
    "mac10": 30, "mp9": 30, "mp7": 30, "mp5sd": 30, "ump45": 25,
    "p90": 50, "bizon": 64,
    # rifles
    "ak47": 30, "m4a4": 30, "m4a1": 20, "aug": 30, "sg553": 30,
    "galil": 35, "famas": 25,
    # snipers
    "ssg08": 10, "awp": 5, "g3sg1": 20, "scar20": 20,
    # heavy
    "nova": 8, "xm1014": 7, "mag7": 5, "sawedoff": 7, "m249": 100, "negev": 150,
}


def mag_size(name: str, default: int = 30) -> int:
    """Full magazine size for a canonical weapon name (default 30 if unknown)."""
    return MAG_SIZE.get(name, default)


def gsi_weapon_to_name(gsi_name: str) -> str:
    """Return the canonical short name for a GSI weapon name, or 'none' if
    there's no data yet or the name is genuinely unrecognized. Does NOT
    imply a recoil pattern exists - check RecoilManager.has_pattern() for
    that separately."""
    if not gsi_name:
        return "none"
    name = gsi_name.lower()
    if name.startswith(_KNIFE_PREFIXES):
        return "knife"
    return GSI_WEAPON_MAP.get(name, "none")


# Backwards-compatible alias (the name implied "pattern" before every
# weapon was mapped; kept so any external caller of the old name still works).
gsi_weapon_to_pattern = gsi_weapon_to_name
