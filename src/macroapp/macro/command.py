from dataclasses import dataclass, field
from enum import Enum
from macroapp.input.controller import is_valid_key
from macroapp.macro.condition_registry import condition_from_entry
from macroapp.macro.conditions import Condition, FindText
from macroapp.log import shown
from macroapp.macro.reporter import Constant, MTypes, Reporter, reporter_from_entry, variable_name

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
    SET = 6
    TYPE = 7
    MACRO = 8
    STOP = 9
    EVENT = 10
    LOG = 11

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
    # click's mouse commands with "at": click the position in this variable instead
    var: str | None = None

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
class SetVar(CommandInfo):
    """Works out `reporter` (on a worker, as it may read the screen) and stores
    its value in variable `name`. While what it reads isn't on screen yet it
    tries again, for up to `max_duration` ms, then stops the macro."""
    name: str
    reporter: Reporter
    max_duration: int

@dataclass(frozen=True)
class TypeVar(CommandInfo):
    """Types what variable `name` holds, as "type" types its text."""
    name: str
    hold: int
    gap: int

@dataclass(frozen=True)
class Event(CommandInfo):
    """What an "event" block does: whenever `condition` is met while its macro
    plays, the macro is interrupted to play `commands`. The compiler moves it
    into its file's MacroBody, so the player never gets one as a command.
    `source` names it when it comes from a "use_events" file ("shared/dc#0"):
    the same one used by two macros playing inside each other happens once."""
    condition: Condition
    commands: list
    source: str | None = None

@dataclass(frozen=True)
class MacroBody(CommandInfo):
    """A macro file played as one command, for its events and "stop" to belong
    to. Files with neither are compiled in place instead."""
    commands: list
    events: list

@dataclass(frozen=True)
class StopMacro(CommandInfo):
    """Leaves the macro file it's in: what ran that file carries on."""

@dataclass(frozen=True)
class LogLine(CommandInfo):
    """A line for the app's log (macroapp/log.py), from macro `file`: `text`,
    or what variable `var` holds."""
    file: str
    text: str | None = None
    var: str | None = None

@dataclass(frozen=True)
class Command:
    type: CommandType
    info: CommandInfo
    # Part of the same press as the command before it (a tap's wait and release):
    # an event waits for these to finish, so it can't cut a click in half
    joined: bool = field(default=False, compare=False)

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
            {"type": "set",        "name": "tower", "value": R, "wait_duration": 10000}
            {"type": "run",        "macro": "lobby_to_dungeon"}

        The conditions are listed in condition_registry.CONDITIONS. Some need `game`
        (button_visible looks its button up in data/memory/<game>.json).
        R is a reporter (see reporter.py): a value, or a block that works one out.

        Positions, here and everywhere in a macro, are pixels from the top left of
        the inside of the Roblox window, so they work wherever the window is.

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

                case "set":
                    value = reporter_from_entry(entry["value"], game, tuple(MTypes))
                    return cls(CommandType.SET, SetVar(variable_name(entry, "set"), value,
                                                       _wait_duration(entry)))

                case "run":
                    raise ValueError('"run" is expanded when a macro file loads '
                                     '(Macro.load_commands), not by from_dict')

                case other:
                    raise ValueError(f"unknown type {other!r}")

        except KeyError as missing:
            raise ValueError(f"missing {missing}") from None
        except TypeError as error:  # e.g. a number is null
            raise ValueError(str(error)) from None


def every_command(commands):
    """`commands` and those inside them: macro files played as one command, and events."""
    for command in commands:
        yield command
        if command.type == CommandType.MACRO:
            yield from every_command(command.info.commands)
            for event in command.info.events:
                yield from every_command(event.commands)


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

    and with a reporter R (see reporter.py), worked out when it plays:
        {"type": "click",      "at": R, "hold": 50, "wait_duration": 10000}       R a position
        {"type": "type",       "text": R, "hold": 50, "gap": 50, "wait_duration": 10000}
                                                                        R a text or number
    These, and "set", wait up to "wait_duration" ms (default DEFAULT_FIND_MS)
    for what R reads to be on screen, then stop the macro, like click_text.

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
        case "click" if "at" in entry:
            return _click_at(entry, game, hold)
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
            return _type(entry, hold, game)
        case _:
            return [Command.from_dict(entry, game)]

    return [Command.from_dict(part) for part in (down, hold, up)]


