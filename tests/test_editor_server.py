"""Tests for the app's server: macro files, settings, memory and playing.

Run with:
    python tests/test_editor_server.py

Macros and memory are written to a temporary folder. The pages' own code
(ui/app/*.js, ui/editor/*.js) isn't tested here.
"""
import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from collections import deque
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import macroapp.game_profile as gameProfile
import macroapp.log as log
import macroapp.paths as paths
import macroapp.ui.editor_server as server
from macroapp.game_profile import GameProfile
from macroapp.vision.area import Area, AreaType

WINDOW = Area("Roblox", 0, 0, 1920, 1080, AreaType.READABLE)


class EditorTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.macros = Path(tmp.name) / "macros"
        (self.macros / "tower").mkdir(parents=True)
        self.trash = Path(tmp.name) / "trash"
        for patcher in (mock.patch.object(server, "MACROS_DIR", self.macros),
                        mock.patch.object(server, "TRASH_DIR", self.trash),
                        mock.patch.object(gameProfile, "MEMORY_DIR", Path(tmp.name) / "memory"),
                        mock.patch.object(paths, "SETTINGS_DIR", Path(tmp.name) / "settings")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, name, entries):
        path = self.macros / "tower" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries), encoding="utf-8")


class TestFiles(EditorTest):
    def test_game_info(self):
        self.write("main", [])
        self.write("dungeon1/place", [])
        profile = GameProfile("tower")
        profile.add_button("lobby", "play", "Play")
        profile.set_readable("in_game", "coins", Area("coins", 10, 10, 50, 20, AreaType.READABLE), WINDOW)
        profile.save()
        self.assertEqual(server.games(), ["tower"])
        self.assertEqual(server.game_info("tower"), {
            "macros": ["dungeon1/place", "main"],
            "folders": ["dungeon1", "primitive"],  # every game gets a primitive folder
            "buttons": [["lobby", "play"]],
            "readables": [["in_game", "coins"]],
        })

    def test_unknown_game_or_macro(self):
        with self.assertRaisesRegex(LookupError, "no game called 'other'"):
            server.game_info("other")
        with self.assertRaisesRegex(LookupError, "no macro called 'main'"):
            server.load_macro("tower", "main")

    def test_names_cant_leave_the_game_folder(self):
        for name in ("../other", "../../memory/tower", ""):
            with self.subTest(name=name):
                with self.assertRaises(LookupError):
                    server.save_macro("tower", name, [])

    def test_save_then_load(self):
        entries = [{"type": "tap", "key": "e"}, {"type": "wait", "duration": 100}]
        self.assertEqual(server.save_macro("tower", "dungeon2/start", entries),
                         {"error": None, "commands": 4, "size": None})
        self.assertEqual(server.load_macro("tower", "dungeon2/start"), entries)

    def test_positions_are_saved_with_the_size_they_are_of(self):
        click = {"type": "click", "x": 5, "y": 5}
        def save(name, entries, now=None):
            with mock.patch.object(server, "window_size", return_value={"width": now and now[0],
                                                                        "height": now and now[1]}):
                return server.save_macro("tower", name, entries)
        self.assertEqual(save("place", [click], (1280, 720))["size"], "1280x720")  # Roblox's now
        self.assertEqual(server.load_macro("tower", "place"),
                         [click, {"type": "made_at", "size": "1280x720"}])
        save("place", [click, click], (1920, 1080))  # the editor doesn't send it: it keeps its own
        self.assertEqual(server.load_macro("tower", "place")[-1], {"type": "made_at", "size": "1280x720"})
        self.assertEqual(save("place", [{"type": "tap", "key": "e"}])["size"], None)  # no positions
        self.assertEqual(server.load_macro("tower", "place"), [{"type": "tap", "key": "e"}])
        self.assertIn("Roblox isn't open", save("place", [click])["error"])
        self.assertEqual(server.load_macro("tower", "place"), [click])

        save("place", [click], (1280, 720))
        self.assertEqual(server.macro_size("tower", "place"), {"size": "1280x720"})
        result = save("main", [{"type": "run", "macro": "place"}])  # made at what it runs at
        self.assertEqual((result["error"], result["size"]), (None, "1280x720"))
        save("other", [click], (1920, 1080))
        result = save("main", [{"type": "run", "macro": "place"}, {"type": "run", "macro": "other"}])
        self.assertIn("the same window size", result["error"])

    def test_save_says_what_wont_play(self):
        result = server.save_macro("tower", "main", [{"type": "tap", "key": "e"},
                                                     {"type": "jump"}])
        self.assertIn("main, command 1", result["error"])
        self.assertTrue((self.macros / "tower" / "main.json").exists())  # saved anyway

    def test_format(self):
        short = {"type": "tap", "key": "e"}
        long = {"type": "if", "condition": {"condition": "always"},
                "then": [{"type": "tap", "key": "a" * 60}]}
        self.assertEqual(server.format_json([short, long], expand=True), "\n".join([
            "[",
            '    {"type": "tap", "key": "e"},',
            "    {",
            '        "type": "if",',
            '        "condition": {"condition": "always"},',
            f'        "then": [{{"type": "tap", "key": "{"a" * 60}"}}]',
            "    }",
            "]",
        ]))
        self.assertEqual(server.format_json([], expand=True), "[]")


