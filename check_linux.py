"""
Linux compatibility check and configuration helper.
Run this before starting the bot to ensure everything is set up correctly.
"""

import sys
import subprocess
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("LinuxCheck")


def check_xdotool():
    """Check if xdotool is installed."""
    try:
        subprocess.run(["xdotool", "version"], capture_output=True, check=True)
        logger.info("✓ xdotool is installed")
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        logger.warning("✗ xdotool is NOT installed")
        logger.warning("  Install it: sudo pacman -S xdotool")
        return False


def check_python_packages():
    """Check if required Python packages are installed."""
    required = ["numpy", "cv2", "torch", "keyboard", "ultralytics", "mss", "pynput"]
    missing = []

    for package in required:
        try:
            if package == "cv2":
                __import__("cv2")
            else:
                __import__(package)
            logger.info(f"✓ {package} is installed")
        except ImportError:
            logger.error(f"✗ {package} is NOT installed")
            missing.append(package)

    return len(missing) == 0


def check_mouse_controls():
    """Check which mouse control backends are available."""
    try:
        from controls.mouse import list_mouse_controls
        available = list_mouse_controls()
        logger.info(f"✓ Available mouse controls: {available}")

        if "pynput" in available:
            logger.info("  → Recommended: pynput (cross-platform)")
            return True
        elif "pyautogui" in available:
            logger.info("  → Available: pyautogui (fallback)")
            return True
        else:
            logger.error("✗ No mouse control backend available!")
            return False
    except Exception as e:
        logger.error(f"✗ Failed to check mouse controls: {e}")
        return False


def check_platform():
    """Report the detected session and whether its backends are usable."""
    import platform_profiles as pp

    profile = pp.resolve("auto")
    logger.info(f"✓ Session detected: {profile.label}")
    problems = pp.check(profile)
    for p in problems:
        logger.warning(f"  ⚠ {p}")
    return not problems


def check_grabber():
    """Check the grabber this session actually uses - and that it returns a
    real frame. On Wayland mss "works" but every pixel is black, which used to
    look like a passing check while the bot saw nothing."""
    import numpy as np
    from config import create_default_config
    from grabbers import get_grabber

    try:
        config = create_default_config()
        name = config.grabber_type
    except Exception as e:
        logger.error(f"✗ Could not resolve grabber from config: {e}")
        return False

    try:
        grabber = get_grabber(name, **config.grabber_options)
    except Exception as e:
        logger.error(f"✗ Grabber '{name}' failed to start: {e}")
        return False

    try:
        img = grabber.get_image({"left": 100, "top": 100, "width": 320, "height": 320})
        if img is None:
            # The window-bound grabber needs CS2 running to have anything to read.
            logger.warning(f"⚠ Grabber '{name}' returned no frame "
                           f"(is CS2 running? it captures the game window)")
            return False
        if float(np.asarray(img).std()) < 1.0:
            logger.error(f"✗ Grabber '{name}' returns a BLANK frame - the bot "
                         f"would be blind. On Wayland use the Hyprland profile.")
            return False
        logger.info(f"✓ Screen grabber '{name}' works (real frame)")
        return True
    except Exception as e:
        logger.error(f"✗ Grabber '{name}' failed: {e}")
        return False
    finally:
        try:
            grabber.cleanup()
        except Exception:
            pass


def check_cuda():
    """Check CUDA availability for PyTorch."""
    try:
        import torch
        if torch.cuda.is_available():
            logger.info(f"✓ CUDA is available ({torch.cuda.get_device_name(0)})")
            return True
        else:
            logger.warning("✗ CUDA is NOT available (will use CPU - slower)")
            return False
    except Exception as e:
        logger.error(f"✗ Failed to check CUDA: {e}")
        return False


def check_yolo_weights():
    """Check that at least one usable detector model is present."""
    from pathlib import Path
    from config import DetectorConfig
    from vision.models import discover, pick_best

    root = Path(__file__).resolve().parent
    classes = DetectorConfig().class_names
    models = discover(root / "vision" / "yolov8", classes, root=root)
    if not models:
        logger.warning("✗ No usable YOLO model in vision/yolov8/")
        logger.warning(f"  A model must have classes {classes}")
        return False
    # Report what "auto" would actually load, not just the top of the list.
    chosen = pick_best(root / "vision" / "yolov8", classes, root=root)
    logger.info(f"✓ {len(models)} usable model(s); auto picks: {chosen}")
    return True


def check_sandbox():
    """Only relevant if sandbox_enabled=True in config - firejail must be
    installed for CS2 to actually launch sandboxed (sandbox/launcher.py falls
    back to a plain launch otherwise, so this is a warning, not a blocker)."""
    import shutil as _shutil
    from config import create_default_config

    try:
        config = create_default_config()
    except Exception as e:
        logger.error(f"✗ Could not resolve config: {e}")
        return False
    if not config.sandbox_enabled:
        logger.info("○ sandbox_enabled=False - CS2 запускається без пісочниці")
        return True
    if _shutil.which("firejail"):
        logger.info("✓ firejail встановлено - CS2 запускатиметься в пісочниці")
        return True
    logger.warning("✗ sandbox_enabled=True, але firejail не встановлено")
    logger.warning("  Встанови: sudo pacman -S firejail")
    return False


def check_keyboard_permissions():
    """Check that global hotkeys can read the input devices - WITHOUT root.

    The old `keyboard` package refused to run unless euid was 0, which forced
    sudo, which in turn stripped the Wayland/X authority out of the environment
    and broke display access entirely. Hotkeys are evdev-based now, so being in
    the `input` group is enough.
    """
    try:
        from controls.hotkeys import HotkeyListener
        listener = HotkeyListener()
        devices = listener._keyboards()
        for d in devices:
            d.close()
        if not devices:
            logger.error("✗ No readable keyboard devices - hotkeys would be off")
            logger.error("  Fix: sudo usermod -aG input $USER   (then log out and back in)")
            return False
        logger.info(f"✓ Hotkeys can read {len(devices)} keyboard device(s) - no root needed")
        return True
    except Exception as e:
        logger.error(f"✗ Hotkey backend failed: {e}")
        return False


def main():
    logger.info("=" * 60)
    logger.info("CS2 Bot - Linux Compatibility Check")
    logger.info("=" * 60)

    checks = {
        "Python packages": check_python_packages(),
        "Platform profile": check_platform(),
        "xdotool (window management)": check_xdotool(),
        "Mouse controls": check_mouse_controls(),
        "Screen grabber": check_grabber(),
        "CUDA": check_cuda(),
        "YOLO weights": check_yolo_weights(),
        "Keyboard library": check_keyboard_permissions(),
        "Sandbox (firejail)": check_sandbox(),
    }

    logger.info("=" * 60)
    logger.info("Summary:")
    logger.info("=" * 60)

    passed = sum(1 for v in checks.values() if v)
    total = len(checks)

    for name, result in checks.items():
        status = "✓ PASS" if result else "✗ FAIL"
        logger.info(f"{status}: {name}")

    logger.info("=" * 60)
    logger.info(f"Results: {passed}/{total} checks passed")
    logger.info("=" * 60)

    if passed == total:
        logger.info("🎉 All checks passed! You can run the bot.")
    else:
        logger.warning("⚠ Some checks failed. Fix the issues above before running.")

    logger.info("\nTo run the bot:")
    logger.info("  cd ~/work/cs2bot")
    logger.info("  source venv/bin/activate")
    logger.info("  python gui.py  # recommended")
    logger.info("  # or: python main.py")

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
