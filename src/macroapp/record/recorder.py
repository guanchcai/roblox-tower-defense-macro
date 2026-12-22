import sys
import threading
import time

import mss
import numpy as np
from pynput import mouse, keyboard

# Importing macroCommand also imports pyautogui, which makes this process
# DPI-aware on Windows, so pynput reports real pixels like pyautogui uses.
from macroapp.macro.command import ActionCommand, InputType, PressType
from macroapp.input.controller import is_valid_key
from macroapp.record.recording import Recording, Screenshot, TimeStamp

def now():
    return time.monotonic()

# pynput key names that don't become a pyautogui name by just removing "_"
_SPECIAL_KEYS = {
    "alt_l": "altleft", "alt_r": "altright", "alt_gr": "altright",
    "ctrl_l": "ctrlleft", "ctrl_r": "ctrlright",
    "shift_l": "shiftleft", "shift_r": "shiftright",
    "cmd": "command" if sys.platform == "darwin" else "win",
    "cmd_l": "command" if sys.platform == "darwin" else "winleft",
    "cmd_r": "command" if sys.platform == "darwin" else "winright",
    "menu": "apps",
    "media_play_pause": "playpause", "media_stop": "stop",
    "media_volume_mute": "volumemute", "media_volume_down": "volumedown",
    "media_volume_up": "volumeup", "media_previous": "prevtrack",
    "media_next": "nexttrack",
}

# Never recorded: kept free for hotkeys like start/stop recording
IGNORED_KEYS = {f"f{i}" for i in range(1, 25)}

def key_name(key):
    """Converts a pynput key to the name pyautogui uses, or None if it has none."""
    if isinstance(key, keyboard.Key):
        name = _SPECIAL_KEYS.get(key.name, key.name.replace("_", ""))
    elif isinstance(key, keyboard.KeyCode):
        name = _char_key_name(key)
    else:
        return None
    return name if name is not None and is_valid_key(name) else None

def _char_key_name(key):
    # On Windows use the virtual key code for letters, digits and the numpad,
    # so Shift+a records "a" (not "A") and Ctrl+a records "a" (not "\x01")
    if sys.platform == "win32" and key.vk is not None:
        if 0x41 <= key.vk <= 0x5A or 0x30 <= key.vk <= 0x39:
            return chr(key.vk).lower()
        if 0x60 <= key.vk <= 0x69:
            return f"num{key.vk - 0x60}"
    if key.char is not None:
        return key.char.lower()
    return None

def window_corner():
    """The top left of the inside of the Roblox window on the screen, or None
    if it isn't open or is minimised."""
    from macroapp.vision.roblox_window import get_roblox_area  # Windows only
    window = get_roblox_area()
    return None if window is None else (window.x, window.y)


