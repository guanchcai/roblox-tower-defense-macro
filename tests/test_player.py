"""Tests for MacroPlayer.

Run with:
    python tests/test_player.py
or a single group / test:
    python tests/test_player.py TestPauseResume
    python tests/test_player.py TestPauseResume.test_pause_during_wait

The player's Controller is swapped for MockController, which records every
input with a timestamp instead of sending it to the game. Tests then check
what was pressed, in what order, and when. Timings are checked to within
TOLERANCE seconds, since thread wake-ups are never exact.
"""
import contextlib
import inspect
import io
import time
import unittest

from macroapp.macro.player import MAX_CATCH_UP, MacroPlayer, TaskState
from macroapp.input.controller import Controller
from macroapp.macro.command import *  # noqa: F403
from macroapp.vision.area import Area, AreaType
from macroapp.macro.conditions import Condition
from fakes import MockController

TOLERANCE = 0.15  # seconds


# ---------------------------------------------------------------- fakes

class TrueAfter(Condition):
    """Becomes true `seconds` after its first check."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.first = None

    def is_met(self, variables=None):
        if self.first is None:
            self.first = time.monotonic()
        return time.monotonic() - self.first >= self.seconds


class Never(Condition):
    """Never true. Counts its checks; each takes `check_seconds`, like a screen read."""

    def __init__(self, check_seconds=0.0):
        self.check_seconds = check_seconds
        self.calls = 0

    def is_met(self, variables=None):
        self.calls += 1
        time.sleep(self.check_seconds)
        return False


class Raises(Condition):
    def is_met(self, variables=None):
        raise ValueError("screen read failed")


class FoundAfter(Condition):
    """Like FindText: `found` becomes `area` (and the check true) `seconds`
    after its first check. With area None it's never found. Each check
    takes `check_seconds`, like a screen read."""

    def __init__(self, area, seconds=0.0, check_seconds=0.0):
        self.area = area
        self.seconds = seconds
        self.check_seconds = check_seconds
        self.first = None
        self.found = None

    def is_met(self, variables=None):
        if self.first is None:
            self.first = time.monotonic()
        time.sleep(self.check_seconds)
        if self.area is None or time.monotonic() - self.first < self.seconds:
            return False
        self.found = self.area
        return True

    def __str__(self):
        return "the Play button"


def box(x, y, w=100, h=40):
    return Area("Play", x, y, w, h, AreaType.READABLE, "Play")


# ---------------------------------------------------------------- command helpers

def click(x, y=0):
    return Command(CommandType.ACTION, ActionCommand(InputType.MOUSE, PressType.DOWN, x, y, ""))


def release(x, y=0):
    return Command(CommandType.ACTION, ActionCommand(InputType.MOUSE, PressType.UP, x, y, ""))


def click_target(target, press=PressType.DOWN):
    """A mouse command like click_text makes: clicks wherever `target` found."""
    return Command(CommandType.ACTION, ActionCommand(InputType.MOUSE, press, 0, 0, "", target))


def key_down(key):
    return Command(CommandType.ACTION, ActionCommand(InputType.KEY, PressType.DOWN, 0, 0, key))


def key_up(key):
    return Command(CommandType.ACTION, ActionCommand(InputType.KEY, PressType.UP, 0, 0, key))


def wait(ms):
    return Command(CommandType.WAIT, WaitCommand(ms))


def wait_until(ms, condition, stop_if_unmet=False):
    return Command(CommandType.WAIT_UNTIL, WaitUntil(ms, condition, stop_if_unmet))


# ---------------------------------------------------------------- base

class PlayerTest(unittest.TestCase):
    def setUp(self):
        self.ct = MockController()
        self.player = MacroPlayer()
        self.player.ct = self.ct
        self.player.start()

    def tearDown(self):
        self.player.shutdown()

    def wait_for(self, task, state=TaskState.DONE, timeout=5):
        """Block until the task reaches `state`; fail if it takes over `timeout` s."""
        end = time.monotonic() + timeout
        while task.state != state:
            if time.monotonic() > end:
                self.fail(f"task stuck in {task.state.name}, expected {state.name}")
            time.sleep(0.01)

    def sleep_until(self, seconds):
        """Sleep until `seconds` after the test started (the mock's clock)."""
        time.sleep(max(0.0, self.ct.start + seconds - time.monotonic()))

    def assert_clicks(self, expected):
        """expected: [(time, x)] for each click, in order."""
        got = self.ct.clicks()
        self.assertEqual([x for _, (x, _) in got], [x for _, x in expected],
                         f"wrong clicks: {got}")
        for (t, _), (expected_t, x) in zip(got, expected):
            self.assertAlmostEqual(t, expected_t, delta=TOLERANCE,
                                   msg=f"click {x} at {t:.2f}s, expected ~{expected_t}s")


# ---------------------------------------------------------------- tests

class TestMock(unittest.TestCase):
    def test_mock_matches_controller(self):
        """MockController must have the same methods as the real Controller."""
        def public_methods(cls):
            return {n for n, _ in inspect.getmembers(cls, inspect.isfunction)
                    if not n.startswith("_")}

        real = public_methods(Controller)
        mock = public_methods(MockController) - {"names", "clicks"}
        self.assertEqual(real, mock)


class TestActions(PlayerTest):
    def test_commands_play_in_order(self):
        task = self.player.play([key_down("e"), click(1), key_up("e")])
        self.wait_for(task)
        # the macro ends with the mouse button still down: the player lets go of it
        self.assertEqual(self.ct.names(),
                         ["key_down", "move_mouse", "mouse_down", "key_up", "mouse_up"])

    def test_mouse_moves_before_press_and_release(self):
        task = self.player.play([click(5, 6), release(7, 8)])
        self.wait_for(task)
        self.assertEqual(self.ct.events[0][1:], ("move_mouse", (5, 6)))
        self.assertEqual(self.ct.events[1][1:], ("mouse_down", ((5, 6),)))
        self.assertEqual(self.ct.events[2][1:], ("move_mouse", (7, 8)))
        self.assertEqual(self.ct.events[3][1:], ("mouse_up", ((7, 8),)))

    def test_positions_are_from_the_roblox_windows_corner(self):
        self.ct.corner = (100, 40)
        task = self.player.play([click(5, 6), wait(200), release(5, 6)])
        self.sleep_until(0.1)
        self.ct.corner = (300, 50)  # the window moved while it plays
        self.wait_for(task)
        self.assertEqual([args for _, name, args in self.ct.events if name == "move_mouse"],
                         [(105, 46), (305, 56)])

    def test_stops_instead_of_clicking_when_roblox_isnt_open(self):
        self.ct.corner = None
        task = self.player.play([click(5, 6), key_down("e")])
        self.wait_for(task)
        self.assertEqual(self.ct.events, [])
        self.assertIn("couldn't see Roblox", task.error)

    def test_empty_macro_finishes(self):
        task = self.player.play([])
        self.wait_for(task)
        self.assertEqual(self.ct.events, [])


class TestWait(PlayerTest):
    def test_waits_space_out_commands(self):
        task = self.player.play([click(1), wait(300), click(2), wait(500), click(3)])
        self.wait_for(task)
        self.assert_clicks([(0.0, 1), (0.3, 2), (0.8, 3)])

    def test_zero_wait(self):
        task = self.player.play([click(1), wait(0), click(2)])
        self.wait_for(task)
        self.assert_clicks([(0.0, 1), (0.0, 2)])

    def test_task_sleeps_during_wait(self):
        task = self.player.play([wait(500), click(1)])
        self.sleep_until(0.2)
        self.assertEqual(task.state, TaskState.SLEEPING)
        self.assertEqual(self.ct.events, [])


class TestWaitUntil(PlayerTest):
    def test_met_condition_wakes_task(self):
        task = self.player.play([wait_until(2000, TrueAfter(0.5)), click(1)])
        self.wait_for(task)
        self.assert_clicks([(0.5, 1)])
        self.assertIs(task.result, True)

    def test_timeout(self):
        task = self.player.play([wait_until(400, Never()), click(1)])
        self.wait_for(task)
        self.assert_clicks([(0.4, 1)])
        self.assertIs(task.result, False)
        self.assertIsNone(task.error)  # an ordinary wait_until just carries on

    def test_condition_error_does_not_crash(self):
        task = self.player.play([wait_until(400, Raises()), click(1)])
        self.wait_for(task)
        self.assertEqual(len(self.ct.clicks()), 1)
        self.assertIs(task.result, False)

    def test_task_blocked_while_waiting(self):
        task = self.player.play([wait_until(1000, Never()), click(1)])
        self.sleep_until(0.2)
        self.assertEqual(task.state, TaskState.BLOCKED)

    def test_old_timeout_does_not_cut_short_a_later_wait(self):
        task = self.player.play([wait_until(300, TrueAfter(0)), click(1), wait(1000), click(2)])
        self.wait_for(task)
        self.assert_clicks([(0.0, 1), (1.0, 2)])

    def test_old_timeout_does_not_cut_short_a_later_wait_until(self):
        task = self.player.play([wait_until(300, TrueAfter(0)),
                                 wait_until(1000, Never()), click(1)])
        self.wait_for(task)
        self.assert_clicks([(1.0, 1)])
        self.assertIs(task.result, False)

    def test_result_not_left_over_from_previous_wait_until(self):
        task = self.player.play([wait_until(1000, TrueAfter(0)), wait_until(200, Never())])
        self.wait_for(task)
        self.assertIs(task.result, False)


class TestClickTarget(PlayerTest):
    def moves(self):
        return [args for _, name, args in self.ct.events if name == "move_mouse"]

    def test_clicks_middle_of_what_was_found(self):
        find = FoundAfter(box(300, 200))  # middle is (350, 220)
        task = self.player.play([wait_until(1000, find), click_target(find),
                                 wait(50), click_target(find, PressType.UP)])
        self.wait_for(task)
        self.assertEqual(self.ct.names(), ["move_mouse", "mouse_down", "move_mouse", "mouse_up"])
        self.assertEqual(self.moves(), [(350, 220), (350, 220)])

    def test_clicks_once_found(self):
        find = FoundAfter(box(300, 200), seconds=0.4)
        task = self.player.play([wait_until(2000, find), click_target(find)])
        self.wait_for(task)
        self.assert_clicks([(0.4, 350)])

    def test_x_and_y_ignored_when_there_is_a_target(self):
        find = FoundAfter(box(300, 200))
        cmd = Command(CommandType.ACTION,
                      ActionCommand(InputType.MOUSE, PressType.DOWN, 5, 5, "", find))
        task = self.player.play([wait_until(1000, find), cmd])
        self.wait_for(task)
        self.assertEqual(self.moves(), [(350, 220)])

    def test_not_found_does_not_click(self):
        find = FoundAfter(None)
        task = self.player.play([wait_until(300, find), click_target(find), wait(50),
                                 click_target(find, PressType.UP), key_down("e")])
        self.wait_for(task)
        # rest of the macro still plays (and "e", left down at the end, is let go)
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])

    def test_each_play_clicks_where_it_found_this_time(self):
        find = FoundAfter(box(300, 200))
        cmds = [wait_until(1000, find), click_target(find)]
        self.wait_for(self.player.play(cmds))
        find.area = box(600, 500)
        self.wait_for(self.player.play(cmds))
        self.assertEqual(self.moves(), [(350, 220), (650, 520)])

    def test_plain_click_unchanged(self):
        task = self.player.play([click(7, 8)])
        self.wait_for(task)
        self.assertEqual(self.moves(), [(7, 8)])


