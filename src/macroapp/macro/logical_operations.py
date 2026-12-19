from macroapp.macro.conditions import Condition


def _parse(entry, game):
    """Builds a child condition. Imported here, not at the top, because the
    registry imports this file: importing it at the top would be a loop."""
    from macroapp.macro.condition_registry import condition_from_entry
    return condition_from_entry(entry, game)


def _two_parts(entry, game):
    """The two child conditions of an "and" or "or": {"of": [C, C]}."""
    parts = entry.get("of")
    if not isinstance(parts, list) or len(parts) != 2:
        raise ValueError(f'"{entry.get("condition")}" needs "of": a list of two conditions')
    return _parse(parts[0], game), _parse(parts[1], game)


class ConditionAnd(Condition):
    def __init__(self, ca, cb):
        super().__init__()
        self.left = ca
        self.right = cb

    @classmethod
    def from_entry(cls, entry, game):
        return cls(*_two_parts(entry, game))

    def is_met(self, variables=None):
        return self.left.is_met(variables) and self.right.is_met(variables)

    def __str__(self):
        return f"({self.left} and {self.right})"


class ConditionOr(Condition):
    def __init__(self, ca, cb):
        super().__init__()
        self.left = ca
        self.right = cb

    @classmethod
    def from_entry(cls, entry, game):
        return cls(*_two_parts(entry, game))

    def is_met(self, variables=None):
        return self.left.is_met(variables) or self.right.is_met(variables)

    def __str__(self):
        return f"({self.left} or {self.right})"


class ConditionNot(Condition):
    def __init__(self, c):
        super().__init__()
        self.cond = c

    @classmethod
    def from_entry(cls, entry, game):
        part = entry.get("of")
        if not isinstance(part, dict):
            raise ValueError('"not" needs "of": one condition')
        return cls(_parse(part, game))

    def is_met(self, variables=None):
        return not self.cond.is_met(variables)

    def __str__(self):
        return f"not {self.cond}"
