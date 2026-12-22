"""Turns a macro file (a tree of blocks) into the flat list of commands the
player runs.

Blocks, besides everything commands_from_dict accepts:
    {"type": "run",          "macro": "lobby_to_dungeon"}
    {"type": "if",           "condition": C, "then": [...], "else": [...]}   ("else" optional)
    {"type": "repeat_until", "condition": C, "do": [...]}
    {"type": "screen",       "screen": "lobby", "do": [...]}
    {"type": "setting",      "kind": "number", "name": "money", "default": 500}   (see settings.py)
    {"type": "event",        "condition": C, "do": [...]}      only at the top of a file
    {"type": "stop"}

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

Other blocks become jumps, which count from themselves, so a compiled block works
wherever it ends up in the list:

    if C then [T] else [E]              repeat_until C do [B]
    +0      JumpIfNot C  -> +len(T)+2   +0      JumpIfNot (not C) -> +len(B)+2
    +1      T...                        +1      B...
    +len(T)+1  Jump      -> +len(E)+1   +len(B)+1  Jump -> -(len(B)+1)
            E...
"""
import json
from dataclasses import replace

from macroapp.macro.command import (DEFAULT_FIND_MS, Command, CommandType, Event, Jump, JumpIfNot,
                                    MacroBody, SetVar, StopMacro, commands_from_dict)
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


def compile_block(entries, game_folder, name, chain, path=""):
    """The commands for a list of entries from file `name`.

    `path` is where the list is in the file ("" for the top, "2.then" for the
    "then" of command 2), for error messages like "main, command 2.then[0]: ...".
    """
    commands = []
    for i, entry in enumerate(entries):
        where = f"{path}[{i}]" if path else str(i)
        try:
            commands.extend(_compile_entry(entry, game_folder, name, chain, where))
        except _Located:
            raise  # from a block inside this one: it already says where
        except ValueError as error:
            is_run = isinstance(entry, dict) and entry.get("type") == "run"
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
            other = entry.get("macro")
            if not isinstance(other, str) or not other:
                raise ValueError('"run" needs a "macro" naming the macro to run')
            try:
                return compile_file(game_folder, other, chain)
            except ValueError as error:
                # plain ValueError, so compile_block adds where this run is
                raise ValueError(str(error)) from None

        case "if":
            condition = _condition(entry, game)
            then_commands = _block(entry, "then", game_folder, name, chain, where)
            else_commands = _block(entry, "else", game_folder, name, chain, where, optional=True)
            if not else_commands:
                return [_jump_if_not(len(then_commands) + 1, condition), *then_commands]
            return [_jump_if_not(len(then_commands) + 2, condition), *then_commands,
                    _jump(len(else_commands) + 1), *else_commands]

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

        case _:
            first, *rest = commands_from_dict(entry, game)
            return [first, *(replace(command, joined=True) for command in rest)]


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


def _jump(offset):
    return Command(CommandType.JUMP, Jump(offset))


def _jump_if_not(offset, condition):
    return Command(CommandType.JUMP_IF_NOT, JumpIfNot(offset, condition))