class TestStopIfUnmet(PlayerTest):
    def test_timeout_stops_macro_and_says_why(self):
        task = self.player.play([key_down("a"), wait_until(400, FoundAfter(None), True),
                                 key_down("b")])
        self.wait_for(task)
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])  # "b" never pressed; "a" let go
        self.assertEqual(task.error, "gave up after 0.4 s waiting for the Play button")
        self.assertIs(task.result, False)
        self.assertAlmostEqual(time.monotonic() - self.ct.start, 0.4, delta=TOLERANCE)

    def test_check_error_stops_macro_and_says_why(self):
        task = self.player.play([wait_until(2000, Raises(), True), key_down("b")])
        self.wait_for(task)
        self.assertEqual(self.ct.events, [])
        self.assertIn("screen read failed", task.error)
        self.assertIn("Raises", task.error)

    def test_met_carries_on(self):
        find = FoundAfter(box(300, 200), seconds=0.2)
        task = self.player.play([wait_until(2000, find, True), click_target(find), key_down("b")])
        self.wait_for(task)
        # the mouse and "b" are still down when it ends: let go of
        self.assertEqual(self.ct.names(),
                         ["move_mouse", "mouse_down", "key_down", "key_up", "mouse_up"])
        self.assertIsNone(task.error)

    def test_read_finishing_after_timeout_does_not_click(self):
        # the check is still reading when time runs out, then finds the button
        find = FoundAfter(box(300, 200), check_seconds=0.5)
        task = self.player.play([wait_until(200, find, True), click_target(find)])
        self.wait_for(task)
        time.sleep(0.5)  # let the read finish
        self.assertIsNotNone(find.found)
        self.assertEqual(self.ct.events, [])
        self.assertIsNotNone(task.error)

    def test_timeout_after_pause_still_stops(self):
        task = self.player.play([wait_until(400, FoundAfter(None), True), key_down("b")])
        self.sleep_until(0.1)
        self.player.pause()
        self.sleep_until(0.4)
        self.player.resume()
        self.wait_for(task)
        self.assertEqual(self.ct.events, [])
        self.assertIn("gave up", task.error)
        # 0.1 s before the pause + 0.3 s after resuming
        self.assertAlmostEqual(time.monotonic() - self.ct.start, 0.7, delta=TOLERANCE)

    def test_can_play_again_after_stopping(self):
        failed = self.player.play([wait_until(200, FoundAfter(None), True)])
        self.wait_for(failed)
        task = self.player.play([key_down("a")])
        self.wait_for(task)
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])  # "a" let go at the end
        self.assertIsNone(task.error)


