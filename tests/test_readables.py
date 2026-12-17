"""Tests for readables: areas set by hand in the game's profile, read by the
"number" and "text" conditions.

Run with:
    python tests/test_readables.py

Nothing real is used: the screen is a FakeReader holding a list of text boxes,
the Roblox window comes from a fake roblox_window module, and
data/memory/<game>.json is written to a temporary folder.
"""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import macroapp.game_profile as gameProfile
import macroapp.macro.conditions as conditions
from macroapp.game_profile import GameProfile
from macroapp.macro.command import CommandType, commands_from_dict
from macroapp.macro.condition_registry import condition_from_entry
from macroapp.macro.conditions import ReadNumber, ReadText
from macroapp.vision.area import Area, AreaType

WINDOW = Area("Roblox", 1000, 100, 1920, 1080, AreaType.READABLE)
COINS = Area("coins", 2600, 140, 300, 40, AreaType.READABLE)  # in screen coordinates


def text_box(text, x, y=145, w=60, h=30):
    return Area(text, x, y, w, h, AreaType.READABLE, text)


class FakeReader:
    """What's on screen is `self.screen`, a list of text boxes. Reads return
    the boxes fully inside the region, in no particular order."""

    def __init__(self):
        self.screen = []
        self.reads = []  # each region read

    def read_area(self, area, **kwargs):
        self.reads.append(area)
        inside = [b for b in self.screen if b.x >= area.x and b.y >= area.y
                  and b.x + b.w <= area.x + area.w and b.y + b.h <= area.y + area.h]
        return list(reversed(inside))  # the reader's order isn't left to right


class ReadableTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.memory = Path(tmp.name)

        self.reader = FakeReader()
        self.window = WINDOW
        fake_window_module = types.ModuleType("macroapp.vision.roblox_window")
        fake_window_module.get_roblox_area = lambda: self.window
        for patcher in (
            mock.patch.object(gameProfile, "MEMORY_DIR", self.memory),
            mock.patch.object(conditions, "_reader", self.reader),
            mock.patch.dict(sys.modules, {"macroapp.vision.roblox_window": fake_window_module}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        profile = GameProfile("tower")
        profile.set_readable("in_game", "coins", COINS, WINDOW)
        profile.save()

    def condition(self, kind="number", op=">=", value=500, **extra):
        entry = {"condition": kind, "screen": "in_game", "area": "coins",
                 "op": op, "value": value, **extra}
        return condition_from_entry(entry, "tower")

    def show(self, *texts):
        """Put these texts in the coins area, left to right."""
        self.reader.screen = [text_box(text, COINS.x + 70 * i) for i, text in enumerate(texts)]


class TestProfile(ReadableTest):
    def test_stored_relative_to_the_window(self):
        data = json.loads((self.memory / "tower.json").read_text(encoding="utf-8"))
        self.assertEqual(data["readables"],
                         {"1920x1080": {"in_game": {"coins": {"x": 1600, "y": 40, "w": 300, "h": 40}}}})

    def test_get_follows_the_window(self):
        moved = Area("Roblox", 0, 0, 1920, 1080, AreaType.READABLE)
        area = GameProfile.load("tower").get_readable("in_game", "coins", moved)
        self.assertEqual((area.x, area.y, area.w, area.h), (1600, 40, 300, 40))
        self.assertEqual(area.area_type, AreaType.READABLE)

    def test_other_window_size_has_none(self):
        small = Area("Roblox", 1000, 100, 1280, 720, AreaType.READABLE)
        profile = GameProfile.load("tower")
        self.assertIsNone(profile.get_readable("in_game", "coins", small))
        self.assertTrue(profile.has_readable("in_game", "coins"))  # set at some size
        self.assertFalse(profile.has_readable("lobby", "coins"))
        self.assertFalse(profile.has_readable("in_game", "wave"))

    def test_file_without_readables_loads(self):
        (self.memory / "old.json").write_text(json.dumps({"buttons": {}, "positions": {}}),
                                              encoding="utf-8")
        self.assertEqual(GameProfile.load("old").readables, {})

    def test_bad_box_in_file(self):
        bad = {"readables": {"1920x1080": {"in_game": {"coins": {"x": 1, "y": 2}}}}}
        (self.memory / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            GameProfile.load("bad")
        self.assertIn("readable 'coins' on 'in_game' at 1920x1080 needs x, y, w and h",
                      str(caught.exception))

    def test_needs_screen_and_name(self):
        with self.assertRaises(ValueError):
            GameProfile("tower").set_readable("", "coins", COINS, WINDOW)


class TestNumber(ReadableTest):
    def test_ops(self):
        self.show("500")
        for op, expected in [("==", True), ("!=", False), ("<", False), ("<=", True),
                             (">", False), (">=", True)]:
            with self.subTest(op=op):
                self.assertIs(self.condition(op=op, value=500).is_met(), expected)

    def test_reads_only_its_area(self):
        self.reader.screen = [text_box("9999", 100, 100)]  # elsewhere on screen
        self.show("12")
        self.assertFalse(self.condition(op=">", value=100).is_met())
        [region] = self.reader.reads
        self.assertEqual((region.x, region.y, region.w, region.h), (2600, 140, 300, 40))

    def test_commas(self):
        self.show("1,250")
        self.assertTrue(self.condition(op="==", value=1250).is_met())

    def test_first_number_left_to_right(self):
        self.show("Wave", "12/30")
        cond = self.condition(op="==", value=12)
        self.assertTrue(cond.is_met())
        self.assertEqual(cond.last_read, "Wave 12/30")

    def test_nothing_readable_is_not_met(self):
        for texts in [(), ("Coins",)]:
            with self.subTest(texts=texts):
                self.show(*texts)
                self.assertFalse(self.condition(op="<", value=10 ** 9).is_met())

    def test_no_window_is_not_met(self):
        self.window = None
        self.assertFalse(self.condition().is_met())

    def test_no_area_at_this_window_size_is_an_error(self):
        self.window = Area("Roblox", 0, 0, 1280, 720, AreaType.READABLE)
        with self.assertRaises(ValueError) as caught:
            self.condition().is_met()
        self.assertEqual(str(caught.exception),
                         "'coins' on screen 'in_game' has no area set for a 1280x720 window")

    def test_reads_again_every_check(self):
        cond = self.condition(op=">=", value=500)
        self.show("100")
        self.assertFalse(cond.is_met())
        self.show("600")
        self.assertTrue(cond.is_met())

    def test_str(self):
        self.assertEqual(str(self.condition()), "coins on screen 'in_game' >= 500")


class TestText(ReadableTest):
    def test_contains_whole_words(self):
        self.show("Victory!")
        self.assertTrue(self.condition("text", "contains", "victory").is_met())
        self.show("Replay")
        self.assertFalse(self.condition("text", "contains", "Play").is_met())

    def test_contains_across_boxes(self):
        self.show("Wave", "Complete")
        self.assertTrue(self.condition("text", "contains", "wave complete").is_met())

    def test_equals(self):
        self.show("Wave", "Complete!")
        self.assertTrue(self.condition("text", "equals", "wave complete").is_met())
        self.assertFalse(self.condition("text", "equals", "wave").is_met())


class TestFromEntry(ReadableTest):
    def test_registered(self):
        self.assertIsInstance(self.condition("number"), ReadNumber)
        self.assertIsInstance(self.condition("text", "contains", "x"), ReadText)

    def test_bad_entries(self):
        bad = [
            (dict(screen=None), 'needs a "screen" and an "area"'),
            (dict(area=""), 'needs a "screen" and an "area"'),
            (dict(op="contains"), "'number' needs \"op\": one of ['==', '!=', '<', '<=', '>', '>=']"),
            (dict(value="500"), "'number' needs \"value\": a number, not '500'"),
            (dict(value=True), 'needs "value": a number'),
            (dict(kind="text", op=">="), "'text' needs \"op\": one of ['contains', 'equals']"),
            (dict(kind="text", op="contains", value=""), "'text' needs \"value\": some text"),
            (dict(kind="text", op="contains", value="!!"), "'text' needs \"value\": some text"),
            (dict(area="wave"), "no readable called 'wave' on screen 'in_game' in tower"),
        ]
        for fields, message in bad:
            with self.subTest(fields=fields):
                fields = dict(fields)
                kind = fields.pop("kind", "number")
                entry = {"condition": kind, "screen": "in_game", "area": "coins",
                         "op": ">=", "value": 500, **fields}
                with self.assertRaises(ValueError) as caught:
                    condition_from_entry(entry, "tower")
                self.assertIn(message, str(caught.exception))

    def test_needs_the_game(self):
        with self.assertRaises(ValueError) as caught:
            condition_from_entry({"condition": "number", "screen": "in_game", "area": "coins",
                                  "op": ">=", "value": 1})
        self.assertIn("needs to know the game", str(caught.exception))

    def test_in_a_wait_until(self):
        [cmd] = commands_from_dict({"type": "wait_until", "max_duration": 100,
                                    "condition": "number", "screen": "in_game",
                                    "area": "coins", "op": ">=", "value": 500}, "tower")
        self.assertEqual(cmd.type, CommandType.WAIT_UNTIL)
        self.show("750")
        self.assertTrue(cmd.info.condition.is_met())


if __name__ == "__main__":
    unittest.main()
