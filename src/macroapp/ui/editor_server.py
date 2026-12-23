"""The app: web pages served to the browser, and the API they use.

Run with:
    python -m macroapp      (or python -m macroapp.ui.editor_server)

It opens the app page (ui/app/) in its own window: Roblox on the left, kept
there by ui/dock.py, and the macro files, their settings, and the block editor
(ui/editor/, at /editor/, made with Blockly) on the right. With --no-window it
only serves the pages, for a browser. The pages read and save the files in data/macros/<game>/
through this small API, and saving also compiles the file, so a mistake shows
straight away instead of when the macro plays:

    GET  /api/games                    ["anime_adventures", ...]
    POST /api/new_game                 body: {"name"}: makes its folder, with the "primitive"
                                       folder in it; answers like /api/games
    GET  /api/game?game=G              {"macros": [names], "folders": ["summer", "summer/shared"],
                                        "buttons": [[screen, name]], "readables": [[screen, name]]}
    GET  /api/macro?game=G&name=N      the file's list of entries
    GET  /api/script?game=G&name=N.py  {"text"}: a Python macro (see macroapp/script.py)
    POST /api/script?game=G&name=N.py  body: {"text"}. Saves it, then answers {"error": null,
                                       or a syntax error: {"line", "message"}}
    POST /api/macro?game=G&name=N      body: the entries. Saves them, then answers
                                       {"error": null or what's wrong, "commands": n}.
                                       One with positions is saved with the size it's made
                                       at: the one it had, or Roblox's now
    GET  /api/size?game=G&name=N       {"size": "WxH" it and what it runs are made at, or
                                       null for any size} (see compiler.made_at)
    GET  /api/users?game=G&name=N      the macros that run N or use its events (N "summer/":
                                       those outside the folder running macros in it)
    POST /api/rename?game=G&name=N     body: {"to": new name}. Moves it, and its picked
                                       settings; answers like /api/game
    POST /api/delete?game=G&name=N     moves it to data/trash/<game>/; answers like /api/game
    POST /api/new_folder?game=G        body: {"name": "summer/shared"}; answers like /api/game
    POST /api/rename_folder?game=G&name=F   body: {"to"}: moves it, its macros and their
                                       picked settings; answers like /api/game
    POST /api/delete_folder?game=G&name=F   moves it to the trash; answers like /api/game

The "primitive" folder is in every game, and can't be renamed or deleted.
Python macros are named with their ".py", block macros without ".json".

and to change what the game's memory (data/memory/<game>.json) knows:

    GET  /api/capture                  a picture of Roblox now, to draw a readable's box on:
                                       {"image": base64 PNG, "width": w, "height": h}
    GET  /api/window                   Roblox's size now: {"width": w, "height": h}, or nulls
    GET  /api/spots?game=G             where things are, per window size "WxH", relative
                                       to the window: {"positions": {size: {screen: {name:
                                       {x, y, w, h}}}}, "readables": the same}
    POST /api/button?game=G            body: {"screen", "name", "text"}
    POST /api/readable?game=G          body: {"screen", "name", "x", "y", "w", "h", "width",
                                       "height"}: the box, inside a captured window that size
    POST /api/forget?game=G            body: {"kind": "button" or "readable", "screen", "name"}
    POST /api/resize                   body: {"width", "height"}: resizes Roblox's inside to
                                       that, and answers the size it ended up
    POST /api/where?game=G             body: a list of position values, like "at" in a
                                       macro file. Answers [{"x", "y"} or {"error"}]

and the settings of macros (see macro/settings.py):

    GET  /api/settings?game=G&name=N   the settings of the macro and of those it runs:
                                       [{"macro", "name", "kind", "default", "value", "comment"}]
    GET  /api/global_settings?game=G   the same, for the macros in its "primitive" folder
    POST /api/settings?game=G          body: [{"macro", "name", "kind", "value"}], the picked
                                       values; null goes back to the default

and the app's window:

    POST /api/dock                     body: {"x", "y", "width", "height", "behind"}: puts
                                       Roblox's inside there in the app's window, in front
                                       of it, or behind it if "behind". null lets it go
                                       -> {"docked", "full_screen": Roblox is in full
                                       screen, so it can't be put there}

and playing them (see ui_handler.py):

    POST /api/play?game=G&name=N       brings Roblox to the front and plays it
    POST /api/pause                    pauses or resumes it
    POST /api/stop
    GET  /api/status                   {"game", "name", "state", "seconds", "error"}
    GET  /api/log?after=ID             [{"id", "time", "file", "message"}]: what macros
                                       logged after line ID (see macroapp/log.py)

It only answers this computer, and only to its own pages (see _allowed).
"""
import base64
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from macroapp import log
from macroapp.game_profile import GameProfile
from macroapp.macro.command import every_command
from macroapp.macro.compiler import compile_file, find_macro, has_positions, made_at
from macroapp.macro.settings import load_picked, save_picked, setting_from_entry, setting_value
from macroapp.paths import MACROS_DIR, TRASH_DIR
from macroapp.vision.area import Area, AreaType

