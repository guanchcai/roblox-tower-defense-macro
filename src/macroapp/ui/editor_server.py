"""The block editor for macro files: a web page made with Blockly (ui/editor/).

Run with:
    python -m macroapp.ui.editor_server

It opens the page in the browser. The page reads and saves the files in
data/macros/<game>/ through this small API, and saving also compiles the
file, so a mistake shows straight away instead of when the macro plays:

    GET  /api/games                    ["anime_adventures", ...]
    GET  /api/game?game=G              {"macros": [names], "buttons": [[screen, name]],
                                        "readables": [[screen, name]]}
    GET  /api/macro?game=G&name=N      the file's list of entries
    POST /api/macro?game=G&name=N      body: the entries. Saves them, then answers
                                       {"error": null or what's wrong, "commands": n}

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
                                       macro file. Answers {"window": {"x", "y"}, "found":
                                       [{"x", "y"} in the window, or {"error"}]}

and the settings of macros (see macro/settings.py):

    GET  /api/settings?game=G&name=N   the settings of the macro and of those it runs:
                                       [{"macro", "name", "kind", "default", "value", "comment"}]
    POST /api/settings?game=G          body: [{"macro", "name", "kind", "value"}], the picked
                                       values; null goes back to the default

It only answers this computer, and only to the page itself (see _allowed).
"""
import base64
import json
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from macroapp.game_profile import GameProfile
from macroapp.macro.compiler import compile_file
from macroapp.macro.settings import load_picked, save_picked, setting_from_entry, setting_value
from macroapp.paths import MACROS_DIR
from macroapp.vision.area import Area, AreaType

PAGE_DIR = Path(__file__).parent / "editor"
PORT = 8765  # another free one is used if it's taken
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
LINE_WIDTH = 100  # saved files put a list or object on one line if it fits


def games():
    if not MACROS_DIR.is_dir():
        return []
    return sorted(path.name for path in MACROS_DIR.iterdir() if path.is_dir())


def _game_folder(game):
    if game not in games():
        raise LookupError(f"no game called {game!r}")
    return MACROS_DIR / game


def game_info(game):
    """The game's macros, and the buttons and readables its memory knows."""
    folder = _game_folder(game)
    macros = sorted(path.relative_to(folder).with_suffix("").as_posix()
                    for path in folder.rglob("*.json"))
    profile = GameProfile.load(game)
    buttons = [[screen, name] for screen, names in profile.buttons.items() for name in names]
    readables = sorted({(screen, name) for screens in profile.readables.values()
                        for screen, names in screens.items() for name in names})
    return {"macros": macros, "buttons": buttons, "readables": [list(pair) for pair in readables]}


def _macro_path(game, name):
    folder = _game_folder(game).resolve()
    path = (folder / f"{name}.json").resolve()
    if not name or not path.is_relative_to(folder):
        raise LookupError(f"{name!r} isn't a macro name")
    return path


def load_macro(game, name):
    path = _macro_path(game, name)
    if not path.is_file():
        raise LookupError(f"no macro called {name!r} in {game}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_macro(game, name, entries):
    """Writes the macro, then compiles it to see if it would play."""
    if not isinstance(entries, list):
        raise ValueError("a macro should be a list of commands")
    path = _macro_path(game, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_json(entries, expand=True) + "\n", encoding="utf-8", newline="\n")
    try:
        commands = compile_file(MACROS_DIR / game, name)
    except ValueError as error:
        return {"error": str(error), "commands": None}
    return {"error": None, "commands": len(commands)}


def settings(game, name):
    """The settings in a macro and in those it runs, in the order they play."""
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
        elif isinstance(value, dict) and value.get("type") == "run":
            look_in(value.get("macro"))
        elif isinstance(value, dict):
            look(macro, list(value.values()))

    def look_in(macro):
        if macro not in opened:
            opened.add(macro)
            look(macro, load_macro(game, macro))

    look_in(name)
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


def where(game, entries):
    """Where position values (as a macro file has them) are on Roblox now,
    relative to its window, worked out as the macro does when it plays: a
    button or text is looked for on screen. Each is {"x", "y"}, or {"error"}
    if it can't be worked out (not on screen, a variable, a mistake)."""
    from macroapp.macro.reporter import MTypes, reporter_from_entry
    from macroapp.vision.roblox_window import get_roblox_area  # Windows only
    _game_folder(game)
    if not isinstance(entries, list):
        raise ValueError("send a list of positions")
    window = get_roblox_area()
    if window is None:
        raise LookupError("couldn't see Roblox: is it open and not minimised?")
    found = []
    for entry in entries:
        try:
            x, y = reporter_from_entry(entry, game, (MTypes.POSITION,)).report({})
            found.append({"x": x - window.x, "y": y - window.y})
        except ValueError as error:  # NotFound is one too
            found.append({"error": str(error)})
    return {"window": {"x": window.x, "y": window.y}, "found": found}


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
            case "/api/capture":
                return capture()
            case "/api/window":
                return window_size()
            case "/api/settings":
                return settings(query["game"], query["name"])
            case "/api/spots":
                return spots(query["game"])
        name = "index.html" if path == "/" else path.lstrip("/")
        file = PAGE_DIR / name
        if "/" in name or not file.is_file():
            raise LookupError(f"nothing at {path}")
        return file

    def _post(self, path, query):
        # A form on another website can't send JSON, so this keeps them from saving files
        if self.headers.get("Content-Type") != "application/json":
            raise ValueError("send it as application/json")
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        match path:
            case "/api/macro":
                return save_macro(query["game"], query["name"], body)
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
                raise PermissionError("only the editor page can use this")
            body, status = handle(url.path, query), 200
        except LookupError as error:  # KeyError too: a missing ?game=, or an unknown button
            body, status = {"error": str(error.args[0]) if error.args else repr(error)}, 404
        except PermissionError as error:
            body, status = {"error": str(error)}, 403
        except (ValueError, OSError) as error:  # bad JSON, a bad profile, a file that won't save
            body, status = {"error": str(error)}, 400
        except Exception as error:  # e.g. the OCR failing to start while checking
            body, status = {"error": f"{type(error).__name__}: {error}"}, 500

        if isinstance(body, Path):
            data, kind = body.read_bytes(), TYPES.get(body.suffix, "application/octet-stream")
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


def main():
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Macro editor at {url} (Ctrl+C to stop)", flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
