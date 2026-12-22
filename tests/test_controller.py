"""Tests for the Controller's keys and mouse nudge, with pyautogui and Windows faked.

Run with:
    python tests/test_controller.py

Nothing real moves or is pressed: pyautogui.moveTo and the Windows calls are mocks.
"""
import sys
import unittest
from unittest import mock

import macroapp.input.controller as gameController
from macroapp.input.controller import (KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP,
                                       KEYEVENTF_SCANCODE, MOUSEEVENTF_MOVE, Controller)

# Key code -> scan code, as Windows' MapVirtualKeyW gives them on a UK/US keyboard
SCAN_CODES = {0x41: 0x1E, 0x31: 0x02, 0x10: 0x2A, 0x25: 0x4B, 0x5B: 0xE05B, 0xFF: 0}
DOWN, UP = KEYEVENTF_SCANCODE, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP


@unittest.skipUnless(sys.platform == "win32", "keys go through SendInput on Windows only")
class TestKeys(unittest.TestCase):
    def sent(self, *presses, accepted=1):
        """Run (method, key) presses on a Controller; returns the (key code,
        scan code, flags) of each key event Windows was given."""
        events = []

        def send_input(count, event, size):
            ki = event._obj.ki
            events.append((ki.wVk, ki.wScan, ki.dwFlags))
            return accepted

        with mock.patch.object(gameController.ctypes, "windll") as windll:
            windll.user32.MapVirtualKeyW.side_effect = lambda vk, _: SCAN_CODES[vk]
            windll.user32.SendInput.side_effect = send_input
            controller = Controller()
            for method, key in presses:
                getattr(controller, method)(key)
        return events

    def test_sends_the_scan_code(self):
        # Roblox reads keys by scan code: pyautogui sent 0 and was ignored
        self.assertEqual(self.sent(("key_down", "a"), ("key_up", "a")),
                         [(0x41, 0x1E, DOWN), (0x41, 0x1E, UP)])

    def test_press_is_down_then_up(self):
        self.assertEqual(self.sent(("press_key", "a")), [(0x41, 0x1E, DOWN), (0x41, 0x1E, UP)])

    def test_arrows_are_extended(self):
        # without the flag, left arrow arrives as number pad 4
        self.assertEqual(self.sent(("key_down", "left")),
                         [(0x25, 0x4B, DOWN | KEYEVENTF_EXTENDEDKEY)])

    def test_extended_when_windows_says_so(self):
        self.assertEqual(self.sent(("key_down", "win")),
                         [(0x5B, 0x5B, DOWN | KEYEVENTF_EXTENDEDKEY)])

    def test_shift_characters_get_shift_around_them(self):
        self.assertEqual(self.sent(("key_down", "!"), ("key_up", "!")), [
            (0x10, 0x2A, DOWN), (0x31, 0x02, DOWN), (0x10, 0x2A, UP),
            (0x10, 0x2A, DOWN), (0x31, 0x02, UP), (0x10, 0x2A, UP),
        ])

    def test_no_scan_code_sends_just_the_key_code(self):
        with mock.patch.dict(gameController.pyautogui.platformModule.keyboardMapping,
                             {"oddkey": 0xFF}):
            self.assertEqual(self.sent(("key_down", "oddkey")), [(0xFF, 0, 0)])

    def test_unknown_key_sends_nothing(self):
        self.assertEqual(self.sent(("key_down", "nosuchkey")), [])

    def test_refused_raises(self):
        with self.assertRaises(OSError):
            self.sent(("key_down", "a"), accepted=0)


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


class TestToScreen(unittest.TestCase):
    def test_adds_the_windows_corner(self):
        window = mock.Mock(x=100, y=40)
        with mock.patch("macroapp.vision.roblox_window.get_roblox_area", side_effect=[window, None]):
            self.assertEqual(Controller().to_screen(5, 6), (105, 46))
            self.assertIsNone(Controller().to_screen(5, 6))


if __name__ == "__main__":
    unittest.main()