PAGES = {"": Path(__file__).parent / "app", "editor": Path(__file__).parent / "editor"}  # by address
PRIMITIVE = "primitive/"  # macros whose settings are global: picked once, for every macro running them
PORT = 8765  # another free one is used if it's taken
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
TITLE = "Macro app"  # the app window's
LINE_WIDTH = 100  # saved files put a list or object on one line if it fits


def games():
    if not MACROS_DIR.is_dir():
        return []
    return sorted(path.name for path in MACROS_DIR.iterdir() if path.is_dir())


def _game_folder(game):
    if game not in games():
        raise LookupError(f"no game called {game!r}")
    return MACROS_DIR / game


def new_game(body):
    name = body.get("name") if isinstance(body, dict) else None
    name = name.strip() if isinstance(name, str) else ""
    if not name or name.startswith(".") or any(c in name for c in '/\\:*?"<>|'):
        raise ValueError('give the game a name, without / \\ : * ? " < > |')
    if name in games():
        raise ValueError(f"there's already a game called {name}")
    (MACROS_DIR / name / PRIMITIVE).mkdir(parents=True)
    return games()


def is_script(name):
    return name.endswith(".py")


def macro_names(game):
    """The game's macros, as paths from its folder: "lobby", "summer/main", "tools/farm.py"."""
    folder = _game_folder(game)
    blocks = [path.relative_to(folder).with_suffix("").as_posix() for path in folder.rglob("*.json")]
    scripts = [path.relative_to(folder).as_posix() for path in folder.rglob("*.py")
               if "__pycache__" not in path.parts]
    return sorted(blocks + scripts)


def folder_names(game):
    """The game's folders, empty ones too: "primitive", "summer", "summer/shared"."""
    folder = _game_folder(game)
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*")
                  if path.is_dir() and "__pycache__" not in path.parts)


def game_info(game):
    """The game's macros and folders, and the buttons and readables its memory knows."""
    (_game_folder(game) / PRIMITIVE).mkdir(exist_ok=True)  # every game has one
    macros = macro_names(game)
    profile = GameProfile.load(game)
    buttons = [[screen, name] for screen, names in profile.buttons.items() for name in names]
    readables = sorted({(screen, name) for screens in profile.readables.values()
                        for screen, names in screens.items() for name in names})
    return {"macros": macros, "folders": folder_names(game), "buttons": buttons,
            "readables": [list(pair) for pair in readables]}


def _macro_path(game, name):
    folder = _game_folder(game).resolve()
    path = (folder / (name if is_script(name) else f"{name}.json")).resolve()
    if not name or not path.is_relative_to(folder):
        raise LookupError(f"{name!r} isn't a macro name")
    return path


