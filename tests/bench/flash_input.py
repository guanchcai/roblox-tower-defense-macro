"""How annoying is "bring Roblox to the front, do something, switch back"?

Brings Roblox to the front, does one thing with real input, then puts back
whichever window was in front before (and the mouse, if it moved), and prints
how long Roblox was in front. Uses the macro's own focus_roblox and Controller.

  type (default): types "/hi<wait>" into chat. No Enter, so nothing is sent.
  --click: clicks where the yellow F sits on the right edge in a match (in
           the lobby that spot is the Quests / Battlepass buttons instead).

`wait` (ms) is used for every pause: after Roblox comes to the front, while
each key or the mouse button is held, between steps, and before switching back.
The default tries several, smallest first: the smallest that works is the
shortest takeover there can be.

Run from a terminal with Roblox open (behind other windows, not minimised):
    python tests/bench/flash_input.py               # type, trying 0, 16, 33, 50, 100, 200 ms
    python tests/bench/flash_input.py --click       # click, trying the same
    python tests/bench/flash_input.py --click --wait 33
"""
import argparse
import ctypes
import time

import pyautogui

from macroapp.input.controller import Controller
from macroapp.vision.roblox_window import focus_roblox, focus_window, get_roblox_area

user32 = ctypes.windll.user32
WAITS_MS = [0, 16, 33, 50, 100, 200]
BETWEEN_RUNS = 3  # seconds, to see each flash on its own
# The F button, as a fraction of the window's inside (found at 1900, 525 in 1963x1053)
F_AT = (1900 / 1963, 525 / 1053)


def tap(controller, key, wait):
    controller.key_down(key)
    time.sleep(wait)
    controller.key_up(key)
    time.sleep(wait)


def type_hi(controller, wait_ms, wait):
    for key in ["/", "h", "i", *str(wait_ms)]:
        tap(controller, key, wait)


def click_f(controller, wait_ms, wait):
    area = get_roblox_area()
    controller.move_mouse(area.x + round(F_AT[0] * area.w), area.y + round(F_AT[1] * area.h))
    time.sleep(wait)
    controller.mouse_down()
    time.sleep(wait)
    controller.mouse_up()
    time.sleep(wait)


def flash(controller, wait_ms, action):
    wait = wait_ms / 1000
    window_before = user32.GetForegroundWindow()
    mouse_before = pyautogui.position()
    start = time.perf_counter()
    if not focus_roblox():
        print("couldn't bring Roblox to the front (not open, or Windows refused)")
        return
    focused = time.perf_counter()
    time.sleep(wait)
    action(controller, wait_ms, wait)
    acted = time.perf_counter()
    pyautogui.moveTo(*mouse_before)
    back = focus_window(window_before)
    end = time.perf_counter()
    print(f"wait {wait_ms} ms: Roblox in front for {(end - start) * 1000:.0f} ms "
          f"(focus {(focused - start) * 1000:.0f}, input {(acted - focused) * 1000:.0f}, "
          f"switch back {(end - acted) * 1000:.0f})"
          + ("" if back else "  -- couldn't switch back!"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--click", action="store_true", help="click the F instead of typing")
    parser.add_argument("--wait", type=int, help="ms for every pause (default: try several)")
    args = parser.parse_args()

    controller = Controller()
    for i in range(3, 0, -1):
        print(f"starting in {i}... (click the window you want to be using)")
        time.sleep(1)
    waits = WAITS_MS if args.wait is None else [args.wait]
    for i, wait_ms in enumerate(waits):
        if i:
            time.sleep(BETWEEN_RUNS)
        flash(controller, wait_ms, click_f if args.click else type_hi)


if __name__ == "__main__":
    main()
