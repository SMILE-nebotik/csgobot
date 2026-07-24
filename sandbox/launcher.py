"""Run CS2 inside a firejail sandbox (X11 only) instead of directly on the
host, to contain bugs in the game or the bot itself.

Steam is single-instance: `steam <uri>` just forwards the URI to whatever
Steam client is already running (over its own IPC), it does not start a new
process. So an unsandboxed Steam client already running defeats sandboxing
entirely - to actually get CS2 into the sandbox, the Steam client itself has
to be the one running inside firejail. `launch_cs2()` therefore checks for an
already-running unsandboxed client (via `~/.steampid`, the same pidfile Steam
itself writes) and cleanly restarts it inside firejail before sending the
launch URI.

Firejail's own `/etc/firejail/steam.profile` (shipped by the firejail
package) already whitelists `~/.local/share/Steam` - which is where
`cs2_install_dir` (config.py) and the GSI cfg path
(main.py::_sync_gsi_cfg) live by default - and already handles GPU/audio/
controller access, so no project-specific profile file is needed here.
"""
import logging
import os
import shutil
import subprocess
import time
from typing import Callable, Dict, Optional, Tuple

import platform_profiles

logger = logging.getLogger("CS2Bot.sandbox")

FIREJAIL_PROFILE = "steam"
STEAM_SHUTDOWN_TIMEOUT_S = 15.0


def is_firejail_available() -> bool:
    return shutil.which("firejail") is not None


def is_applicable(config) -> bool:
    """Sandbox is wired up for the X11 profile only - Hyprland and Windows
    are untouched, per explicit request (nested-sandbox/uinput interactions
    on Hyprland haven't been tested)."""
    if not config.sandbox_enabled:
        return False
    profile = platform_profiles.resolve(config.platform_mode)
    return profile.key == platform_profiles.LINUX_X11


def _sudo_target_user() -> Optional[str]:
    """Mirrors main.py::_launch_steam_uri - the bot may run as root (needed
    for the `keyboard` lib), but firejail/Steam must run as the desktop user."""
    if os.geteuid() != 0:
        return None
    return os.environ.get("SUDO_USER")


def _read_steampid() -> Optional[int]:
    """The pid Steam itself last wrote - the same file firejail's own
    steam.profile whitelists (~/.steampid)."""
    for path in ("~/.steampid", "~/.local/share/Steam/steam.pid"):
        try:
            return int(open(os.path.expanduser(path)).read().strip())
        except Exception:
            continue
    return None


def _read_proc_table() -> Dict[int, Tuple[str, int]]:
    """pid -> (comm, ppid) for every live process, read straight from /proc."""
    table: Dict[int, Tuple[str, int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            with open(f"/proc/{pid}/stat") as f:
                stat = f.read()
            l, r = stat.index("("), stat.rindex(")")
            comm = stat[l + 1:r]
            rest = stat[r + 2:].split()
            table[pid] = (comm, int(rest[1]))  # rest[0]=state, rest[1]=ppid
        except Exception:
            continue
    return table


def _has_firejail_ancestor(pid: int, proc_table: Dict[int, Tuple[str, int]],
                            max_depth: int = 12) -> bool:
    seen = set()
    cur = pid
    for _ in range(max_depth):
        if cur in seen or cur not in proc_table:
            return False
        seen.add(cur)
        name, ppid = proc_table[cur]
        if name == "firejail":
            return True
        if ppid == cur or ppid <= 1:
            return False
        cur = ppid
    return False


def find_unsandboxed_steam_pid(
    steampid: Optional[int],
    proc_table: Dict[int, Tuple[str, int]],
) -> Optional[int]:
    """Pure logic, kept separate from the /proc reads above so it's testable
    without a live process tree. Returns the pid of a running Steam client
    that is NOT already inside firejail, or None if there's nothing to do
    (no client running, or it's already sandboxed)."""
    if steampid is None or steampid not in proc_table:
        return None
    name, _ = proc_table[steampid]
    if name != "steam":
        return None
    if _has_firejail_ancestor(steampid, proc_table):
        return None
    return steampid


def build_firejail_launch_cmd(steam_bin: str, uri: str,
                               profile: str = FIREJAIL_PROFILE) -> list:
    return ["firejail", f"--profile={profile}", steam_bin, uri]


def stop_unsandboxed_steam(steam_bin: str, target_user: Optional[str],
                            timeout_s: float = STEAM_SHUTDOWN_TIMEOUT_S) -> None:
    """Clean shutdown (`steam -shutdown`, not pkill -9) so the running game/
    library state is saved, then wait for the client to actually exit."""
    cmd = [steam_bin, "-shutdown"]
    if target_user:
        cmd = ["sudo", "-u", target_user] + cmd
    subprocess.run(cmd, timeout=10)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if find_unsandboxed_steam_pid(_read_steampid(), _read_proc_table()) is None:
            return
        time.sleep(0.5)
    logger.warning(
        f"Steam ще не завершився через {timeout_s:.0f}с після -shutdown - "
        f"запускаю firejail все одно (можливий конфлікт single-instance lock)."
    )


def launch_cs2(config, uri: str, plain_launch: Callable[[str], None]) -> None:
    """Launch CS2 via a firejailed Steam client. `plain_launch(uri)` is the
    existing unsandboxed launcher (main.py::_launch_steam_uri), used as a
    fallback when firejail isn't installed so sandbox_enabled can never hard-
    block a launch."""
    if not is_firejail_available():
        logger.warning(
            "sandbox_enabled=True, але firejail не встановлено "
            "(sudo pacman -S firejail) - запускаю CS2 без пісочниці."
        )
        plain_launch(uri)
        return

    steam_bin = shutil.which("steam") or "/usr/bin/steam"
    target_user = _sudo_target_user()

    pid = find_unsandboxed_steam_pid(_read_steampid(), _read_proc_table())
    if pid is not None:
        logger.info(f"Steam (pid {pid}) працює поза пісочницею - "
                    f"перезапускаю усередині firejail...")
        stop_unsandboxed_steam(steam_bin, target_user)

    cmd = build_firejail_launch_cmd(steam_bin, uri)
    if target_user:
        cmd = ["sudo", "-u", target_user] + cmd
    logger.info(f"Запускаю CS2 у пісочниці: {' '.join(cmd)}")
    subprocess.Popen(cmd)