def _blocks_path(game, name):
    if is_script(name):
        raise ValueError(f"{name} is a Python macro, not blocks")
    return _macro_path(game, name)


def load_macro(game, name):
    path = _blocks_path(game, name)
    if not path.is_file():
        raise LookupError(f"no macro called {name!r} in {game}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_script(game, name):
    path = _script_path(game, name)
    if not path.is_file():
        raise LookupError(f"no macro called {name!r} in {game}")
    return {"text": path.read_text(encoding="utf-8")}


def save_script(game, name, body):
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str):
        raise ValueError('send {"text": the script}')
    path = _script_path(game, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    try:
        compile(text, name, "exec")
    except SyntaxError as error:
        return {"error": {"line": error.lineno, "message": error.msg}}
    return {"error": None}


def _script_path(game, name):
    if not is_script(name):
        raise LookupError(f"{name!r} isn't a Python macro: its name ends in .py")
    return _macro_path(game, name)


def save_macro(game, name, entries):
    """Writes the macro, then compiles it to see if it would play. One with
    positions in pixels is saved with the window size it's made at: the one it
    says, or had, or Roblox's now. One without is made at any size."""
    if not isinstance(entries, list):
        raise ValueError("a macro should be a list of commands")
    path = _blocks_path(game, name)
    is_size = lambda entry: isinstance(entry, dict) and entry.get("type") == "made_at"
    sizes = [entry.get("size") for entry in entries if is_size(entry)]
    entries = [entry for entry in entries if not is_size(entry)]
    unsized = None
    if has_positions(entries):
        if not sizes and path.is_file():
            sizes = [entry.get("size") for entry in load_macro(game, name) if is_size(entry)]
        now = window_size()
        size = sizes[0] if sizes else now["width"] and f"{now['width']}x{now['height']}"
        if size:
            entries.append({"type": "made_at", "size": size})  # last: errors count entries
        else:
            unsized = ("it has positions in pixels, but Roblox isn't open to say which window "
                       "size they're of: open Roblox and save it again")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_json(entries, expand=True) + "\n", encoding="utf-8", newline="\n")
    try:
        commands = compile_file(MACROS_DIR / game, name)
        size = made_at(MACROS_DIR / game, name)
    except ValueError as error:
        return {"error": str(error), "commands": None, "size": None}
    return {"error": unsized, "commands": sum(1 for _ in every_command(commands)), "size": size}


def macro_size(game, name):
    """The window size the macro and what it runs are made at, or None for any."""
    _game_folder(game)
    if is_script(name):
        return {"size": None}
    return {"size": made_at(MACROS_DIR / game, name)}


def users(game, name):
    """The macros that run `name` or use its events. For a folder ("summer/"):
    the macros outside it that run ones in it."""
    folder = _game_folder(game)
    names = [macro for macro in macro_names(game) if not is_script(macro)]  # scripts run no macros
    targets = {macro for macro in names if macro.startswith(name)} if name.endswith("/") else {name}

    def names_it(macro, value):
        if isinstance(value, list):
            return any(names_it(macro, item) for item in value)
        if not isinstance(value, dict):
            return False
        other = value.get("macro")
        if value.get("type") in ("run", "use_events") and isinstance(other, str) and other:
            if find_macro(folder, other, macro) in targets:
                return True
        return any(names_it(macro, item) for item in value.values())

    found = []
    for macro in names:
        try:
            if macro not in targets and names_it(macro, load_macro(game, macro)):
                found.append(macro)
        except ValueError:  # not valid JSON: it can't run anything
            pass
    return found


def _new_name(body):
    to = body.get("to") if isinstance(body, dict) else None
    if not isinstance(to, str) or not to.strip(" /"):
        raise ValueError("give it a new name")
    return to.strip(" /")


def _to_trash(game, path, name, suffix=""):
    """Moves a macro or folder to data/trash/<game>/, with the time in its name."""
    trash = TRASH_DIR / game / f"{name} {time.strftime('%Y-%m-%d %H.%M.%S')}{suffix}"
    trash.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, trash)


