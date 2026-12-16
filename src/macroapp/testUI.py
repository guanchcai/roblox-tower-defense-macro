"""A small window for trying out recording and replaying.

Run with:
    python src/macroapp/testUI.py

    F1  Record  counts down 3 s, then records the mouse and keyboard
    F2  Stop    stops recording (dropping the last second, so clicking Stop
                isn't recorded), cancels the countdown, or stops the macro playing
    F3  Play    plays the last recording
    F4  Pause   pauses / resumes the macro playing

The hotkeys work while another window (the game) has focus. The last recording
is saved to macros/test/last_recording.json, so it's still there next time.
"""
import json
import queue
import time
import tkinter as tk

from pynput import keyboard

from core.macro import MACROS_DIR, Macro
from core.macroPlayer import TaskState
from core.recorder import Recorder

COUNTDOWN = 3     # seconds before recording starts
TRIM_MS = 1000    # dropped from the end of each recording
GAME, NAME = "test", "last_recording"

IDLE_COLOUR, COUNTDOWN_COLOUR, RECORDING_COLOUR = "#444444", "#d98200", "#d0312d"
PLAYING_COLOUR, PAUSED_COLOUR = "#2e7d32", "#1565c0"


class TestUI:
    def __init__(self):
        self.recorder = Recorder()
        self.macro = Macro()
        self.task = None           # the macro playing, if any
        self.mode = "idle"         # "idle", "countdown" or "recording"
        self.countdown_left = 0
        self.countdown_job = None  # the pending tick, so Stop can cancel it
        self.record_start = 0.0

        self.root = tk.Tk()
        self.root.title("Macro test")
        self.root.attributes("-topmost", True)  # stay visible over the game
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.status = tk.Label(self.root, font=("Segoe UI", 20, "bold"), width=18)
        self.status.pack(padx=12, pady=(12, 4))
        self.info = tk.Label(self.root, font=("Segoe UI", 9), fg="#666666",
                             wraplength=360, justify="center")
        self.info.pack(padx=12, pady=(0, 8))

        buttons = tk.Frame(self.root)
        buttons.pack(padx=12, pady=(0, 12))
        for label, key, action in [("Record", "F1", self.record), ("Stop", "F2", self.stop),
                                   ("Play", "F3", self.play), ("Pause", "F4", self.pause)]:
            tk.Button(buttons, text=f"{label}\n{key}", width=8, command=action) \
                .pack(side="left", padx=3)

        # pynput calls hotkeys on its own thread, and tkinter must only be used
        # from this one, so hotkeys just queue the action and _poll runs it
        self.actions = queue.Queue()
        self.hotkeys = keyboard.GlobalHotKeys({
            "<f1>": lambda: self.actions.put(self.record),
            "<f2>": lambda: self.actions.put(self.stop),
            "<f3>": lambda: self.actions.put(self.play),
            "<f4>": lambda: self.actions.put(self.pause),
        })
        self.hotkeys.start()

        self.set_info(f"F1 to record. Saves to macros/{GAME}/{NAME}.json")
        self._poll()

    # ------------------------------------------------------------ buttons

    def record(self):
        if self.mode != "idle" or self.is_playing():
            return
        self.mode = "countdown"
        self.countdown_left = COUNTDOWN
        self.set_info("F2 to cancel")
        self._tick()

    def _tick(self):
        if self.countdown_left == 0:
            self.countdown_job = None
            self.mode = "recording"
            self.record_start = time.monotonic()
            self.recorder.start()
            self.set_info(f"F2 to stop (the last {TRIM_MS / 1000:g} s is dropped)")
            return
        self.countdown_left -= 1
        self.countdown_job = self.root.after(1000, self._tick)

    def stop(self):
        if self.mode == "countdown":
            self.root.after_cancel(self.countdown_job)
            self.countdown_job = None
            self.mode = "idle"
            self.set_info("Recording cancelled")
        elif self.mode == "recording":
            self.mode = "idle"
            recording = self.recorder.stop().trimmed(TRIM_MS)
            entries = recording.to_macro()
            path = MACROS_DIR / GAME / f"{NAME}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(entries, f, indent=4)
            self.set_info(f"Saved {len(recording)} inputs ({recording.length / 1000:.1f} s) "
                          f"as {len(entries)} macro entries")
        elif self.is_playing():
            self.macro.player.stop()
            self.task = None
            self.set_info("Stopped playing")

    def play(self):
        if self.mode != "idle" or self.is_playing():
            return
        if not (MACROS_DIR / GAME / f"{NAME}.json").exists():
            self.set_info("Nothing recorded yet: F1 to record")
            return
        try:
            self.macro.load_commands(GAME, None, NAME)
        except ValueError as error:
            self.set_info(f"Couldn't load the recording: {error}")
            return
        self.task = self.macro.play_macro()
        if self.task is None:
            self.set_info("The recording is empty")
        else:
            self.set_info("F4 to pause, F2 to stop")

    def pause(self):
        if not self.is_playing():
            return
        if self.task.state == TaskState.PAUSED:
            self.macro.player.resume()
        else:
            self.macro.player.pause()

    def close(self):
        self.hotkeys.stop()
        if self.mode == "recording":
            self.recorder.stop()
        self.macro.player.shutdown()
        self.root.destroy()

    # ------------------------------------------------------------ display

    def is_playing(self):
        return self.task is not None and self.task.state != TaskState.DONE

    def set_info(self, text):
        self.info.config(text=text)

    def _poll(self):
        """Runs queued hotkeys and refreshes the status, 20 times a second."""
        while not self.actions.empty():
            self.actions.get()()

        if self.task is not None and self.task.state == TaskState.DONE:
            # finished by itself (stop() clears it straight away)
            if self.task.error:
                self.set_info(f"Stopped: {self.task.error}")
            else:
                self.set_info("Finished playing")
            self.task = None

        if self.mode == "countdown":
            self.show(f"Recording in {self.countdown_left + 1}", COUNTDOWN_COLOUR)
        elif self.mode == "recording":
            seconds = time.monotonic() - self.record_start
            self.show(f"● REC  {int(seconds // 60)}:{int(seconds % 60):02d}", RECORDING_COLOUR)
        elif self.is_playing():
            step = f"{min(self.task.pc + 1, len(self.task.cmds))}/{len(self.task.cmds)}"
            if self.task.state == TaskState.PAUSED:
                self.show(f"❚❚ Paused  {step}", PAUSED_COLOUR)
            else:
                self.show(f"▶ Playing  {step}", PLAYING_COLOUR)
        else:
            self.show("Idle", IDLE_COLOUR)

        self.root.after(50, self._poll)

    def show(self, text, colour):
        self.status.config(text=text, fg=colour)

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    TestUI().run()
