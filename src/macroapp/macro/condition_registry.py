"""Every condition a macro file can name, by its "condition" name.

Kept apart from conditions.py and logical_operations.py because it needs both,
and "and" / "or" / "not" need condition_from_entry to build their parts.
"""
from macroapp.macro.conditions import Condition, FindText, ReadNumber, ReadText
from macroapp.macro.logical_operations import ConditionAnd, ConditionNot, ConditionOr
from macroapp.macro.value_conditions import Compare, IsTrue, TextVisible

# Register new Condition classes here; each builds itself with from_entry.
CONDITIONS = {
    "always": Condition,           # met straight away
    "button_visible": FindText,    # needs "screen" and "button"
    "text_visible": TextVisible,   # "text": R, and "screen" (optional)
    "number": ReadNumber,          # needs "screen", "area", "op" (== != < <= > >=), "value"
    "text": ReadText,              # needs "screen", "area", "op" (contains, equals), "value"
    "compare": Compare,            # "of": [R, R] (see reporter.py), "op" (== != < <= > >=)
    "and": ConditionAnd,           # "of": [C, C]
    "or": ConditionOr,             # "of": [C, C]
    "not": ConditionNot,           # "of": C
}


def condition_from_entry(entry, game=None):
    """Creates the Condition an entry names in "condition", e.g.
    {"condition": "button_visible", "screen": "lobby", "button": "play"}. A variable
    is one too, {"reporter": "var", "name": N}: met if it's true.

    Raises ValueError if it's unknown or its settings are wrong.
    """
    if not isinstance(entry, dict):
        raise ValueError(f'expected a condition like {{"condition": ...}}, got {entry!r}')
    if "condition" not in entry and entry.get("reporter") == "var":
        return IsTrue.from_entry(entry, game)
    name = entry.get("condition")
    if name not in CONDITIONS:
        raise ValueError(f"unknown condition {name!r}, expected one of {list(CONDITIONS)}")
    return CONDITIONS[name].from_entry(entry, game)
