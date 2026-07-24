"""
Windows compatibility check and configuration helper.
Run this before starting the bot to ensure everything is set up correctly.

Mirrors check_linux.py - same check names/structure where the underlying
check is already cross-platform (packages, grabber, CUDA, weights); only the
genuinely OS-specific ones (window backend, hotkeys, Steam location) differ.

Written without access to a real Windows machine to test against - if
something here is wrong, this script itself is the fastest way to find out
exactly what and where (each check prints the real exception, not just
pass/fail).
"""

import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("WindowsCheck")


def check_python_packages():
    """Check if required Python packages are installed."""
    required = ["numpy", "cv2", "torch", "keyboard", "ultralytics", "mss",
               "pynput", "win32api", "win32gui"]
    missing = []

    for package in required:
        try:
            __import__(package if package != "cv2" else "cv2")
            logger.info(f"✓ {package} is installed")
        except ImportError:
            logger.error(f"✗ {package} is NOT installed")
            missing.append(package)

    if any(p.startswith("win32") for p in missing):
        logger.error("  pywin32 missing: pip install pywin32")
    return len(missing) == 0


def check_platform():
    """Report the detected session and whether its backends are usable."""
    import platform_profiles as pp

    profile = pp.resolve("auto")
    logger.info(f"✓ Session detected: {profile.label}")
    problems = pp.check(profile)
    for p in problems:
        logger.warning(f"  ⚠ {p}")
    return not problems


def check_mouse_controls():
    """Check which mouse control backends are available."""
    try:
        from controls.mouse import list_mouse_controls
        available = list_mouse_controls()
        logger.info(f"✓ Available mouse controls: {available}")
        if "win32" in available:
            logger.info("  → Recommended: win32 (lowest latency, matches raw input)")
            return True
        elif "pydirectinput" in available:
            logger.info("  → Available: pydirectinput (fallback)")
            return True
        else:
            logger.error("✗ No mouse control backend available!")
            return False
    except Exception as e:
        logger.error(f"✗ Failed to check mouse controls: {e}")
        return False


def check_hotkeys():
    """Windows hotkeys go through the `keyboard` package (SetWindowsHookEx) -
    no admin rights needed, unlike Linux's old root-requiring approach this
    project deliberately moved away from. Only checks that the backend
    resolves and imports; doesn't actually register a hook here (a check
    script silently hooking global keys would be a bad surprise)."""
    try:
        from controls.hotkeys import HotkeyListener
        if sys.platform != "win32":
            logger.warning("⚠ Not running on Windows - can't verify the real backend")
            return False
        import keyboard  # noqa: F401
        HotkeyListener()  # just construct it - registration happens in start()
        logger.info("✓ Hotkey backend (keyboard package) importable")
        return True
    except Exception as e:
        logger.error(f"✗ Hotkey backend failed: {e}")
        return False


def check_grabber():
    """Check the grabber this session actually uses - and that it returns a
    real frame."""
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
            logger.warning(f"⚠ Grabber '{name}' returned no frame")
            return False
        if img.shape[2] != 4:
            logger.error(f"✗ Grabber '{name}' returned {img.shape[2]} channels, "
                         f"expected 4 (BGRA) - the shared frame buffer needs exactly this")
            return False
        if float(np.asarray(img).std()) < 1.0:
            logger.error(f"✗ Grabber '{name}' returns a BLANK frame - the bot would be blind")
            return False
        logger.info(f"✓ Screen grabber '{name}' works (real frame, {img.shape})")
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
        logger.warning("  Models are NOT in git - copy them in separately")
        return False
    chosen = pick_best(root / "vision" / "yolov8", classes, root=root)
    logger.info(f"✓ {len(models)} usable model(s); auto picks: {chosen}")
    return True


def check_steam():
    """Locates steam.exe and CS2's actual install dir (possibly on a
    different drive/library than Steam itself) via the registry -
    win32_steam.py. Informational: the bot still works if this fails, it
    just means auto-launch/GSI-cfg-sync won't find anything to act on."""
    if sys.platform != "win32":
        logger.warning("⚠ Not running on Windows - skipping")
        return False
    try:
        import win32_steam
        exe = win32_steam.find_steam_exe()
        cs2 = win32_steam.find_cs2_install_dir()
        if exe:
            logger.info(f"✓ steam.exe found: {exe}")
        else:
            logger.warning("✗ Could not find steam.exe (checked registry + common paths)")
        if cs2:
            logger.info(f"✓ CS2 install found: {cs2}")
        else:
            logger.warning("✗ Could not find CS2's install dir - is it installed?")
        return bool(exe and cs2)
    except Exception as e:
        logger.error(f"✗ Steam lookup failed: {e}")
        return False


def main():
    logger.info("=" * 60)
    logger.info("CS2 Bot - Windows Compatibility Check")
    logger.info("=" * 60)

    checks = {
        "Python packages": check_python_packages(),
        "Platform profile": check_platform(),
        "Mouse controls": check_mouse_controls(),
        "Hotkey backend": check_hotkeys(),
        "Screen grabber": check_grabber(),
        "CUDA": check_cuda(),
        "YOLO weights": check_yolo_weights(),
        "Steam / CS2 location": check_steam(),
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
        logger.info("All checks passed! You can run the bot.")
    else:
        logger.warning("Some checks failed. Fix the issues above before running.")

    logger.info("\nTo run the bot:")
    logger.info("  venv\\Scripts\\python gui.py")

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
