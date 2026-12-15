"""Tests for MacroPlayer.

Run with:
    python tests/macroPlayerTests.py
or a single group / test:
    python tests/macroPlayerTests.py TestPauseResume
    python tests/macroPlayerTests.py TestPauseResume.test_pause_during_wait

The player's Controller is swapped for MockController, which records every
input with a timestamp instead of sending it to the game. Tests then check
what was pressed, in what order, and when. Timings are checked to within
TOLERANCE seconds, since thread wake-ups are never exact.
"""
import inspect
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "macroapp"))

from core.macroPlayer import MacroPlayer, TaskState  # noqa: E402
from utils.gameController import Controller  # noqa: E402
from utils.macroCommand import *  # noqa: E402,F403
from utils.waitCondition import Condition  # noqa: E402

TOLERANCE = 0.15  # seconds


# ---------------------------------------------------------------- fakes

class MockController:
    """Stands in for Controller: records inputs instead of sending them."""

    def __init__(self):
        self.start = time.monotonic()
        self.events = []  # (seconds since start, method name, args)
        self.pos = (0, 0)

    def _record(self, name, *args):
        self.events.append((time.monotonic() - self.start, name, args))

    def press_key(self, key):
        self._record("press_key", key)

    def key_down(self, key):
        self._record("key_down", key)

    def key_up(self, key):
        self._record("key_up", key)

    def hold_key(self, key, duration):
        self._record("hold_key", key, duration)

    def move_mouse(self, x, y):
        self.pos = (x, y)
        self._record("move_mouse", x, y)

    def mouse_down(self):
        self._record("mouse_down", self.pos)

    def mouse_up(self):
        self._record("mouse_up", self.pos)

    def hold_mouse(self, duration):
        self._record("hold_mouse", duration)

    def names(self):
        return [name for _, name, _ in self.events]

    def clicks(self):
        """[(time, (x, y))] for every mouse_down."""
        return [(t, args[0]) for t, name, args in self.events if name == "mouse_down"]


class TrueAfter(Condition):
    """Becomes true `seconds` after its first check."""

    def __init__(self, seconds):
        self.seconds = seconds
        self.first = None

    def is_met(self):
        if self.first is None:
            self.first = time.monotonic()
        return time.monotonic() - self.first >= self.seconds


class Never(Condition):
    """Never true. Counts its checks; each takes `check_seconds`, like a screen read."""

    def __init__(self, check_seconds=0.0):
        self.check_seconds = check_seconds
        self.calls = 0

    def is_met(self):
        self.calls += 1
        time.sleep(self.check_seconds)
        return False


class Raises(Condition):
    def is_met(self):
        raise ValueError("screen read failed")


# ---------------------------------------------------------------- command helpers

def click(x, y=0):
    return Command(CommandType.ACTION, ActionCommand(InputType.MOUSE, PressType.DOWN, x, y, ""))


def release(x, y=0):
    return Command(CommandType.ACTION, ActionCommand(InputType.MOUSE, PressType.UP, x, y, ""))


def key_down(key):
    return Command(CommandType.ACTION, ActionCommand(InputType.KEY, PressType.DOWN, 0, 0, key))


def key_up(key):
    return Command(CommandType.ACTION, ActionCommand(InputType.KEY, PressType.UP, 0, 0, key))


def wait(ms):
    return Command(CommandType.WAIT, WaitCommand(ms))


def wait_until(ms, condition):
    return Command(CommandType.WAIT_UNTIL, WaitUntil(ms, condition))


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
        self.assertEqual(self.ct.names(), ["key_down", "move_mouse", "mouse_down", "key_up"])

    def test_mouse_moves_before_press_and_release(self):
        task = self.player.play([click(5, 6), release(7, 8)])
        self.wait_for(task)
        self.assertEqual(self.ct.events[0][1:], ("move_mouse", (5, 6)))
        self.assertEqual(self.ct.events[1][1:], ("mouse_down", ((5, 6),)))
        self.assertEqual(self.ct.events[2][1:], ("move_mouse", (7, 8)))
        self.assertEqual(self.ct.events[3][1:], ("mouse_up", ((7, 8),)))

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
        """40 waits of 50 ms: each wake-up is a few ms late, but that mustn't build up."""
        cmds = []
        for i in range(1, 41):
            cmds += [wait(50), click(i)]
        task = self.player.play(cmds)
        self.wait_for(task)
        self.assert_clicks([(0.05 * i, i) for i in range(1, 41)])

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
