from dataclasses import dataclass
from enum import Enum
from utils.gameController import is_valid_key
from utils.waitCondition import Condition, condition_from_name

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

class CommandInfo:
    pass
        
@dataclass(frozen=True)
class ActionCommand(CommandInfo):
    input_type: InputType
    press_type: PressType
    x: int
    y: int 
    key: str

@dataclass(frozen=True)
class WaitCommand(CommandInfo):
    duration: int

@dataclass(frozen=True)
class WaitUntil(CommandInfo):
    max_duration: int
    condition: Condition

@dataclass(frozen=True)
class Command:
    type: CommandType
    info: CommandInfo

    @classmethod
    def from_dict(cls, entry):
        """Builds a Command from one JSON object in a macro file.

        Formats ("comment" is allowed on any of them and ignored):
            {"type": "key",        "press": "down" | "up", "key": "e"}
            {"type": "mouse",      "press": "down" | "up", "x": 100, "y": 200}
            {"type": "wait",       "duration": <ms>}
            {"type": "wait_until", "max_duration": <ms>, "condition": "always"}
            {"type": "run",        "macro": "lobby_to_dungeon"}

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
                                     condition_from_name(entry["condition"]))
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


def commands_from_dict(entry):
    """Builds the Commands for one JSON object in a macro file.

    Besides everything Command.from_dict accepts, two shortcuts expand into
    down -> wait `hold` ms -> up ("hold" is optional, default DEFAULT_HOLD_MS):
        {"type": "click", "x": 100, "y": 200, "hold": 50}
        {"type": "tap",   "key": "e",         "hold": 50}

    Raises ValueError if the entry is invalid.
    """
    if not isinstance(entry, dict):
        raise ValueError(f"expected an object like {{\"type\": ...}}, got {entry!r}")

    match entry.get("type"):
        case "click":
            fields = {k: entry[k] for k in ("x", "y") if k in entry}
            down = {"type": "mouse", "press": "down", **fields}
            up = {"type": "mouse", "press": "up", **fields}
        case "tap":
            fields = {k: entry[k] for k in ("key",) if k in entry}
            down = {"type": "key", "press": "down", **fields}
            up = {"type": "key", "press": "up", **fields}
        case _:
            return [Command.from_dict(entry)]

    # Build the expanded commands through from_dict, so they get the same checks
    hold = {"type": "wait", "duration": entry.get("hold", DEFAULT_HOLD_MS)}
    return [Command.from_dict(part) for part in (down, hold, up)]


def _press_type(entry):
    press = entry["press"]
    if press not in ("down", "up"):
        raise ValueError(f"press must be 'down' or 'up', not {press!r}")
    return PressType[press.upper()]