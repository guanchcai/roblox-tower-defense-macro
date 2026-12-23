"""Turns a macro file (a tree of blocks) into the flat list of commands the
player runs.

Blocks, besides everything commands_from_dict accepts:
    {"type": "run",          "macro": "lobby_to_dungeon"}
    {"type": "if",           "condition": C, "then": [...], "else": [...]}   ("else" optional)
    {"type": "repeat_until", "condition": C, "do": [...]}
    {"type": "forever",      "do": [...]}       until a stop (or the player's) ends it; an
                                                 empty one waits, so the file's events can happen
    {"type": "screen",       "screen": "lobby", "do": [...]}
    {"type": "setting",      "kind": "number", "name": "money", "default": 500}   (see settings.py)
    {"type": "event",        "condition": C, "do": [...]}      only at the top of a file
    {"type": "use_events",   "macro": "shared/disconnected"}  only at the top of a file
    {"type": "stop"}
    {"type": "log",          "message": "..." or R}   a line in the app's log, under Roblox
Nothing can come after a forever or a stop in the same list: it would never play.
    {"type": "note",         "text": "..."}       a note for whoever reads it; does nothing
    {"type": "made_at",      "size": "1963x1053"}  the window size its positions are
                                                   pixels of; only at the top of a file

Any entry can also have a "comment", which does nothing either.

Macros can be in folders. The macro a run names is looked for in the folder of
the file it's in, then in each folder above it up to the game's: a macro in
"summer/" runs "summer/round" for "round", and its own copy of
"summer/shared/reconnect" before the game's "shared/reconnect".

A macro with positions in pixels (see has_positions) only lines up while Roblox
is the size it was made at, so the app saves that size with it as "made_at".
One without is flexible: it plays at whatever size Roblox is, as buttons and
text are looked for. A flexible macro running one with a size plays at that
size (see made_at); only two with different sizes can't play together.
Reading areas are drawn per size too, so a macro only plays at a size where
the areas it reads are all drawn (see readables_used, and Macro.fit_roblox).

C is a condition object, e.g. {"condition": "button_visible", "screen": "lobby",
"button": "play"} (see condition_registry). repeat_until checks C before each
pass, so if it's met straight away the body never runs.

screen saves writing "screen" over and over: a button or readable inside its
"do" with no "screen" of its own is on that screen. It only groups: its
commands are compiled in its place.

event plays its "do" whenever C is met while its file is playing, interrupting
what the file was doing, which then carries on. stop leaves the file it's in (in
an event: the event's file), and what ran that file carries on. A file with
either becomes one MACRO command; see player.py for how events are checked.
use_events puts another file's events in this one, as if they were written
here, so events can be shared; that file should have nothing but events.

Other blocks become jumps, which count from themselves, so a compiled block works
wherever it ends up in the list:

    if C then [T] else [E]              repeat_until C do [B]
    +0      JumpIfNot C  -> +len(T)+2   +0      JumpIfNot (not C) -> +len(B)+2
    +1      T...                        +1      B...
    +len(T)+1  Jump      -> +len(E)+1   +len(B)+1  Jump -> -(len(B)+1)
            E...
                                        forever do [B]
                                        +0      B...
                                        +len(B) Jump -> -len(B)
"""
import json
from dataclasses import replace
from pathlib import PurePosixPath

from macroapp.macro.command import (DEFAULT_FIND_MS, Command, CommandType, Event, Jump, JumpIfNot,
                                    MacroBody, SetVar, StopMacro, WaitCommand, commands_from_dict,
                                    log_commands)
from macroapp.macro.condition_registry import condition_from_entry
from macroapp.macro.logical_operations import ConditionNot
from macroapp.macro.settings import load_picked, setting_from_entry


class _Located(ValueError):
    """An error whose message already says which file and command it's in."""


def compile_file(game_folder, name, chain=()):
    """Loads game_folder/<name>.json and returns its commands.

    `name` is relative to the game folder ("lobby" or "dungeon1/place_towers").
    `chain` is the files being compiled above this one (through "run"), to
    catch loops. Raises ValueError saying which file and command is at fault.
    """
    if name in chain:
        raise ValueError(f"loop: {' > '.join([*chain, name])}")

    path = game_folder / f"{name}.json"
    try:
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)
    except FileNotFoundError:
        raise ValueError(f"no macro called {name!r}") from None
    except json.JSONDecodeError as error:
        raise ValueError(f"{name} isn't valid JSON: {error}") from None
    if not isinstance(entries, list):
        raise ValueError(f"{name} should be a list of commands")

    compiled = compile_block(entries, game_folder, name, [*chain, name])
    commands = [command for command in compiled if command.type != CommandType.EVENT]
    events = [command.info for command in compiled if command.type == CommandType.EVENT]
    if events or any(command.type == CommandType.STOP for command in commands):
        return [Command(CommandType.MACRO, MacroBody(commands, events))]
    return commands


