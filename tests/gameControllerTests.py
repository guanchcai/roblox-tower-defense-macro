"""Tests for Controller.move_mouse's nudge, with pyautogui and Windows faked.

Run with:
    python tests/gameControllerTests.py

Nothing real moves: pyautogui.moveTo and Windows' mouse_event are mocks.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "macroapp"))

import utils.gameController as gameController  # noqa: E402
from utils.gameController import MOUSEEVENTF_MOVE, Controller  # noqa: E402


@unittest.skipUnless(sys.platform == "win32", "the nudge is Windows only")
class TestMoveMouse(unittest.TestCase):
    def test_teleports_then_nudges_and_back(self):
        calls = mock.Mock()
        with mock.patch.object(gameController.pyautogui, "moveTo", calls.moveTo), \
                mock.patch.object(gameController.ctypes, "windll") as windll:
            windll.user32.mouse_event = calls.mouse_event
            Controller().move_mouse(500, 300)
        self.assertEqual(calls.mock_calls, [
            mock.call.moveTo(500, 300),
            mock.call.mouse_event(MOUSEEVENTF_MOVE, 1, 0, 0, 0),
            mock.call.mouse_event(MOUSEEVENTF_MOVE, -1, 0, 0, 0),
        ])

    def test_no_nudge_off_windows(self):
        with mock.patch.object(gameController.pyautogui, "moveTo") as move_to, \
                mock.patch.object(gameController.ctypes, "windll") as windll, \
                mock.patch.object(gameController.sys, "platform", "darwin"):
            Controller().move_mouse(500, 300)
        move_to.assert_called_once_with(500, 300)
        windll.user32.mouse_event.assert_not_called()


if __name__ == "__main__":
    unittest.main()