class TestPauseResume(PlayerTest):
    def test_pause_during_wait(self):
        """Pause 0.3 s into a 1 s wait, for 0.5 s: the click moves from 1.0 s to 1.5 s."""
        task = self.player.play([wait(1000), click(1)])
        self.sleep_until(0.3)
        self.player.pause()
        self.sleep_until(0.8)
        self.player.resume()
        self.wait_for(task)
        self.assert_clicks([(1.5, 1)])

    def test_task_paused_state(self):
        task = self.player.play([wait(1000), click(1)])
        self.sleep_until(0.2)
        self.player.pause()
        self.sleep_until(0.4)
        self.assertEqual(task.state, TaskState.PAUSED)

    def test_paused_wait_until_does_not_time_out_or_check(self):
        """A 0.6 s wait-until paused at 0.3 s for 1 s: no timeout or checks while paused."""
        condition = Never()
        task = self.player.play([wait_until(600, condition), click(1)])
        self.sleep_until(0.3)
        self.player.pause()
        self.sleep_until(0.4)
        calls_at_pause = condition.calls
        self.sleep_until(1.3)
        self.assertEqual(task.state, TaskState.PAUSED)
        self.assertEqual(condition.calls, calls_at_pause, "checks ran while paused")
        self.player.resume()
        self.wait_for(task)
        self.assert_clicks([(1.6, 1)])  # 0.3 s left after resuming at 1.3 s

    def test_paused_wait_until_can_still_succeed_after_resume(self):
        task = self.player.play([wait_until(2000, TrueAfter(0.8)), click(1)])
        self.sleep_until(0.2)
        self.player.pause()
        self.sleep_until(0.5)
        self.player.resume()
        self.wait_for(task)
        self.assertEqual(len(self.ct.clicks()), 1)
        self.assertIs(task.result, True)

    def test_repeated_pause_resume_does_not_multiply_checks(self):
        """Each check takes 0.05 s then waits 0.1 s: one chain is ~6.7 checks/s."""
        condition = Never(check_seconds=0.05)
        self.player.play([wait_until(5000, condition)])
        for _ in range(5):
            time.sleep(0.02)
            self.player.pause()
            time.sleep(0.02)
            self.player.resume()
        time.sleep(0.5)
        before = condition.calls
        time.sleep(1.0)
        self.assertLessEqual(condition.calls - before, 8, "checks are running in duplicate")

    def test_pause_and_resume_with_nothing_playing(self):
        self.player.pause()
        self.player.resume()
        task = self.player.play([click(1)])
        self.wait_for(task)
        self.assert_clicks([(0.0, 1)])

    def test_resume_without_pause_does_nothing(self):
        task = self.player.play([wait(300), click(1)])
        self.player.resume()
        self.wait_for(task)
        self.assert_clicks([(0.3, 1)])


