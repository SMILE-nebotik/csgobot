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


def check_grabber():
    """Check if MSS grabber works."""
    try:
        from grabbers import get_grabber
        grabber = get_grabber("mss")
        logger.info("✓ MSS screen grabber works")
        grabber.cleanup()
        return True
    except Exception as e:
        logger.error(f"✗ MSS grabber failed: {e}")
        return False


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


def check_keyboard_permissions():
    """Check if we can use keyboard library."""
    try:
        import keyboard
        logger.info("✓ keyboard library imported")
        logger.warning("⚠ Note: keyboard library may require root permissions on Linux")
        logger.warning("  If you get permission errors, run with sudo or configure udev rules")
        return True
    except Exception as e:
        logger.error(f"✗ keyboard library failed: {e}")
        return False


def main():
    logger.info("=" * 60)
    logger.info("CS2 Bot - Linux Compatibility Check")
    logger.info("=" * 60)

    checks = {
        "Python packages": check_python_packages(),
        "xdotool (window management)": check_xdotool(),
        "Mouse controls": check_mouse_controls(),
        "Screen grabber": check_grabber(),
        "CUDA": check_cuda(),
        "YOLO weights": check_yolo_weights(),
        "Keyboard library": check_keyboard_permissions(),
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
    logger.info("  cd ~/work/csgobot")
    logger.info("  source venv/bin/activate")
    logger.info("  python run.py")

    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
