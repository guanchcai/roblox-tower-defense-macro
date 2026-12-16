import ctypes
import sys
import time

import pyautogui

MOUSEEVENTF_MOVE = 0x0001  # mouse_event: relative movement, like a real mouse

# pyautogui waits 0.1 s after every call by default; the macro player does its own timing
pyautogui.PAUSE = 0
# Emergency stop: slamming the mouse into a screen corner makes the next input
# raise pyautogui.FailSafeException
pyautogui.FAILSAFE = True


def is_valid_key(key):
    """Whether `key` is a key name the Controller understands."""
    return key in pyautogui.KEYBOARD_KEYS


class Controller:
    """Sends keyboard and mouse input to the OS.

    Keys use pyautogui's names: single characters ("e", "1") or names such as
    "shift", "space", "enter", "esc", "f1" (full list: pyautogui.KEYBOARD_KEYS).
    Coordinates are screen pixels, the same as in ScreenReader screenshots.
    """

    def press_key(self, key):
        pyautogui.press(key)

    def key_down(self, key):
        pyautogui.keyDown(key)

    def key_up(self, key):
        pyautogui.keyUp(key)

    def hold_key(self, key, duration):
        """Hold a key for `duration` ms. Blocks while held, so the macro player
        uses key_down, a wait and key_up instead."""
        pyautogui.keyDown(key)
        time.sleep(duration / 1000)
        pyautogui.keyUp(key)

    def move_mouse(self, x, y):
        pyautogui.moveTo(x, y)
        if sys.platform == "win32":
            # moveTo teleports the cursor (SetCursorPos) without sending any
            # movement input, and Roblox only notices the mouse when it moves,
            # so a click there lands on nothing. Nudge it 1 px and back with
            # real relative movement, like jiggling the mouse, so the game sees
            # it arrive.
            ctypes.windll.user32.mouse_event(MOUSEEVENTF_MOVE, 1, 0, 0, 0)
            ctypes.windll.user32.mouse_event(MOUSEEVENTF_MOVE, -1, 0, 0, 0)

    def mouse_down(self):
        pyautogui.mouseDown()

    def mouse_up(self):
        pyautogui.mouseUp()

    def hold_mouse(self, duration):
        """Hold the left mouse button for `duration` ms. Blocks while held."""
        pyautogui.mouseDown()
        time.sleep(duration / 1000)
        pyautogui.mouseUp()