class SlowKeyDown(MockController):
    """key_down takes `seconds` once, like an input call that stalls."""

    def __init__(self, seconds):
        super().__init__()
        self.seconds = seconds

    def key_down(self, key):
        super().key_down(key)
        time.sleep(self.seconds)
        self.seconds = 0


class TestDrift(PlayerTest):
    def test_many_waits_do_not_add_up(self):
        """40 waits of 50 ms: each wake-up is a few ms late, but that mustn't build up.

        If the computer stalls the test for a moment, the player carries on from
        then on purpose (MAX_CATCH_UP), shifting every later click. A stall shows
        as one long gap between two clicks, so the schedule restarts from there.
        Drift can't hide behind that: it makes every gap a little long, never one
        gap very long, so it still builds up past TOLERANCE.
        """
        cmds = []
        for i in range(1, 41):
            cmds += [wait(50), click(i)]
        task = self.player.play(cmds)
        self.wait_for(task)

        clicks = self.ct.clicks()
        self.assertEqual([x for _, (x, _) in clicks], list(range(1, 41)))
        stalls = 0
        anchor_t, anchor_i = 0.0, 0  # the schedule: click i at anchor_t + 0.05 * (i - anchor_i)
        previous = 0.0
        for i, (t, _) in enumerate(clicks, start=1):
            if t - previous > 0.05 + MAX_CATCH_UP:  # stalled: carried on from here
                stalls += 1
                anchor_t, anchor_i = t, i
            expected = anchor_t + 0.05 * (i - anchor_i)
            self.assertAlmostEqual(t, expected, delta=TOLERANCE,
                                   msg=f"click {i} at {t:.2f}s, expected ~{expected:.2f}s")
            previous = t
        self.assertLessEqual(stalls, 2, "stalled too often to say anything about drift")

    def test_stall_does_not_shrink_next_wait(self):
        """After falling far behind, a tap's hold still lasts its full 50 ms."""
        self.ct = self.player.ct = SlowKeyDown(0.2)
        task = self.player.play([key_down("e"), wait(50), key_up("e")])
        self.wait_for(task)
        (down_t, _, _), (up_t, _, _) = self.ct.events
        self.assertGreaterEqual(up_t - down_t, 0.2 + 0.04)

    def test_wait_after_wait_until_counts_from_its_end(self):
        task = self.player.play([wait_until(2000, TrueAfter(0.3)), wait(1000), click(1)])
        self.wait_for(task)
        (t, _), = self.ct.clicks()
        self.assertAlmostEqual(t, 1.35, delta=TOLERANCE)  # condition met at ~0.3-0.4 s

    def test_waits_after_resume_count_from_resume(self):
        """Paused 0.1 s in for 0.5 s: every later click moves 0.5 s later."""
        task = self.player.play([wait(300), click(1), wait(300), click(2), wait(300), click(3)])
        self.sleep_until(0.1)
        self.player.pause()
        self.sleep_until(0.6)
        self.player.resume()
        self.wait_for(task)
        self.assert_clicks([(0.8, 1), (1.1, 2), (1.4, 3)])