# The variables click's "at", type's "text" and log's "message" store their value in
CLICK_VAR = "click position"
TYPE_VAR = "text to type"
LOG_VAR = "log message"


def log_commands(entry, game, file):
    """{"type": "log", "message": "text" or R}, from macro `file`. A reporter
    is worked out first, like type's."""
    if "message" not in entry:
        raise ValueError('"log" needs "message": what to write')
    reporter = reporter_from_entry(entry["message"], game, tuple(MTypes))
    if isinstance(reporter, Constant):
        return [Command(CommandType.LOG, LogLine(file, text=shown(reporter.value)))]
    return [Command(CommandType.SET, SetVar(LOG_VAR, reporter, _wait_duration(entry))),
            Command(CommandType.LOG, LogLine(file, var=LOG_VAR))]


def _click_at(entry, game, hold):
    """set CLICK_VAR -> mouse down -> wait `hold` ms -> mouse up, all at CLICK_VAR."""
    at = Command(CommandType.SET,
                 SetVar(CLICK_VAR, reporter_from_entry(entry["at"], game, (MTypes.POSITION,)),
                        _wait_duration(entry)))
    down, up = (Command(CommandType.ACTION,
                        ActionCommand(InputType.MOUSE, press, 0, 0, "", var=CLICK_VAR))
                for press in (PressType.DOWN, PressType.UP))
    return [at, down, Command.from_dict(hold), up]


def _type(entry, hold, game):
    """down -> hold -> up -> gap for each character of "text". With a reporter
    for "text": set TYPE_VAR -> type it (the key presses are made when it plays)."""
    text = entry.get("text")
    gap = {"type": "wait", "duration": entry.get("gap", DEFAULT_GAP_MS)}
    if text is None or text == "" or isinstance(text, list):
        raise ValueError(f'"type" needs "text": the characters to type, not {text!r}')
    if isinstance(text, str):
        return type_commands(text, hold, gap)

    reporter = reporter_from_entry(text, game, (MTypes.TEXT, MTypes.NUMBER))
    # through from_dict, so "hold" and "gap" are checked now, not when it plays
    hold_ms, gap_ms = (Command.from_dict(wait).info.duration for wait in (hold, gap))
    return [Command(CommandType.SET, SetVar(TYPE_VAR, reporter, _wait_duration(entry))),
            Command(CommandType.TYPE, TypeVar(TYPE_VAR, hold_ms, gap_ms))]


def type_commands(text, hold, gap):
    """The commands that type `text`. `hold` and `gap` are wait entries."""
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
    max_duration = _wait_duration(entry)

    wait_till = Command(CommandType.WAIT_UNTIL, WaitUntil(max_duration, find, stop_if_unmet=True))
    down = Command(CommandType.ACTION,
                   ActionCommand(InputType.MOUSE, PressType.DOWN, 0, 0, "", find))
    up = Command(CommandType.ACTION,
                 ActionCommand(InputType.MOUSE, PressType.UP, 0, 0, "", find))
    # through from_dict, so "hold" gets the same checks as click's and tap's
    hold = Command.from_dict({"type": "wait", "duration": entry.get("hold", DEFAULT_HOLD_MS)})
    return [wait_till, down, hold, up]


def _wait_duration(entry):
    """How long a statement looks for what it needs: "wait_duration" ms."""
    try:
        return int(entry.get("wait_duration", DEFAULT_FIND_MS))
    except (TypeError, ValueError):
        raise ValueError(f"wait_duration should be a number of ms, "
                         f"not {entry.get('wait_duration')!r}") from None


def _press_type(entry):
    press = entry["press"]
    if press not in ("down", "up"):
        raise ValueError(f"press must be 'down' or 'up', not {press!r}")
    return PressType[press.upper()]