"""Tests for settings (macro/settings.py) and the conditions that use their
values (macro/value_conditions.py).

Run with:
    python tests/test_settings.py

Files are written to a temporary folder, and macros play into MockController,
so no real input is sent.
"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import macroapp.macro.loader as loader
import macroapp.paths as paths
from fakes import MockController
from macroapp.macro.condition_registry import condition_from_entry
from macroapp.macro.loader import Macro
from macroapp.macro.player import TaskState
from macroapp.macro.reporter import NotFound, Variable
from macroapp.macro.settings import load_picked, save_picked


def setting(name, kind, default):
    return {"type": "setting", "kind": kind, "name": name, "default": default}


def var(name):
    return {"reporter": "var", "name": name}


def compare(a, op, b):
    return {"condition": "compare", "of": [a, b], "op": op}


class TestPlaying(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for patcher in (mock.patch.object(loader, "MACROS_DIR", self.root / "macros"),
                        mock.patch.object(paths, "SETTINGS_DIR", self.root / "settings")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, name, entries):
        path = self.root / "macros" / "tower" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries), encoding="utf-8")

    def play(self, name="main"):
        """Plays the macro and answers its task once it's done."""
        macro = Macro()
        macro.player.ct = MockController()
        self.addCleanup(macro.player.shutdown)
        macro.load_commands("tower", None, name)
        task = macro.play_macro()
        end = time.monotonic() + 5
        while task.state != TaskState.DONE and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual(task.state, TaskState.DONE)
        return task

    def test_default_then_picked_value(self):
        self.write("main", [setting("money", "number", 500), setting("spot", "position", [1, 2])])
        self.assertEqual(self.play().variables, {"money": 500, "spot": (1, 2)})
        save_picked("tower", {"main": {"money": 800, "spot": [3, 4]}})
        self.assertEqual(self.play().variables, {"money": 800, "spot": (3, 4)})

    def test_picked_value_belongs_to_its_own_macro(self):
        self.write("place", [setting("money", "number", 500)])
        self.write("main", [{"type": "run", "macro": "place"}])
        save_picked("tower", {"main": {"money": 1}, "place": {"money": 2}})
        self.assertEqual(self.play().variables, {"money": 2})

    def test_value_of_the_wrong_kind_is_ignored(self):
        self.write("main", [setting("money", "number", 500)])  # it used to be text
        save_picked("tower", {"main": {"money": "lots"}})
        self.assertEqual(self.play().variables, {"money": 500})

    def test_bad_settings_dont_load(self):
        for entry in (setting("", "number", 1), setting("a", "colour", 1), setting("a", "number", "x"),
                      setting("a", "number", None), setting("a", "position", var("b"))):
            with self.subTest(entry), self.assertRaisesRegex(ValueError, "main, command 0"):
                self.write("main", [entry])
                Macro().load_commands("tower", None, "main")

    def test_broken_file_says_so(self):
        save_picked("tower", {})
        (self.root / "settings" / "tower.json").write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "settings/tower.json"):
            load_picked("tower")

    def test_decides_what_the_macro_does(self):
        """An if on a yes/no setting, and a loop counting up to a number one."""
        self.write("main", [
            setting("boss", "bool", False), setting("towers", "number", 3),
            {"type": "set", "name": "placed", "value": 0},
            {"type": "if", "condition": var("boss"), "then": [{"type": "set", "name": "mode", "value": "boss"}]},
            {"type": "repeat_until", "condition": compare(var("placed"), ">=", var("towers")), "do": [
                {"type": "set", "name": "placed", "value": {"reporter": "add", "of": [var("placed"), 1]}}]}])
        self.assertEqual(self.play().variables, {"boss": False, "towers": 3, "placed": 3})
        save_picked("tower", {"main": {"boss": True, "towers": 5}})
        self.assertEqual(self.play().variables, {"boss": True, "towers": 5, "placed": 5, "mode": "boss"})


class TestConditions(unittest.TestCase):
    def met(self, entry, **variables):
        return condition_from_entry(entry).is_met(variables)

    def test_compare(self):
        for a, op, b, expected in [(5, ">=", 5, True), (4, ">=", 5, False), (4, "<", 5, True),
                                   (4, "!=", 5, True), ("Fire Mage", "==", "firemage", True),
                                   ("Mage", "!=", "Archer", True)]:
            with self.subTest(a=a, op=op, b=b):
                self.assertIs(self.met(compare(a, op, b)), expected)
                self.assertIs(self.met(compare(var("a"), op, var("b")), a=a, b=b), expected)

    def test_mistakes_show_when_it_loads(self):
        for entry in (compare(1, "=", 1), compare(1, "==", "1"), compare("a", "<", "b"),
                      compare([1, 2], "==", [1, 2]), {"condition": "compare", "op": "==", "of": [1]}):
            with self.subTest(entry), self.assertRaises(ValueError):
                condition_from_entry(entry)

    def test_variable_of_the_wrong_kind(self):
        for entry in (compare(var("a"), "<", 5), var("a")):
            with self.subTest(entry), self.assertRaises(ValueError):
                self.met(entry, a="five")

    def test_not_met_while_not_on_screen(self):
        with mock.patch.object(Variable, "report", side_effect=NotFound("no number")):
            self.assertFalse(self.met(compare(var("coins"), ">=", 5)))

    def test_inside_and_or_not(self):
        yes, no = var("yes"), var("no")
        for entry, expected in [({"condition": "and", "of": [yes, no]}, False),
                                ({"condition": "or", "of": [no, yes]}, True),
                                ({"condition": "not", "of": no}, True)]:
            with self.subTest(entry):
                self.assertIs(self.met(entry, yes=True, no=False), expected)


if __name__ == "__main__":
    unittest.main()
