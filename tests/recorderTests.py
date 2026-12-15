"""Tests for Recorder.

Run with:
    python tests/recorderTests.py
or a single group / test:
    python tests/recorderTests.py TestMouse
    python tests/recorderTests.py TestMouse.test_click_outside_area_ignored

No real input is sent or listened to: pynput's listeners are swapped for
FakeListener and mss for FakeMSS, and the tests call the recorder's callbacks
directly, the way pynput would. (Otherwise anything you typed or clicked while
the tests ran would end up in the recordings.) TestRealScreen and
TestRealListeners at the end use the real ones, only to check they start,
stop and grab.
"""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "macroapp"))

from pynput.keyboard import Key, KeyCode  # noqa: E402
from pynput.mouse import Button  # noqa: E402

from core import recorder as recorder_module  # noqa: E402
from core.recorder import IGNORED_KEYS, Recorder, key_name  # noqa: E402
from utils.area import Area  # noqa: E402
from utils.areaTypes import AreaType  # noqa: E402
from utils.gameController import is_valid_key  # noqa: E402
from utils.macroCommand import InputType, PressType  # noqa: E402

TOLERANCE = 60  # ms

AREA = Area("game", 100, 50, 400, 300, AreaType.BUTTON)  # x 100..499, y 50..349


# ---------------------------------------------------------------- fakes

class FakeListener:
    """Stands in for pynput's mouse and keyboard Listener: never listens to anything."""

    def __init__(self, **callbacks):
        self.callbacks = callbacks
        self.started = self.stopped = self.joined = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def join(self):
        self.joined = True

    def is_alive(self):
        return self.started and not self.stopped


class FakeMSS:
    """Stands in for mss.MSS: two monitors with a gap between them (x 1000..1999)."""

    PIXEL = [1, 2, 3, 255]  # B, G, R, alpha

    def __init__(self):
        self.monitors = [
            {"left": 0, "top": 0, "width": 3000, "height": 1000},    # all monitors together
            {"left": 0, "top": 0, "width": 1000, "height": 800},
            {"left": 2000, "top": 0, "width": 1000, "height": 1000},
        ]
        self.grabs = []  # every region asked for
        self.closed = False

    def grab(self, region):
        self.grabs.append(region)
        return np.full((region["height"], region["width"], 4), self.PIXEL, np.uint8)

    def close(self):
        self.closed = True


def letter(c):
    """A letter or digit key the way pynput gives it on Windows (vk = its ASCII code)."""
    return KeyCode(vk=ord(c.upper()), char=c)


# ---------------------------------------------------------------- base

