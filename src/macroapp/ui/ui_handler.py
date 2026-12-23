"""Plays macros for the app page (ui/app/), through editor_server's API.

One macro plays at a time. Playing brings Roblox to the front, so the page is
behind it; these keys work wherever the focus is, while the app runs:

    F2  stop
    F4  pause / resume
"""
import threading
import time

from macroapp.macro.loader import Macro
from macroapp.macro.player import TaskState
from macroapp.paths import MACROS_DIR
from macroapp.script import ScriptRun

HOTKEYS = {"<f2>": "stop", "<f4>": "pause"}


class UIHandler:
    """Handles the main communication between front end and back end"""
    def __init__(self):
        self.macro = Macro()
        self.task = None     # the macro playing, or the last one played (a ScriptRun for a .py)
        self.controls = None # what pauses and stops it: the player, or the ScriptRun
        self.playing = None  # {"game", "name"} of that macro
        self.started = 0.0
        self.ended = None    # when it was seen to be done
        self.stopped = False # by stop(), not by finishing
        self._lock = threading.Lock()  # the server answers each request on its own thread
        self._hotkeys = None

    def play(self, game, name):
        """Loads the macro, makes Roblox its size and brings it to the front,
        then plays it. Raises ValueError saying why it can't."""
        from macroapp.vision.roblox_window import focus_roblox  # Windows only
        with self._lock:
            if self._is_playing():
                raise ValueError(f"{self.playing['name']} is playing: stop it first (F2)")
            if name.endswith(".py"):
                task = ScriptRun(MACROS_DIR / game / name, game, name)
                if not focus_roblox():
                    raise ValueError("couldn't bring Roblox to the front")
                task.start()
                self.controls = task
            else:
                self.macro.load_commands(game, None, name)  # the first load starts the OCR: a few seconds
                problem = self.macro.fit_roblox()
                if problem:
                    raise ValueError(problem)
                if not focus_roblox():
                    raise ValueError("couldn't bring Roblox to the front")
                task = self.macro.play_macro()
                if task is None:
                    raise ValueError(f"{name} has nothing to play")
                self.controls = self.macro.player
            self.task, self.playing = task, {"game": game, "name": name}
            self.started, self.ended, self.stopped = time.monotonic(), None, False
            self._listen()
        return self.status()

    def pause(self):
        """Pauses the macro playing, or resumes it if it's paused."""
        with self._lock:
            if not self._is_playing():
                return self.status()
            if self.task.state == TaskState.PAUSED:
                self.controls.resume()
            else:
                self.controls.pause()
        return self.status()

    def stop(self):
        with self._lock:
            if self._is_playing():
                self.stopped = True
                self.controls.stop()
        return self.status()

    def status(self):
        """What's playing: {"game", "name", "state", "seconds", "error"}. state
        is "playing", "paused", "finished", "stopped" (by an error or F2), or
        "idle" if nothing has played yet."""
        if self.task is None:
            return {"game": None, "name": None, "state": "idle", "seconds": 0, "error": None}
        state = self.task.state
        if state == TaskState.DONE and self.ended is None:
            self.ended = time.monotonic()
        if state == TaskState.DONE:
            shown = "stopped" if self.stopped or self.task.error else "finished"
        else:
            shown = "paused" if state == TaskState.PAUSED else "playing"
        seconds = (self.ended or time.monotonic()) - self.started
        return {**self.playing, "state": shown, "seconds": round(seconds, 1), "error": self.task.error}

    def close(self):
        if self._hotkeys is not None:
            self._hotkeys.stop()
        self.macro.player.shutdown()

    def _is_playing(self):
        return self.task is not None and self.task.state != TaskState.DONE

    def _listen(self):
        """Starts the hotkeys, the first time a macro plays."""
        if self._hotkeys is None:
            from pynput import keyboard
            actions = {"stop": self.stop, "pause": self.pause}
            self._hotkeys = keyboard.GlobalHotKeys({key: actions[name] for key, name in HOTKEYS.items()})
            self._hotkeys.start()