class TestScripts(EditorTest):
    def setUp(self):
        super().setUp()
        self.write("main", [{"type": "tap", "key": "e"}])
        self.assertEqual(server.save_script("tower", "tools/farm.py", {"text": "def main():\n    pass\n"}),
                         {"error": None})

    def test_listed_with_their_py(self):
        (self.macros / "tower" / "tools" / "__pycache__").mkdir()
        (self.macros / "tower" / "tools" / "__pycache__" / "x.py").write_text("")
        info = server.game_info("tower")
        self.assertEqual(info["macros"], ["main", "tools/farm.py"])
        self.assertEqual(info["folders"], ["primitive", "tools"])

    def test_save_says_where_the_syntax_is_wrong(self):
        result = server.save_script("tower", "tools/farm.py", {"text": "def main(:\n    pass\n"})
        self.assertEqual(result["error"]["line"], 1)
        self.assertEqual(server.load_script("tower", "tools/farm.py"), {"text": "def main(:\n    pass\n"})  # saved anyway

    def test_not_blocks(self):
        with self.assertRaisesRegex(ValueError, "Python macro"):
            server.load_macro("tower", "tools/farm.py")
        with self.assertRaisesRegex(LookupError, "isn't a Python macro"):
            server.load_script("tower", "main")
        self.assertEqual(server.settings("tower", "tools/farm.py"), [])
        self.assertEqual(server.macro_size("tower", "tools/farm.py"), {"size": None})
        self.assertEqual(server.users("tower", "main"), [])

    def test_rename_keeps_the_kind(self):
        self.assertIn("farm2.py", server.rename_macro("tower", "tools/farm.py", {"to": "farm2.py"})["macros"])
        with self.assertRaisesRegex(ValueError, "ends in .py"):
            server.rename_macro("tower", "farm2.py", {"to": "farm2"})
        with self.assertRaisesRegex(ValueError, "ends in .py"):
            server.rename_macro("tower", "main", {"to": "main.py"})

    def test_delete_moves_it_to_the_trash(self):
        self.assertNotIn("tools/farm.py", server.delete_macro("tower", "tools/farm.py")["macros"])
        [trashed] = (self.trash / "tower" / "tools").iterdir()
        self.assertTrue(trashed.name.startswith("farm ") and trashed.name.endswith(".py"))


