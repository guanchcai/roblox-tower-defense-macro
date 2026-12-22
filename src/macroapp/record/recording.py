from dataclasses import dataclass, field

import numpy as np

from macroapp.vision.area import Area
from macroapp.macro.command import DEFAULT_HOLD_MS, ActionCommand, CommandInfo, InputType, PressType

# the maximum amount of time before a key press is parsed as held
TAP_THRESHHOLD = 300

# Never merged into taps: these are almost always held on purpose (Shift+A)
MODIFIER_KEYS = {
    "shift", "shiftleft", "shiftright", "ctrl", "ctrlleft", "ctrlright",
    "alt", "altleft", "altright", "option", "optionleft", "optionright",
    "win", "winleft", "winright", "command",
}

@dataclass(frozen=True, eq=False)
class Screenshot:
    x: int  # where the image's top-left corner was, from the Roblox window's
    y: int
    image: np.ndarray  # BGR, ready for ScreenReader.read_image(image, x, y)

@dataclass(frozen=True)
class TimeStamp:
    time: int  # ms since recording started
    cmd: CommandInfo
    screenshot: Screenshot | None = None  # the screen just before a mouse down

@dataclass
class Recording:
    text_based: bool
    area: Area | None  # the recording area; None means the whole screen
    steps: list[TimeStamp] = field(default_factory=list)
    length: int = 0  # ms from start to stop, set when recording stops

    def add(self, stamp):
        self.steps.append(stamp)

    def __len__(self): return len(self.steps)
    def __iter__(self): return iter(self.steps)
    def __getitem__(self, i): return self.steps[i]

    def trimmed(self, ms):
        """A copy without the last `ms` ms, e.g. the click on a Stop button.

        Anything pressed before the cut but released after it is released at the
        cut, so playing it back doesn't leave a key or the mouse held down.
        """
        cut = max(self.length - ms, 0)
        kept = [step for step in self.steps if step.time <= cut]

        held_keys = set()
        mouse_down_at = None  # (x, y) while the mouse is held
        for step in kept:
            cmd = step.cmd
            down = cmd.press_type == PressType.DOWN
            if cmd.input_type == InputType.KEY:
                if down:
                    held_keys.add(cmd.key)
                else:
                    held_keys.discard(cmd.key)
            else:
                mouse_down_at = (cmd.x, cmd.y) if down else None

        for key in sorted(held_keys):
            kept.append(TimeStamp(cut, ActionCommand(InputType.KEY, PressType.UP, 0, 0, key)))
        if mouse_down_at is not None:
            x, y = mouse_down_at  # release where it was pressed, so it isn't a drag
            kept.append(TimeStamp(cut, ActionCommand(InputType.MOUSE, PressType.UP, x, y, "")))

        return Recording(self.text_based, self.area, kept, cut)

    def to_macro(self):
        """Converts the recording into macro entries: the list of dicts a macro JSON file holds.

        - A press released within TAP_THRESHHOLD ms becomes a "tap" or "click", even if
          other input happened in between (fast typing presses the next key before
          releasing the last one).
        - These stay as separate "key"/"mouse" down and up entries: modifier keys (Shift
          in Shift+A is held on purpose), longer holds, and drags.
        - The time between steps becomes "wait"s, including the time before the first one.

        The player runs one entry at a time, so a tap that overlapped an earlier one is
        pushed back until that one ends. It still releases at its recorded time, so the
        macro takes as long as the recording, but is held at least DEFAULT_HOLD_MS (or its
        real hold, if shorter) so the game doesn't miss it.

        Positions are from the top left of the Roblox window, as in the recording.
        """
        entries = []
        last_time = 0  # when the previous entry finished
        merged = set()  # indexes of releases already part of a tap or click
        for i, step in enumerate(self.steps):
            if i in merged:
                continue
            start = max(step.time, last_time)  # pushed back if the last entry ran over
            if start > last_time:
                entries.append({"type": "wait", "duration": start - last_time})

            up = self._quick_release(i)
            if up is None:
                entries.append(_action_entry(step.cmd))
                last_time = start
                continue

            merged.add(up)
            real_hold = self.steps[up].time - step.time
            hold = self.steps[up].time - start  # release at the recorded time...
            if start > step.time:
                hold = max(hold, min(real_hold, DEFAULT_HOLD_MS))  # ...but not too briefly
            entries.append(_quick_press_entry(step.cmd, hold))
            last_time = start + hold
        return entries

    def _quick_release(self, i):
        """Index of the release of the press at steps[i], if it should become a tap or
        click; otherwise None."""
        down = self.steps[i]
        cmd = down.cmd
        if cmd.press_type != PressType.DOWN:
            return None
        if cmd.input_type == InputType.KEY and cmd.key in MODIFIER_KEYS:
            return None
        for j in range(i + 1, len(self.steps)):
            later = self.steps[j]
            if later.time - down.time > TAP_THRESHHOLD:
                return None  # held too long
            other = later.cmd
            if other.input_type != cmd.input_type:
                continue
            if cmd.input_type == InputType.KEY and other.key != cmd.key:
                continue  # a different key, e.g. the next one while typing fast
            # the next event of this key or of the mouse: it should be this press's release
            if other.press_type != PressType.UP:
                return None
            if cmd.input_type == InputType.MOUSE and (other.x, other.y) != (cmd.x, cmd.y):
                return None  # released somewhere else = a drag, keep both
            return j
        return None


def _quick_press_entry(cmd, hold):
    if cmd.input_type == InputType.KEY:
        return {"type": "tap", "key": cmd.key, "hold": hold}
    return {"type": "click", "x": cmd.x, "y": cmd.y, "hold": hold}


def _action_entry(cmd):
    press = "down" if cmd.press_type == PressType.DOWN else "up"
    if cmd.input_type == InputType.KEY:
        return {"type": "key", "press": press, "key": cmd.key}
    return {"type": "mouse", "press": press, "x": cmd.x, "y": cmd.y}