class Recorder:
    """Records the mouse and keyboard. Clicks are stored from the top left of
    the Roblox window, as macros have them, so clicks made while it isn't open
    are ignored."""

    def __init__(self, area=None, text_based=False):
        """area: only record clicks inside this Area (on the screen); None records
        the whole screen."""
        self.recording_area = area
        self._is_recording = False
        self._recording = Recording(text_based, area)
        self._start_time = 0.0
        self._lock = threading.Lock()  # the mouse and keyboard listeners are two threads
        self._held_keys = set()
        self._mouse_held = False
        self._mouse_down_at = (0, 0)  # in the window
        self._corner = (0, 0)         # where the window was at the last mouse down
        self._mouse_listener = None
        self._keyboard_listener = None
        self._text_based = text_based
        self._sct = None

    def start(self):
        if self._is_recording:
            return
        self._recording = Recording(self._text_based, self.recording_area)
        self._held_keys = set()
        self._mouse_held = False
        self._sct = mss.MSS()
        self._start_time = now()
        self._is_recording = True
        self._mouse_listener = mouse.Listener(on_click=self._record_mouse_input)
        self._keyboard_listener = keyboard.Listener(on_press=self._record_key_press,
                                                    on_release=self._record_key_release)
        self._mouse_listener.start()
        self._keyboard_listener.start()

    def stop(self):
        """Stops recording and returns the Recording."""
        if not self._is_recording:
            return self._recording
        self._is_recording = False
        for listener in (self._mouse_listener, self._keyboard_listener):
            listener.stop()  # only asks the thread to finish
            listener.join()
        with self._lock:
            # Release anything still held, so playback doesn't leave it held down
            for key in sorted(self._held_keys):
                self._add(ActionCommand(InputType.KEY, PressType.UP, 0, 0, key))
            if self._mouse_held:
                # Release where it was pressed: the player moves the mouse before
                # releasing, so anywhere else would turn into a drag
                x, y = self._mouse_down_at
                self._add(ActionCommand(InputType.MOUSE, PressType.UP, x, y, ""))
            self._held_keys.clear()
            self._mouse_held = False
            self._recording.length = int((now() - self._start_time) * 1000)
        self._sct.close()
        self._sct = None
        return self._recording

    def is_recording(self):
        return self._is_recording

    def _add(self, cmd, screenshot=None):
        # Call with self._lock held; taking the time inside the lock keeps the list in order
        ms = int((now() - self._start_time) * 1000)
        self._recording.add(TimeStamp(ms, cmd, screenshot))

    def _capture(self, x, y):
        """Screenshot of the recording area, or with no area, the monitor (x, y)
        (on the screen) is on."""
        region = self._capture_region(x, y)
        shot = self._sct.grab(region)
        left, top = self._corner
        return Screenshot(region["left"] - left, region["top"] - top, np.array(shot)[:, :, :3])  # drop alpha

    def _capture_region(self, x, y):
        area = self.recording_area
        if area is not None:
            return {"left": area.x, "top": area.y, "width": area.w, "height": area.h}
        # One monitor, not all of them: both of yours together take ~120 ms to grab
        for m in self._sct.monitors[1:]:  # monitors[0] is all monitors together
            if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]:
                return {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}
        m = self._sct.monitors[0]
        return {"left": m["left"], "top": m["top"], "width": m["width"], "height": m["height"]}

    def _in_area(self, x, y):
        area = self.recording_area
        if area is None:
            return True
        return area.x <= x < area.x + area.w and area.y <= y < area.y + area.h

    # The callbacks below run on pynput's threads, and the input waits for them
    # before it reaches the game, so they only record and return.
    # injected = the event came from a program (e.g. our macro player), not the user.

    def _record_mouse_input(self, x, y, button, pressed, injected=False):
        if not self._is_recording or injected or button != mouse.Button.left:
            return
        x, y = int(x), int(y)
        with self._lock:
            if pressed:
                if not self._in_area(x, y):
                    return

                corner = window_corner()
                if corner is None:
                    return
                self._corner = corner

                screenshot = None
                if self._text_based:
                    # Taken here, before returning, so the game hasn't reacted to the click
                    # yet. Costs ~30-50 ms of click delay for a game window or monitor.
                    screenshot = self._capture(x, y)
                self._mouse_held = True
                self._mouse_down_at = x, y = x - corner[0], y - corner[1]
                self._add(ActionCommand(InputType.MOUSE, PressType.DOWN, x, y, ""), screenshot)
            elif self._mouse_held:  # record the release even if it's outside the area
                self._mouse_held = False
                # from where the window was at the press, so dragging the window is a drag
                x, y = x - self._corner[0], y - self._corner[1]
                self._add(ActionCommand(InputType.MOUSE, PressType.UP, x, y, ""))

    def _record_key_press(self, key, injected=False):
        if not self._is_recording or injected:
            return
        name = key_name(key)
        if name is None or name in IGNORED_KEYS:
            return
        with self._lock:
            if name in self._held_keys:  # holding a key repeats presses; keep only the first
                return
            self._held_keys.add(name)
            self._add(ActionCommand(InputType.KEY, PressType.DOWN, 0, 0, name))

    def _record_key_release(self, key, injected=False):
        if not self._is_recording or injected:
            return
        name = key_name(key)
        with self._lock:
            if name not in self._held_keys:  # was pressed before recording started
                return
            self._held_keys.remove(name)
            self._add(ActionCommand(InputType.KEY, PressType.UP, 0, 0, name))