class TestFolders(EditorTest):
    def setUp(self):
        super().setUp()
        self.write("shared/dc", [{"type": "event", "condition": {"condition": "always"}, "do": []}])
        self.write("summer/round", [{"type": "setting", "kind": "number", "name": "wave", "default": 3}])
        self.write("summer/main", [{"type": "use_events", "macro": "shared/dc"}, {"type": "run", "macro": "round"}])
        self.write("other", [{"type": "if", "condition": {"condition": "always"},
                              "then": [{"type": "run", "macro": "summer/round"}]}])

    def test_who_runs_a_macro(self):
        self.assertEqual(server.users("tower", "summer/round"), ["other", "summer/main"])
        self.assertEqual(server.users("tower", "shared/dc"), ["summer/main"])
        self.assertEqual(server.users("tower", "other"), [])

    def test_settings_of_macros_it_runs_from_its_folder(self):
        self.assertEqual([(s["macro"], s["name"]) for s in server.settings("tower", "summer/main")],
                         [("summer/round", "wave")])

    def test_rename_takes_its_settings_along(self):
        server.save_settings("tower", [{"macro": "summer/round", "name": "wave", "kind": "number", "value": 5}])
        info = server.rename_macro("tower", "summer/round", {"to": " later/round/ "})
        self.assertIn("later/round", info["macros"])
        self.assertNotIn("summer/round", info["macros"])
        self.assertEqual(server.settings("tower", "later/round")[0]["value"], 5)
        with self.assertRaisesRegex(ValueError, "already a macro"):
            server.rename_macro("tower", "other", {"to": "summer/main"})
        with self.assertRaises(LookupError):
            server.rename_macro("tower", "summer/round", {"to": "x"})

    def test_delete_moves_it_to_the_trash(self):
        info = server.delete_macro("tower", "shared/dc")
        self.assertNotIn("shared/dc", info["macros"])
        self.assertIn("shared", info["folders"])  # an empty folder stays
        [trashed] = (self.trash / "tower" / "shared").iterdir()
        self.assertTrue(trashed.name.startswith("dc "))
        with self.assertRaises(LookupError):
            server.delete_macro("tower", "shared/dc")

    def test_new_game_has_a_primitive_folder(self):
        self.assertEqual(server.new_game({"name": " dungeons "}), ["dungeons", "tower"])
        self.assertEqual(server.game_info("dungeons")["folders"], ["primitive"])
        for name, message in (("tower", "already a game"), ("a/b", "without"), ("", "without")):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                server.new_game({"name": name})

    def test_new_folder(self):
        info = server.new_folder("tower", {"name": "winter/shared/"})
        self.assertEqual(info["folders"], ["primitive", "shared", "summer", "winter", "winter/shared"])
        with self.assertRaisesRegex(ValueError, "already a folder"):
            server.new_folder("tower", {"name": "summer"})
        with self.assertRaises(LookupError):
            server.new_folder("tower", {"name": "../outside"})

    def test_rename_folder_takes_its_macros_and_settings(self):
        server.save_settings("tower", [{"macro": "summer/round", "name": "wave", "kind": "number", "value": 5}])
        info = server.rename_folder("tower", "summer", {"to": "events/summer"})
        self.assertEqual(info["macros"], ["events/summer/main", "events/summer/round", "other", "shared/dc"])
        self.assertEqual(server.settings("tower", "events/summer/round")[0]["value"], 5)
        with self.assertRaisesRegex(ValueError, "inside itself"):
            server.rename_folder("tower", "events", {"to": "events/inner"})
        with self.assertRaisesRegex(ValueError, "already a folder"):
            server.rename_folder("tower", "shared", {"to": "events"})

    def test_delete_folder_moves_it_to_the_trash(self):
        info = server.delete_folder("tower", "summer")
        self.assertEqual(info["macros"], ["other", "shared/dc"])
        [trashed] = (self.trash / "tower").iterdir()
        self.assertEqual(sorted(path.name for path in trashed.iterdir()), ["main.json", "round.json"])

    def test_primitive_folder_stays(self):
        server.game_info("tower")
        for action in (lambda: server.rename_folder("tower", "primitive", {"to": "x"}),
                       lambda: server.delete_folder("tower", "primitive/")):
            with self.assertRaisesRegex(ValueError, "primitive"):
                action()
        self.assertTrue((self.macros / "tower" / "primitive").is_dir())

    def test_who_runs_macros_in_a_folder(self):
        self.assertEqual(server.users("tower", "summer/"), ["other"])  # not summer/main: it's inside
        self.assertEqual(server.users("tower", "shared/"), ["summer/main"])

    def test_global_settings_are_those_of_primitive_macros(self):
        self.write("primitive/place", [{"type": "setting", "kind": "text", "name": "tower", "default": "mage"},
                                       {"type": "run", "macro": "summer/round"}])
        self.assertEqual([(s["macro"], s["name"]) for s in server.global_settings("tower")],
                         [("primitive/place", "tower")])


class TestSettings(EditorTest):
    def setUp(self):
        super().setUp()
        server.save_macro("tower", "place", [
            {"type": "setting", "kind": "position", "name": "spot", "default": [1, 2]}])
        server.save_macro("tower", "main", [
            {"type": "setting", "kind": "number", "name": "money", "default": 500, "comment": "to place"},
            {"type": "if", "condition": {"condition": "always"}, "then": [{"type": "run", "macro": "place"}]}])

    def values(self):
        return {(s["macro"], s["name"]): s["value"] for s in server.settings("tower", "main")}

    def pick(self, value, macro="main", name="money", kind="number"):
        server.save_settings("tower", [{"macro": macro, "name": name, "kind": kind, "value": value}])

    def test_lists_settings_of_the_macros_it_runs_too(self):
        self.assertEqual(server.settings("tower", "main")[0], {
            "macro": "main", "name": "money", "kind": "number", "default": 500, "value": 500,
            "comment": "to place"})
        self.assertEqual(self.values(), {("main", "money"): 500, ("place", "spot"): (1, 2)})

    def test_pick_then_back_to_the_default(self):
        self.pick(800)
        self.pick([30, 40], "place", "spot", "position")
        self.assertEqual(self.values(), {("main", "money"): 800, ("place", "spot"): (30, 40)})
        self.pick(None)
        self.assertEqual(self.values()[("main", "money")], 500)

    def test_wrong_value_saves_nothing(self):
        for value in ("lots", True, {"reporter": "var", "name": "x"}):
            with self.assertRaises(ValueError):
                self.pick(value)
        with self.assertRaises(LookupError):
            self.pick(1, macro="../main")
        self.assertEqual(self.values()[("main", "money")], 500)


