"""
Steam Guard mobile-auth TOTP codes generated straight from an account's
"""
import os
import shutil
import subprocess
import sys
import time
from typing import Callable, Optional

from .totp import generate_code

CS2_URI = "steam://rungameid/730"
Logger = Callable[[str], None]
_WIN = sys.platform == "win32"


def _steam_bin() -> str:
    if _WIN:
        found = shutil.which("steam") or shutil.which("steam.exe")
        if found:
            return found
        try:
            import win32_steam
            found = win32_steam.find_steam_exe()
        except Exception:
            found = None
        return found or r"C:\Program Files (x86)\Steam\steam.exe"
    return shutil.which("steam") or "/usr/bin/steam"


def _run(args, log: Logger) -> None:
    """Run a steam command. On Linux, drops root -> desktop user (Steam runs
    as the user, but the bot may run as root for the keyboard hotkey lib) -
    meaningless on Windows, which has no such split."""
    cmd = [_steam_bin(), *args]
    if not _WIN and os.geteuid() == 0:
        target = os.environ.get("SUDO_USER")
        if not target:
            log("[steam] запущено від root без SUDO_USER — не дістатися до Steam користувача")
            return
        cmd = ["sudo", "-u", target] + cmd
    log(f"[steam] {' '.join(cmd)}")
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _steam_running() -> bool:
    if _WIN:
        # tasklist is a standard built-in - no extra dependency needed.
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq steam.exe"],
                             capture_output=True, text=True).stdout
        return "steam.exe" in out.lower()
    return subprocess.run(["pgrep", "-x", "steam"],
                          capture_output=True).returncode == 0


def switch_account(login: str, password: str, launch_game: bool = True,
                   on_log: Optional[Logger] = None, shutdown_wait_s: float = 12.0,
                   shared_secret: str = "") -> None:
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
        if shared_secret:
            # generated right before -login, not before shutdown - the
            # 30s TOTP window would otherwise burn away during the wait above.
            code = generate_code(shared_secret)
            log(f"[steam] Guard код: {code} (дійсний ~30с)")
        args = ["-login", login, password]
        if launch_game:
            args.append(CS2_URI)
        log(f"[steam] логінюся як {login}" + (" + запуск CS2" if launch_game else ""))
        _run(args, log)
        if shared_secret:
            log("[steam] команду відправлено. Якщо Steam Guard спитає код — "
                "код вище, дійсний ще кілька секунд (за потреби онови вкладку).")
        else:
            log("[steam] команду відправлено. Якщо Steam Guard спитає код — введи "
                "вручну (один раз на акаунт на цій машині).")
    except Exception as e:
        log(f"[steam] помилка перемикання: {e}")
