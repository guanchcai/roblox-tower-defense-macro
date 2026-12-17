from dataclasses import dataclass
from enum import Enum
from macroapp.input.controller import is_valid_key
from macroapp.macro.condition_registry import condition_from_entry
from macroapp.macro.conditions import Condition, FindText

class InputType(Enum):
    KEY = 0
    MOUSE = 1

class PressType(Enum):
    UP = 0
    DOWN = 1

class CommandType(Enum):
    NONE = 0
    ACTION = 1
    WAIT = 2
    WAIT_UNTIL = 3
    JUMP = 4
    JUMP_IF_NOT = 5

class CommandInfo:
    pass


@dataclass(frozen=True)
class ActionCommand(CommandInfo):
    input_type: InputType
    press_type: PressType
    x: int
    y: int
    key: str
    # click_text's mouse commands: click the middle of target.found instead of x, y
    target: FindText | None = None

@dataclass(frozen=True)
class WaitCommand(CommandInfo):
    duration: int

@dataclass(frozen=True)
class WaitUntil(CommandInfo):
    max_duration: int
    condition: Condition
    # If the condition isn't met in time (or its check fails), stop the macro
    stop_if_unmet: bool = False

# Jumps are made by the compiler, not written in macro files. `offset` counts
# from the jump itself: +1 is the next command, -2 the one two before it.
@dataclass(frozen=True)
class Jump(CommandInfo):
    offset: int

@dataclass(frozen=True)
class JumpIfNot(CommandInfo):
    """Jumps by `offset` if the condition isn't met, else carries on."""
    offset: int
    condition: Condition

@dataclass(frozen=True)
class Command:
    type: CommandType
    info: CommandInfo

    @classmethod
    def from_dict(cls, entry, game=None):
        """Builds a Command from one JSON object in a macro file.

        Formats ("comment" is allowed on any of them and ignored):
            {"type": "key",        "press": "down" | "up", "key": "e"}
            {"type": "mouse",      "press": "down" | "up", "x": 100, "y": 200}
            {"type": "wait",       "duration": <ms>}
            {"type": "wait_until", "max_duration": <ms>, "condition": "always"}
            {"type": "wait_until", "max_duration": <ms>, "condition": "button_visible",
                                   "screen": "game_end", "button": "victory"}
            {"type": "run",        "macro": "lobby_to_dungeon"}

        The conditions are listed in condition_registry.CONDITIONS. Some need `game`
        (button_visible looks its button up in data/memory/<game>.json).

        "run" plays another macro file (path relative to the game's folder) in
        its place. It's expanded by Macro.load_commands when the file loads, so
        it never gets here: from_dict rejects it.

        Raises ValueError if the entry is invalid.
        """
        if not isinstance(entry, dict):
            raise ValueError(f"expected an object like {{\"type\": ...}}, got {entry!r}")
        try:
            match entry["type"]:
                case "key":
                    key = entry["key"]
                    if not is_valid_key(key):
                        raise ValueError(f"unknown key {key!r}")
                    info = ActionCommand(InputType.KEY, _press_type(entry), 0, 0, key)
                    return cls(CommandType.ACTION, info)

                case "mouse":
                    info = ActionCommand(InputType.MOUSE, _press_type(entry),
                                         int(entry["x"]), int(entry["y"]), "")
                    return cls(CommandType.ACTION, info)

                case "wait":
                    return cls(CommandType.WAIT, WaitCommand(int(entry["duration"])))

                case "wait_until":
                    info = WaitUntil(int(entry["max_duration"]),
                                     condition_from_entry(entry, game))
                    return cls(CommandType.WAIT_UNTIL, info)

                case "run":
                    raise ValueError('"run" is expanded when a macro file loads '
                                     '(Macro.load_commands), not by from_dict')

                case other:
                    raise ValueError(f"unknown type {other!r}")

        except KeyError as missing:
            raise ValueError(f"missing {missing}") from None
        except TypeError as error:  # e.g. a number is null
            raise ValueError(str(error)) from None


DEFAULT_HOLD_MS = 50  # long enough for a game that checks input once per frame
DEFAULT_GAP_MS = 50   # between keys typed by "type", so each is seen as its own press
# How long click_text looks for its button before stopping the macro. Long
# enough for a few reads of the whole window (2-3 s each) and for a screen
# to finish loading after the last click.
DEFAULT_FIND_MS = 10000


