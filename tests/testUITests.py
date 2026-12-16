"""Tests for the test UI's preset report (the F5 timings).

Run with:
    python tests/testUITests.py

Only the report is tested, on a made-up finished task: no window is opened.
"""
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "macroapp"))

from testUI import TestUI  # noqa: E402
from utils.area import Area  # noqa: E402
from utils.areaTypes import AreaType  # noqa: E402
from utils.macroCommand import (ActionCommand, Command, CommandType, InputType,  # noqa: E402
                                PressType, WaitUntil)
from utils.waitCondition import FindText  # noqa: E402


def find(button, found=True, reads=1, searched="whole window", seconds=2.5, last_read=()):
    f = FindText("aa", "lobby", button)
    f.reads, f.searched, f.last_read = reads, searched, list(last_read)
    if found:
        f.found = Area(button, 0, 0, 10, 10, AreaType.READABLE, button)
        f.seconds_to_find = seconds
    return f


def task(finds, error=None):
    cmds = []
    for f in finds:
        cmds.append(Command(CommandType.WAIT_UNTIL, WaitUntil(10000, f, True)))
        cmds.append(Command(CommandType.ACTION,
                            ActionCommand(InputType.MOUSE, PressType.DOWN, 0, 0, "", f)))
    return SimpleNamespace(cmds=cmds, error=error)


def report(ui, t):
    return TestUI._preset_report(ui, t).splitlines()


class TestPresetReport(unittest.TestCase):
    def ui(self, seconds_ago=3.0, run_times=()):
        return SimpleNamespace(play_start=time.monotonic() - seconds_ago, run_times=list(run_times))

    def test_finished_run(self):
        ui = self.ui(run_times=[9.0])
        lines = report(ui, task([find("play", seconds=2.5),
                                 find("summer_event", searched="saved spot", seconds=0.1)]))
        self.assertEqual(lines[0], "Run 2 took 3.0 s")
        self.assertEqual(lines[1], "  play: 2.50 s, 1 read(s), whole window")
        self.assertEqual(lines[2], "  summer_event: 0.10 s, 1 read(s), saved spot")
        self.assertEqual(lines[3], "Runs: 9.0 s, 3.0 s")
        self.assertIsNone(ui.play_start)

    def test_stopped_run_shows_what_was_read(self):
        ui = self.ui(run_times=[9.0])
        t = task([find("play"), find("summer_event", found=False, reads=4, searched="saved spot",
                                     last_read=["Summer", "Evnt"])],
                 error="gave up after 10 s waiting for button 'summer_event' on screen 'lobby'")
        lines = report(ui, t)
        self.assertTrue(lines[0].startswith("Stopped after 3.0 s: gave up after 10 s"))
        self.assertEqual(lines[2], "  summer_event: not found after 4 read(s) of the saved spot; "
                                   "last read ['Summer', 'Evnt']")
        self.assertEqual(ui.run_times, [9.0])  # a stopped run isn't counted

    def test_unreached_finds_left_out(self):
        lines = report(self.ui(), task([find("play"), find("start", found=False, reads=0)]))
        self.assertFalse(any("start" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
