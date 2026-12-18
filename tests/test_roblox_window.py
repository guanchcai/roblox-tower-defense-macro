"""Tests for focus_roblox and capture_roblox, with pygetwindow and Windows faked.

Run with:
    python tests/test_roblox_window.py

No real window is touched: the windows found and every Windows call are mocks.
"""
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from macroapp.vision.area import Area, AreaType

if sys.platform == "win32":
    import macroapp.vision.roblox_window as robloxWindow
    from macroapp.vision.roblox_window import (KEYEVENTF_KEYUP, SW_RESTORE, VK_MENU,
                                                capture_roblox, focus_roblox)


@unittest.skipUnless(sys.platform == "win32", "the window finder is Windows only")
class TestFocusRoblox(unittest.TestCase):
    def focus(self, windows, minimised=False, comes_to_front=True):
        """focus_roblox with these windows on screen; returns (result, user32 mock)."""
        user32 = mock.Mock()
        user32.IsIconic.return_value = minimised
        user32.GetForegroundWindow.side_effect = \
            lambda: user32.SetForegroundWindow.call_args[0][0] if comes_to_front else 999
        with mock.patch.object(robloxWindow.pygetwindow, "getWindowsWithTitle",
                               return_value=windows), \
                mock.patch.object(robloxWindow.ctypes, "windll", SimpleNamespace(user32=user32)):
            return focus_roblox(), user32

    def test_brings_roblox_forward(self):
        result, user32 = self.focus([SimpleNamespace(title="Roblox", _hWnd=42)])
        self.assertTrue(result)
        user32.SetForegroundWindow.assert_called_once_with(42)
        user32.ShowWindow.assert_not_called()

    def test_taps_alt_before_asking(self):
        _, user32 = self.focus([SimpleNamespace(title="Roblox", _hWnd=42)])
        calls = [c for c in user32.mock_calls
                 if c[0] in ("keybd_event", "SetForegroundWindow")]
        self.assertEqual(calls, [
            mock.call.keybd_event(VK_MENU, 0, 0, 0),
            mock.call.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0),
            mock.call.SetForegroundWindow(42),
        ])

    def test_unminimises_first(self):
        _, user32 = self.focus([SimpleNamespace(title="Roblox", _hWnd=42)], minimised=True)
        user32.ShowWindow.assert_called_once_with(42, SW_RESTORE)

    def test_only_the_window_titled_exactly_roblox(self):
        windows = [SimpleNamespace(title="Roblox Studio", _hWnd=1),
                   SimpleNamespace(title="Roblox", _hWnd=2)]
        _, user32 = self.focus(windows)
        user32.SetForegroundWindow.assert_called_once_with(2)

    def test_not_open(self):
        result, user32 = self.focus([SimpleNamespace(title="Roblox Studio", _hWnd=1)])
        self.assertFalse(result)
        user32.SetForegroundWindow.assert_not_called()
        user32.keybd_event.assert_not_called()

    def test_waits_for_the_switch(self):
        # Windows switches a moment after being asked: the first checks still
        # see the old window
        user32 = mock.Mock()
        user32.IsIconic.return_value = False
        user32.GetForegroundWindow.side_effect = [7, 7, 42]
        with mock.patch.object(robloxWindow.pygetwindow, "getWindowsWithTitle",
                               return_value=[SimpleNamespace(title="Roblox", _hWnd=42)]), \
                mock.patch.object(robloxWindow.ctypes, "windll", SimpleNamespace(user32=user32)):
            self.assertTrue(focus_roblox())

    def test_windows_refuses(self):
        result, _ = self.focus([SimpleNamespace(title="Roblox", _hWnd=42)], comes_to_front=False)
        self.assertFalse(result)