class TestStop(PlayerTest):
    def test_stop_during_wait(self):
        task = self.player.play([click(1), wait(500), click(2)])
        self.sleep_until(0.2)
        self.player.stop()
        self.sleep_until(0.8)
        self.assertEqual(task.state, TaskState.DONE)
        self.assert_clicks([(0.0, 1)])

    def test_stop_during_wait_until(self):
        task = self.player.play([wait_until(500, Never()), click(1)])
        self.sleep_until(0.2)
        self.player.stop()
        self.sleep_until(0.8)
        self.assertEqual(task.state, TaskState.DONE)
        self.assertEqual(self.ct.clicks(), [])

    def test_stop_while_paused(self):
        task = self.player.play([wait(300), click(1)])
        self.sleep_until(0.1)
        self.player.pause()
        self.player.stop()
        self.player.resume()
        self.sleep_until(0.6)
        self.assertEqual(task.state, TaskState.DONE)
        self.assertEqual(self.ct.clicks(), [])

    def test_playing_a_new_macro_stops_the_old_one(self):
        old = self.player.play([wait(300), click(1)])
        self.sleep_until(0.1)
        new = self.player.play([wait(600), click(2)])
        self.wait_for(new)
        self.sleep_until(0.9)
        self.assertEqual(old.state, TaskState.DONE)
        self.assert_clicks([(0.7, 2)])


