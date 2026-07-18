"""
Sensitivity-curve calibration tool.

Empirically measures whether the linear angle -> mouse-units conversion
(FOVConfig.pixels_per_degree, i.e. x360/360) actually holds at different
move magnitudes, and fits a small correction polynomial if not.

Why this matters: fov_mouse.py's atan-based screen->angle math
(screen_to_angle) is a property of the game's rendering (perspective
projection) and doesn't need calibration - it's already exact. But turning
that angle into an actual move_relative() delta depends on things the
render model knows nothing about: raw input scaling, any residual OS
pointer acceleration, per-call overhead of the mouse backend, etc. This
tool measures the real relationship across a range of single-move sizes
(the same kind of single move_relative() call the aim loop sends once per
frame) and fits np.polyfit(angles, correction_ratio, deg=2) so
aiming/fov_mouse.py::angle_to_mouse() can correct for it via
FOVConfig.correction_poly.

Method (manual/visual - same idea as calibrate_x360.py's 360-degree test,
generalized to several move sizes instead of one): for a test angle, send
repeated single move_relative() calls of the size that SHOULD produce that
angle (given the current x360), enough times to add up to exactly 360
degrees. Then nudge the mouse a few raw units at a time until you're
looking at the exact same spot you started at, and the tool records how
far off the naive prediction was at that move size.

Usage:
    python tools/calibrate_sensitivity_curve.py --x360 16364
    python tools/calibrate_sensitivity_curve.py --x360 16364 --angles 5,10,20,30,45
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np

try:
    import keyboard
except ImportError:
    keyboard = None

from controls.mouse import get_mouse_controls, list_mouse_controls

# All divisors of 360, so a whole number of single "frame-sized" moves
# brings you back to exactly your starting point.
DEFAULT_ANGLES = [5, 8, 9, 10, 12, 15, 20, 30, 45]

CAPS_LOCK_SCANCODE = 58


def pick_mouse_backend():
    available = list_mouse_controls()
    for name in ("xtest_relative", "pynput", "pyautogui", "win32", "pydirectinput"):
        if name in available:
            return get_mouse_controls(name), name
    raise RuntimeError(f"Немає доступного бекенду миші (знайдено: {available})")


def _disable_keyboard_if_unusable():
    """The `keyboard` package needs root to read raw /dev/input on Linux -
    it fails lazily (an ImportError raised the first time it's actually
    used, not at `import keyboard` time), so a plain try/except around the
    import doesn't catch it. Probe it once up front and fall back to
    plain terminal input() for the rest of the run instead of crashing
    mid-calibration."""
    global keyboard
    if keyboard is None:
        return
    try:
        keyboard.is_pressed('shift')
    except Exception as e:
        print(
            f"Примітка: пакету 'keyboard' потрібен root на Linux ({e}); "
            "переходжу на введення чисел у цьому терміналі замість "
            "CAPS LOCK / стрілок до кінця цього запуску."
        )
        keyboard = None


def _wait_to_start():
    if keyboard is not None:
        print("Подивись на чітку точку в грі, потім натисни CAPS LOCK щоб почати.")
        try:
            keyboard.wait(CAPS_LOCK_SCANCODE)
        except KeyboardInterrupt:
            return False
        time.sleep(0.2)
    else:
        input("Подивись на чітку точку в грі, потім натисни Enter щоб почати...")
    return True


def _nudge_to_alignment(mouse, nudge_step: int) -> float:
    """Let the user nudge the mouse back to the reference point with
    arrow keys, returning the net raw-unit correction they applied."""
    if keyboard is None:
        print(
            "Підправ приціл назад до точної точки: введи число одиниць руху "
            "миші (+вправо / -вліво) і натисни Enter щоб застосувати, "
            "перевір у грі, повтори за потреби. Натисни Enter на порожньому "
            "рядку, коли вирівняно."
        )
        nudge_total = 0.0
        while True:
            raw = input("одиниць зсуву (порожньо = вирівняно): ").strip()
            if raw == "":
                break
            try:
                amount = float(raw)
            except ValueError:
                print("Це не число, спробуй ще раз.")
                continue
            mouse.move_relative(int(amount), 0)
            nudge_total += amount
        return nudge_total

    print(f"Підправ приціл назад до точної точки: Ліво/Право = +-{nudge_step} одиниць, Enter = підтвердити")
    nudge_total = 0
    while True:
        event = keyboard.read_event(suppress=False)
        if event.event_type != "down":
            continue
        if event.name == "left":
            mouse.move_relative(-nudge_step, 0)
            nudge_total -= nudge_step
        elif event.name == "right":
            mouse.move_relative(nudge_step, 0)
            nudge_total += nudge_step
        elif event.name == "enter":
            break
    return float(nudge_total)


def calibrate_angle(mouse, angle_deg: float, x360: float, nudge_step: int) -> float:
    """Run one calibration lap for `angle_deg` and return the correction
    ratio (theoretical_units / actual_units_needed) for that move size."""
    repeats = round(360.0 / angle_deg)
    step_units = (angle_deg / 360.0) * x360

    print()
    print(f"--- Перевіряю розмір руху для кута {angle_deg:.1f}° ({step_units:.1f} одиниць миші) ---")
    print(f"Зараз буде надіслано {repeats} окремих рухів такого розміру (один повний оберт 360°).")

    if not _wait_to_start():
        print("Скасовано.")
        return 1.0

    whole = int(step_units)
    frac_carry = 0.0
    for _ in range(repeats):
        frac_carry += step_units - whole
        extra = int(frac_carry)
        frac_carry -= extra
        mouse.move_relative(whole + extra, 0)
        time.sleep(0.005)

    print("Рух завершено.")
    nudge_total = _nudge_to_alignment(mouse, nudge_step)

    theoretical_total = repeats * step_units
    actual_total = theoretical_total + nudge_total
    if actual_total <= 0:
        print("Увага: некоректний вимір (actual_total <= 0), пропускаю цей кут.")
        return 1.0

    ratio = theoretical_total / actual_total
    print(f"коефіцієнт корекції @ {angle_deg:.1f}° = {ratio:.4f}")
    return ratio


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--x360", type=float, required=True,
                         help="Поточне значення x360 (одиниць миші на повний оберт 360°)")
    parser.add_argument("--angles", type=str,
                         default=",".join(str(a) for a in DEFAULT_ANGLES),
                         help="Кути для тесту через кому (мають ділити 360 без залишку)")
    parser.add_argument("--nudge-step", type=int, default=2,
                         help="Одиниць миші на одне натискання стрілки (тільки в режимі keyboard/root)")
    parser.add_argument("--degree", type=int, default=2,
                         help="Степінь полінома для апроксимації")
    args = parser.parse_args()

    angles = [float(a) for a in args.angles.split(",")]

    _disable_keyboard_if_unusable()

    mouse, backend_name = pick_mouse_backend()
    print(f"Використовую бекенд миші: {backend_name}")
    print("Зараз перемкнись (alt-tab) у CS2.")

    ratios = [calibrate_angle(mouse, angle, args.x360, args.nudge_step) for angle in angles]

    coeffs = np.polyfit(angles, ratios, deg=args.degree).tolist()

    print()
    print("=" * 60)
    print("Виміряні коефіцієнти корекції:")
    for angle, ratio in zip(angles, ratios):
        print(f"  {angle:>6.1f}° -> {ratio:.4f}")
    print()
    print(f"Підібраний поліном (степінь {args.degree}): {coeffs}")
    print()
    print("Додай це у конфіг, в run.py постав:")
    print(f"    CORRECTION_POLY = {coeffs}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