@unittest.skipUnless(sys.platform == "win32", "the window finder is Windows only")
@unittest.skipUnless(sys.platform == "win32", "the window finder is Windows only")
class TestResizeRoblox(unittest.TestCase):
    def resize(self, insides, maximised=False):
        """resize_roblox(1280, 720) where the inside reads as each of `insides`
        in turn; the outer window is 16 wider and 39 taller than an 800x600 inside."""
        user32 = mock.Mock()
        user32.IsZoomed.return_value = maximised

        def window_rect(hwnd, rect):
            rect._obj.left, rect._obj.top, rect._obj.right, rect._obj.bottom = 10, 20, 826, 659
        user32.GetWindowRect.side_effect = window_rect
        areas = [Area("Roblox", 0, 0, w, h, AreaType.READABLE) for w, h in insides]
        with mock.patch.object(robloxWindow, "_roblox_hwnd", return_value=42), \
                mock.patch.object(robloxWindow, "_client_area", side_effect=areas), \
                mock.patch.object(robloxWindow.ctypes, "windll", SimpleNamespace(user32=user32)):
            return robloxWindow.resize_roblox(1280, 720, wait=0.3, settle=0), user32

    def test_sizes_the_outside_so_the_inside_fits(self):
        inside, user32 = self.resize([(800, 600), (800, 600), (1280, 720)])
        self.assertEqual((inside.w, inside.h), (1280, 720))
        user32.SetWindowPos.assert_called_once_with(42, None, 0, 0, 1296, 759, robloxWindow.SWP_NOMOVE |
                                                    robloxWindow.SWP_NOZORDER | robloxWindow.SWP_NOACTIVATE)
        user32.ShowWindow.assert_not_called()

    def test_unmaximises_first(self):
        _, user32 = self.resize([(800, 600), (1280, 720)], maximised=True)
        user32.ShowWindow.assert_called_once_with(42, SW_RESTORE)

    def test_says_what_size_it_ended_up(self):
        inside, _ = self.resize([(800, 600)] + [(1920, 1080)] * 1000)  # full screen: it won't change
        self.assertEqual((inside.w, inside.h), (1920, 1080))

    def test_not_open(self):
        with mock.patch.object(robloxWindow, "_roblox_hwnd", return_value=None):
            self.assertIsNone(robloxWindow.resize_roblox(1280, 720))


class TestCaptureRoblox(unittest.TestCase):
    def capture(self, windows, prints=True):
        """capture_roblox with these windows; returns (result, user32, gdi32)."""
        user32, gdi32 = mock.Mock(), mock.Mock()
        user32.PrintWindow.return_value = prints
        with mock.patch.object(robloxWindow.pygetwindow, "getWindowsWithTitle",
                               return_value=windows), \
                mock.patch.object(robloxWindow, "_client_area",
                                  return_value=SimpleNamespace(w=4, h=3)), \
                mock.patch.object(robloxWindow.ctypes, "windll",
                                  SimpleNamespace(user32=user32, gdi32=gdi32)):
            return capture_roblox(), user32, gdi32

    def test_picture_is_the_window_size(self):
        (area, image), user32, _ = self.capture([SimpleNamespace(title="Roblox", _hWnd=42,
                                                                 isMinimized=False)])
        self.assertEqual(image.shape, (3, 4, 3))
        self.assertEqual(user32.PrintWindow.call_args[0][0], 42)

    def test_not_open_or_minimised(self):
        for windows in ([], [SimpleNamespace(title="Roblox", _hWnd=42, isMinimized=True)],
                        [SimpleNamespace(title="Roblox Studio", _hWnd=1, isMinimized=False)]):
            with self.subTest(windows=windows):
                result, user32, _ = self.capture(windows)
                self.assertIsNone(result)
                user32.GetDC.assert_not_called()

    def test_refused_still_frees_what_it_made(self):
        result, user32, gdi32 = self.capture(
            [SimpleNamespace(title="Roblox", _hWnd=42, isMinimized=False)], prints=False)
        self.assertIsNone(result)
        gdi32.DeleteObject.assert_called_once()
        gdi32.DeleteDC.assert_called_once()
        user32.ReleaseDC.assert_called_once()


if __name__ == "__main__":
    unittest.main()
