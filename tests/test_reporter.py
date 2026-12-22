"""Tests for reporters (blocks that give back a value) and the statements
that use them: set, click with "at", type with a reporter.

Run with:
    python tests/test_reporter.py

The screen is test_readables' FakeReader and fake Roblox window; the player's
input goes to MockController.
"""
import time
import unittest

from fakes import MockController
from test_readables import COINS, ReadableTest, text_box

from macroapp.macro.command import Command, CommandType, SetVar, commands_from_dict
from macroapp.macro.player import MacroPlayer, TaskState
from macroapp.macro.reporter import MTypes, NotFound, Reporter, reporter_from_entry

READ_COINS = {"screen": "in_game", "area": "coins"}


class ReporterTest(ReadableTest):
    def setUp(self):
        super().setUp()
        # position_of text reads the whole window, biggest text first
        def read_biggest_first(x, y, w, h, **kwargs):
            yield from self.reader.read_area(text_box("", x, y, w, h))
        self.reader.read_biggest_first = read_biggest_first
        self.reader.read_window_biggest_first = read_biggest_first

    def report(self, entry, wanted=tuple(MTypes), variables=None):
        return reporter_from_entry(entry, "tower", wanted).report(variables or {})


class TestValues(ReporterTest):
    def test_constants(self):
        for entry, expected in [("abc", "abc"), (12, 12), ([100, 200], (100, 200)), (True, True)]:
            with self.subTest(entry=entry):
                self.assertEqual(self.report(entry), expected)

    def test_read_text_left_to_right(self):
        self.reader.screen = [text_box("coins", 2700, 145), text_box("Gold", 2610, 145)]
        self.assertEqual(self.report({"reporter": "read_text", **READ_COINS}), "Gold coins")

    def test_read_number(self):
        self.reader.screen = [text_box("1,250", COINS.x + 10, 145)]
        self.assertEqual(self.report({"reporter": "read_number", **READ_COINS}), 1250)

    def test_no_number_is_an_error(self):
        self.reader.screen = [text_box("Loading", COINS.x + 10, 145)]
        with self.assertRaisesRegex(ValueError, "no number in 'coins'.*'Loading'"):
            self.report({"reporter": "read_number", **READ_COINS})

    def test_position_of_text_plus_offset(self):
        self.reader.screen = [text_box("Captcha", 1500, 400, 100, 40)]
        entry = {"reporter": "add", "of": [{"reporter": "position_of", "text": "captcha"}, [0, 170]]}
        self.assertEqual(self.report(entry), (550, 490))  # from the window's corner, (1000, 100)

    def test_position_of_what_was_read(self):
        self.reader.screen = [text_box("Gold", 2610, 145), text_box("Silver", 1500, 400)]
        entry = {"reporter": "position_of", "text": {"reporter": "read_text", **READ_COINS}}
        self.assertEqual(self.report(entry), (1640, 60))

    def test_text_not_on_screen_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "couldn't see 'Captcha'"):
            self.report({"reporter": "position_of", "text": "Captcha"})

    def test_add_numbers_and_variables(self):
        entry = {"reporter": "add", "of": [{"reporter": "var", "name": "n"}, 2]}
        self.assertEqual(self.report(entry, variables={"n": 3}), 5)

    def test_unset_variable_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "'n' hasn't been set"):
            self.report({"reporter": "var", "name": "n"})


class TestLoadErrors(ReporterTest):
    def test_wrong_type(self):
        with self.assertRaisesRegex(ValueError, "is a text, but this needs a position"):
            reporter_from_entry("abc", "tower", (MTypes.POSITION,))

    def test_add_needs_matching_types(self):
        with self.assertRaisesRegex(ValueError, "is a number, but this needs a position"):
            reporter_from_entry({"reporter": "add", "of": [[0, 1], 5]}, "tower", tuple(MTypes))

    def test_unknown_reporter(self):
        with self.assertRaisesRegex(ValueError, "one of"):
            reporter_from_entry({"reporter": "nope"}, "tower", tuple(MTypes))

    def test_unknown_readable(self):
        with self.assertRaisesRegex(ValueError, "no readable called 'gems'"):
            reporter_from_entry({"reporter": "read_text", "screen": "in_game", "area": "gems"},
                                "tower", tuple(MTypes))

    def test_click_at_needs_a_position(self):
        with self.assertRaisesRegex(ValueError, "this needs a position"):
            commands_from_dict({"type": "click", "at": {"reporter": "read_text", **READ_COINS}},
                               "tower")

    def test_type_takes_a_number(self):
        cmds = commands_from_dict({"type": "type", "text": {"reporter": "read_number", **READ_COINS}},
                                  "tower")
        self.assertEqual([c.type for c in cmds], [CommandType.SET, CommandType.TYPE])