class Answers(Condition):
    """Gives `answers` in turn (then the last one forever). Counts its checks;
    each takes `check_seconds`, like a screen read."""

    def __init__(self, *answers, check_seconds=0.0):
        self.answers = list(answers)
        self.check_seconds = check_seconds
        self.calls = 0

    def is_met(self, variables=None):
        self.calls += 1
        time.sleep(self.check_seconds)
        return self.answers[min(self.calls, len(self.answers)) - 1]

    def __str__(self):
        return "the answer"


def jump(offset):
    return Command(CommandType.JUMP, Jump(offset))


def jump_if_not(condition, offset):
    return Command(CommandType.JUMP_IF_NOT, JumpIfNot(offset, condition))


class TestJump(PlayerTest):
    def keys(self):
        return [args[0] for _, name, args in self.ct.events if name == "key_down"]

    def test_forward_jump_skips(self):
        task = self.player.play([key_down("a"), jump(2), key_down("b"), key_down("c")])
        self.wait_for(task)
        self.assertEqual(self.keys(), ["a", "c"])

    def test_jump_to_the_end_finishes(self):
        task = self.player.play([key_down("a"), jump(2), key_down("b")])
        self.wait_for(task)
        self.assertEqual(self.keys(), ["a"])
        self.assertIsNone(task.error)

    def if_else(self, condition):
        # if condition: press "t" else: press "e"; then press "z"
        return [jump_if_not(condition, 3), key_down("t"), jump(2), key_down("e"), key_down("z")]

    def test_if_met_runs_then(self):
        task = self.player.play(self.if_else(Answers(True)))
        self.wait_for(task)
        self.assertEqual(self.keys(), ["t", "z"])

    def test_if_unmet_runs_else(self):
        task = self.player.play(self.if_else(Answers(False)))
        self.wait_for(task)
        self.assertEqual(self.keys(), ["e", "z"])

    def test_loop_checks_every_pass(self):
        # while condition: press "a"
        cond = Answers(True, True, True, False)
        task = self.player.play([jump_if_not(cond, 3), key_down("a"), jump(-2), key_down("z")])
        self.wait_for(task)
        self.assertEqual(self.keys(), ["a", "a", "a", "z"])
        self.assertEqual(cond.calls, 4)

    def test_waits_inside_a_loop_keep_time(self):
        cond = Answers(True, True, False)
        task = self.player.play([jump_if_not(cond, 4), key_down("a"), wait(200), jump(-3)])
        self.wait_for(task)
        times = [t for t, name, _ in self.ct.events if name == "key_down"]
        self.assertAlmostEqual(times[1] - times[0], 0.2, delta=TOLERANCE)

    def test_tight_loop_still_stops(self):
        """No waits in the loop: without yielding, stop would never be read."""
        task = self.player.play([key_down("a"), key_up("a"), jump(-2)])
        self.sleep_until(0.2)
        self.player.stop()
        self.wait_for(task, timeout=1)
        self.assertGreater(len(self.keys()), 1)
        count = len(self.ct.events)
        time.sleep(0.1)
        self.assertEqual(len(self.ct.events), count)  # nothing after stopping

    def test_jump_to_itself_still_stops(self):
        task = self.player.play([jump(0)])
        self.sleep_until(0.1)
        self.player.stop()
        self.wait_for(task, timeout=1)

    def test_tight_loop_pauses_and_resumes(self):
        task = self.player.play([key_down("a"), key_up("a"), jump(-2)])
        self.sleep_until(0.1)
        self.player.pause()
        self.wait_for(task, TaskState.PAUSED, timeout=1)
        count = len(self.ct.events)
        time.sleep(0.2)
        self.assertEqual(len(self.ct.events), count)  # nothing while paused
        self.player.resume()
        time.sleep(0.1)
        self.assertGreater(len(self.ct.events), count)
        self.player.stop()
        self.wait_for(task, timeout=1)

    def test_check_error_stops_and_says_why(self):
        task = self.player.play([jump_if_not(Raises(), 2), key_down("a"), key_down("b")])
        self.wait_for(task)
        self.assertEqual(self.ct.events, [])
        self.assertIn("screen read failed", task.error)

    def test_bad_target_stops_and_says_why(self):
        for offset in (4, -2):
            target = 1 + offset
            with self.subTest(offset=offset):
                self.ct.events.clear()
                task = self.player.play([key_down("a"), jump(offset), key_down("b")])
                self.wait_for(task)
                self.assertEqual(self.keys(), ["a"])
                self.assertEqual(task.error,
                                 f"command 1: jump to {target}, but the macro has 3 commands")

    def test_bad_target_after_check_stops(self):
        task = self.player.play([key_down("a"), jump_if_not(Answers(False), 8), key_down("b")])
        self.wait_for(task)
        self.assertEqual(self.keys(), ["a"])
        self.assertEqual(task.error, "command 1: jump to 9, but the macro has 3 commands")

    def test_unknown_command_stops_and_says_why(self):
        task = self.player.play([key_down("a"), Command(CommandType.NONE, None), key_down("b")])
        self.wait_for(task)
        self.assertEqual(self.keys(), ["a"])
        self.assertIn("command 1: can't play", task.error)

    def test_blocked_while_checking(self):
        task = self.player.play([jump_if_not(Answers(True, check_seconds=0.3), 1)])
        self.sleep_until(0.1)
        self.assertEqual(task.state, TaskState.BLOCKED)
        self.wait_for(task)

    def test_answer_that_came_while_paused_is_checked_again(self):
        """The screen may have changed while paused, so it checks again."""
        cond = Answers(True, False, check_seconds=0.2)
        task = self.player.play([jump_if_not(cond, 2), key_down("t"), key_down("z")])
        self.sleep_until(0.1)
        self.player.pause()
        self.sleep_until(0.4)  # the first check (True) finished while paused
        self.assertEqual(task.state, TaskState.PAUSED)
        self.assertEqual(self.keys(), [])
        self.player.resume()
        self.wait_for(task)
        self.assertEqual(cond.calls, 2)
        self.assertEqual(self.keys(), ["z"])  # the second answer (False) decided

    def test_resume_while_check_running_does_not_check_twice(self):
        cond = Answers(True, check_seconds=0.3)
        task = self.player.play([jump_if_not(cond, 2), key_down("t")])
        self.sleep_until(0.1)
        self.player.pause()
        self.sleep_until(0.15)
        self.player.resume()
        self.wait_for(task)
        self.assertEqual(cond.calls, 1)
        self.assertEqual(self.keys(), ["t"])

    def test_stop_during_check(self):
        task = self.player.play([jump_if_not(Answers(True, check_seconds=0.3), 1),
                                 key_down("a")])
        self.sleep_until(0.1)
        self.player.stop()
        self.sleep_until(0.5)
        self.assertEqual(task.state, TaskState.DONE)
        self.assertEqual(self.keys(), [])

    def test_late_answer_from_a_timed_out_wait_is_not_the_jumps_answer(self):
        # The wait_until gives up at 0.1 s with its check (True, at 0.3 s) still
        # running. The jump's own check says False at 0.6 s: it must go by that.
        task = self.player.play([
            wait_until(100, Answers(True, check_seconds=0.3)),
            jump_if_not(Answers(False, check_seconds=0.5), 2),
            key_down("met"),
            key_down("end"),
        ])
        self.wait_for(task)
        self.assertEqual(self.keys(), ["end"])

    def test_waits_after_a_check_count_from_its_end(self):
        task = self.player.play([jump_if_not(Answers(True, check_seconds=0.2), 3),
                                 wait(100), key_down("a")])
        self.wait_for(task)
        self.assertAlmostEqual(self.ct.events[0][0], 0.3, delta=TOLERANCE)


