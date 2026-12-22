"""Stand-ins shared by several test files, so tests never send real input."""
import time

from pynput.keyboard import KeyCode


class MockController:
    """Stands in for Controller: records inputs instead of sending them."""

    def __init__(self):
        self.start = time.monotonic()
        self.events = []  # (seconds since start, method name, args)
        self.pos = (0, 0)
        self.corner = (0, 0)  # where the Roblox window is; None if it isn't open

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

    def to_screen(self, x, y):
        return None if self.corner is None else (self.corner[0] + x, self.corner[1] + y)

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


def letter(c):
    """A letter or digit key the way pynput gives it on Windows (vk = its ASCII code)."""
    return KeyCode(vk=ord(c.upper()), char=c)