# ---------------------------------------------------------------- player

class Gives(Reporter):
    """Gives `answers` in turn (then the last one forever), raising any that
    are exceptions. Each takes `seconds`, like a screen read."""

    def __init__(self, *answers, seconds=0.0):
        self.answers = answers
        self.seconds = seconds
        self.calls = 0

    def report(self, variables):
        self.calls += 1
        time.sleep(self.seconds)
        answer = self.answers[min(self.calls, len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


def set_var(name, reporter, max_duration=5000):
    return Command(CommandType.SET, SetVar(name, reporter, max_duration))


class PlayerTest(unittest.TestCase):
    def setUp(self):
        self.ct = MockController()
        self.player = MacroPlayer()
        self.player.ct = self.ct
        self.player.start()
        self.addCleanup(self.player.shutdown)

    def play(self, cmds):
        task = self.player.play(cmds)
        end = time.monotonic() + 5
        while task.state != TaskState.DONE:
            self.assertLess(time.monotonic(), end, f"stuck in {task.state.name}")
            time.sleep(0.01)
        return task

    def keys(self):
        return [args[0] for _, name, args in self.ct.events if name == "key_down"]


class TestPlayer(PlayerTest):
    def test_set_stores_the_value(self):
        task = self.play([set_var("n", Gives(7))])
        self.assertEqual(task.variables, {"n": 7})

    def test_click_at(self):
        cmds = commands_from_dict({"type": "click", "at": {"reporter": "var", "name": "p"}})
        self.play([set_var("p", Gives((10.4, 20))), *cmds])
        self.assertEqual([args for _, (args) in self.ct.clicks()], [(10, 20)])

    def test_click_at_text_stops_the_macro(self):
        cmds = commands_from_dict({"type": "click", "at": {"reporter": "var", "name": "p"}})
        task = self.play([set_var("p", Gives("abc")), *cmds])
        self.assertIn("should be a position, not 'abc'", task.error)
        self.assertEqual(self.ct.clicks(), [])

    def test_type_then_carry_on(self):
        cmds = commands_from_dict({"type": "type", "text": {"reporter": "var", "name": "n"},
                                   "hold": 0, "gap": 0})
        tail = commands_from_dict({"type": "tap", "key": "z", "hold": 0})
        self.play([set_var("n", Gives(98)), *cmds, *tail])
        self.assertEqual(self.keys(), ["9", "8", "z"])

    def test_error_stops_and_says_why(self):
        task = self.play([set_var("n", Gives(ValueError("couldn't see 'Captcha'"))),
                          *commands_from_dict({"type": "tap", "key": "z"})])
        self.assertEqual(task.error, "couldn't work out 'n': couldn't see 'Captcha'")
        self.assertEqual(self.keys(), [])

    def test_not_found_tries_again(self):
        reporter = Gives(NotFound("couldn't see 'Captcha'"), NotFound("same"), 7)
        task = self.play([set_var("n", reporter)])
        self.assertEqual(reporter.calls, 3)
        self.assertEqual(task.variables, {"n": 7})
        self.assertIsNone(task.error)

    def test_gives_up_and_says_what_it_couldnt_find(self):
        task = self.play([set_var("n", Gives(NotFound("couldn't see 'Captcha' on screen")), 300),
                          *commands_from_dict({"type": "tap", "key": "z"})])
        self.assertEqual(task.error, "gave up after 0.3 s working out 'n': "
                                     "couldn't see 'Captcha' on screen")
        self.assertEqual(self.keys(), [])

    def test_found_cancels_its_timeout(self):
        # the 0.3 s timeout would fire during the wait if it were still set
        task = self.play([set_var("a", Gives(1), 300),
                          *commands_from_dict({"type": "wait", "duration": 400})])
        self.assertIsNone(task.error)

    def test_pause_works_it_out_again(self):
        reporter = Gives(1, seconds=0.2)
        task = self.player.play([set_var("n", reporter)])
        time.sleep(0.05)
        self.player.pause()
        time.sleep(0.3)  # the first answer comes while paused: dropped
        self.player.resume()
        end = time.monotonic() + 5
        while task.state != TaskState.DONE:
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)
        self.assertEqual(reporter.calls, 2)
        self.assertEqual(task.variables, {"n": 1})


if __name__ == "__main__":
    unittest.main()