class KeyUpFails(MockController):
    """key_up("a") raises, like pyautogui's fail-safe would."""

    def key_up(self, key):
        if key == "a":
            raise RuntimeError("fail-safe")
        super().key_up(key)


class TestHeld(PlayerTest):
    """Keys and the mouse button the macro holds down are let go of when it
    pauses or stops, so they don't stay held in the game."""

    def calls(self):
        return [(name, args) for _, name, args in self.ct.events]

    def test_stop_lets_go_of_a_key(self):
        task = self.player.play([key_down("a"), wait(500), key_up("a")])
        self.sleep_until(0.2)
        self.player.stop()
        self.sleep_until(0.7)
        self.assertEqual(task.state, TaskState.DONE)
        self.assertEqual(self.calls(), [("key_down", ("a",)), ("key_up", ("a",))])

    def test_stop_lets_go_of_the_mouse(self):
        task = self.player.play([click(5, 6), wait(500), release(5, 6)])
        self.sleep_until(0.2)
        self.player.stop()
        self.sleep_until(0.7)
        self.assertEqual(self.ct.names(), ["move_mouse", "mouse_down", "mouse_up"])

    def test_several_keys_let_go_in_order(self):
        self.player.play([key_down("a"), key_down("b"), wait(500)])
        self.sleep_until(0.1)
        self.player.stop()
        self.sleep_until(0.3)
        self.assertEqual(self.calls()[2:], [("key_up", ("a",)), ("key_up", ("b",))])

    def test_keys_already_let_go_are_not_let_go_again(self):
        self.player.play([key_down("a"), key_up("a"), key_down("b"), wait(500)])
        self.sleep_until(0.1)
        self.player.stop()
        self.sleep_until(0.3)
        self.assertEqual(self.calls(), [("key_down", ("a",)), ("key_up", ("a",)),
                                        ("key_down", ("b",)), ("key_up", ("b",))])

    def test_nothing_held_sends_nothing(self):
        self.player.play([key_down("a"), key_up("a"), wait(500)])
        self.sleep_until(0.1)
        self.player.stop()
        self.sleep_until(0.3)
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])

    def test_pause_lets_go_and_resume_presses_again(self):
        task = self.player.play([key_down("a"), wait(400), key_up("a")])
        self.sleep_until(0.1)
        self.player.pause()
        self.sleep_until(0.3)
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])  # let go while paused
        self.player.resume()
        self.wait_for(task)
        self.assertEqual(self.calls(), [("key_down", ("a",)), ("key_up", ("a",)),
                                        ("key_down", ("a",)), ("key_up", ("a",))])
        # held 0.1 s before the pause and the other 0.3 s after it
        self.assertAlmostEqual(self.ct.events[-1][0], 0.6, delta=TOLERANCE)

    def test_resume_presses_the_mouse_where_it_went_down(self):
        task = self.player.play([click(5, 6), wait(400), release(5, 6)])
        self.sleep_until(0.1)
        self.player.pause()
        self.sleep_until(0.2)
        self.ct.pos = (99, 99)  # the user moved the mouse while paused
        self.player.resume()
        self.wait_for(task)
        self.assertEqual(self.calls()[2:5], [("mouse_up", ((5, 6),)),
                                             ("move_mouse", (5, 6)), ("mouse_down", ((5, 6),))])

    def test_stop_while_paused_does_not_let_go_twice(self):
        task = self.player.play([key_down("a"), wait(500)])
        self.sleep_until(0.1)
        self.player.pause()
        self.player.stop()
        self.sleep_until(0.3)
        self.assertEqual(task.state, TaskState.DONE)
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])

    def test_resume_after_stop_presses_nothing(self):
        self.player.play([key_down("a"), wait(500)])
        self.sleep_until(0.1)
        self.player.pause()
        self.player.stop()
        self.player.resume()
        self.sleep_until(0.3)
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])

    def test_a_new_macro_lets_go_of_the_old_ones_keys(self):
        self.player.play([key_down("a"), wait(500)])
        self.sleep_until(0.1)
        new = self.player.play([key_down("b"), key_up("b")])
        self.wait_for(new)
        self.assertEqual(self.calls(), [("key_down", ("a",)), ("key_up", ("a",)),
                                        ("key_down", ("b",)), ("key_up", ("b",))])

    def test_shutdown_lets_go(self):
        self.player.play([key_down("a"), wait(2000)])
        self.sleep_until(0.1)
        self.player.shutdown()
        self.assertEqual(self.ct.names(), ["key_down", "key_up"])

    def test_failed_release_does_not_stop_the_others(self):
        self.ct = KeyUpFails()
        self.player.ct = self.ct
        self.player.play([key_down("a"), key_down("b"), wait(500)])
        self.sleep_until(0.1)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.player.stop()
            self.sleep_until(0.3)
        self.assertIn("couldn't let go: key_up('a',)", printed.getvalue())
        self.assertEqual(self.calls()[-1], ("key_up", ("b",)))
        self.assertTrue(self.player.is_running())  # the scheduler didn't crash


class TestShutdown(unittest.TestCase):
    def test_shutdown_during_long_wait_is_immediate(self):
        player = MacroPlayer()
        player.ct = MockController()
        player.start()
        player.play([wait(30000)])
        time.sleep(0.1)
        start = time.monotonic()
        player.shutdown()
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertFalse(player._thread.is_alive())


if __name__ == "__main__":
    unittest.main(verbosity=2)
