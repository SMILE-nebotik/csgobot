"""Find Steam's own install dir and where CS2 actually lives on Windows.

Unlike Linux (~/.local/share/Steam is a safe default almost nobody changes),
Steam on Windows is typically installed under Program Files, but games
routinely live in a SEPARATE library on another drive (steamapps/
libraryfolders.vdf lists every library, not just the default one) - so
finding CS2 needs an actual search, not a single guessed path.

winreg is stdlib but Windows-only; every function here assumes it's already
been confirmed to be running on win32 (callers guard on sys.platform).
"""
import os
import re
from typing import Optional

CS2_SUBPATH = os.path.join("steamapps", "common", "Counter-Strike Global Offensive")


def _registry_steam_path() -> Optional[str]:
    import winreg
    # HKCU is written by the per-user installer and is the more reliable of
    # the two; HKLM\...\WOW6432Node is the machine-wide fallback.
    for hive, key in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
    ):
        try:
            with winreg.OpenKey(hive, key) as k:
                value, _ = winreg.QueryValueEx(k, "SteamPath" if hive == winreg.HKEY_CURRENT_USER else "InstallPath")
                # Steam writes SteamPath with forward slashes even on Windows.
                return os.path.normpath(value)
        except OSError:
            continue
    return None


def find_steam_exe() -> Optional[str]:
    base = _registry_steam_path()
    if base:
        exe = os.path.join(base, "steam.exe")
        if os.path.exists(exe):
            return exe
    # Last resort: the two locations the vast majority of installs use.
    for guess in (r"C:\Program Files (x86)\Steam\steam.exe",
                 r"C:\Program Files\Steam\steam.exe"):
        if os.path.exists(guess):
            return guess
    return None


def _library_paths(steam_base: str) -> list:
    """Every Steam library folder (default one plus any added on other
    drives), parsed out of libraryfolders.vdf. Deliberately not a real VDF
    parser - only the quoted path strings are needed here."""
    libs = [steam_base]
    vdf = os.path.join(steam_base, "steamapps", "libraryfolders.vdf")
    try:
        with open(vdf, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return libs
    # Lines look like:   "path"        "D:\\SteamLibrary"
    for m in re.finditer(r'"path"\s*"([^"]+)"', text):
        path = m.group(1).replace("\\\\", "\\")
        if path not in libs:
            libs.append(path)
    return libs


def find_cs2_install_dir() -> Optional[str]:
    base = _registry_steam_path()
    if not base:
        return None
    for lib in _library_paths(base):
        candidate = os.path.join(lib, CS2_SUBPATH)
        if os.path.isdir(candidate):
            return candidate
    return None
