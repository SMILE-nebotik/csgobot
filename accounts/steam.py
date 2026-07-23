"""Switch the logged-in Steam account and (optionally) launch CS2.

`steam -login <user> <pass>` is Steam's own account switcher on Linux: it logs
out whoever is active and signs the given account in. We shut Steam down first
so the switch takes cleanly, then log in and hand it the CS2 run URI.

Honest limits: Steam Guard / 2FA may still pop its own dialog the FIRST time an
account signs in on this machine - type the code once and Steam remembers it,
after which this is fully automatic. Nothing here can bypass that.
"""
import os
import shutil
import subprocess
import time
from typing import Callable, Optional

CS2_URI = "steam://rungameid/730"
Logger = Callable[[str], None]


def _steam_bin() -> str:
    return shutil.which("steam") or "/usr/bin/steam"


def _run(args, log: Logger) -> None:
    """Run a steam command, dropping root -> desktop user (Steam runs as the
    user, but the bot may run as root for the keyboard hotkey lib)."""
    cmd = [_steam_bin(), *args]
    if os.geteuid() == 0:
        target = os.environ.get("SUDO_USER")
        if not target:
            log("[steam] запущено від root без SUDO_USER — не дістатися до Steam користувача")
            return
        cmd = ["sudo", "-u", target] + cmd
    log(f"[steam] {' '.join(cmd)}")
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _steam_running() -> bool:
    return subprocess.run(["pgrep", "-x", "steam"],
                          capture_output=True).returncode == 0


def switch_account(login: str, password: str, launch_game: bool = True,
                   on_log: Optional[Logger] = None, shutdown_wait_s: float = 12.0) -> None:
    """Log the given account into Steam; launch CS2 too if launch_game.

    Never raises - problems are reported through on_log so the GUI keeps going.
    """
    log = on_log or (lambda _m: None)
    if not login:
        log("[steam] порожній логін — пропускаю")
        return
    try:
        if _steam_running():
            log("[steam] закриваю поточну сесію (-shutdown)...")
            _run(["-shutdown"], log)
            deadline = time.time() + shutdown_wait_s
            while _steam_running() and time.time() < deadline:
                time.sleep(0.5)
            time.sleep(1.0)  # let the socket free up before re-launch
        args = ["-login", login, password]
        if launch_game:
            args.append(CS2_URI)
        log(f"[steam] логінюся як {login}" + (" + запуск CS2" if launch_game else ""))
        _run(args, log)
        log("[steam] команду відправлено. Якщо Steam Guard спитає код — введи "
            "вручну (один раз на акаунт на цій машині).")
    except Exception as e:
        log(f"[steam] помилка перемикання: {e}")