def find_macro(game_folder, name, beside):
    """The file, from the game folder, that a run of `name` in file `beside`
    means (see the top of this file). `name` itself if there's none, for
    compile_file to say so."""
    here = PurePosixPath(beside).parent
    for folder in (here, *here.parents):
        found = (folder / name).as_posix()
        if (game_folder / f"{found}.json").is_file():
            return found
    return name


def made_at(game_folder, name):
    """The window size ("1963x1053") macro `name` plays at: the one it, or a
    macro it runs or uses the events of, is made at. Flexible macros (no
    "made_at") don't count. None if none has one: it plays at any size.
    Raises ValueError if two are made at different sizes."""
    sizes = {}  # size: the first macro made at it
    for macro, entries in _files(game_folder, name):
        for entry in entries:
            if isinstance(entry, dict) and entry.get("type") == "made_at":
                sizes.setdefault(entry.get("size"), macro)
    if len(sizes) > 1:
        (first, by), (second, other) = list(sizes.items())[:2]
        raise ValueError(f"{by} is made at {first} but {other} at {second}: macros that play "
                         f"together have to be made at the same window size")
    return next(iter(sizes), None)


def readables_used(game_folder, name):
    """The reading areas, as (screen, area), that macro `name` and the macros it
    runs or uses the events of read."""
    used = set()

    def look(value, screen):
        if isinstance(value, list):
            for item in value:
                look(item, screen)
        elif isinstance(value, dict):
            if value.get("type") == "screen":  # its "do" is on its screen (see _on_screen)
                screen = value.get("screen")
            if isinstance(value.get("area"), str) and value.get("screen", screen):
                used.add((value.get("screen", screen), value["area"]))
            for item in value.values():
                look(item, screen)

    for _, entries in _files(game_folder, name):
        look(entries, None)
    return sorted(used)


