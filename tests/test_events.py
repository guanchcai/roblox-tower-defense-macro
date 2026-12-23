"""Tests for "event" and "stop" blocks, from the macro file to what's played.

Run with:
    python tests/test_events.py

Files are written to a temporary folder and played into MockController, like
test_compiler's TestPlay. Events are met by flags the tests turn on and off.
"""
import time
import unittest
from unittest import mock

import macroapp.macro.player as player
from fakes import MockController
from macroapp.macro.command import CommandType, every_command
from macroapp.macro.condition_registry import CONDITIONS
from macroapp.macro.conditions import Condition, CutOff, _turns
from macroapp.macro.player import TaskState
from test_compiler import CompilerTest as _CompilerTest, cond, press, repeat_until, run, wait

TOLERANCE = 0.15  # seconds

flags = {}  # name -> whether it's met; a list gives its answers in turn, then False
             # (an exception, in either, is raised)
checks = []  # (name, background, cuttable) of each check, as the screen reads would see it


class Flag(Condition):
    def __init__(self, name):
        self.name = name

    @classmethod
    def from_entry(cls, entry, game):
        return cls(entry["flag"])

    def is_met(self, variables=None):
        thread = _turns._thread
        checks.append((self.name, getattr(thread, "background", False), getattr(thread, "cuttable", None)))
        value = flags.get(self.name, False)
        if isinstance(value, list):
            value = value.pop(0) if value else False
        if isinstance(value, Exception):
            raise value
        return value

    def __str__(self):
        return self.name


def flag(name):
    return {"condition": "flag", "flag": name}


def event(name, *do):
    return {"type": "event", "condition": flag(name), "do": list(do)}


def tap(key, hold=20):
    return {"type": "tap", "key": key, "hold": hold}


STOP = {"type": "stop"}