def commands_from_dict(entry, game=None):
    """Builds the Commands for one JSON object in a macro file.

    Besides everything Command.from_dict accepts, these shortcuts expand into
    down -> wait `hold` ms -> up ("hold" is optional, default DEFAULT_HOLD_MS):
        {"type": "click",      "x": 100, "y": 200, "hold": 50}
        {"type": "tap",        "key": "e",         "hold": 50}
        {"type": "click_text", "screen": "lobby", "button": "play",
                               "hold": 50, "wait_duration": 10000}
        {"type": "type",       "text": "Hello world!", "hold": 50, "gap": 50}

    type taps each character in turn, waiting "gap" ms (default DEFAULT_GAP_MS)
    after each one. Capital letters are typed with shift held down.

    click_text first waits until the button is on screen ("wait_duration" is
    optional, default DEFAULT_FIND_MS), then clicks the middle of where it was
    found. If it isn't found in time, the macro stops and says why. The button must be in data/memory/<game>.json, so `game` is needed for
    it (Macro.load_commands passes it).

    Raises ValueError if the entry is invalid.
    """
    if not isinstance(entry, dict):
        raise ValueError(f"expected an object like {{\"type\": ...}}, got {entry!r}")

    # Build the expanded commands through from_dict, so they get the same checks
    hold = {"type": "wait", "duration": entry.get("hold", DEFAULT_HOLD_MS)}

    match entry.get("type"):
        case "click":
            fields = {k: entry[k] for k in ("x", "y") if k in entry}
            down = {"type": "mouse", "press": "down", **fields}
            up = {"type": "mouse", "press": "up", **fields}
        case "tap":
            fields = {k: entry[k] for k in ("key",) if k in entry}
            down = {"type": "key", "press": "down", **fields}
            up = {"type": "key", "press": "up", **fields}
        case "click_text":
            return _click_text(entry, game)
        case "type":
            return _type(entry, hold)
        case _:
            return [Command.from_dict(entry, game)]

    return [Command.from_dict(part) for part in (down, hold, up)]


def _type(entry, hold):
    """down -> hold -> up -> gap for each character of "text"."""
    text = entry.get("text")
    if not isinstance(text, str) or not text:
        raise ValueError(f'"type" needs "text": the characters to type, not {text!r}')
    gap = {"type": "wait", "duration": entry.get("gap", DEFAULT_GAP_MS)}

    parts = []
    for c in text:
        # pyautogui has no key called "H": hold shift and tap "h" instead
        shifted = c.isupper()
        key = c.lower() if shifted else c
        if shifted:
            parts.append({"type": "key", "press": "down", "key": "shift"})
        parts += [{"type": "key", "press": "down", "key": key}, hold,
                  {"type": "key", "press": "up", "key": key}]
        if shifted:
            parts.append({"type": "key", "press": "up", "key": "shift"})
        parts.append(gap)
    # through from_dict, so every key and wait gets the usual checks
    return [Command.from_dict(part) for part in parts]


def _click_text(entry, game):
    """wait_until the button is found -> mouse down -> wait `hold` ms -> mouse up.

    Where to click isn't known until the macro plays and finds the button, so
    the mouse commands can't be built from an x and y like "click". Instead all
    of them share one FindText: the wait_until checks it, and the mouse
    commands point at it (target) to click the middle of what it found.
    """
    find = FindText.from_entry(entry, game)  # checks screen and button, starts the OCR
    try:
        max_duration = int(entry.get("wait_duration", DEFAULT_FIND_MS))
    except (TypeError, ValueError):
        raise ValueError(f"wait_duration should be a number of ms, "
                         f"not {entry.get('wait_duration')!r}") from None

    wait_till = Command(CommandType.WAIT_UNTIL, WaitUntil(max_duration, find, stop_if_unmet=True))
    down = Command(CommandType.ACTION,
                   ActionCommand(InputType.MOUSE, PressType.DOWN, 0, 0, "", find))
    up = Command(CommandType.ACTION,
                 ActionCommand(InputType.MOUSE, PressType.UP, 0, 0, "", find))
    # through from_dict, so "hold" gets the same checks as click's and tap's
    hold = Command.from_dict({"type": "wait", "duration": entry.get("hold", DEFAULT_HOLD_MS)})
    return [wait_till, down, hold, up]


def _press_type(entry):
    press = entry["press"]
    if press not in ("down", "up"):
        raise ValueError(f"press must be 'down' or 'up', not {press!r}")
    return PressType[press.upper()]