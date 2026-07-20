"""
x360 calibration for CS2/CSGO.

x360 = mouse units for a full 360 turn. The formula-only value
(360 / (0.022 * sensitivity)) assumes NOTHING between your mouse and the
game's yaw except that constant - but raw input scaling, OS pointer
acceleration, per-call overhead of the injection backend, and DPI/polling
quirks vary per machine, so the formula value can be off in practice. This
tool has two modes:

  --sensitivity   the old formula-only calculation (a good STARTING guess,
                   not a substitute for measuring on your own hardware).
  --live          measure it for real: turn a full 360 using the bot's OWN
                   mouse backend (the exact injection path aiming/movement
                   use), then nudge the view back to your exact starting
                   point with the arrow keys. Whatever nudge that took IS
                   the correction - no eyeballing/guessing "was that short
                   or long". Same proven method as
                   calibrate_sensitivity_curve.py's per-angle nudge, applied
                   directly to the one number that matters most.
                   At the end it offers to write the result straight into
                   config.py's FOVConfig.x360, or just print it to paste
                   yourself - your call.

Usage:
    python tools/calibrate_x360.py                    # interactive formula calculator
    python tools/calibrate_x360.py --sensitivity 1.5   # direct formula calculation
    python tools/calibrate_x360.py --live              # measure on THIS hardware
    python tools/calibrate_x360.py --live --apply      # measure and auto-write, no prompt
"""

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import keyboard
except ImportError:
    keyboard = None

from controls.mouse import get_mouse_controls, list_mouse_controls

# CS2/CSGO constants: the game uses 0.022 degrees per mouse count at
# sensitivity 1.0.
CSGO_YAW = 0.022
BASE_X360 = 360.0 / CSGO_YAW  # = 16363.636...

CAPS_LOCK_SCANCODE = 58
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.py"


def calculate_x360(sensitivity: float, m_yaw: float = CSGO_YAW) -> int:
    if sensitivity <= 0:
        raise ValueError("Sensitivity must be positive")
    return int(round(360.0 / (m_yaw * sensitivity)))


def calculate_sensitivity(x360: int, m_yaw: float = CSGO_YAW) -> float:
    if x360 <= 0:
        raise ValueError("x360 must be positive")
    return 360.0 / (m_yaw * x360)


def current_config_x360() -> int:
    """Best-effort read of the x360 currently in config.py, for a sane
    starting point in --live mode. Falls back to the sensitivity-1.0 value."""
    try:
        text = CONFIG_PATH.read_text(encoding="utf-8")
        m = re.search(r"x360:\s*int\s*=\s*(\d+)", text)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return int(round(BASE_X360))


def write_config_x360(value: int) -> bool:
    """Patch FOVConfig.x360 in config.py in place. Returns False (and prints
    manual-paste instructions) if the expected line can't be found, e.g. the
    field was renamed - never silently fails to apply a wrong edit."""
    try:
        text = CONFIG_PATH.read_text(encoding="utf-8")
    except Exception as e:
        print(f"Не вдалось прочитати {CONFIG_PATH}: {e}")
        return False
    new_text, n = re.subn(r"x360:\s*int\s*=\s*\d+", f"x360: int = {value}", text, count=1)
    if n == 0:
        print(f"Не знайшов рядок 'x360: int = ...' у {CONFIG_PATH} - встав вручну:")
        print(f"    x360: int = {value}")
        return False
    CONFIG_PATH.write_text(new_text, encoding="utf-8")
    print(f"Записано x360 = {value} у {CONFIG_PATH}")
    return True


# ---------------------------------------------------------------------------
# --live: measure on THIS hardware using the bot's own mouse backend
# ---------------------------------------------------------------------------

def pick_mouse_backend():
    available = list_mouse_controls()
    for name in ("xtest_relative", "pynput", "pyautogui", "win32", "pydirectinput"):
        if name in available:
            return get_mouse_controls(name), name
    # Nothing loaded - almost always means this was run with the wrong
    # Python (system python instead of venv/bin/python, which is where
    # Xlib/pynput are actually installed). Say so explicitly instead of
    # just "found: []", which gives no clue why.
    hint = ""
    if not sys.executable.endswith(("/venv/bin/python", "/venv/bin/python3")):
        hint = (f"\nСхоже, запущено НЕ через venv (поточний інтерпретатор: "
                f"{sys.executable}) - спробуй:\n"
                f"    venv/bin/python {' '.join(sys.argv)}")
    try:
        from controls.mouse import _LOAD_ERRORS
        errors = "\n".join(f"  {n}: {e}" for n, e in _LOAD_ERRORS.items())
    except Exception:
        errors = ""
    raise RuntimeError(
        f"Немає доступного бекенду миші (знайдено: {available}){hint}\n{errors}"
    )


def _disable_keyboard_if_unusable():
    """The `keyboard` package needs root to read raw /dev/input on Linux - it
    fails lazily on first real use, not at import time. Probe it once and
    fall back to plain terminal input() for the rest of the run."""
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
        print("Подивись на чітку точку в грі (кут стіни, постер), потім натисни CAPS LOCK щоб почати.")
        try:
            keyboard.wait(CAPS_LOCK_SCANCODE)
        except KeyboardInterrupt:
            return False
        time.sleep(0.2)
    else:
        input("Подивись на чітку точку в грі, потім натисни Enter щоб почати...")
    return True


