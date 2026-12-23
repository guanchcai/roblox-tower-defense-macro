"""What a Python macro can import to play Roblox. Play runs its main().

Positions are pixels from the top left of the inside of the Roblox window, as
in block macros. Every function here checks for stop (F2) and pause (F4), so
a loop that calls none of them can't be stopped. print() in a script writes
to the app's log, like log().
"""
import threading
import time
import traceback

from macroapp import log as _log
from macroapp.macro.command import DEFAULT_HOLD_MS
from macroapp.macro.player import TaskState

_controller = None
_run = None  # the ScriptRun playing


class Stopped(BaseException):
    """Ends a stopped script. Not an Exception, so a script's `except Exception` lets it through."""


def _check():
    """Blocks while paused; raises Stopped once stopped."""
    if _run is not None:
        _run.checkpoint()


def _input():
    global _controller
    _check()
    if _controller is None:
        from macroapp.input.controller import Controller
        _controller = Controller()
    return _controller


def _game():
    if _run is None:
        raise RuntimeError("reading needs the game: play the script from the app")
    return _run.game


def wait(ms):
    """Paused time doesn't count."""
    left = ms / 1000
    while left > 0:
        _check()
        step = min(left, 0.05)
        time.sleep(step)
        left -= step


def move(x, y):
    controller = _input()
    at = controller.to_screen(x, y)
    if at is None:
        raise RuntimeError("Roblox isn't open")
    controller.move_mouse(*at)


def click(x, y, hold=DEFAULT_HOLD_MS):
    move(x, y)
    controller = _input()
    controller.mouse_down()
    try:
        wait(hold)
    finally:
        controller.mouse_up()


def press(key, hold=DEFAULT_HOLD_MS):
    """`key` as in block macros: "e", "1", "space", "enter", "f1", ..."""
    controller = _input()
    controller.key_down(key)
    try:
        wait(hold)
    finally:
        controller.key_up(key)


def type_text(text, hold=DEFAULT_HOLD_MS, gap=DEFAULT_HOLD_MS):
    for c in text:
        if c.isupper():  # there's no key called "H"
            _input().key_down("shift")
            try:
                press(c.lower(), hold)
            finally:
                _input().key_up("shift")
        else:
            press(c, hold)
        wait(gap)


def read_text(screen, area):
    """What one of the game's reading areas says, left to right ("" if nothing)."""
    from macroapp.macro.conditions import read_readable
    _check()
    boxes = read_readable(_game(), screen, area)
    if boxes is None:
        raise RuntimeError("Roblox isn't open")
    return " ".join(box.content for box in boxes)


def read_number(screen, area):
    """The first number in a reading area ("1,250" is 1250), or None."""
    from macroapp.macro.conditions import first_number
    return first_number(read_text(screen, area))


def find_text(text):
    """(x, y) of the middle of `text` anywhere in the window, or None."""
    from macroapp.macro.conditions import find_anywhere
    _check()
    return find_anywhere(text)


def find_button(screen, button):
    """(x, y) of one of the game's buttons, or None. Looked for where it was last seen."""
    from macroapp.macro.conditions import FindText
    _check()
    find = FindText(_game(), screen, button)
    return find.position if find.is_met() else None


def log(*values, sep=" "):
    """Writes a line to the app's log, under Roblox, with the time and this macro's name."""
    _check()
    _log.write(_run.name if _run else "script", sep.join(map(str, values)))


def window_size():
    """(width, height) of the inside of the Roblox window, or None if it isn't open."""
    from macroapp.vision.roblox_window import get_roblox_area
    window = get_roblox_area()
    return None if window is None else (window.w, window.h)


class ScriptRun:
    """Plays a Python macro's main() on a thread of its own. Has what UIHandler
    uses of a player Task (state, error) and of a player (pause, resume, stop).
    Raises ValueError for a script that won't compile."""

    def __init__(self, path, game, name=None):
        self.path, self.game = path, game
        self.name = name or path.name  # in the log
        self.state = TaskState.RUNNING
        self.error = None
        self._code = _compile(path)
        self._going = threading.Event()  # cleared while paused
        self._going.set()
        self._stopped = False

    def start(self):
        threading.Thread(target=self._play, name="script", daemon=True).start()

    def _play(self):
        global _run
        _run = self
        try:
            namespace = {"__name__": "__macro__", "__file__": str(self.path), "print": self._print}
            exec(self._code, namespace)
            if not callable(namespace.get("main")):
                raise ValueError("it has no main() to run")
            namespace["main"]()
        except Stopped:
            pass
        except BaseException as error:
            self.error = _where(error, self.path)
        finally:
            _run = None
            self.state = TaskState.DONE

    def _print(self, *values, sep=" ", end="\n", file=None, flush=False):
        """print() for the script: to the log, unless it's printing to a file."""
        if file is not None:
            return print(*values, sep=sep, end=end, file=file, flush=flush)
        _log.write(self.name, (sep or " ").join(map(str, values)))

    def checkpoint(self):
        self._going.wait()
        if self._stopped:
            raise Stopped()

    def pause(self):
        if self.state == TaskState.RUNNING:
            self._going.clear()
            self.state = TaskState.PAUSED

    def resume(self):
        if self.state == TaskState.PAUSED:
            self.state = TaskState.RUNNING
            self._going.set()

    def stop(self):
        self._stopped = True
        self._going.set()


def _compile(path):
    if not path.is_file():
        raise LookupError(f"no macro called {path.name}")
    try:
        return compile(path.read_text(encoding="utf-8"), str(path), "exec")
    except SyntaxError as error:
        raise ValueError(f"line {error.lineno}: {error.msg}") from None


def _where(error, path):
    """"line 12: NameError: ..." for the script's own line, if it's in the traceback."""
    lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == str(path)]
    what = "".join(traceback.format_exception_only(error)).strip()
    return f"line {lines[-1]}: {what}" if lines else what
