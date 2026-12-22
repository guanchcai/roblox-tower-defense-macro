"""Tests for Macro: load_commands (mainly "run" entries) and play_macro.

Run with:
    python tests/test_loader.py

Macro files are written to a temporary folder (MACROS_DIR is patched).
TestPlay plays them into MockController, so no real input is sent.
"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import macroapp.game_profile as gameProfile
import macroapp.macro.loader as macroModule
from macroapp.game_profile import GameProfile
from macroapp.vision.area import Area, AreaType
from macroapp.macro.loader import Macro
from macroapp.macro.player import TaskState
from fakes import MockController
from macroapp.macro.command import commands_from_dict


def wait(ms):
    return {"type": "wait", "duration": ms}


def roblox(w, h):
    return Area("Roblox", 0, 0, w, h, AreaType.READABLE)


def run(name):
    return {"type": "run", "macro": name}


def expected(*entries):
    """The commands these (non-run) entries load as."""
    return [cmd for entry in entries for cmd in commands_from_dict(entry)]


class LoadTest(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        patcher = mock.patch.object(macroModule, "MACROS_DIR", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.macro = Macro()

    def write(self, name, entries, game="game"):
        path = self.root / game / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = entries if isinstance(entries, str) else json.dumps(entries)
        path.write_text(text, encoding="utf-8")

    def load(self, name, map=None):
        self.macro.load_commands("game", map, name)
        return self.macro.commands

    def load_error(self, name, map=None):
        with self.assertRaises(ValueError) as caught:
            self.load(name, map)
        return str(caught.exception)


class TestPlain(LoadTest):
    def test_file_without_runs_loads_as_before(self):
        entries = [wait(10), {"type": "tap", "key": "e"}, {"type": "click", "x": 1, "y": 2}]
        self.write("plain", entries)
        self.assertEqual(self.load("plain"), expected(*entries))
        self.assertEqual(self.macro.currentMacroName, "plain")

    def test_map_folder(self):
        self.write("dungeon/place", [wait(5)])
        self.assertEqual(self.load("place", map="dungeon"), expected(wait(5)))
        self.assertEqual(self.macro.currentMacroName, "place")

    def test_bad_command_names_file_and_entry(self):
        self.write("plain", [wait(1), {"type": "clik"}])
        message = self.load_error("plain")
        self.assertTrue(message.startswith("plain, command 1 ({'type': 'clik'}): "), message)

    def test_failed_load_keeps_old_commands(self):
        self.write("good", [wait(1)])
        self.write("bad", [{"type": "clik"}])
        self.load("good")
        self.load_error("bad")
        self.assertEqual(self.macro.commands, expected(wait(1)))
        self.assertEqual(self.macro.currentMacroName, "good")


class TestRun(LoadTest):
    def test_run_pastes_commands_in_place(self):
        self.write("block", [wait(2), wait(3)])
        self.write("main", [wait(1), run("block"), wait(4)])
        self.assertEqual(self.load("main"), expected(wait(1), wait(2), wait(3), wait(4)))

    def test_nested_runs(self):
        self.write("inner", [wait(3)])
        self.write("middle", [wait(2), run("inner")])
        self.write("main", [wait(1), run("middle"), wait(4)])
        self.assertEqual(self.load("main"), expected(wait(1), wait(2), wait(3), wait(4)))

    def test_same_block_twice_is_not_a_loop(self):
        self.write("block", [wait(2)])
        self.write("main", [run("block"), run("block")])
        self.assertEqual(self.load("main"), expected(wait(2), wait(2)))

    def test_same_block_in_two_branches_is_not_a_loop(self):
        self.write("shared", [wait(9)])
        self.write("a", [run("shared")])
        self.write("b", [run("shared")])
        self.write("main", [run("a"), run("b")])
        self.assertEqual(self.load("main"), expected(wait(9), wait(9)))

    def test_block_run_again_after_it_finished_is_not_a_loop(self):
        # a has finished expanding by the time b runs it, so a > ... > a isn't a loop
        self.write("leaf", [wait(1)])
        self.write("a", [run("leaf")])
        self.write("b", [run("a")])
        self.write("main", [run("a"), run("b")])
        self.assertEqual(self.load("main"), expected(wait(1), wait(1)))

    def test_run_from_a_map_is_relative_to_game_folder(self):
        self.write("shared", [wait(2)])
        self.write("dungeon/place", [run("shared"), run("dungeon/towers")])
        self.write("dungeon/towers", [wait(3)])
        self.assertEqual(self.load("place", map="dungeon"), expected(wait(2), wait(3)))

    def test_run_looks_in_its_own_folder_first(self):
        self.write("round", [wait(1)])
        self.write("shared/reconnect", [wait(2)])
        self.write("summer/round", [run("shared/reconnect")])
        self.write("summer/shared/reconnect", [wait(3)])  # its own copy
        self.write("summer/main", [run("round"), run("other/x")])
        self.write("other/x", [run("round"), run("shared/reconnect")])
        self.assertEqual(self.load("main", map="summer"), expected(wait(3), wait(1), wait(2)))

    def test_loops_through_folders_are_found(self):
        self.write("summer/main", [run("round")])
        self.write("summer/round", [run("main")])
        self.assertIn("loop: summer/main > summer/round > summer/main", self.load_error("main", map="summer"))

    def test_empty_block(self):
        self.write("empty", [])
        self.write("main", [wait(1), run("empty")])
        self.assertEqual(self.load("main"), expected(wait(1)))


class TestRunErrors(LoadTest):
    def test_runs_itself(self):
        self.write("main", [run("main")])
        self.assertIn("loop: main > main", self.load_error("main"))

    def test_loop_through_other_files(self):
        self.write("a", [run("b")])
        self.write("b", [wait(1), run("a")])
        self.write("main", [run("a")])
        message = self.load_error("main")
        self.assertIn("loop: main > a > b > a", message)
        self.assertTrue(message.startswith("main, command 0: a, command 0: b, command 1: "), message)

    def test_missing_block_names_chain(self):
        self.write("block", [wait(1), run("nowhere")])
        self.write("main", [run("block")])
        self.assertEqual(self.load_error("main"),
                         "main, command 0: block, command 1: no macro called 'nowhere'")

    def test_missing_top_file(self):
        self.assertEqual(self.load_error("nowhere"), "no macro called 'nowhere'")

    def test_bad_command_deep_down_names_chain_and_entry(self):
        self.write("block", [{"type": "clik"}])
        self.write("main", [wait(1), run("block")])
        message = self.load_error("main")
        self.assertTrue(message.startswith("main, command 1: block, command 0 ({'type': 'clik'}): "),
                        message)

    def test_run_without_macro(self):
        for entry in ({"type": "run"}, {"type": "run", "macro": ""}, {"type": "run", "macro": 5}):
            with self.subTest(entry=entry):
                self.write("main", [entry])
                self.assertIn('"run" needs a "macro"', self.load_error("main"))

    def test_bad_files(self):
        for text in ("not json", json.dumps({"type": "wait", "duration": 1})):
            with self.subTest(text=text):
                self.write("block", text)
                self.write("main", [run("block")])
                self.assertTrue(self.load_error("main").startswith("main, command 0: block "))


class TestFitRoblox(LoadTest):
    """Resizing Roblox to the size the macro is made at."""

    def setUp(self):
        super().setUp()
        self.write("place", [{"type": "made_at", "size": "1280x720"}, {"type": "click", "x": 5, "y": 5}])
        self.write("main", [wait(10), {"type": "run", "macro": "place"}])
        self.load("main")

    def fit(self, now, after=None):
        with mock.patch("macroapp.vision.roblox_window.get_roblox_area", return_value=now), \
                mock.patch("macroapp.vision.roblox_window.resize_roblox", return_value=after) as resize:
            return self.macro.fit_roblox(), resize

    def test_resizes_to_the_size_of_what_it_runs(self):
        self.assertEqual(self.macro.size, "1280x720")
        problem, resize = self.fit(roblox(1920, 1080), roblox(1280, 720))
        self.assertIsNone(problem)
        resize.assert_called_once_with(1280, 720)

    def test_leaves_it_at_the_right_size(self):
        problem, resize = self.fit(roblox(1280, 720))
        self.assertIsNone(problem)
        resize.assert_not_called()

    def test_a_macro_made_at_any_size_plays_at_any(self):
        self.write("other", [wait(10)])
        self.load("other")
        self.assertIsNone(self.macro.size)
        problem, resize = self.fit(roblox(1920, 1080))
        self.assertIsNone(problem)
        resize.assert_not_called()

    def test_says_when_it_cant(self):
        problem, _ = self.fit(roblox(1920, 1080), roblox(1920, 1080))  # full screen
        self.assertIn("F11", problem)
        problem, _ = self.fit(None)
        self.assertIn("couldn't see Roblox", problem)

    def test_macros_made_at_different_sizes_cant_run_together(self):
        self.write("dungeon/place", [{"type": "made_at", "size": "1920x1080"}])
        self.write("both", [{"type": "run", "macro": "main"},  # main runs place
                            {"type": "if", "condition": {"condition": "always"},
                             "then": [{"type": "run", "macro": "dungeon/place"}]}])
        with self.assertRaisesRegex(ValueError, "place is made at 1280x720 but dungeon/place at 1920x1080"):
            self.load("both")


class TestReadablesDrawn(LoadTest):
    """A flexible macro plays at a size where the areas it reads are drawn."""

    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.object(gameProfile, "MEMORY_DIR", self.root / "memory"),
                        mock.patch("macroapp.macro.conditions.shared_reader")):  # no OCR
            patcher.start()
            self.addCleanup(patcher.stop)
        profile = GameProfile("game")
        profile.set_readable("in_game", "coins", Area("coins", 10, 10, 50, 20, AreaType.READABLE),
                             roblox(1963, 1053))
        profile.save()
        read = {"type": "set", "name": "c", "value": {"reporter": "read_number", "area": "coins"}}
        self.write("reads", [{"type": "screen", "screen": "in_game", "do": [read]}])
        self.write("main", [wait(10), {"type": "run", "macro": "reads"}])
        self.load("main")

    def fit(self, now):
        with mock.patch("macroapp.vision.roblox_window.get_roblox_area", return_value=now), \
                mock.patch("macroapp.vision.roblox_window.resize_roblox") as resize:
            problem = self.macro.fit_roblox()
        resize.assert_not_called()  # it's flexible: it's checked, not resized
        return problem

    def test_finds_the_areas_of_macros_it_runs(self):
        self.assertEqual(self.macro.readables, [("in_game", "coins")])
        self.assertIsNone(self.macro.size)

    def test_plays_where_they_are_drawn(self):
        self.assertIsNone(self.fit(roblox(1963, 1053)))

    def test_says_which_are_not_drawn_at_this_size(self):
        problem = self.fit(roblox(1280, 720))
        self.assertIn("Roblox is 1280x720", problem)
        self.assertIn("coins on in_game (drawn at 1963x1053)", problem)


class TestPlay(LoadTest):
    def setUp(self):
        super().setUp()
        self.ct = MockController()
        self.macro.player.ct = self.ct
        self.addCleanup(self.macro.player.shutdown)

    def play_to_end(self):
        task = self.macro.play_macro()
        end = time.monotonic() + 5
        while task.state != TaskState.DONE:
            self.assertLess(time.monotonic(), end, "macro never finished")
            time.sleep(0.01)
        return task

    def keys_pressed(self):
        return [args[0] for _, name, args in self.ct.events if name == "key_down"]

    def test_nothing_loaded_plays_nothing(self):
        self.assertIsNone(self.macro.play_macro())
        self.assertFalse(self.macro.player.is_running())
        self.assertEqual(self.ct.events, [])

    def test_empty_macro_plays_nothing(self):
        self.write("empty", [])
        self.load("empty")
        self.assertIsNone(self.macro.play_macro())

    def test_starts_player(self):
        self.write("main", [{"type": "tap", "key": "a"}])
        self.load("main")
        self.play_to_end()
        self.assertTrue(self.macro.player.is_running())
        self.assertEqual(self.keys_pressed(), ["a"])

    def test_plays_runs_in_order(self):
        tap = lambda key: {"type": "tap", "key": key, "hold": 10}  # noqa: E731
        self.write("inner", [tap("c")])
        self.write("block", [tap("b"), run("inner")])
        self.write("main", [tap("a"), run("block"), tap("d"), run("inner")])
        self.load("main")
        self.play_to_end()
        self.assertEqual(self.keys_pressed(), ["a", "b", "c", "d", "c"])

    def test_waits_inside_blocks_are_kept(self):
        self.write("pause", [wait(200)])
        self.write("main", [{"type": "tap", "key": "a", "hold": 10}, run("pause"),
                            {"type": "tap", "key": "b", "hold": 10}])
        self.load("main")
        self.ct.start = time.monotonic()
        self.play_to_end()
        times = {args[0]: t for t, name, args in self.ct.events if name == "key_down"}
        self.assertAlmostEqual(times["b"] - times["a"], 0.21, delta=0.05)

    def test_play_twice(self):
        self.write("main", [{"type": "tap", "key": "a", "hold": 10}])
        self.load("main")
        self.play_to_end()
        self.play_to_end()
        self.assertEqual(self.keys_pressed(), ["a", "a"])


if __name__ == "__main__":
    unittest.main()