class EventsTest(_CompilerTest):
    def setUp(self):
        super().setUp()
        flags.clear()
        checks.clear()
        for patcher in (mock.patch.dict(CONDITIONS, {"flag": Flag}),
                        mock.patch.object(player, "POLL_INTERVAL", 0.02),
                        mock.patch.object(player, "EVENT_REST", 0.05)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ct = MockController()
        self.macro.player.ct = self.ct
        self.addCleanup(self.macro.player.shutdown)

    def start(self, *entries):
        self.load(list(entries))
        self.ct.start = time.monotonic()
        self.task = self.macro.play_macro()

    def until(self, met, what):
        end = time.monotonic() + 5
        while not met():
            if time.monotonic() > end:
                self.fail(f"never {what}: {self.task.state.name}, {self.ct.events}")
            time.sleep(0.005)

    def finish(self, error=None):
        self.until(lambda: self.task.state == TaskState.DONE, "finished")
        self.assertEqual(self.task.error, error)
        return self.keys()

    def play(self, *entries):
        self.start(*entries)
        return self.finish()

    def keys(self):
        return [args[0] for _, name, args in self.ct.events if name == "key_down"]

    def inputs(self):
        return [(name, args[0]) for _, name, args in self.ct.events]

    def time_of(self, name, key):
        return next(t for t, n, args in self.ct.events if (n, args) == (name, (key,)))


class TestCompile(EventsTest):
    def test_a_file_with_neither_is_still_a_flat_list(self):
        self.assertEqual(self.shape(self.load([wait(1), wait(2)])), ["wait 1", "wait 2"])

    def test_events_are_taken_out_of_the_files_commands(self):
        [macro] = self.load([event("a", wait(3)), wait(1), event("b"), wait(2)])
        self.assertEqual(macro.type, CommandType.MACRO)
        self.assertEqual(self.shape(macro.info.commands), ["wait 1", "wait 2"])
        self.assertEqual([self.shape(e.commands) for e in macro.info.events], [["wait 3"], []])
        self.assertEqual(self.shape(every_command([macro])), ["macro", "wait 1", "wait 2", "wait 3"])

    def test_errors(self):
        message = self.load_error([{"type": "screen", "screen": "x", "do": [event("a")]}])
        self.assertIn("main, command 0.do[0]", message)
        self.assertIn("top of a file", message)
        self.assertIn('"event" needs "condition"', self.load_error([{"type": "event", "do": []}]))
        self.assertIn("main, command 1.do[0]", self.load_error([wait(1), event("a", {"type": "clik"})]))


class TestEvent(EventsTest):
    def test_interrupts_a_wait_which_then_lasts_as_long_as_it_had_left(self):
        flags["a"] = [False, True]
        self.assertEqual(self.play(wait(300), press("z"), event("a", press("e"), wait(200))), ["e", "z"])
        self.assertAlmostEqual(self.time_of("key_down", "z"), 0.5, delta=TOLERANCE)

    def test_interrupts_a_wait_until(self):
        flags["a"] = [True]
        self.start({"type": "wait_until", "max_duration": 5000, **flag("b")}, press("z"),
                   event("a", press("e")))
        self.until(lambda: "e" in self.keys(), "pressed e")
        flags["b"] = True
        self.assertEqual(self.finish(), ["e", "z"])

    def test_interrupts_a_loop_with_no_waits(self):
        self.start(repeat_until(flag("end"), [press("l")]), event("a", press("e")))
        flags["a"] = [True]
        self.until(lambda: "e" in self.keys(), "pressed e")
        flags["end"] = True
        self.finish()

    def test_never_met_changes_nothing(self):
        self.assertEqual(self.play(wait(100), press("z"), event("a", press("e"))), ["z"])

    def test_happens_again_while_still_met(self):
        flags["a"] = [True, True, False, True]
        self.assertEqual(self.play(wait(500), press("z"), event("a", press("e"))), ["e", "e", "e", "z"])

    def test_rests_after_playing(self):
        flags["a"] = True
        with mock.patch.object(player, "EVENT_REST", 0.4):
            self.assertEqual(self.play(wait(300), press("z"), event("a", press("e"))), ["e", "z"])

    def test_each_event_gets_its_turn(self):
        flags.update(a=True, b=[True])
        self.assertIn("b", self.play(wait(500), event("a", press("a")), event("b", press("b"))))

    def test_one_event_at_a_time_in_a_file(self):
        flags.update(a=[True], b=True)
        self.start(wait(50), event("a", press("1"), wait(200), press("2")), event("b", press("b")))
        keys = self.finish()
        self.assertEqual(keys[keys.index("1") + 1], "2")

    def test_uses_and_changes_the_macros_variables(self):
        is_set = {"condition": "compare", "op": "==", "of": [{"reporter": "var", "name": "n"}, 1]}
        self.play({"type": "set", "name": "n", "value": 1}, wait(300),
                  {"type": "event", "condition": is_set, "do": [press("e"), {"type": "set", "name": "n", "value": 2}]})
        self.assertEqual(self.keys(), ["e"])
        self.assertEqual(self.task.variables, {"n": 2})

    def test_checks_read_after_the_macro(self):
        flags["a"] = [True]
        self.play({"type": "wait_until", "max_duration": 1000, **flag("b")}, event("a", press("e")),
                  event("b"))
        seen = {(name, background) for name, background, _ in checks}
        self.assertIn(("a", True), seen)   # an event check: after the macro's reads
        self.assertIn(("b", False), seen)  # the macro's own wait until: first

    def test_cut_off_check_goes_again_next_and_finishes(self):
        flags.update(a=[CutOff(), True], b=False)
        self.assertEqual(self.play(wait(300), press("z"), event("a", press("e")), event("b")), ["e", "z"])
        self.assertEqual(checks[:2], [("a", True, True), ("a", True, False)])

    def test_failed_check_stops_the_macro_and_says_why(self):
        flags["a"] = ValueError("no area set")
        self.start(wait(3000), event("a"))
        self.finish("couldn't check for the event a: ValueError('no area set')")


class TestHeld(EventsTest):
    def test_held_keys_are_let_go_during_the_event(self):
        flags["a"] = [True]
        self.play(press("w"), wait(200), {"type": "key", "press": "up", "key": "w"}, event("a", tap("e")))
        self.assertEqual(self.inputs(), [
            ("key_down", "w"), ("key_up", "w"), ("key_down", "e"), ("key_up", "e"),
            ("key_down", "w"), ("key_up", "w")])

    def test_does_not_cut_a_tap_in_half(self):
        flags["a"] = [True]
        self.play(tap("t", hold=200), wait(100), event("a", tap("e")))
        self.assertEqual(self.inputs(), [("key_down", "t"), ("key_up", "t"), ("key_down", "e"), ("key_up", "e")])

    def test_waits_for_a_variable_to_be_typed(self):
        flags["a"] = [True]
        typed = {"type": "type", "text": {"reporter": "var", "name": "n"}, "hold": 20, "gap": 20}
        keys = self.play({"type": "set", "name": "n", "value": "hello"}, typed, wait(200), event("a", press("1")))
        self.assertIn("hello", "".join(keys))
        self.assertIn("1", keys)

    def test_stop_during_an_event_lets_go(self):
        flags["a"] = [True]
        self.start(press("w"), wait(3000), event("a", press("e"), wait(3000)))
        self.until(lambda: "e" in self.keys(), "pressed e")
        self.macro.player.stop()
        self.finish()
        self.assertEqual(self.inputs()[-1], ("key_up", "e"))
        self.assertEqual(self.inputs().count(("key_up", "w")), 1)


class TestPause(EventsTest):
    def test_no_events_while_paused(self):
        self.start(wait(300), press("z"), event("a", press("e")))
        self.macro.player.pause()
        self.until(lambda: self.task.state == TaskState.PAUSED, "paused")
        flags["a"] = [True]
        time.sleep(0.15)
        self.assertEqual(self.keys(), [])
        self.macro.player.resume()
        self.assertEqual(self.finish(), ["e", "z"])

    def test_pause_inside_an_event(self):
        flags["a"] = [True]
        self.start(wait(200), press("z"), event("a", press("e"), wait(200), press("f")))
        self.until(lambda: "e" in self.keys(), "pressed e")
        self.macro.player.pause()
        self.until(lambda: self.task.state == TaskState.PAUSED, "paused")
        self.macro.player.resume()
        self.assertEqual(self.finish(), ["e", "e", "f", "z"])  # e: held again after the pause


class TestStopBlock(EventsTest):
    def test_ends_the_macro(self):
        self.assertEqual(self.play(press("a"), {"type": "if", "condition": cond(True), "then": [STOP]},
                                   press("b")), ["a"])

    def test_only_leaves_its_own_file(self):
        self.write("game", [press("a"), {"type": "if", "condition": cond(True), "then": [STOP]}, press("b")])
        self.assertEqual(self.play(run("game"), press("z")), ["a", "z"])

    def test_in_an_event_leaves_the_events_file(self):
        """Victory: click next, stop, and the story goes on."""
        self.write("inner", [wait(5000)])
        self.write("game", [run("inner"), press("b"), event("victory", press("n"), STOP)])
        flags["victory"] = [True]
        self.assertEqual(self.play(run("game"), press("z")), ["n", "z"])

    def test_the_file_can_be_played_again(self):
        self.write("game", [wait(5000), event("victory", press("n"), STOP)])
        flags["victory"] = [True, False, True]
        self.assertEqual(self.play(repeat_until(cond(False, False, True), [run("game")]), press("z")),
                         ["n", "n", "z"])


class TestNested(EventsTest):
    def test_events_of_the_macro_that_runs_it_still_happen(self):
        self.write("game", [wait(300), press("b")])
        flags["lost"] = [False, True]
        self.assertEqual(self.play(run("game"), press("z"), event("lost", press("r"))), ["r", "b", "z"])

    def test_events_end_with_their_file(self):
        self.write("game", [wait(50), event("a", press("e"))])
        self.start(run("game"), {"type": "key", "press": "up", "key": "q"}, wait(200))
        self.until(lambda: ("key_up", "q") in self.inputs(), "left game")
        flags["a"] = True
        self.assertEqual(self.finish(), [])

    def test_an_outer_event_interrupts_an_inner_one(self):
        self.write("game", [wait(100), press("b"), event("a", press("1"), wait(200), press("2"))])
        flags["a"] = [True]
        self.start(run("game"), press("z"), event("lost", press("r")))
        self.until(lambda: "1" in self.keys(), "pressed 1")
        flags["lost"] = [True]
        self.assertEqual([k for k in self.finish()], ["1", "r", "1", "2", "b", "z"])  # 1: held again

    def test_an_outer_stop_leaves_everything(self):
        self.write("game", [wait(5000), event("a", press("1"), wait(5000))])
        flags["a"] = [True]
        self.start(run("game"), press("z"), event("lost", press("r"), STOP))
        self.until(lambda: "1" in self.keys(), "pressed 1")
        flags["lost"] = [True]
        self.assertEqual(self.finish(), ["1", "r"])

    def test_a_macro_run_by_an_event_has_its_own_events(self):
        self.write("redo", [wait(200), event("b", press("2"), STOP)])
        flags.update(a=[True], b=[True])
        self.assertEqual(self.play(wait(100), press("z"), event("a", run("redo"), press("3"))), ["2", "3", "z"])


class TestUseEvents(EventsTest):
    def use(self, name):
        return {"type": "use_events", "macro": name}

    def test_they_happen_as_if_written_in_the_file(self):
        """Disconnected: reconnect, and the macro that runs the round starts it again."""
        self.write("shared/dc", [event("dc", press("r"), STOP)])
        self.write("round", [self.use("shared/dc"), wait(5000)])
        flags["dc"] = [True]
        self.assertEqual(self.play(run("round"), press("z")), ["r", "z"])

    def test_one_used_by_two_macros_happens_in_the_inner_one(self):
        self.write("shared/dc", [event("dc", press("r"), STOP)])
        self.write("round", [self.use("shared/dc"), press("a"), wait(300), press("b")])
        self.start(self.use("shared/dc"), run("round"), press("z"))
        self.until(lambda: "a" in self.keys(), "started the round")
        flags["dc"] = [True]
        # the outer one would stop everything, before "z"
        self.assertEqual(self.finish(), ["a", "r", "z"])

    def test_errors(self):
        self.write("shared/dc", [event("dc"), wait(1)])
        self.assertIn("shared/dc should have nothing but events", self.load_error([self.use("shared/dc")]))
        self.write("shared/dc", [event("dc")])
        message = self.load_error([repeat_until(cond(True), [self.use("shared/dc")])])
        self.assertIn("top of a file", message)
        self.assertIn('"use_events" needs a "macro"', self.load_error([{"type": "use_events"}]))


if __name__ == "__main__":
    unittest.main()
