"""
Recoil-multiplier autocalibration via optical flow.

Problem: the spray patterns (patterns/*.csv) were recorded at some unknown
foreign mouse sensitivity, so their raw offsets don't directly match ours.
RecoilConfig.multiplier scales them - but picking it by feel is fiddly.

This measures it for real. You aim at a flat wall up close; the tool fires
the weapon (mouse held down) while applying recoil compensation at a trial
multiplier, and watches the scene through the grabber. If compensation is
too weak the view still drifts up during the spray; too strong and it drags
down. It measures that residual vertical drift with dense optical flow and
binary-searches the multiplier that drives the drift to zero, then writes it
to patterns/multipliers.json (which RecoilManager reads per weapon).

Usage:
    python tools/calibrate_recoil.py --weapon ak47
    python tools/calibrate_recoil.py --weapon m4a4 --iterations 7 --frames 22

Run it from a bot-only server, standing point-blank against a wall, full
magazine. Use --auto-reload to let it reload (taps R) between sprays.
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2
import numpy as np

from config import create_default_config
from aiming.recoil import RecoilManager, MULTIPLIERS_FILENAME
from controls.mouse import get_mouse_controls, list_mouse_controls

try:
    from controls.keyboard import get_keyboard_controls, list_keyboard_controls
except Exception:
    get_keyboard_controls = None
    list_keyboard_controls = lambda: []

from grabbers import get_grabber


def pick_mouse_backend():
    available = list_mouse_controls()
    for name in ("xtest_relative", "pynput", "pyautogui", "win32", "pydirectinput"):
        if name in available:
            return get_mouse_controls(name), name
    raise RuntimeError(f"Немає доступного бекенду миші (знайдено: {available})")


def binary_search_multiplier(measure_fn, lo: float, hi: float,
                             iterations: int, eps: float):
    """Find the multiplier where residual drift crosses zero.

    measure_fn(multiplier) -> signed vertical drift (px). Drift is a
    monotonically DECREASING function of the multiplier (more compensation =
    more downward pull = less/negative drift), so: drift > 0 means
    under-compensated (true multiplier is higher) -> search the upper half.
    Returns (best_multiplier, last_drift).
    """
    mid = (lo + hi) / 2.0
    drift = None
    for i in range(iterations):
        mid = (lo + hi) / 2.0
        drift = measure_fn(mid)
        print(f"  ітерація {i + 1}/{iterations}: multiplier={mid:.3f} -> "
              f"залишковий дрейф={drift:+.2f}px")
        if abs(drift) < eps:
            print("  дрейф у межах допуску, зупиняюсь.")
            break
        if drift > 0:      # under-compensated -> need more
            lo = mid
        else:              # over-compensated -> need less
            hi = mid
    return mid, drift


def _grab_gray(grabber, region):
    img = grabber.get_image(region)
    if img is None:
        return None
    # mss returns BGRA
    if img.shape[2] == 4:
        img = img[:, :, :3]
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def make_measure_fn(grabber, region, mouse, recoil, weapon, frames, dt):
    """Build the closure that fires one spray at a given multiplier and
    returns the summed median vertical optical flow (residual drift)."""
    def measure(multiplier: float) -> float:
        recoil.set_weapon_multiplier(weapon, multiplier)
        recoil.set_weapon(weapon)

        prev = _grab_gray(grabber, region)
        if prev is None:
            raise RuntimeError("Грабер не повернув кадр.")

        recoil.start_firing()
        mouse.press()
        total_dy = 0.0
        try:
            for _ in range(frames):
                cx, cy = recoil.get_compensation()
                mouse.move_relative(int(round(cx)), int(round(cy)))
                time.sleep(dt)
                cur = _grab_gray(grabber, region)
                if cur is None:
                    continue
                flow = cv2.calcOpticalFlowFarneback(
                    prev, cur, None, 0.5, 3, 15, 3, 5, 1.2, 0)
                total_dy += float(np.median(flow[..., 1]))
                prev = cur
        finally:
            mouse.release()
            recoil.stop_firing()
        return total_dy

    return measure


def central_region(config, size):
    """A `size`x`size` capture region centered on the game window."""
    win = config.game_window_region
    cx = win.left + win.width // 2
    cy = win.top + win.height // 2
    half = size // 2
    return {"left": cx - half, "top": cy - half, "width": size, "height": size}


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--weapon", required=True,
                        help="Ім'я зброї (як у patterns/<weapon>.csv), напр. ak47")
    parser.add_argument("--iterations", type=int, default=7,
                        help="Кроків бінарного пошуку (кожен = один спрей)")
    parser.add_argument("--frames", type=int, default=22,
                        help="Кадрів (пострілів) на спрей")
    parser.add_argument("--low", type=float, default=0.3, help="Нижня межа multiplier")
    parser.add_argument("--high", type=float, default=2.0, help="Верхня межа multiplier")
    parser.add_argument("--dt", type=float, default=0.1,
                        help="Секунд між пострілами (темп спрею)")
    parser.add_argument("--eps", type=float, default=1.5,
                        help="Допуск дрейфу (px), при якому пошук зупиняється")
    parser.add_argument("--roi", type=int, default=400,
                        help="Розмір центрального ROI для оптичного потоку (px)")
    parser.add_argument("--auto-reload", action="store_true",
                        help="Тиснути R між спреями (потрібен xtest keyboard)")
    args = parser.parse_args()

    config = create_default_config()
    patterns_dir = Path(config.aim.recoil.patterns_dir)

    csv_name = f"{args.weapon}.csv"
    if not (patterns_dir / csv_name).exists():
        print(f"ПОМИЛКА: нема патерну {patterns_dir / csv_name}")
        return 1

    recoil = RecoilManager(patterns_dir=str(patterns_dir))
    recoil.load_pattern(args.weapon, csv_name)

    mouse, backend = pick_mouse_backend()
    print(f"Бекенд миші: {backend}")

    keyboard_ctl = None
    if args.auto_reload and get_keyboard_controls and "xtest" in list_keyboard_controls():
        keyboard_ctl = get_keyboard_controls("xtest")

    grabber = get_grabber(config.grabber_type, **config.grabber_options)
    region = central_region(config, args.roi)
    print(f"ROI оптичного потоку: {region}")

    print()
    print("=" * 60)
    print(f"Калібрую віддачу для: {args.weapon.upper()}")
    print("Стань ВПРИТУЛ до рівної стіни, повний магазин, приціл у стіну.")
    print("Кожен крок = один повний спрей. Не рухай мишу під час спрею.")
    print("=" * 60)
    input("Готовий? Перемкнись у CS2 і натисни Enter тут...")
    time.sleep(1.5)

    def measure(multiplier):
        d = make_measure_fn(grabber, region, mouse, recoil,
                            args.weapon, args.frames, args.dt)(multiplier)
        # Recover / reload between sprays.
        if keyboard_ctl is not None:
            time.sleep(0.3)
            keyboard_ctl.tap("r")
            time.sleep(2.5)  # reload animation
        else:
            input("  Перезарядись (R) і наведись у стіну знову, тоді Enter...")
        return d

    best, drift = binary_search_multiplier(
        measure, args.low, args.high, args.iterations, args.eps)

    # Merge into patterns/multipliers.json
    out_path = patterns_dir / MULTIPLIERS_FILENAME
    data = {}
    if out_path.exists():
        try:
            data = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data[args.weapon] = round(best, 4)
    out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    print()
    print("=" * 60)
    print(f"Готово. {args.weapon} multiplier = {best:.4f} "
          f"(залишковий дрейф {drift:+.2f}px)")
    print(f"Збережено у {out_path}")
    print("RecoilManager підхопить це автоматично при наступному запуску.")
    print("=" * 60)
    grabber.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
