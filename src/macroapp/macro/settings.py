"""A macro's settings: variables whose value is picked without editing the macro.

In a macro file:
    {"type": "setting", "kind": "number", "name": "money to place", "default": 500}

sets the variable "money to place" when it plays, to the value picked for it,
or to "default" if none was. KINDS lists the kinds. Use it like any variable.

Picked values are kept out of the macro file, in data/settings/<game>.json:
    {"<macro file>": {"<setting>": value}}
"""
import json
import os

import macroapp.paths as paths
from macroapp.macro.reporter import MTypes, reporter_from_entry, variable_name

KINDS = {"number": MTypes.NUMBER, "text": MTypes.TEXT,
         "bool": MTypes.BOOL, "position": MTypes.POSITION}


def _path(game):
    return paths.SETTINGS_DIR / f"{game}.json"


def load_picked(game):
    """Every value picked for the game's macros: {macro: {setting: value}}."""
    path = _path(game)
    if not path.exists():
        return {}
    try:
        picked = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"settings/{path.name} isn't valid JSON: {error}") from None
    if not isinstance(picked, dict) or not all(isinstance(v, dict) for v in picked.values()):
        raise ValueError(f"settings/{path.name} should be {{macro: {{setting: value}}}}")
    return picked


def save_picked(game, picked):
    path = _path(game)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")  # swapped in, so a crash can't leave half a file
    temp.write_text(json.dumps(picked, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def setting_value(kind, value):
    """The reporter (a Constant) for a setting's value. Raises ValueError if
    it's not a plain value of that kind."""
    if kind not in KINDS:
        raise ValueError(f'a setting needs "kind": one of {list(KINDS)}, not {kind!r}')
    if isinstance(value, dict):
        raise ValueError(f"a setting should be a plain {kind}, not worked out from {value!r}")
    return reporter_from_entry(value, None, (KINDS[kind],))


def setting_from_entry(entry, picked):
    """The name and value (a Constant) of a "setting" entry. `picked` is its
    macro's picked values. One that no longer fits the kind is ignored."""
    name = variable_name(entry, "setting")
    default = setting_value(entry.get("kind"), entry.get("default"))
    if name in picked:
        try:
            return name, setting_value(entry["kind"], picked[name])
        except ValueError:
            pass
    return name, default
