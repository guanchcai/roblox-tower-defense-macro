import ctypes
import sys
import time
from ctypes import wintypes

import pyautogui

MOUSEEVENTF_MOVE = 0x0001  # mouse_event: relative movement, like a real mouse

# Keys are sent with SendInput and their scan code (which physical key it is).
# pyautogui sends only the key code, with scan code 0, and Roblox reads keys
# by scan code, so it ignored every key pyautogui pressed.
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x1, 0x2, 0x8
MAPVK_VK_TO_VSC_EX = 4
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
# These share a scan code with a number pad key and are told apart by the
# "extended" flag: without it, left arrow arrives as number pad 4. Windows
# only marks some extended keys itself, so here are the rest: page up/down,
# end, home, arrows, print screen, insert, delete, windows keys, menu key,
# number pad /, num lock, right ctrl, right alt
EXTENDED_KEYS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E,
                 0x5B, 0x5C, 0x5D, 0x6F, 0x90, 0xA3, 0xA5}


class _KeyboardInput(ctypes.Structure):  # Windows' KEYBDINPUT
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _MouseInput(ctypes.Structure):  # Windows' MOUSEINPUT: only here so _Input is the right size
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _Input(ctypes.Structure):  # Windows' INPUT
    class _Union(ctypes.Union):
        _fields_ = [("ki", _KeyboardInput), ("mi", _MouseInput)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _Union)]


def _send_key(vk, up):
    """Press or release one key, by key code, sending its scan code too."""
    user32 = ctypes.windll.user32
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC_EX)
    flags = KEYEVENTF_KEYUP if up else 0
    if scan:
        flags |= KEYEVENTF_SCANCODE
        if scan >> 8 == 0xE0 or vk in EXTENDED_KEYS:
            flags |= KEYEVENTF_EXTENDEDKEY
    event = _Input(type=INPUT_KEYBOARD)
    event.ki = _KeyboardInput(vk, scan & 0xFF, flags, 0, 0)
    if user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input)) != 1:
        raise OSError(f"Windows refused to {'release' if up else 'press'} a key "
                      "(is Roblox running as administrator?)")


def _key_codes(key):
    """A pyautogui key name as (key code, modifier keys it needs), e.g. "!" is
    the 1 key with shift. (None, []) if the keyboard has no such key."""
    code = pyautogui.platformModule.keyboardMapping.get(key)
    if code is None:
        return None, []
    mods, vk = divmod(code, 0x100)  # the high byte says which modifiers
    needed = [mod_vk for bit, mod_vk in ((4, VK_MENU), (2, VK_CONTROL), (1, VK_SHIFT)) if mods & bit]
    if pyautogui.isShiftCharacter(key) and VK_SHIFT not in needed:
        needed.append(VK_SHIFT)
    return vk, needed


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
    Coordinates are screen pixels, the same as in ScreenReader screenshots;
    to_screen gives them for a position in the Roblox window, as macros have.
    """

    def press_key(self, key):
        self.key_down(key)
        self.key_up(key)

    def key_down(self, key):
        self._key(key, up=False)

    def key_up(self, key):
        self._key(key, up=True)

    def _key(self, key, up):
        if sys.platform != "win32":
            (pyautogui.keyUp if up else pyautogui.keyDown)(key)
            return
        vk, modifiers = _key_codes(key)
        if vk is None:
            return  # not on this keyboard: pyautogui skipped these too
        # Like pyautogui: modifiers go down just around the key, then back up
        for mod in modifiers:
            _send_key(mod, up=False)
        _send_key(vk, up)
        for mod in reversed(modifiers):
            _send_key(mod, up=True)

    def hold_key(self, key, duration):
        """Hold a key for `duration` ms. Blocks while held, so the macro player
        uses key_down, a wait and key_up instead."""
        self.key_down(key)
        time.sleep(duration / 1000)
        self.key_up(key)

    def to_screen(self, x, y):
        """Where (x, y) from the top left of the inside of the Roblox window is
        on the screen now. None if Roblox isn't open or is minimised."""
        # Windows only, and sets DPI awareness when imported: only import it here
        from macroapp.vision.roblox_window import get_roblox_area
        window = get_roblox_area()
        return None if window is None else (window.x + x, window.y + y)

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