def rename_macro(game, name, body):
    to = _new_name(body)
    if is_script(name) != is_script(to):
        raise ValueError("a Python macro's name ends in .py, a block macro's doesn't")
    old, new = _macro_path(game, name), _macro_path(game, to)
    if not old.is_file():
        raise LookupError(f"no macro called {name!r} in {game}")
    if new.exists():
        raise ValueError(f"there's already a macro called {to}")
    new.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old, new)
    _move_picked(game, lambda macro: to if macro == name else macro)
    return game_info(game)


def delete_macro(game, name):
    path = _macro_path(game, name)
    if not path.is_file():
        raise LookupError(f"no macro called {name!r} in {game}")
    _to_trash(game, path, name.removesuffix(".py"), ".py" if is_script(name) else ".json")
    return game_info(game)


def _folder_path(game, name):
    folder = _game_folder(game).resolve()
    path = (folder / name).resolve()
    if not name.strip(" /") or path == folder or not path.is_relative_to(folder):
        raise LookupError(f"{name!r} isn't a folder name")
    return path


def _keep_primitive(name, doing):
    if name.strip(" /") == PRIMITIVE.rstrip("/"):
        raise ValueError(f"the \"primitive\" folder can't be {doing}: the settings of its "
                         f"macros are the game's global settings")


def new_folder(game, body):
    name = body.get("name") if isinstance(body, dict) else None
    if not isinstance(name, str):
        raise ValueError("give the folder a name")
    name = name.strip(" /")
    path = _folder_path(game, name)
    if path.exists():
        raise ValueError(f"there's already a folder called {name}")
    path.mkdir(parents=True)
    return game_info(game)


def rename_folder(game, name, body):
    _keep_primitive(name, "renamed")
    to = _new_name(body)
    old, new = _folder_path(game, name), _folder_path(game, to)
    if not old.is_dir():
        raise LookupError(f"no folder called {name!r} in {game}")
    if new.exists():
        raise ValueError(f"there's already a folder called {to}")
    if new.is_relative_to(old):
        raise ValueError("a folder can't go inside itself")
    new.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old, new)
    inside = f"{name.strip(' /')}/"
    _move_picked(game, lambda macro: f"{to}/{macro[len(inside):]}" if macro.startswith(inside) else macro)
    return game_info(game)


def delete_folder(game, name):
    _keep_primitive(name, "deleted")
    path = _folder_path(game, name)
    if not path.is_dir():
        raise LookupError(f"no folder called {name!r} in {game}")
    _to_trash(game, path, name.strip(" /"))
    return game_info(game)


def _move_picked(game, renamed):
    """Keeps the picked settings with their macros: `renamed` gives a macro's new name."""
    picked = load_picked(game)
    moved = {renamed(macro): values for macro, values in picked.items()}
    if moved != picked:
        save_picked(game, moved)


def settings(game, name):
    """The settings in a macro and in those it runs, in the order they play."""
    folder = _game_folder(game)
    if is_script(name):
        return []
    picked = load_picked(game)
    found, opened = {}, set()

    def look(macro, value):
        if isinstance(value, list):
            for item in value:
                look(macro, item)
        elif isinstance(value, dict) and value.get("type") == "setting":
            setting, now = setting_from_entry(value, picked.get(macro, {}))
            found.setdefault((macro, setting), {
                "macro": macro, "name": setting, "kind": value["kind"], "default": value["default"],
                "value": now.value, "comment": value.get("comment", "")})
        elif isinstance(value, dict) and value.get("type") in ("run", "use_events"):
            if isinstance(value.get("macro"), str) and value["macro"]:
                look_in(find_macro(folder, value["macro"], macro))
        elif isinstance(value, dict):
            look(macro, list(value.values()))

    def look_in(macro):
        if macro not in opened:
            opened.add(macro)
            try:
                entries = load_macro(game, macro)
            except LookupError:
                if macro == name:
                    raise
                return  # a run of a macro that isn't there: saving it says so
            look(macro, entries)

    look_in(name)
    return list(found.values())