def _nudge_to_alignment(mouse, nudge_step: int) -> float:
    """Let the user nudge the view back to the exact starting point with the
    arrow keys (or typed numbers without root), returning the net raw-unit
    correction applied. That correction IS the calibration error."""
    if keyboard is None:
        print(
            "Підправ приціл назад до точної точки: введи число одиниць руху "
            "миші (+вправо / -вліво) і натисни Enter щоб застосувати, "
            "перевір у грі, повтори за потреби. Порожній рядок = вирівняно."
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


def _send_turn(mouse, units: int) -> None:
    """One full 360 turn as chunked relative moves (a single huge delta can
    get dropped/clamped by some input paths)."""
    remaining = abs(units)
    sign = 1 if units >= 0 else -1
    chunk = 200
    while remaining > 0:
        step = min(chunk, remaining)
        mouse.move_relative(sign * step, 0)
        remaining -= step
        time.sleep(0.002)


def live_calibrate(start_x360: int, rounds: int, nudge_step: int) -> int:
    _disable_keyboard_if_unusable()
    mouse, backend_name = pick_mouse_backend()
    print(f"Використовую бекенд миші: {backend_name} (той самий, що аім/рух бота)")
    print("Зараз перемкнись (alt-tab) у CS2.")
    print()

    x360 = start_x360
    for i in range(1, rounds + 1):
        print("=" * 60)
        print(f"Раунд {i}/{rounds}: поточне x360 = {x360:.0f}")
        print("=" * 60)
        if not _wait_to_start():
            print("Скасовано.")
            break

        _send_turn(mouse, int(round(x360)))
        print("Оберт на 360° завершено.")
        nudge_total = _nudge_to_alignment(mouse, nudge_step)

        # A full turn SHOULD take exactly x360 raw units by definition - the
        # nudge needed to get back to the exact start IS the error, so the
        # corrected value is just what was actually sent.
        actual = x360 + nudge_total
        if actual <= 0:
            print("Некоректний вимір (<=0), пропускаю цей раунд.")
            continue
        print(f"Скориговане x360 = {actual:.0f} (нудж {nudge_total:+.0f})")
        x360 = actual

        if abs(nudge_total) <= nudge_step:
            print("Підправка в межах одного кроку - вважаю відкаліброваним.")
            break

    x360 = int(round(x360))
    print()
    print("=" * 60)
    print(f"РЕЗУЛЬТАТ: x360 = {x360}")
    print(f"(відповідна ефективна чутливість: {calculate_sensitivity(x360):.4f})")
    print("=" * 60)
    return x360


def interactive_mode():
    print("=" * 60)
    print("x360 CALCULATOR FOR CS2/CSGO")
    print("=" * 60)
    print()
    print("Це рахує x360 з формули (чутливість). Формула вважає залізо")
    print("ідеальним - якщо хочеш виміряти реальне значення на СВОЄМУ")
    print("залізі, запусти:  python tools/calibrate_x360.py --live")
    print()
    print("Де взяти свою чутливість: консоль CS2 (~) -> sensitivity")
    print()

    while True:
        try:
            sens_input = input("Введи свою чутливість (або 'q' щоб вийти): ").strip()
            if sens_input.lower() == 'q':
                break
            sensitivity = float(sens_input)
            if sensitivity <= 0:
                print("Чутливість має бути додатною!")
                continue
            x360 = calculate_x360(sensitivity)
            print()
            print("=" * 60)
            print(f"  Чутливість: {sensitivity}")
            print(f"  >>> x360 = {x360} <<<")
            print("=" * 60)
            print()
            if input("Записати це в config.py (FOVConfig.x360)? [y/N]: ").strip().lower().startswith("y"):
                write_config_x360(x360)
            print()
        except ValueError:
            print("Введи коректне число!")
            continue


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-s", "--sensitivity", type=float, metavar="VALUE",
                         help="Порахувати x360 для цієї чутливості (формула, без вимірювання)")
    parser.add_argument("--live", action="store_true",
                         help="Виміряти x360 наживо на цьому залізі (реальний бекенд миші бота)")
    parser.add_argument("--rounds", type=int, default=3,
                         help="Максимум раундів вимірювання для --live (деф. 3; зупиняється раніше, якщо збіглось)")
    parser.add_argument("--nudge-step", type=int, default=2,
                         help="Одиниць миші на одне натискання стрілки (тільки в режимі keyboard/root)")
    parser.add_argument("--apply", action="store_true",
                         help="Після --live одразу записати результат у config.py без питання")
    parser.add_argument("--m_yaw", type=float, default=CSGO_YAW)
    args = parser.parse_args()

    if args.live:
        start = calculate_x360(args.sensitivity, args.m_yaw) if args.sensitivity else current_config_x360()
        result = live_calibrate(start, rounds=args.rounds, nudge_step=args.nudge_step)
        if args.apply:
            write_config_x360(result)
        elif input("Записати це в config.py (FOVConfig.x360)? [y/N]: ").strip().lower().startswith("y"):
            write_config_x360(result)
        else:
            print(f"Встав вручну в config.py:\n    x360: int = {result}")
    elif args.sensitivity:
        x360 = calculate_x360(args.sensitivity, args.m_yaw)
        print(f"Чутливість {args.sensitivity} -> x360 = {x360}")
        if input("Записати це в config.py (FOVConfig.x360)? [y/N]: ").strip().lower().startswith("y"):
            write_config_x360(x360)
    else:
        interactive_mode()

    return 0


if __name__ == "__main__":
    sys.exit(main())
