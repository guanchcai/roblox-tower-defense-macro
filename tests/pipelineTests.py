"""End-to-end tests: record input, save it as a macro file, load it and replay it.

Run with:
    python tests/pipelineTests.py
or a single test:
    python tests/pipelineTests.py TestPipeline.test_replays_what_was_recorded

Only the two ends are checked:
- in:  input given to the Recorder, the way pynput would give it
- out: input the player sends, caught by MockController
Everything in between runs as the app runs it (Recording.to_macro, a JSON file,
Macro.load_commands, MacroPlayer) and is never looked at.

No real input is listened to or sent: pynput's listeners are swapped for
FakeListener, and the player's Controller for MockController.
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "macroapp"))

from pynput.keyboard import Key  # noqa: E402
from pynput.mouse import Button  # noqa: E402

from core import macro as macro_module  # noqa: E402
from core import recorder as recorder_module  # noqa: E402
from core.macro import Macro  # noqa: E402
from core.macroPlayer import TaskState  # noqa: E402
from core.recorder import Recorder  # noqa: E402
from macroPlayerTests import MockController  # noqa: E402
from recorderTests import FakeListener, letter  # noqa: E402

TOLERANCE = 0.1  # seconds between when something was recorded and when it's replayed

KEYS = {name: letter(name) for name in "abeqw"} | {"shift": Key.shift, "f8": Key.f8}


class TestPipeline(unittest.TestCase):
    def setUp(self):
        for module in (recorder_module.mouse, recorder_module.keyboard):
            p = mock.patch.object(module, "Listener", FakeListener)
            p.start()
            self.addCleanup(p.stop)

    # ------------------------------------------------------------ the two ends

    def record(self, script, stop_at=None):
        """Feeds the script to a Recorder like pynput would, at the script's times.

        script: [(seconds since start, kind, what)], kind being "key down"/"key up"
        with a name from KEYS, or "mouse down"/"mouse up"/"right down"/"right up"
        with an (x, y). Returns the Recording.
        """
        rec = Recorder()
        rec.start()
        start = time.monotonic()
        for t, kind, what in script:
            time.sleep(max(0.0, start + t - time.monotonic()))
            device, press = kind.split()
            pressed = press == "down"
            if device == "key":
                if pressed:
                    rec._record_key_press(KEYS[what])
                else:
                    rec._record_key_release(KEYS[what])
            else:
                button = Button.left if device == "mouse" else Button.right
                rec._record_mouse_input(*what, button, pressed)
        if stop_at is not None:
            time.sleep(max(0.0, start + stop_at - time.monotonic()))
        return rec.stop()

    def replay(self, recording):
        """Saves the recording as a macro file, loads it with Macro and plays it.

        Returns what the player sent: [(seconds since play, kind, what)] in the
        same form as record's script.
        """
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(macro_module, "MACROS_DIR", Path(tmp)):
            folder = Path(tmp) / "test"
            folder.mkdir()
            with open(folder / "recorded.json", "w", encoding="utf-8") as f:
                json.dump(recording.to_macro(), f)

            macro = Macro()
            ct = MockController()
            macro.player.ct = ct
            macro.load_commands("test", None, "recorded")
            ct.start = time.monotonic()
            task = macro.play_macro()
            try:
                end = time.monotonic() + 10
                while task.state != TaskState.DONE:
                    self.assertLess(time.monotonic(), end, "replay never finished")
                    time.sleep(0.01)
            finally:
                macro.player.shutdown()

        names = {"key_down": "key down", "key_up": "key up",
                 "mouse_down": "mouse down", "mouse_up": "mouse up"}
        return [(t, names[name], args[0]) for t, name, args in ct.events if name in names]

    def assert_replayed(self, expected, got, ordered=True):
        """Same inputs (in the same order, if ordered), each within TOLERANCE of its time."""
        if not ordered:  # compare each key's / the mouse's own inputs in order
            expected = sorted(expected, key=lambda e: (str(e[2]), e[0]))
            got = sorted(got, key=lambda e: (str(e[2]), e[0]))
        self.assertEqual([e[1:] for e in got], [e[1:] for e in expected],
                         f"\nrecorded: {expected}\nreplayed: {got}")
        for (t, kind, what), (expected_t, _, _) in zip(got, expected):
            self.assertAlmostEqual(t, expected_t, delta=TOLERANCE,
                                   msg=f"{kind} {what} at {t:.3f}s, recorded at {expected_t:.3f}s")

    # ------------------------------------------------------------ tests

    def test_replays_what_was_recorded(self):
        script = [
            (0.10, "key down", "e"), (0.16, "key up", "e"),                  # tap
            (0.30, "key down", "shift"), (0.35, "key down", "a"),            # Shift+A
            (0.40, "key up", "a"), (0.45, "key up", "shift"),
            (0.60, "mouse down", (200, 100)), (0.65, "mouse up", (200, 100)),  # click
            (0.80, "key down", "w"), (0.90, "key down", "e"),                # hold W, tap E
            (0.95, "key up", "e"), (1.40, "key up", "w"),
            (1.50, "mouse down", (10, 10)), (1.60, "mouse up", (300, 40)),   # drag
        ]
        self.assert_replayed(script, self.replay(self.record(script)))

    def test_fast_typing_replays_every_key(self):
        # keys overlap; each key must still go down and up near when it did
        script = [
            (0.10, "key down", "q"), (0.13, "key down", "w"), (0.16, "key up", "q"),
            (0.19, "key down", "e"), (0.22, "key up", "w"), (0.30, "key up", "e"),
        ]
        self.assert_replayed(script, self.replay(self.record(script)), ordered=False)

    def test_key_held_when_recording_stops_is_released(self):
        script = [(0.10, "key down", "w")]
        expected = script + [(0.50, "key up", "w")]
        self.assert_replayed(expected, self.replay(self.record(script, stop_at=0.50)))

    def test_hotkeys_and_right_clicks_not_replayed(self):
        script = [
            (0.10, "key down", "f8"), (0.15, "key up", "f8"),
            (0.20, "right down", (50, 50)), (0.25, "right up", (50, 50)),
            (0.30, "key down", "b"), (0.35, "key up", "b"),
        ]
        expected = [(0.30, "key down", "b"), (0.35, "key up", "b")]
        self.assert_replayed(expected, self.replay(self.record(script)))

    def test_nothing_recorded_replays_nothing(self):
        recording = self.record([], stop_at=0.1)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(macro_module, "MACROS_DIR", Path(tmp)):
            (Path(tmp) / "test").mkdir()
            with open(Path(tmp) / "test" / "recorded.json", "w", encoding="utf-8") as f:
                json.dump(recording.to_macro(), f)
            macro = Macro()
            macro.player.ct = MockController()
            macro.load_commands("test", None, "recorded")
            self.assertIsNone(macro.play_macro())  # nothing to play
            self.assertEqual(macro.player.ct.events, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
