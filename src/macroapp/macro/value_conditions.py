"""Conditions on values (see reporter.py), e.g. a variable or setting."""
from macroapp.macro.conditions import (Condition, ReadNumber, RememberedText, find_anywhere,
                                       shared_reader)
from macroapp.macro.reporter import (Constant, MTypes, NotFound, Variable, _is_number, reporter_from_entry)
from macroapp.vision.text_match import squash


class Compare(Condition):
    """Registered as "compare": {"condition": "compare", "of": [R, R], "op": ">="}.

    Both values are numbers, or both are text. Text can only be == or !=,
    ignoring case, spacing and punctuation. Not met while something a value
    reads isn't on screen.
    """
    OPS = ReadNumber.OPS
    TEXT_OPS = ("==", "!=")
    COMPARABLE = (MTypes.NUMBER, MTypes.TEXT)

    def __init__(self, left, op, right):
        super().__init__()
        self.left = left
        self.op = op
        self.right = right

    @classmethod
    def from_entry(cls, entry, game):
        op, parts = entry.get("op"), entry.get("of")
        if op not in cls.OPS:
            raise ValueError(f'"compare" needs "op": one of {list(cls.OPS)}, not {op!r}')
        if not isinstance(parts, list) or len(parts) != 2:
            raise ValueError('"compare" needs "of": a list of two values')
        left = reporter_from_entry(parts[0], game, cls.COMPARABLE)
        # the right has to match the left, unless the left is a variable
        right = reporter_from_entry(parts[1], game, (left.kind,) if left.kind else cls.COMPARABLE)
        if MTypes.TEXT in (left.kind, right.kind) and op not in cls.TEXT_OPS:
            raise ValueError(f"text can only be compared with == or !=, not {op!r}")
        return cls(left, op, right)

    def is_met(self, variables=None):
        try:
            a, b = self.left.report(variables or {}), self.right.report(variables or {})
        except NotFound:
            return False
        if _is_number(a) and _is_number(b):
            return self.OPS[self.op](a, b)
        if isinstance(a, str) and isinstance(b, str) and self.op in self.TEXT_OPS:
            return self.OPS[self.op](squash(a), squash(b))
        raise ValueError(f"can't compare {a!r} {self.op} {b!r}")


class TextVisible(Condition):
    """Registered as "text_visible": {"condition": "text_visible", "text": R}.
    Met while the text shows in the Roblox window. Once found, it's looked for
    where it was (see RememberedText). "screen" is optional, and keeps a text
    that's on several screens apart: a "screen" block fills it in.

    A text that's worked out, like a variable's, isn't remembered: each check
    reads the whole window, up to several seconds while it isn't there.
    """

    def __init__(self, text, remembered=None):
        super().__init__()
        self.text = text  # a text or number reporter
        self.remembered = remembered  # a RememberedText, if it's always the same text

    @classmethod
    def from_entry(cls, entry, game):
        text = reporter_from_entry(entry.get("text"), game, (MTypes.TEXT, MTypes.NUMBER))
        if isinstance(text, Constant) and not squash(str(text.value)):
            raise ValueError('"text_visible" needs "text": the text to look for')
        if not game:
            raise ValueError('"text_visible" needs to know the game (load it with Macro.load_commands)')
        shared_reader()  # start the OCR now, as FindText does
        if isinstance(text, Constant):
            return cls(text, RememberedText(game, entry.get("screen") or "", str(text.value)))
        return cls(text)

    def is_met(self, variables=None):
        if self.remembered is not None:
            return self.remembered.is_there()
        try:
            text = str(self.text.report(variables or {}))
        except NotFound:
            return False
        return bool(squash(text)) and find_anywhere(text) is not None

    def __str__(self):
        return f"text {self.remembered.text!r} on screen" if self.remembered else "text on screen"


class IsTrue(Condition):
    """A variable as a condition, {"reporter": "var", "name": N}: met if it's
    true, for a yes/no setting."""

    def __init__(self, variable):
        super().__init__()
        self.variable = variable

    @classmethod
    def from_entry(cls, entry, game):
        return cls(Variable.from_entry(entry, game))

    def is_met(self, variables=None):
        value = self.variable.report(variables or {})
        if not isinstance(value, bool):
            raise ValueError(f"variable {self.variable.name!r} should be yes or no, not {value!r}")
        return value

    def __str__(self):
        return f"variable {self.variable.name!r}"