def _files(game_folder, name, seen=None):
    """(name, entries) of macro `name` and of every macro it runs or uses the
    events of, each once. Ones that won't load are left out: compile_file
    says what's wrong with them."""
    seen = set() if seen is None else seen
    if name in seen:
        return
    seen.add(name)
    try:
        entries = json.loads((game_folder / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(entries, list):
        return
    yield name, entries
    for other in _macros_named(entries):
        yield from _files(game_folder, find_macro(game_folder, other, name), seen)


def _macros_named(value):
    """The macros the "run" and "use_events" anywhere in `value` name."""
    if isinstance(value, list):
        return [name for item in value for name in _macros_named(item)]
    if not isinstance(value, dict):
        return []
    named = [value["macro"]] if value.get("type") in ("run", "use_events") and \
        isinstance(value.get("macro"), str) and value["macro"] else []
    return named + _macros_named(list(value.values()))


def has_positions(value):
    """Whether macro entries have a position in pixels: a click or mouse at
    "x", "y", or a position value like [100, 200] (also an offset added to one)."""
    if isinstance(value, list):
        if len(value) == 2 and all(isinstance(n, (int, float)) and not isinstance(n, bool) for n in value):
            return True
        return any(has_positions(item) for item in value)
    if isinstance(value, dict):
        if value.get("type") in ("click", "mouse") and ("x" in value or "y" in value):
            return True
        # "of" is a list of values, not one: [3, 4] there adds two numbers
        return any(any(has_positions(i) for i in item) if key == "of" and isinstance(item, list)
                   else has_positions(item) for key, item in value.items())
    return False


def _is_size(size):
    width, _, height = size.partition("x") if isinstance(size, str) else ("", "", "")
    return width.isdigit() and height.isdigit()


# Blocks that end the list they're in, and why
ENDS = {"forever": "it never ends", "stop": "it ends the macro"}


def compile_block(entries, game_folder, name, chain, path=""):
    """The commands for a list of entries from file `name`.

    `path` is where the list is in the file ("" for the top, "2.then" for the
    "then" of command 2), for error messages like "main, command 2.then[0]: ...".
    """
    commands = []
    for i, entry in enumerate(entries):
        where = f"{path}[{i}]" if path else str(i)
        try:
            kind = entry.get("type") if isinstance(entry, dict) else None
            if kind in ENDS and i < len(entries) - 1:
                raise ValueError(f'nothing can come after "{kind}": {ENDS[kind]}')
            commands.extend(_compile_entry(entry, game_folder, name, chain, where))
        except _Located:
            raise  # from a block inside this one: it already says where
        except ValueError as error:
            is_run = isinstance(entry, dict) and entry.get("type") in ("run", "use_events")
            # a run's own file and command are already in the message
            shown = "" if is_run else f" ({entry!r})"
            raise _Located(f"{name}, command {where}{shown}: {error}") from None
    return commands


def _compile_entry(entry, game_folder, name, chain, where):
    if not isinstance(entry, dict):
        raise ValueError(f"expected an object like {{\"type\": ...}}, got {entry!r}")
    game = game_folder.name

    match entry.get("type"):
        case "run":
            return _compile_other(entry, game_folder, name, chain)

        case "use_events":
            if "." in where:
                raise ValueError('"use_events" goes at the top of a file, not inside another block')
            other = _compile_other(entry, game_folder, name, chain)
            body = other[0].info if len(other) == 1 and other[0].type == CommandType.MACRO else None
            if body is None or body.commands or not body.events:
                raise ValueError(f"{entry['macro']} should have nothing but events to be used like this")
            found = find_macro(game_folder, entry["macro"], name)
            return [Command(CommandType.EVENT, replace(event, source=event.source or f"{found}#{i}"))
                    for i, event in enumerate(body.events)]

        case "if":
            condition = _condition(entry, game)
            then_commands = _block(entry, "then", game_folder, name, chain, where)
            else_commands = _block(entry, "else", game_folder, name, chain, where, optional=True)
            if not else_commands:
                return [_jump_if_not(len(then_commands) + 1, condition), *then_commands]
            return [_jump_if_not(len(then_commands) + 2, condition), *then_commands,
                    _jump(len(else_commands) + 1), *else_commands]

        case "forever":
            # empty: wait instead, or it would jump to itself as fast as it can
            do_commands = _block(entry, "do", game_folder, name, chain, where) or [_idle()]
            return [*do_commands, _jump(-len(do_commands))]

        case "screen":
            screen = entry.get("screen")
            if not isinstance(screen, str) or not screen:
                raise ValueError('"screen" needs "screen": the name of the screen')
            inside = {**entry, "do": _on_screen(entry.get("do"), screen)}
            return _block(inside, "do", game_folder, name, chain, where)

        case "setting":
            variable, value = setting_from_entry(entry, load_picked(game).get(name, {}))
            return [Command(CommandType.SET, SetVar(variable, value, DEFAULT_FIND_MS))]

        case "repeat_until":
            condition = _condition(entry, game)
            do_commands = _block(entry, "do", game_folder, name, chain, where)
            return [_jump_if_not(len(do_commands) + 2, ConditionNot(condition)), *do_commands,
                    _jump(-(len(do_commands) + 1))]

        case "event":
            if "." in where:
                raise ValueError('an "event" goes at the top of a file, not inside another block')
            return [Command(CommandType.EVENT, Event(
                _condition(entry, game), _block(entry, "do", game_folder, name, chain, where)))]

        case "stop":
            return [Command(CommandType.STOP, StopMacro())]

        case "note":
            return []

        case "log":
            first, *rest = log_commands(entry, game, name)
            return [first, *(replace(command, joined=True) for command in rest)]

        case "made_at":
            if "." in where:
                raise ValueError('"made_at" goes at the top of a file, not inside another block')
            if not _is_size(entry.get("size")):
                raise ValueError('"made_at" needs "size": the window size, like "1920x1080"')
            return []

        case _:
            first, *rest = commands_from_dict(entry, game)
            return [first, *(replace(command, joined=True) for command in rest)]


def _compile_other(entry, game_folder, name, chain):
    """The commands of the file a "run" or "use_events" names."""
    other = entry.get("macro")
    if not isinstance(other, str) or not other:
        raise ValueError(f'"{entry["type"]}" needs a "macro" naming another macro')
    try:
        return compile_file(game_folder, find_macro(game_folder, other, name), chain)
    except ValueError as error:
        # plain ValueError, so compile_block adds where this entry is
        raise ValueError(str(error)) from None


def _condition(entry, game):
    condition = entry.get("condition")
    if not isinstance(condition, dict):
        raise ValueError(f'"{entry["type"]}" needs "condition": an object like '
                         f'{{"condition": "button_visible", ...}}')
    return condition_from_entry(condition, game)


def _block(entry, key, game_folder, name, chain, where, optional=False):
    """Compiles the list in entry[key] ("then", "else" or "do")."""
    entries = entry.get(key, [] if optional else None)
    if not isinstance(entries, list):
        raise ValueError(f'"{entry["type"]}" needs "{key}": a list of commands')
    return compile_block(entries, game_folder, name, chain, f"{where}.{key}")


def _on_screen(value, screen):
    """A copy of `value` where every button or readable with no "screen" is on
    `screen`. Screen blocks inside it keep their own."""
    if isinstance(value, list):
        return [_on_screen(item, screen) for item in value]
    if not isinstance(value, dict) or value.get("type") == "screen":
        return value
    value = {key: _on_screen(item, screen) for key, item in value.items()}
    named = "button" in value or "area" in value or value.get("condition") == "text_visible"
    if named and "screen" not in value:
        value["screen"] = screen
    return value


IDLE_MS = 100  # how long an empty forever waits each time round


def _idle():
    return Command(CommandType.WAIT, WaitCommand(IDLE_MS))


def _jump(offset):
    return Command(CommandType.JUMP, Jump(offset))


def _jump_if_not(offset, condition):
    return Command(CommandType.JUMP_IF_NOT, JumpIfNot(offset, condition))
