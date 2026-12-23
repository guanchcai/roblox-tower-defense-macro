"""Tests for macroapp.script, what Python macros import, and ScriptRun, which plays them.

Run with:
    python tests/test_script.py

Input goes to a MockController and reading is patched, so nothing reaches Roblox.
"""
import tempfile
import time
from collections import deque
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import macroapp.log as log
import macroapp.script as script
from macroapp.macro.player import TaskState
from fakes import MockController


class ScriptTest(unittest.TestCase):
    def setUp(self):
        self.controller = MockController()
        self.controller.corner = (100, 50)
        patcher = mock.patch.object(script, "_controller", self.controller)
        patcher.start()
        self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def inputs(self):
        return [(name, args) for _, name, args in self.controller.events]

    def make(self, text):
        path = self.folder / "farm.py"
        path.write_text(text, encoding="utf-8")
        return script.ScriptRun(path, "tower")

    def wait_until_done(self, run):
        end = time.monotonic() + 5
        while run.state != TaskState.DONE:
            self.assertLess(time.monotonic(), end, "it never finished")
            time.sleep(0.01)


class TestApi(ScriptTest):
    def test_click_is_in_roblox_pixels(self):
        script.click(10, 20, hold=0)
        self.assertEqual(self.inputs(), [("move_mouse", (110, 70)), ("mouse_down", ((110, 70),)),
                                         ("mouse_up", ((110, 70),))])

    def test_no_roblox_no_click(self):
        self.controller.corner = None
        with self.assertRaisesRegex(RuntimeError, "Roblox isn't open"):
            script.click(10, 20)
        self.assertEqual(self.inputs(), [])

    def test_type_text_holds_shift_for_capitals(self):
        script.type_text("Hi", hold=0, gap=0)
        self.assertEqual(self.inputs(), [("key_down", ("shift",)), ("key_down", ("h",)), ("key_up", ("h",)),
                                         ("key_up", ("shift",)), ("key_down", ("i",)), ("key_up", ("i",))])

    def test_reading_needs_a_game(self):
        with self.assertRaisesRegex(RuntimeError, "play the script from the app"):
            script.read_text("lobby", "coins")

    def test_read_text_and_number(self):
        boxes = [SimpleNamespace(content="Coins:"), SimpleNamespace(content="1,250")]
        run = SimpleNamespace(game="tower", checkpoint=lambda: None)
        with mock.patch.object(script, "_run", run), \
                mock.patch("macroapp.macro.conditions.read_readable", return_value=boxes) as read:
            self.assertEqual(script.read_text("lobby", "coins"), "Coins: 1,250")
            self.assertEqual(script.read_number("lobby", "coins"), 1250)
            read.assert_called_with("tower", "lobby", "coins")
            read.return_value = None
            with self.assertRaisesRegex(RuntimeError, "Roblox isn't open"):
                script.read_text("lobby", "coins")


class TestScriptRun(ScriptTest):
    def test_plays_main(self):
        run = self.make("from macroapp.script import press\n\ndef main():\n    press('e', hold=0)\n")
        run.start()
        self.wait_until_done(run)
        self.assertIsNone(run.error)
        self.assertEqual(self.inputs(), [("key_down", ("e",)), ("key_up", ("e",))])
        self.assertIsNone(script._run)

    def test_log_and_print_go_to_the_log(self):
        run = self.make("from macroapp.script import log\n\n"
                        "def main():\n    log('coins', 5)\n    print('a', 'b', sep='-')\n")
        with mock.patch.object(log, "_lines", deque()):
            run.start()
            self.wait_until_done(run)
            self.assertEqual([(line["file"], line["message"]) for line in log.since(0)],
                             [("farm.py", "coins 5"), ("farm.py", "a-b")])

    def test_error_says_its_line(self):
        run = self.make("def main():\n    x = 1\n    raise ValueError('bad')\n")
        run.start()
        self.wait_until_done(run)
        self.assertEqual(run.error, "line 3: ValueError: bad")

    def test_needs_main(self):
        run = self.make("x = 1\n")
        run.start()
        self.wait_until_done(run)
        self.assertIn("no main()", run.error)

    def test_wont_compile(self):
        with self.assertRaisesRegex(ValueError, "line 1: "):
            self.make("def main(:\n    pass\n")
        with self.assertRaises(LookupError):
            script.ScriptRun(self.folder / "missing.py", "tower")

    def test_pause_and_stop(self):
        run = self.make("from macroapp.script import wait, press\n\n"
                        "def main():\n    while True:\n        press('e', hold=0)\n        wait(10)\n")
        run.start()
        time.sleep(0.1)
        run.pause()
        self.assertEqual(run.state, TaskState.PAUSED)
        time.sleep(0.1)
        pressed = len(self.inputs())
        time.sleep(0.2)
        self.assertEqual(len(self.inputs()), pressed)  # nothing while paused
        run.resume()
        time.sleep(0.1)
        self.assertGreater(len(self.inputs()), pressed)
        run.stop()
        self.wait_until_done(run)
        self.assertIsNone(run.error)
        self.assertEqual(self.inputs()[-1], ("key_up", ("e",)))  # never left held


if __name__ == "__main__":
    unittest.main()
