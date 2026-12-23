"""Tests for FindText (the condition behind click_text) and loading click_text.

Run with:
    python tests/test_conditions.py

Nothing real is used: the screen is a FakeReader holding a list of text
boxes, the Roblox window comes from a fake robloxWindow module, and
data/memory/<game>.json is written to a temporary folder.
"""
import json
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import macroapp.macro.loader as macroModule
import macroapp.game_profile as gameProfile
import macroapp.macro.conditions as waitCondition
from macroapp.macro.loader import Macro
from macroapp.vision.area import Area, AreaType
from macroapp.macro.command import (CommandType, PressType,
                                commands_from_dict, DEFAULT_FIND_MS, DEFAULT_HOLD_MS)
from macroapp.macro.condition_registry import CONDITIONS, condition_from_entry
from macroapp.macro.conditions import FindText, SEARCH_PADDING

WINDOW = Area("Roblox", 1000, 100, 1920, 1080, AreaType.READABLE)


def text_box(text, x, y, w=100, h=40):
    return Area(text, x, y, w, h, AreaType.READABLE, text)


class FakeReader:
    """What's on screen is `self.screen`, a list of text boxes. Reads return
    the boxes fully inside the region, like OCR on a screenshot of it."""

    def __init__(self):
        self.screen = []
        self.reads = []         # (x, y, w, h) of each read
        self.boxes_read = 0     # boxes handed out by read_biggest_first

    def read(self, x, y, w, h, **kwargs):
        self.reads.append((x, y, w, h))
        return [b for b in self.screen
                if b.x >= x and b.y >= y and b.x + b.w <= x + w and b.y + b.h <= y + h]

    def read_biggest_first(self, x, y, w, h, **kwargs):
        inside = self.read(x, y, w, h)
        for box in sorted(inside, key=lambda b: b.h, reverse=True):
            self.boxes_read += 1
            yield box

    read_window_biggest_first = read_biggest_first  # what it remembers is tested in test_screen_reader


class FindTextTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

        self.reader = FakeReader()
        self.window = WINDOW
        fake_window_module = types.ModuleType("macroapp.vision.roblox_window")
        fake_window_module.get_roblox_area = lambda: self.window
        for patcher in (
            mock.patch.object(gameProfile, "MEMORY_DIR", self.tmp / "memory"),
            mock.patch.object(macroModule, "MACROS_DIR", self.tmp / "macros"),
            mock.patch.object(waitCondition, "_reader", self.reader),
            mock.patch.dict(sys.modules, {"macroapp.vision.roblox_window": fake_window_module}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.profile = gameProfile.GameProfile("tower")
        self.profile.add_button("lobby", "play", "Play")
        self.profile.add_button("in_game", "play", "Play")
        self.profile.save()

    def store(self, screen, name, box):
        self.profile.update_button(screen, name, box, WINDOW)
        self.profile.save()

    def stored(self, screen="lobby", name="play"):
        return gameProfile.GameProfile.load("tower").positions.get("1920x1080", {}) \
            .get(screen, {}).get(name)

    def whole_window(self):
        return (WINDOW.x, WINDOW.y, WINDOW.w, WINDOW.h)


class TestFindText(FindTextTest):
    def test_not_on_screen(self):
        self.reader.screen = [text_box("Shop", 1100, 200)]
        find = FindText("tower", "lobby", "play")
        self.assertFalse(find.is_met())
        self.assertIsNone(find.found)

    def test_no_window_does_not_read(self):
        self.window = None
        self.assertFalse(FindText("tower", "lobby", "play").is_met())
        self.assertEqual(self.reader.reads, [])

    def test_never_found_reads_whole_window_and_stores_it(self):
        play = text_box("Play", 1800, 700)
        self.reader.screen = [play]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(find.found, play)
        self.assertEqual(self.reader.reads, [self.whole_window()])
        self.assertEqual(self.stored(), {"x": 800, "y": 600, "w": 100, "h": 40})

    def test_stored_and_still_there_reads_only_around_it(self):
        play = text_box("Play", 1800, 700)
        self.store("lobby", "play", play)
        self.reader.screen = [play]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(find.found, play)
        p = SEARCH_PADDING
        self.assertEqual(self.reader.reads, [(1800 - p, 700 - p, 100 + 2 * p, 40 + 2 * p)])

    def test_not_at_stored_place_gives_up_without_reading_whole_window(self):
        self.store("lobby", "play", text_box("Play", 1800, 700))
        self.reader.screen = [text_box("Play", 1200, 300)]  # elsewhere in the window
        find = FindText("tower", "lobby", "play")
        self.assertFalse(find.is_met())
        self.assertIsNone(find.found)
        self.assertEqual(len(self.reader.reads), 1)
        self.assertNotEqual(self.reader.reads[0], self.whole_window())
        self.assertEqual(self.stored(), {"x": 800, "y": 600, "w": 100, "h": 40})  # unchanged

    def test_moved_a_little_is_found_and_stored(self):
        self.store("lobby", "play", text_box("Play", 1800, 700))
        nudged = text_box("Play", 1820, 690)  # still inside the margin
        self.reader.screen = [nudged]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(find.found, nudged)
        self.assertEqual(self.stored(), {"x": 820, "y": 590, "w": 100, "h": 40})

    def test_misread_at_stored_place_still_found(self):
        self.store("lobby", "play", text_box("Play", 1800, 700))
        lay = text_box("lay", 1815, 700)  # OCR dropped the P
        self.reader.screen = [lay]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(find.found, lay)

    def test_exact_beats_a_closer_misread(self):
        self.store("lobby", "play", text_box("Play", 1800, 700))
        exact = text_box("Play", 1830, 720)
        self.reader.screen = [text_box("lay", 1800, 700), exact]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(find.found, exact)

    def test_misread_not_accepted_in_whole_window(self):
        self.reader.screen = [text_box("lay", 1800, 700)]
        self.assertFalse(FindText("tower", "lobby", "play").is_met())

    def test_search_around_stored_stays_inside_window(self):
        corner = text_box("Play", WINDOW.x + 5, WINDOW.y + 5)
        self.store("lobby", "play", corner)
        self.reader.screen = [corner]
        self.assertTrue(FindText("tower", "lobby", "play").is_met())
        x, y, w, h = self.reader.reads[0]
        self.assertEqual((x, y), (WINDOW.x, WINDOW.y))

    def test_screens_have_their_own_positions(self):
        lobby_play = text_box("Play", 1800, 700)
        self.store("lobby", "play", lobby_play)
        game_play = text_box("Play", 1050, 1100)
        self.reader.screen = [game_play]
        find = FindText("tower", "in_game", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(find.found, game_play)
        self.assertEqual(self.reader.reads, [self.whole_window()])  # lobby's place not used
        self.assertEqual(self.stored("lobby"), {"x": 800, "y": 600, "w": 100, "h": 40})

    def test_whole_words_only(self):
        self.reader.screen = [text_box("Replay", 1200, 300), text_box("Players: 3", 1400, 300)]
        self.assertFalse(FindText("tower", "lobby", "play").is_met())

    def test_other_words_around_it_allowed(self):
        self.reader.screen = [text_box("Play now", 1400, 300, w=160)]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual((find.found.x, find.found.w), (1400, 80))  # just "Play", not "now"

    def test_case_and_spacing_ignored(self):
        self.profile.add_button("lobby", "next", "Next  Layer")
        self.profile.save()
        self.reader.screen = [text_box(" NEXT layer", 1200, 300)]
        self.assertTrue(FindText("tower", "lobby", "next").is_met())

    def test_missing_or_extra_space_still_matches(self):
        self.profile.add_button("lobby", "summer_event", "Summer Event")
        self.profile.save()
        for read in ("SummerEvent", "Summer  Event", "SUMMER EVENT"):
            with self.subTest(read=read):
                self.reader.screen = [text_box(read, 1200, 300)]
                self.assertTrue(FindText("tower", "lobby", "summer_event").is_met())

    def test_words_read_apart_are_joined(self):
        self.profile.add_button("lobby", "summer_event", "Summer Event")
        self.profile.save()
        summer, event = text_box("Summer", 1200, 300, w=120), text_box("Event", 1335, 302, w=100)
        self.reader.screen = [event, summer]
        find = FindText("tower", "lobby", "summer_event")
        self.assertTrue(find.is_met())
        self.assertEqual((find.found.x, find.found.y), (1200, 300))
        self.assertEqual((find.found.w, find.found.h), (235, 42))  # around both words
        self.assertEqual(find.found.content, "Summer Event")

    def test_words_not_joined_across_lines_or_gaps_or_backwards(self):
        self.profile.add_button("lobby", "summer_event", "Summer Event")
        self.profile.save()
        layouts = {
            "different lines": [text_box("Summer", 1200, 300), text_box("Event", 1200, 360)],
            "next line, to the right": [text_box("Summer", 1200, 300), text_box("Event", 1310, 360)],
            "far apart": [text_box("Summer", 1200, 300), text_box("Event", 1500, 300)],
            "wrong order": [text_box("Event", 1200, 300), text_box("Summer", 1310, 300)],
        }
        for name, screen in layouts.items():
            with self.subTest(name):
                self.reader.screen = screen
                self.assertFalse(FindText("tower", "lobby", "summer_event").is_met())

    def test_whole_window_stops_reading_at_first_match(self):
        self.reader.screen = [text_box(f"small text {i}", 1050, 150 + 20 * i, h=15)
                              for i in range(30)]
        self.reader.screen.append(text_box("Play", 1800, 700, h=60))  # biggest text
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(self.reader.boxes_read, 1)
        self.assertEqual(find.last_read, ["Play"])

    def test_saved_spot_reads_everything_there(self):
        play = text_box("Play", 1800, 700)
        self.store("lobby", "play", play)
        self.reader.screen = [play, text_box("x", 1780, 680, w=10, h=10)]
        self.assertTrue(FindText("tower", "lobby", "play").is_met())
        self.assertEqual(self.reader.boxes_read, 2)

    def test_stats_first_time_whole_window(self):
        self.reader.screen = [text_box("Shop", 1100, 200)]
        find = FindText("tower", "lobby", "play")
        find.is_met()
        self.assertEqual((find.reads, find.searched, find.last_read), (1, "whole window", ["Shop"]))
        self.assertIsNone(find.seconds_to_find)
        self.reader.screen.append(text_box("Play", 1800, 700))
        find.is_met()
        self.assertEqual(find.reads, 2)
        self.assertIsNotNone(find.seconds_to_find)

    def test_stats_saved_spot(self):
        play = text_box("Play", 1800, 700)
        self.store("lobby", "play", play)
        self.reader.screen = [play]
        find = FindText("tower", "lobby", "play")
        find.is_met()
        self.assertEqual((find.reads, find.searched, find.last_read), (1, "saved spot", ["Play"]))

    def test_two_matches_picks_closest_to_stored(self):
        self.store("lobby", "play", text_box("Play", 1800, 700))
        # both inside the margin around the stored place
        near = text_box("Play", 1810, 710)
        far = text_box("Play", 1760, 660)
        self.reader.screen = [far, near]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.assertEqual(find.found, near)

    def test_found_cleared_when_next_check_fails(self):
        self.reader.screen = [text_box("Play", 1800, 700)]
        find = FindText("tower", "lobby", "play")
        self.assertTrue(find.is_met())
        self.reader.screen = []
        self.assertFalse(find.is_met())
        self.assertIsNone(find.found)

    def test_window_size_change_searches_again(self):
        self.store("lobby", "play", text_box("Play", 1800, 700))
        self.window = Area("Roblox", 1000, 100, 1280, 720, AreaType.READABLE)
        self.reader.screen = [text_box("Play", 1500, 500)]
        self.assertTrue(FindText("tower", "lobby", "play").is_met())
        self.assertEqual(self.reader.reads, [(1000, 100, 1280, 720)])
        saved = gameProfile.GameProfile.load("tower").positions
        self.assertEqual(saved["1280x720"]["lobby"]["play"], {"x": 500, "y": 400, "w": 100, "h": 40})
        self.assertEqual(saved["1920x1080"]["lobby"]["play"]["x"], 800)  # old size kept

    def test_button_removed_from_file(self):
        find = FindText("tower", "lobby", "play")
        self.profile.buttons["lobby"].pop("play")
        self.profile.save()
        with self.assertRaises(KeyError):
            find.is_met()


class TestLoadClickText(FindTextTest):
    def entry(self, **extra):
        return {"type": "click_text", "screen": "lobby", "button": "play", **extra}

    def test_expands_to_find_then_click(self):
        wait_till, down, hold, up = commands_from_dict(self.entry(hold=80, wait_duration=5000),
                                                       "tower")
        find = wait_till.info.condition
        self.assertEqual(wait_till.type, CommandType.WAIT_UNTIL)
        self.assertEqual((find.game, find.screen, find.button), ("tower", "lobby", "play"))
        self.assertEqual(wait_till.info.max_duration, 5000)
        self.assertEqual((down.info.press_type, up.info.press_type), (PressType.DOWN, PressType.UP))
        self.assertTrue(wait_till.info.stop_if_unmet)
        self.assertIs(down.info.target, find)
        self.assertIs(up.info.target, find)
        self.assertEqual(hold.info.duration, 80)

    def test_defaults(self):
        wait_till, _, hold, _ = commands_from_dict(self.entry(), "tower")
        self.assertEqual(wait_till.info.max_duration, DEFAULT_FIND_MS)
        self.assertEqual(hold.info.duration, DEFAULT_HOLD_MS)

    def test_each_click_text_has_its_own_find(self):
        a = commands_from_dict(self.entry(), "tower")
        b = commands_from_dict(self.entry(), "tower")
        self.assertIsNot(a[0].info.condition, b[0].info.condition)

    def test_bad_entries(self):
        bad = [
            (self.entry(), None, "needs to know the game"),
            ({"type": "click_text", "button": "play"}, "tower", 'needs a "screen" and a "button"'),
            ({"type": "click_text", "screen": "lobby"}, "tower", 'needs a "screen" and a "button"'),
            (self.entry(button="shop"), "tower", "no button called 'shop'"),
            (self.entry(screen="game_end"), "tower", "on screen 'game_end'"),
            (self.entry(wait_duration="soon"), "tower", "wait_duration"),
            (self.entry(hold="long"), "tower", "long"),
        ]
        for entry, game, message in bad:
            with self.subTest(entry=entry, game=game):
                with self.assertRaises(ValueError) as caught:
                    commands_from_dict(entry, game)
                self.assertIn(message, str(caught.exception))

    def test_loader_passes_game(self):
        folder = self.tmp / "macros" / "tower"
        folder.mkdir(parents=True)
        (folder / "go.json").write_text(json.dumps([self.entry()]), encoding="utf-8")
        macro = Macro()
        macro.load_commands("tower", None, "go")
        self.assertEqual(macro.commands[0].info.condition.game, "tower")

    def test_loader_reports_unknown_button(self):
        folder = self.tmp / "macros" / "tower"
        folder.mkdir(parents=True)
        (folder / "go.json").write_text(json.dumps([self.entry(button="shop")]), encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            Macro().load_commands("tower", None, "go")
        self.assertIn("go, command 0", str(caught.exception))
        self.assertIn("no button called 'shop'", str(caught.exception))


class TestTextVisible(FindTextTest):
    def visible(self, text, variables=None):
        return condition_from_entry({"condition": "text_visible", "text": text}, "tower").is_met(variables)

    def test_anywhere_in_the_window(self):
        self.reader.screen = [text_box("Victory!", 1800, 700)]
        self.assertTrue(self.visible("victory"))
        self.assertFalse(self.visible("Defeat"))

    def test_text_from_a_variable(self):
        self.reader.screen = [text_box("Mage", 1800, 700)]
        tower = {"reporter": "var", "name": "tower"}
        self.assertTrue(self.visible(tower, {"tower": "Mage"}))
        self.assertFalse(self.visible(tower, {"tower": ""}))

    def test_not_met_while_roblox_isnt_open(self):
        self.window = None
        self.assertFalse(self.visible("Victory"))

    def test_remembers_where_it_was(self):
        self.reader.screen = [text_box("Victory", 1800, 700)]
        self.visible("Victory")
        self.assertEqual(gameProfile.GameProfile.load("tower").texts,
                         {"1920x1080": {"": {"Victory": {"x": 800, "y": 600, "w": 100, "h": 40}}}})
        self.reader.reads.clear()
        self.assertTrue(self.visible("Victory"))
        self.reader.screen = []
        self.assertFalse(self.visible("Victory"))
        p = SEARCH_PADDING
        self.assertEqual(self.reader.reads, [(1800 - p, 700 - p, 100 + 2 * p, 40 + 2 * p)] * 2)

    def test_looks_everywhere_again_after_a_while(self):
        self.reader.screen = [text_box("Victory", 1800, 700)]
        self.visible("Victory")
        self.reader.screen = [text_box("Victory", 1200, 300)]
        condition = condition_from_entry({"condition": "text_visible", "text": "Victory"}, "tower")
        with mock.patch.object(waitCondition.time, "monotonic") as clock:
            clock.return_value = 100.0
            self.assertFalse(condition.is_met())
            clock.return_value += waitCondition.LOOK_EVERYWHERE_EVERY + 1
            self.assertTrue(condition.is_met())
            self.assertTrue(condition.is_met())
        self.assertEqual(self.reader.reads.count(self.whole_window()), 2)

    def test_screens_are_remembered_apart(self):
        self.reader.screen = [text_box("Play", 1800, 700)]
        for screen in ("lobby", "in_game"):
            condition_from_entry({"condition": "text_visible", "text": "Play", "screen": screen}, "tower").is_met()
        self.assertEqual(self.reader.reads, [self.whole_window()] * 2)

    def test_needs_a_text(self):
        for text in ("", "  ", None, [1, 2]):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.visible(text)

    def test_says_what_it_waits_for(self):
        self.assertEqual(str(condition_from_entry({"condition": "text_visible", "text": "Play"}, "tower")),
                         "text 'Play' on screen")


class TestButtonVisible(FindTextTest):
    def entry(self, **extra):
        return {"type": "wait_until", "max_duration": 600000, "condition": "button_visible",
                "screen": "lobby", "button": "play", **extra}

    def test_registered(self):
        self.assertIs(CONDITIONS["button_visible"], FindText)
        self.assertIn("always", CONDITIONS)

    def test_builds_find_text(self):
        [cmd] = commands_from_dict(self.entry(), "tower")
        find = cmd.info.condition
        self.assertEqual(cmd.type, CommandType.WAIT_UNTIL)
        self.assertIsInstance(find, FindText)
        self.assertEqual((find.game, find.screen, find.button), ("tower", "lobby", "play"))
        self.assertEqual(cmd.info.max_duration, 600000)
        self.assertFalse(cmd.info.stop_if_unmet)  # unlike click_text, carries on if unmet

    def test_waits_without_clicking(self):
        [cmd] = commands_from_dict(self.entry(), "tower")
        self.reader.screen = [text_box("Play", 1800, 700)]
        self.assertTrue(cmd.info.condition.is_met())

    def test_bad_entries(self):
        bad = [
            (self.entry(), None, "needs to know the game"),
            (self.entry(screen=None), "tower", 'needs a "screen" and a "button"'),
            (self.entry(button=""), "tower", 'needs a "screen" and a "button"'),
            (self.entry(button="shop"), "tower", "no button called 'shop'"),
            (self.entry(condition="nope"), "tower", "unknown condition 'nope'"),
        ]
        for entry, game, message in bad:
            with self.subTest(entry=entry, game=game):
                with self.assertRaises(ValueError) as caught:
                    commands_from_dict(entry, game)
                self.assertIn(message, str(caught.exception))
                if message.startswith("needs"):
                    self.assertIn("'button_visible'", str(caught.exception))

    def test_always_still_works_without_game(self):
        [cmd] = commands_from_dict({"type": "wait_until", "max_duration": 10,
                                    "condition": "always"})
        self.assertTrue(cmd.info.condition.is_met())

    def test_loader_passes_game(self):
        folder = self.tmp / "macros" / "tower"
        folder.mkdir(parents=True)
        (folder / "end.json").write_text(json.dumps([self.entry()]), encoding="utf-8")
        macro = Macro()
        macro.load_commands("tower", None, "end")
        self.assertEqual(macro.commands[0].info.condition.game, "tower")


class TestReadTurns(unittest.TestCase):
    """The macro's screen reads go before event checks' (see conditions.background)."""

    def setUp(self):
        self.log = []

    def event_read(self, cuttable, boxes=30):
        """An event check reading `boxes` text boxes, one every 10 ms."""
        def read():
            with waitCondition.background(cuttable):
                try:
                    with waitCondition._turns():
                        for box in range(boxes):
                            self.reading.set()
                            time.sleep(0.01)
                            waitCondition._turns.give_way()
                            self.log.append(box)
                except waitCondition.CutOff:
                    self.log.append("cut off")
        self.reading = threading.Event()
        thread = threading.Thread(target=read)
        thread.start()
        self.reading.wait(2)
        return thread

    def macro_read(self):
        with waitCondition._turns():
            self.log.append("macro")

    def test_an_event_read_gives_way_between_boxes(self):
        thread = self.event_read(cuttable=True)
        self.macro_read()
        thread.join()
        self.assertEqual(self.log[-2:], ["cut off", "macro"])
        self.assertLess(len(self.log), 6)  # it stopped at the next box, not at the end

    def test_one_not_to_be_cut_off_finishes_first(self):
        thread = self.event_read(cuttable=False)
        self.macro_read()
        thread.join()
        self.assertEqual(self.log, [*range(30), "macro"])

    def test_waiting_macro_reads_go_first(self):
        first_done = threading.Event()
        def macro_first():
            with waitCondition._turns():
                self.log.append("macro 1")
                first_done.wait(2)
        threads = [threading.Thread(target=macro_first)]
        threads[0].start()
        time.sleep(0.05)
        def event_check():
            with waitCondition.background(), waitCondition._turns():
                self.log.append("event")
        threads.append(threading.Thread(target=event_check))
        threads[1].start()
        time.sleep(0.05)  # the event check is waiting...
        threads.append(threading.Thread(target=self.macro_read))
        threads[2].start()
        time.sleep(0.05)  # ...and so is the macro, which came after it
        first_done.set()
        for thread in threads:
            thread.join(2)
        self.assertEqual(self.log, ["macro 1", "macro", "event"])


if __name__ == "__main__":
    unittest.main()