class TestMemory(EditorTest):
    def test_add_and_forget_a_button(self):
        info = server.add_button("tower", {"screen": "lobby", "name": "play", "text": "Play"})
        self.assertEqual(info["buttons"], [["lobby", "play"]])
        info = server.forget("tower", {"kind": "button", "screen": "lobby", "name": "play"})
        self.assertEqual(info["buttons"], [])

    def test_add_a_readable_drawn_on_a_picture(self):
        box = {"x": 100, "y": 20, "w": 80, "h": 30, "width": 1280, "height": 720}
        server.add_readable("tower", {"screen": "in_game", "name": "coins", **box})
        profile = GameProfile.load("tower")
        window = Area("Roblox", 500, 300, 1280, 720, AreaType.READABLE)
        area = profile.get_readable("in_game", "coins", window)
        self.assertEqual((area.x, area.y, area.w, area.h), (600, 320, 80, 30))
        server.forget("tower", {"kind": "readable", "screen": "in_game", "name": "coins"})
        self.assertFalse(GameProfile.load("tower").has_readable("in_game", "coins"))

    def test_bad_requests(self):
        bad = [
            (server.add_button, {"screen": "lobby", "name": "a/b", "text": "x"}, ValueError),
            (server.add_button, {"screen": "lobby", "name": "play"}, ValueError),
            (server.add_readable, {"screen": "s", "name": "n", "x": 1, "y": 1, "w": 0, "h": 5,
                                   "width": 9, "height": 9}, ValueError),
            (server.forget, {"kind": "button", "screen": "lobby", "name": "nope"}, KeyError),
            (server.forget, {"kind": "thing", "screen": "lobby", "name": "x"}, ValueError),
        ]
        for action, body, error in bad:
            with self.subTest(body=body):
                with self.assertRaises(error):
                    action("tower", body)
        with self.assertRaisesRegex(LookupError, "no game called '../x'"):
            server.add_button("../x", {"screen": "s", "name": "n", "text": "t"})

    def test_spots_and_window(self):
        server.add_button("tower", {"screen": "lobby", "name": "play", "text": "Play"})
        server.add_readable("tower", {"screen": "in_game", "name": "coins", "x": 1, "y": 2, "w": 3, "h": 4,
                                      "width": 1280, "height": 720})
        self.assertEqual(server.spots("tower"), {
            "positions": {},
            "readables": {"1280x720": {"in_game": {"coins": {"x": 1, "y": 2, "w": 3, "h": 4}}}},
        })
        with mock.patch("macroapp.vision.roblox_window.get_roblox_area",
                        return_value=Area("Roblox", 50, 60, 1280, 720, AreaType.READABLE)):
            self.assertEqual(server.window_size(), {"width": 1280, "height": 720})
        with mock.patch("macroapp.vision.roblox_window.get_roblox_area", return_value=None):
            self.assertEqual(server.window_size(), {"width": None, "height": None})

    def test_resize(self):
        with mock.patch("macroapp.vision.roblox_window.resize_roblox",
                        return_value=Area("Roblox", 0, 0, 1280, 720, AreaType.READABLE)) as resize:
            self.assertEqual(server.resize({"width": "1280", "height": 720}), {"width": 1280, "height": 720})
        resize.assert_called_once_with(1280, 720)
        with mock.patch("macroapp.vision.roblox_window.resize_roblox", return_value=None):
            with self.assertRaisesRegex(LookupError, "couldn't see Roblox"):
                server.resize({"width": 1, "height": 1})
        with self.assertRaises(ValueError):
            server.resize({"width": 1})

    def test_capture(self):
        import numpy as np
        window = Area("Roblox", 0, 0, 4, 2, AreaType.READABLE)
        with mock.patch("macroapp.vision.roblox_window.capture_roblox",
                        return_value=(window, np.zeros((2, 4, 3), np.uint8))):
            shot = server.capture()
        self.assertEqual((shot["width"], shot["height"]), (4, 2))
        self.assertTrue(base64.b64decode(shot["image"]).startswith(b"\x89PNG"))
        with mock.patch("macroapp.vision.roblox_window.capture_roblox", return_value=None):
            with self.assertRaisesRegex(LookupError, "couldn't see Roblox"):
                server.capture()

    def test_dock(self):
        self.assertEqual(server.dock({"x": 0, "y": 40, "width": 800, "height": 600}),
                         {"docked": False, "full_screen": False})
        dock = mock.Mock(full_screen=False)
        with mock.patch.object(server, "_dock", dock):
            server.dock({"x": 0, "y": 40.0, "width": 800, "height": 600, "behind": True})
            dock.place.assert_called_with((0, 40, 800, 600), True)
            self.assertEqual(server.dock(None), {"docked": True, "full_screen": False})
            dock.place.assert_called_with(None, False)
            dock.full_screen = True  # Roblox in full screen: the page says to press F11
            self.assertEqual(server.dock(None)["full_screen"], True)

    def test_where(self):
        server.add_button("tower", {"screen": "lobby", "name": "play", "text": "Play"})
        def seen(find):  # FindText.is_met: found where it was looked for
            find.position = (300, 360)
            return True
        entries = [[50, 60],
                   {"reporter": "add", "of": [{"reporter": "position_of", "screen": "lobby", "button": "play"},
                                              [0, 30]]},
                   {"reporter": "var", "name": "spot"},
                   {"reporter": "position_of", "screen": "lobby", "button": "nope"}]
        with mock.patch("macroapp.macro.reporter.shared_reader"), \
                mock.patch("macroapp.macro.conditions.shared_reader"), \
                mock.patch("macroapp.macro.conditions.FindText.is_met", seen):
            found = server.where("tower", entries)
        self.assertEqual(found[:2], [{"x": 50, "y": 60}, {"x": 300, "y": 390}])
        self.assertIn("hasn't been set", found[2]["error"])
        self.assertIn("nope", found[3]["error"])

        with self.assertRaises(ValueError):
            server.where("tower", {"not": "a list"})


