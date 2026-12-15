class Condition:
    def __init__(self):
        pass

    def is_met(self):
        return True


# Names a wait_until command in a macro file can use as its "condition".
# Register new Condition classes here.
CONDITIONS = {
    "always": Condition,
}


def condition_from_name(name):
    """Creates the Condition registered as `name`. Raises ValueError if unknown."""
    if name not in CONDITIONS:
        raise ValueError(f"unknown condition {name!r}, expected one of {list(CONDITIONS)}")
    return CONDITIONS[name]()