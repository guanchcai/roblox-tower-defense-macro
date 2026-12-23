"""Tests for UIHandler: playing a macro for the app page.

Run with:
    python tests/test_ui_handler.py

Macros are written to a temporary folder and played into MockController;
bringing Roblox to the front and the hotkeys are mocked.
"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import macroapp.macro.loader as loader
import macroapp.script as script
import macroapp.ui.ui_handler as handler
from fakes import MockController
from macroapp.ui.ui_handler import UIHandler


class HandlerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.focused = True
        for patcher in (mock.patch.object(loader, "MACROS_DIR", self.folder),
                        mock.patch.object(loader.Macro, "fit_roblox", return_value=None),
                        mock.patch("macroapp.vision.roblox_window.focus_roblox", lambda: self.focused),
                        mock.patch("pynput.keyboard.GlobalHotKeys")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.ui = UIHandler()
        self.ui.macro.player.ct = MockController()
        self.addCleanup(self.ui.close)

    def write(self, name, entries):
        path = self.folder / "tower" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries), encoding="utf-8")

    def until(self, state):
        end = time.monotonic() + 5
        while self.ui.status()["state"] != state:
            self.assertLess(time.monotonic(), end, f"never {state}: {self.ui.status()}")
            time.sleep(0.01)
        return self.ui.status()


class TestPlay(HandlerTest):
    def test_plays_then_finishes(self):
        self.assertEqual(self.ui.status()["state"], "idle")
        self.write("summer/main", [{"type": "wait", "duration": 100}])
        self.assertEqual(self.ui.play("tower", "summer/main")["state"], "playing")
        status = self.until("finished")
        self.assertEqual((status["game"], status["name"], status["error"]), ("tower", "summer/main", None))
        self.assertGreaterEqual(status["seconds"], 0.1)

    def test_one_at_a_time(self):
        self.write("main", [{"type": "wait", "duration": 5000}])
        self.ui.play("tower", "main")
        with self.assertRaisesRegex(ValueError, "main is playing"):
            self.ui.play("tower", "main")

    def test_pause_resume_and_stop(self):
        self.write("main", [{"type": "wait", "duration": 5000}])
        self.ui.play("tower", "main")
        self.ui.pause()
        self.until("paused")
        self.ui.pause()
        self.until("playing")
        self.ui.stop()
        self.assertIsNone(self.until("stopped")["error"])

    def test_says_why_it_cant_play(self):
        self.write("empty", [])
        with self.assertRaisesRegex(ValueError, "nothing to play"):
            self.ui.play("tower", "empty")
        with self.assertRaisesRegex(ValueError, "no macro called"):
            self.ui.play("tower", "nowhere")
        self.focused = False
        self.write("main", [{"type": "wait", "duration": 1}])
        with self.assertRaisesRegex(ValueError, "front"):
            self.ui.play("tower", "main")
        self.assertEqual(self.ui.status()["state"], "idle")

    def test_an_error_stops_it(self):
        self.write("main", [{"type": "click", "x": 1, "y": 2}])
        self.ui.macro.player.ct.corner = None  # Roblox closed
        self.ui.play("tower", "main")
        self.assertIn("couldn't see Roblox", self.until("stopped")["error"])


class TestPlayScript(HandlerTest):
    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.object(handler, "MACROS_DIR", self.folder),
                        mock.patch.object(script, "_controller", MockController())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write_script(self, name, text):
        path = self.folder / "tower" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_plays_main_and_pauses_and_stops(self):
        self.write_script("farm.py", "from macroapp.script import wait\n\ndef main():\n    wait(5000)\n")
        self.assertEqual(self.ui.play("tower", "farm.py")["state"], "playing")
        self.ui.pause()
        self.until("paused")
        self.ui.pause()
        self.until("playing")
        self.ui.stop()
        self.assertIsNone(self.until("stopped")["error"])

    def test_error_and_wont_compile(self):
        self.write_script("farm.py", "def main():\n    1 / 0\n")
        self.ui.play("tower", "farm.py")
        self.assertEqual(self.until("stopped")["error"], "line 2: ZeroDivisionError: division by zero")
        self.write_script("farm.py", "def main(:\n")
        with self.assertRaisesRegex(ValueError, "line 1"):
            self.ui.play("tower", "farm.py")


if __name__ == "__main__":
    unittest.main()