class TestHttp(EditorTest):
    def setUp(self):
        super().setUp()
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.url = f"http://127.0.0.1:{self.http.server_port}"

    def request(self, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        headers = headers or ({"Content-Type": "application/json"} if body is not None else {})
        request = urllib.request.Request(self.url + path, data, headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_page_and_api(self):
        status, page = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"app.js", page)
        status, page = self.request("/editor/")
        self.assertEqual(status, 200)
        self.assertIn(b"blockly", page)
        status, body = self.request("/api/macro?game=tower&name=main", [{"type": "tap", "key": "e"}])
        self.assertEqual((status, json.loads(body)["error"]), (200, None))
        status, body = self.request("/api/macro?game=tower&name=main")
        self.assertEqual(json.loads(body), [{"type": "tap", "key": "e"}])

    def test_log(self):
        with mock.patch.object(log, "_lines", deque()):
            log.write("main", "hi")
            log.write("main", "there")
            [first, second] = json.loads(self.request("/api/log")[1])
            self.assertEqual((first["file"], first["message"]), ("main", "hi"))
            self.assertEqual(json.loads(self.request(f"/api/log?after={first['id']}")[1]), [second])

    def test_only_json_can_save(self):
        status, _ = self.request("/api/macro?game=tower&name=main", [],
                                 headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 400)
        self.assertFalse((self.macros / "tower" / "main.json").exists())

    def test_other_host_names_refused(self):
        status, _ = self.request("/api/games", headers={"Host": f"evil.example:{self.http.server_port}"})
        self.assertEqual(status, 403)

    def test_missing_query_value(self):
        status, body = self.request("/api/game")
        self.assertEqual((status, json.loads(body)["error"]), (400, "missing ?game= in the address"))

    def test_only_the_page_files(self):
        self.assertEqual(self.request("/app.js")[0], 200)
        self.assertEqual(self.request("/editor/editor.js")[0], 200)
        for path in ("/editor.js", "/../editor_server.py", "/editor/../editor_server.py", "/ui_handler.py"):
            self.assertEqual(self.request(path)[0], 404, path)

    def test_playing(self):
        status, body = self.request("/api/status")
        self.assertEqual((status, json.loads(body)["state"]), (200, "idle"))
        handler = mock.Mock()
        handler.play.side_effect = ValueError("couldn't bring Roblox to the front")
        handler.stop.return_value = {"state": "stopped"}
        with mock.patch.object(server, "_ui", handler):
            status, body = self.request("/api/play?game=tower&name=main", {})
            self.assertEqual((status, json.loads(body)["error"]), (400, "couldn't bring Roblox to the front"))
            handler.play.assert_called_once_with("tower", "main")
            self.assertEqual(json.loads(self.request("/api/stop", {})[1]), {"state": "stopped"})


if __name__ == "__main__":
    unittest.main()
