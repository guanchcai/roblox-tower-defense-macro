"""Reporters: blocks that give back a value, like Scratch's round blocks, for
the statements that take one (see command.commands_from_dict):
    click at (position_of "Captcha" + (0, 170))

In a macro file a reporter is a plain value or an object naming one:
    "abc"   12   [100, 200]   true                   constants: text, number, position, bool
    {"reporter": "read_text",   "screen": S, "area": A}   text: what a readable area says
    {"reporter": "read_number", "screen": S, "area": A}   number: the first number in it
    {"reporter": "position_of", "screen": S, "button": B} position: the middle of a button
    {"reporter": "position_of", "text": R}                position: the middle of text R
                                                              anywhere in the window
    {"reporter": "add", "of": [R, R]}                     number + number, position + position
    {"reporter": "var", "name": N}                        what "set" last stored in N

Positions are pixels from the top left of the inside of the Roblox window.

Each slot says which types it takes, and a reporter of the wrong type is an
error when the macro loads. A variable's type isn't known until it's set, so
it fits any slot; a wrong one stops the macro when it plays instead.

A reporter is worked out when the statement using it plays. If something it
reads isn't there yet (no number, text not on screen) it raises NotFound, and
the player tries the whole value again until it's found or the statement's
"wait_duration" runs out, like click_text. Any other error stops the macro.
"""
from enum import Enum, auto

from macroapp.macro.conditions import (FindText, find_anywhere, first_number, read_readable,
                                       readable_from_entry, shared_reader)


class NotFound(ValueError):
    """What a reporter reads isn't on screen yet: the player tries again."""


class NotSet(ValueError):
    """A variable that has no value yet."""


class MTypes(Enum):
    NUMBER = auto()
    TEXT = auto()
    BOOL = auto()
    POSITION = auto()


class Reporter:
    kind = None  # the MType it gives back; None for a variable: not known until it plays

    @classmethod
    def from_entry(cls, entry, game):
        raise NotImplementedError

    def report(self, variables):
        """Works out the value now. Runs on a worker thread, so it may read
        the screen. `variables` is a copy of the macro's variables."""
        raise NotImplementedError


class Constant(Reporter):
    def __init__(self, value, kind):
        self.value = value
        self.kind = kind

    def report(self, variables):
        return self.value


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _constant(entry):
    """A Constant if `entry` is a plain value, else None."""
    if isinstance(entry, bool):
        return Constant(entry, MTypes.BOOL)
    if _is_number(entry):
        return Constant(entry, MTypes.NUMBER)
    if isinstance(entry, str):
        return Constant(entry, MTypes.TEXT)
    if isinstance(entry, list) and len(entry) == 2 and all(map(_is_number, entry)):
        return Constant(tuple(entry), MTypes.POSITION)
    return None


class Variable(Reporter):
    def __init__(self, name):
        self.name = name

    @classmethod
    def from_entry(cls, entry, game):
        return cls(variable_name(entry, "var"))

    def report(self, variables):
        if self.name not in variables:
            raise NotSet(f"variable {self.name!r} hasn't been set")
        return variables[self.name]


class Add(Reporter):
    ADDABLE = (MTypes.NUMBER, MTypes.POSITION)

    def __init__(self, left, right):
        self.left = left
        self.right = right
        self.kind = left.kind or right.kind

    @classmethod
    def from_entry(cls, entry, game):
        parts = entry.get("of")
        if not isinstance(parts, list) or len(parts) != 2:
            raise ValueError('"add" needs "of": a list of two values')
        left = reporter_from_entry(parts[0], game, cls.ADDABLE)
        # the right has to match the left, unless the left is a variable
        right = reporter_from_entry(parts[1], game, (left.kind,) if left.kind else cls.ADDABLE)
        return cls(left, right)

    def report(self, variables):
        a, b = self.left.report(variables), self.right.report(variables)
        if _is_number(a) and _is_number(b):
            return a + b
        if isinstance(a, tuple) and isinstance(b, tuple):
            return a[0] + b[0], a[1] + b[1]
        raise ValueError(f"can't add {a!r} and {b!r}")


class ReadTextOf(Reporter):
    """The text in one of the game's readables (see conditions.ReadArea), left to right."""
    kind = MTypes.TEXT

    def __init__(self, game, screen, area):
        self.game = game
        self.screen = screen
        self.area = area

    @classmethod
    def from_entry(cls, entry, game):
        return cls(game, *readable_from_entry(entry, game))

    def report(self, variables):
        boxes = read_readable(self.game, self.screen, self.area)
        if boxes is None:
            raise NotFound("Roblox isn't open")
        return " ".join(box.content for box in boxes)


class ReadNumberOf(ReadTextOf):
    """The first number in one of the game's readables ("1,250" is 1250)."""
    kind = MTypes.NUMBER

    def report(self, variables):
        text = super().report(variables)
        number = first_number(text)
        if number is None:
            raise NotFound(f"no number in {self.area!r} on screen {self.screen!r} "
                             f"(it read {text!r})")
        return number


class PositionOf(Reporter):
    """The middle of a button (looked for where it was last found, like
    click_text) or of any text (looked for in the whole window)."""
    kind = MTypes.POSITION

    def __init__(self, button=None, text=None):
        self.button = button  # a FindText
        self.text = text      # a text or number reporter

    @classmethod
    def from_entry(cls, entry, game):
        if "button" in entry:
            return cls(button=FindText.from_entry(entry, game))
        if "text" not in entry:
            raise ValueError('"position_of" needs a "screen" and a "button", or a "text"')
        shared_reader()  # start the OCR now, as FindText does
        return cls(text=reporter_from_entry(entry["text"], game, (MTypes.TEXT, MTypes.NUMBER)))

    def report(self, variables):
        if self.button is not None:
            if not self.button.is_met():
                raise NotFound(f"couldn't see {self.button}")
            return self.button.position
        text = str(self.text.report(variables))
        found = find_anywhere(text)
        if found is None:
            raise NotFound(f"couldn't see {text!r} on screen")
        return found


# Register new Reporter classes here; each builds itself with from_entry.
REPORTERS = {
    "read_text": ReadTextOf,
    "read_number": ReadNumberOf,
    "position_of": PositionOf,
    "add": Add,
    "var": Variable,
}


def reporter_from_entry(entry, game, wanted):
    """The Reporter for a value in a macro file: a plain value or an object
    like {"reporter": "read_text", ...}. `wanted` is the MTypes the slot
    takes. Raises ValueError if it's unknown, its settings are wrong or it's
    the wrong type."""
    reporter = _constant(entry)
    if reporter is None:
        name = entry.get("reporter") if isinstance(entry, dict) else None
        if name not in REPORTERS:
            raise ValueError(f'expected a value or a reporter like {{"reporter": ...}} '
                             f"(one of {list(REPORTERS)}), got {entry!r}")
        reporter = REPORTERS[name].from_entry(entry, game)
    if reporter.kind is not None and reporter.kind not in wanted:
        names = " or ".join(kind.name.lower() for kind in wanted)
        raise ValueError(f"{entry!r} is a {reporter.kind.name.lower()}, but this needs a {names}")
    return reporter


def variable_name(entry, kind):
    """The "name" of a "set" or "var" entry."""
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError(f'"{kind}" needs "name": the variable\'s name')
    return name