def global_settings(game):
    """The settings of the macros in the game's primitive folder: picked once,
    they're used by every macro that runs those."""
    found = {}
    for name in macro_names(game):
        if name.startswith(PRIMITIVE):
            for setting in settings(game, name):
                if setting["macro"].startswith(PRIMITIVE):
                    found.setdefault((setting["macro"], setting["name"]), setting)
    return list(found.values())


def save_settings(game, body):
    if not isinstance(body, list) or not all(isinstance(item, dict) for item in body):
        raise ValueError("send a list of settings")
    picked = load_picked(game)
    for item in body:
        macro, name = item.get("macro"), item.get("name")
        load_macro(game, macro)  # it has to exist
        if not isinstance(name, str) or not name:
            raise ValueError("a setting needs a name")
        values = picked.setdefault(macro, {})
        if item.get("value") is None:
            values.pop(name, None)
        else:
            values[name] = setting_value(item.get("kind"), item["value"]).value
    save_picked(game, {macro: values for macro, values in picked.items() if values})
    return {"saved": len(body)}


def _screen_and_name(body):
    screen, name = body.get("screen"), body.get("name")
    for what, value in (("screen", screen), ("name", name)):
        if not isinstance(value, str) or not value.strip() or "/" in value:
            raise ValueError(f"the {what} should be some text without a /, not {value!r}")
    return screen.strip(), name.strip()


def add_button(game, body):
    """Adds a button (or changes its text), and answers game_info."""
    _game_folder(game)
    screen, name = _screen_and_name(body)
    profile = GameProfile.load(game)
    profile.add_button(screen, name, body.get("text"))
    profile.save()
    return game_info(game)


def add_readable(game, body):
    """Sets where a readable is read, for windows the size of the one it was
    drawn on, and answers game_info."""
    _game_folder(game)
    screen, name = _screen_and_name(body)
    try:
        x, y, w, h, width, height = (int(body[key]) for key in ("x", "y", "w", "h", "width", "height"))
    except (KeyError, TypeError, ValueError):
        raise ValueError("a readable needs x, y, w, h, width and height") from None
    if w <= 0 or h <= 0:
        raise ValueError("draw a box around where the value shows")
    window = Area("Roblox", 0, 0, width, height, AreaType.READABLE)
    profile = GameProfile.load(game)
    profile.set_readable(screen, name, Area(name, x, y, w, h, AreaType.READABLE), window)
    profile.save()
    return game_info(game)


def forget(game, body):
    """Removes a button or readable from the game's memory, and answers game_info."""
    _game_folder(game)
    screen, name = _screen_and_name(body)
    profile = GameProfile.load(game)
    match body.get("kind"):
        case "button":
            profile.remove_button(screen, name)
        case "readable":
            profile.remove_readable(screen, name)
        case other:
            raise ValueError(f'"kind" should be "button" or "readable", not {other!r}')
    profile.save()
    return game_info(game)


def spots(game):
    """Where the game's buttons were found and its readables are read."""
    _game_folder(game)
    profile = GameProfile.load(game)
    return {"positions": profile.positions, "readables": profile.readables}


def window_size():
    from macroapp.vision.roblox_window import get_roblox_area  # Windows only
    window = get_roblox_area()
    if window is None:
        return {"width": None, "height": None}
    return {"width": window.w, "height": window.h}