class RecorderTest(unittest.TestCase):
    def setUp(self):
        self.fake_mss = None

        def make_mss():
            self.fake_mss = FakeMSS()
            return self.fake_mss

        patches = [
            mock.patch.object(recorder_module.mouse, "Listener", FakeListener),
            mock.patch.object(recorder_module.keyboard, "Listener", FakeListener),
            mock.patch.object(recorder_module.mss, "MSS", make_mss),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def start(self, area=None, text_based=False):
        self.rec = Recorder(area, text_based=text_based)
        self.rec.start()
        return self.rec

    # pretend to be pynput calling the recorder
    def down(self, x, y, button=Button.left, injected=False):
        self.rec._record_mouse_input(x, y, button, True, injected)

    def up(self, x, y, button=Button.left, injected=False):
        self.rec._record_mouse_input(x, y, button, False, injected)

    def press(self, key, injected=False):
        self.rec._record_key_press(key, injected)

    def release(self, key, injected=False):
        self.rec._record_key_release(key, injected)

    def tap(self, key):
        self.press(key)
        self.release(key)

    def events(self, recording=None):
        """The recording as short tuples: ("key", "down", "a") or ("mouse", "up", (x, y))."""
        if recording is None:
            recording = self.rec._recording
        out = []
        for ts in recording:
            c = ts.cmd
            what = c.key if c.input_type == InputType.KEY else (c.x, c.y)
            out.append((c.input_type.name.lower(), c.press_type.name.lower(), what))
        return out


# ---------------------------------------------------------------- key names

class TestKeyName(unittest.TestCase):
    def test_special_keys(self):
        cases = {
            Key.shift: "shift", Key.shift_r: "shiftright", Key.ctrl_l: "ctrlleft",
            Key.alt_gr: "altright", Key.caps_lock: "capslock", Key.page_down: "pagedown",
            Key.enter: "enter", Key.space: "space", Key.esc: "esc", Key.f5: "f5",
            Key.print_screen: "printscreen", Key.media_next: "nexttrack",
        }
        for key, name in cases.items():
            with self.subTest(key=key):
                self.assertEqual(key_name(key), name)

    @unittest.skipUnless(sys.platform == "win32", "Windows key names")
    def test_cmd_is_windows_key(self):
        self.assertEqual(key_name(Key.cmd), "win")

    def test_every_special_key_is_valid_or_none(self):
        for key in Key:
            with self.subTest(key=key):
                name = key_name(key)
                if name is not None:
                    self.assertTrue(is_valid_key(name), name)

    def test_letters_are_lowercase(self):
        self.assertEqual(key_name(letter("a")), "a")
        self.assertEqual(key_name(KeyCode(vk=0x41, char="A")), "a")  # with Shift

    @unittest.skipUnless(sys.platform == "win32", "uses Windows virtual key codes")
    def test_ctrl_letter_is_letter(self):
        self.assertEqual(key_name(KeyCode(vk=0x41, char="\x01")), "a")  # Ctrl+A

    @unittest.skipUnless(sys.platform == "win32", "uses Windows virtual key codes")
    def test_shift_digit_is_digit(self):
        self.assertEqual(key_name(KeyCode(vk=0x31, char="!")), "1")

    @unittest.skipUnless(sys.platform == "win32", "uses Windows virtual key codes")
    def test_numpad(self):
        self.assertEqual(key_name(KeyCode(vk=0x60, char="0")), "num0")
        self.assertEqual(key_name(KeyCode(vk=0x69, char="9")), "num9")

    def test_char_without_vk(self):
        self.assertEqual(key_name(KeyCode(char="-")), "-")

    def test_unknown_keys_are_none(self):
        self.assertIsNone(key_name(KeyCode(char="é")))
        self.assertIsNone(key_name(KeyCode()))  # no vk, no char
        self.assertIsNone(key_name(None))       # pynput passes None for keys it can't read


# ---------------------------------------------------------------- keyboard

class TestKeyboard(RecorderTest):
    def test_press_and_release(self):
        self.start()
        self.press(Key.shift)
        self.tap(letter("a"))
        self.release(Key.shift)
        self.assertEqual(self.events(), [
            ("key", "down", "shift"), ("key", "down", "a"),
            ("key", "up", "a"), ("key", "up", "shift"),
        ])

    def test_key_repeat_recorded_once(self):
        self.start()
        for _ in range(5):  # holding a key makes pynput report many presses
            self.press(letter("e"))
        self.release(letter("e"))
        self.assertEqual(self.events(), [("key", "down", "e"), ("key", "up", "e")])

    def test_release_without_press_ignored(self):
        self.start()
        self.release(letter("b"))  # was held before recording started
        self.assertEqual(self.events(), [])

    def test_function_keys_ignored(self):
        self.start()
        for key in (Key.f1, Key.f8, Key.f12, Key.f24):
            self.tap(key)
        self.tap(letter("q"))
        self.assertEqual(self.events(), [("key", "down", "q"), ("key", "up", "q")])

    def test_ignored_keys_are_f1_to_f24(self):
        self.assertEqual(IGNORED_KEYS, {f"f{i}" for i in range(1, 25)})

    def test_unknown_key_ignored(self):
        self.start()
        self.tap(KeyCode(char="é"))
        self.tap(None)
        self.assertEqual(self.events(), [])

    def test_injected_ignored(self):
        self.start()
        self.press(letter("a"), injected=True)
        self.release(letter("a"), injected=True)
        self.assertEqual(self.events(), [])

    def test_injected_release_of_real_press_ignored(self):
        self.start()
        self.press(letter("a"))
        self.release(letter("a"), injected=True)
        rec = self.rec.stop()
        # the program's release doesn't count; stop() releases it instead
        self.assertEqual(self.events(rec), [("key", "down", "a"), ("key", "up", "a")])

    def test_ignored_before_start(self):
        self.rec = Recorder()
        self.tap(letter("a"))
        self.assertEqual(self.events(), [])

    def test_ignored_after_stop(self):
        self.start()
        self.rec.stop()
        self.tap(letter("a"))
        self.assertEqual(self.events(), [])


# ---------------------------------------------------------------- mouse

class TestMouse(RecorderTest):
    def test_click(self):
        self.start()
        self.down(200, 100)
        self.up(200, 100)
        self.assertEqual(self.events(), [("mouse", "down", (200, 100)), ("mouse", "up", (200, 100))])

    def test_float_positions_become_ints(self):
        self.start()
        self.down(200.7, 100.2)  # pynput gives floats on Mac
        cmd = self.rec._recording[0].cmd
        self.assertEqual((cmd.x, cmd.y), (200, 100))
        self.assertIsInstance(cmd.x, int)

    def test_other_buttons_ignored(self):
        self.start()
        for button in (Button.right, Button.middle):
            self.down(200, 100, button)
            self.up(200, 100, button)
        self.assertEqual(self.events(), [])

    def test_release_without_press_ignored(self):
        self.start()
        self.up(200, 100)  # was held before recording started
        self.assertEqual(self.events(), [])

    def test_click_outside_area_ignored(self):
        self.start(AREA)
        for x, y in [(99, 100), (500, 100), (200, 49), (200, 350)]:  # just outside each edge
            self.down(x, y)
            self.up(x, y)
        self.assertEqual(self.events(), [])

    def test_click_on_area_edges_recorded(self):
        self.start(AREA)
        for x, y in [(100, 50), (499, 349)]:  # top-left and bottom-right pixels
            self.down(x, y)
            self.up(x, y)
        self.assertEqual(len(self.events()), 4)

    def test_release_outside_area_recorded(self):
        self.start(AREA)
        self.down(200, 100)
        self.up(900, 100)  # dragged out of the area before letting go
        self.assertEqual(self.events(), [("mouse", "down", (200, 100)), ("mouse", "up", (900, 100))])

    def test_injected_ignored(self):
        self.start()
        self.down(200, 100, injected=True)
        self.up(200, 100, injected=True)
        self.assertEqual(self.events(), [])


# ---------------------------------------------------------------- start / stop

class TestStartStop(RecorderTest):
    def test_starts_both_listeners(self):
        rec = self.start()
        self.assertTrue(rec._mouse_listener.started)
        self.assertTrue(rec._keyboard_listener.started)
        self.assertTrue(rec.is_recording())

    def test_stop_stops_and_joins_listeners(self):
        rec = self.start()
        rec.stop()
        for listener in (rec._mouse_listener, rec._keyboard_listener):
            self.assertTrue(listener.stopped)
            self.assertTrue(listener.joined)
        self.assertFalse(rec.is_recording())

    def test_stop_closes_mss(self):
        rec = self.start()
        sct = self.fake_mss
        rec.stop()
        self.assertTrue(sct.closed)

    def test_stop_releases_held_keys(self):
        self.start()
        self.press(letter("w"))
        self.press(Key.shift)
        rec = self.rec.stop()
        self.assertEqual(self.events(rec), [
            ("key", "down", "w"), ("key", "down", "shift"),
            ("key", "up", "shift"), ("key", "up", "w"),  # sorted by name
        ])

    def test_stop_releases_mouse_where_it_was_pressed(self):
        self.start()
        self.down(200, 100)
        rec = self.rec.stop()
        self.assertEqual(self.events(rec), [("mouse", "down", (200, 100)), ("mouse", "up", (200, 100))])

    def test_stop_returns_recording(self):
        self.start()
        self.tap(letter("a"))
        rec = self.rec.stop()
        self.assertEqual(len(rec), 2)
        self.assertIs(self.rec.stop(), rec)  # stopping twice is harmless

    def test_start_twice_keeps_listeners(self):
        rec = self.start()
        listener = rec._mouse_listener
        rec.start()
        self.assertIs(rec._mouse_listener, listener)

    def test_restart_clears_recording(self):
        self.start()
        self.tap(letter("a"))
        self.press(letter("b"))
        self.rec.stop()
        self.rec.start()
        self.release(letter("b"))  # held from the last recording: not part of this one
        self.tap(letter("c"))
        self.assertEqual(self.events(), [("key", "down", "c"), ("key", "up", "c")])


# ---------------------------------------------------------------- timing

class TestTiming(RecorderTest):
    def test_times_are_ms_since_start(self):
        self.start()
        time.sleep(0.2)
        self.tap(letter("a"))
        time.sleep(0.3)
        self.tap(letter("b"))
        times = [ts.time for ts in self.rec._recording]
        self.assertTrue(all(isinstance(t, int) for t in times))
        self.assertAlmostEqual(times[0], 200, delta=TOLERANCE)
        self.assertAlmostEqual(times[2], 500, delta=TOLERANCE)

    def test_two_threads_stay_in_order(self):
        # pynput's mouse and keyboard listeners call the recorder from two threads
        self.start()
        n = 300

        def clicks():
            for i in range(n):
                self.down(200, 100 + i % 10)
                self.up(200, 100 + i % 10)

        def keys():
            for _ in range(n):
                self.tap(letter("a"))

        threads = [threading.Thread(target=clicks), threading.Thread(target=keys)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        recording = self.rec.stop()
        self.assertEqual(len(recording), 4 * n)
        times = [ts.time for ts in recording]
        self.assertEqual(times, sorted(times))
        # each kind still alternates down, up, down, up...
        for kind in ("mouse", "key"):
            presses = [e[1] for e in self.events(recording) if e[0] == kind]
            self.assertEqual(presses, ["down", "up"] * n)


# ---------------------------------------------------------------- screenshots

class TestScreenshots(RecorderTest):
    def test_none_unless_text_based(self):
        self.start(AREA)
        self.down(200, 100)
        self.assertIsNone(self.rec._recording[0].screenshot)
        self.assertEqual(self.fake_mss.grabs, [])

    def test_only_on_mouse_down(self):
        self.start(AREA, text_based=True)
        self.down(200, 100)
        self.up(200, 100)
        self.tap(letter("a"))
        shots = [ts.screenshot is not None for ts in self.rec._recording]
        self.assertEqual(shots, [True, False, False, False])
        self.assertEqual(len(self.fake_mss.grabs), 1)

    def test_captures_area(self):
        self.start(AREA, text_based=True)
        self.down(200, 100)
        shot = self.rec._recording[0].screenshot
        self.assertEqual(self.fake_mss.grabs, [{"left": 100, "top": 50, "width": 400, "height": 300}])
        self.assertEqual((shot.x, shot.y), (100, 50))
        self.assertEqual(shot.image.shape, (300, 400, 3))

    def test_alpha_dropped(self):
        self.start(AREA, text_based=True)
        self.down(200, 100)
        image = self.rec._recording[0].screenshot.image
        self.assertEqual(image[0, 0].tolist(), [1, 2, 3])  # B, G, R

    def test_no_area_captures_monitor_clicked_on(self):
        self.start(text_based=True)
        self.down(500, 500)   # first monitor
        self.up(500, 500)
        self.down(2500, 500)  # second monitor
        self.up(2500, 500)
        first, second = (ts.screenshot for ts in self.rec._recording if ts.screenshot)
        self.assertEqual((first.x, first.y, first.image.shape), (0, 0, (800, 1000, 3)))
        self.assertEqual((second.x, second.y, second.image.shape), (2000, 0, (1000, 1000, 3)))

    def test_no_monitor_found_captures_everything(self):
        self.start(text_based=True)
        self.down(1500, 500)  # in the gap between the two monitors
        shot = self.rec._recording[0].screenshot
        self.assertEqual((shot.x, shot.y, shot.image.shape), (0, 0, (1000, 3000, 3)))

    def test_click_outside_area_takes_no_screenshot(self):
        self.start(AREA, text_based=True)
        self.down(900, 900)
        self.assertEqual(self.fake_mss.grabs, [])


# ---------------------------------------------------------------- real pynput / mss

class TestRealScreen(unittest.TestCase):
    def test_grabs_real_screen(self):
        with mock.patch.object(recorder_module.mouse, "Listener", FakeListener), \
             mock.patch.object(recorder_module.keyboard, "Listener", FakeListener):
            rec = Recorder(Area("corner", 0, 0, 200, 100, AreaType.BUTTON), text_based=True)
            rec.start()
            rec._record_mouse_input(50, 50, Button.left, True)
            recording = rec.stop()
        shot = recording[0].screenshot
        self.assertEqual(shot.image.shape, (100, 200, 3))
        self.assertEqual(shot.image.dtype, np.uint8)


class TestRealListeners(unittest.TestCase):
    def test_listeners_start_and_stop(self):
        rec = Recorder()
        rec.start()
        time.sleep(0.1)
        self.assertTrue(rec._mouse_listener.is_alive())
        self.assertTrue(rec._keyboard_listener.is_alive())
        rec.stop()
        self.assertFalse(rec._mouse_listener.is_alive())
        self.assertFalse(rec._keyboard_listener.is_alive())


if __name__ == "__main__":
    unittest.main(verbosity=2)