def resize(body):
    from macroapp.vision.roblox_window import resize_roblox  # Windows only
    try:
        width, height = int(body["width"]), int(body["height"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("resizing needs a width and a height") from None
    window = resize_roblox(width, height)
    if window is None:
        raise LookupError("couldn't see Roblox: is it open and not minimised?")
    return {"width": window.w, "height": window.h}


def capture():
    """A picture of the inside of the Roblox window, even if it's covered."""
    import cv2  # comes with rapidocr
    from macroapp.vision.roblox_window import capture_roblox  # Windows only
    captured = capture_roblox()
    if captured is None:
        raise LookupError("couldn't see Roblox: is it open and not minimised?")
    window, image = captured
    ok, png = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("couldn't turn the picture into a PNG")
    return {"image": base64.b64encode(png.tobytes()).decode(), "width": window.w, "height": window.h}


_dock = None  # the Dock, while the app's window is open


def dock(body):
    if _dock is not None:
        view = body and tuple(int(body[key]) for key in ("x", "y", "width", "height"))
        _dock.place(view, bool(body and body.get("behind")))
    return {"docked": _dock is not None, "full_screen": _dock is not None and _dock.full_screen}


_ui = None  # the UIHandler, made when a macro first plays


def ui():
    global _ui
    if _ui is None:
        from macroapp.ui.ui_handler import UIHandler  # starts the player
        _ui = UIHandler()
    return _ui


def play_status():
    if _ui is None:
        return {"game": None, "name": None, "state": "idle", "seconds": 0, "error": None}
    return _ui.status()


def where(game, entries):
    """Where position values (as a macro file has them) are in Roblox now,
    worked out as the macro does when it plays: a button or text is looked for
    on screen. Each is {"x", "y"}, or {"error"} if it can't be worked out (not
    on screen, a variable, a mistake)."""
    from macroapp.macro.reporter import MTypes, reporter_from_entry
    _game_folder(game)
    if not isinstance(entries, list):
        raise ValueError("send a list of positions")
    found = []
    for entry in entries:
        try:
            x, y = reporter_from_entry(entry, game, (MTypes.POSITION,)).report({})
            found.append({"x": x, "y": y})
        except ValueError as error:  # NotFound is one too
            found.append({"error": str(error)})
    return found


def format_json(value, indent=0, expand=False):
    """JSON with each list or object on one line if it fits in LINE_WIDTH,
    else one item per line, like the hand-written macro files."""
    flat = json.dumps(value, ensure_ascii=False)
    if not expand and (indent + len(flat) <= LINE_WIDTH or not isinstance(value, (list, dict))
                       or not value):
        return flat
    inner = " " * (indent + 4)
    if isinstance(value, list):
        items = [inner + format_json(item, indent + 4) for item in value]
        brackets = "[]"
    else:
        items = [f"{inner}{json.dumps(key)}: {format_json(item, indent + 4)}"
                 for key, item in value.items()]
        brackets = "{}"
    if not items:
        return brackets
    return brackets[0] + "\n" + ",\n".join(items) + "\n" + " " * indent + brackets[1]


class _File:
    """What to answer with: `data` of the kind its `suffix` says."""
    def __init__(self, suffix, data):
        self.suffix, self.data = suffix, data


class _Query(dict):
    """The ?key=value pairs of a request."""
    def __missing__(self, key):
        raise ValueError(f"missing ?{key}= in the address")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._answer(self._get)

    def do_POST(self):
        self._answer(self._post)

    def _get(self, path, query):
        match path:
            case "/api/games":
                return games()
            case "/api/game":
                return game_info(query["game"])
            case "/api/macro":
                return load_macro(query["game"], query["name"])
            case "/api/script":
                return load_script(query["game"], query["name"])
            case "/api/capture":
                return capture()
            case "/api/window":
                return window_size()
            case "/api/settings":
                return settings(query["game"], query["name"])
            case "/api/spots":
                return spots(query["game"])
            case "/api/size":
                return macro_size(query["game"], query["name"])
            case "/api/users":
                return users(query["game"], query["name"])
            case "/api/global_settings":
                return global_settings(query["game"])
            case "/api/status":
                return play_status()
            case "/api/log":
                return log.since(int(query.get("after", 0)))
        folder, _, name = path.lstrip("/").rpartition("/")  # "editor/convert.js"
        page = PAGES.get(folder)
        file = page / (name or "index.html") if page else None
        if file is None or not file.is_file():
            raise LookupError(f"nothing at {path}")
        return _File(file.suffix, file.read_bytes())

    def _post(self, path, query):
        # A form on another website can't send JSON, so this keeps them from saving files
        if self.headers.get("Content-Type") != "application/json":
            raise ValueError("send it as application/json")
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        match path:
            case "/api/macro":
                return save_macro(query["game"], query["name"], body)
            case "/api/script":
                return save_script(query["game"], query["name"], body)
            case "/api/button":
                return add_button(query["game"], body)
            case "/api/readable":
                return add_readable(query["game"], body)
            case "/api/forget":
                return forget(query["game"], body)
            case "/api/resize":
                return resize(body)
            case "/api/settings":
                return save_settings(query["game"], body)
            case "/api/where":
                return where(query["game"], body)
            case "/api/rename":
                return rename_macro(query["game"], query["name"], body)
            case "/api/delete":
                return delete_macro(query["game"], query["name"])
            case "/api/new_game":
                return new_game(body)
            case "/api/new_folder":
                return new_folder(query["game"], body)
            case "/api/rename_folder":
                return rename_folder(query["game"], query["name"], body)
            case "/api/delete_folder":
                return delete_folder(query["game"], query["name"])
            case "/api/play":
                return ui().play(query["game"], query["name"])
            case "/api/pause":
                return ui().pause()
            case "/api/stop":
                return ui().stop()
            case "/api/dock":
                return dock(body)
        raise LookupError(f"nothing at {path}")

    def _allowed(self):
        """Only pages from this server, by its own name: a website that points
        its own domain at 127.0.0.1 still sends that domain as the Host."""
        host = self.headers.get("Host", "")
        port = self.server.server_port
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _answer(self, handle):
        url = urlparse(self.path)
        query = _Query((key, values[0]) for key, values in parse_qs(url.query).items())
        try:
            if not self._allowed():
                raise PermissionError("only the app's pages can use this")
            body, status = handle(url.path, query), 200
        except LookupError as error:  # KeyError too: a missing ?game=, or an unknown button
            body, status = {"error": str(error.args[0]) if error.args else repr(error)}, 404
        except PermissionError as error:
            body, status = {"error": str(error)}, 403
        except (ValueError, OSError) as error:  # bad JSON, a bad profile, a file that won't save
            body, status = {"error": str(error)}, 400
        except Exception as error:  # e.g. the OCR failing to start while checking
            body, status = {"error": f"{type(error).__name__}: {error}"}, 500

        if isinstance(body, _File):
            data, kind = body.data, TYPES.get(body.suffix, "application/octet-stream")
        else:
            data, kind = json.dumps(body).encode(), "application/json"
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")  # always the latest page and files
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass  # no line per request


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows it would let a second app share the port


def main():
    global _dock
    try:
        server = _Server(("127.0.0.1", PORT), Handler)
    except OSError:
        server = _Server(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        if "--no-window" in sys.argv:
            print(f"Macro app at {url} (Ctrl+C to stop)", flush=True)
            server.serve_forever()
        else:
            import webview  # pywebview: the page in a window of its own, drawn by Edge
            from macroapp.ui.dock import Dock
            threading.Thread(target=server.serve_forever, daemon=True).start()
            webview.create_window(TITLE, url, maximized=True, min_size=(900, 500))
            _dock = Dock(TITLE)
            webview.start()  # until the window is closed
            server.shutdown()
    except KeyboardInterrupt:
        pass
    finally:
        if _dock is not None:
            _dock.close()
        server.server_close()
        if _ui is not None:
            _ui.close()


if __name__ == "__main__":
    main()
