"""Keeps the Roblox window over the app's view of it, without a title bar.

Roblox stays its own window, moved there 50 times a second: making it a child
of the app's would tie the two programs together, so one freezing would freeze
the other.
"""
import ctypes
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

from macroapp.input.controller import Controller
from macroapp.vision.roblox_window import _client_area, _roblox_hwnd, focus_window

TICK = 0.02            # seconds between checks
KEY_WAIT = 0.05        # seconds Roblox needs in front before it takes keys (0 is too soon)
F11_RETRY = 2.0        # seconds before trying F11 again, if Roblox wouldn't come to the front
GWL_STYLE = -16
FRAME = 0x00C00000 | 0x00040000   # WS_CAPTION | WS_THICKFRAME: the title bar and borders
SW_RESTORE = 9
GW_HWNDNEXT, GW_HWNDPREV = 2, 3  # GetWindow: the window below, above
HWND_TOP = None        # SetWindowPos: in front of all other (not always-on-top) windows
GWL_EXSTYLE, WS_EX_TOPMOST = -20, 0x8
SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF
MONITOR_DEFAULTTONEAREST = 2
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20

user32 = ctypes.WinDLL("user32")  # its own copy, so setting restype here changes nothing elsewhere
user32.GetWindow.restype = user32.FindWindowW.restype = user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.restype = wintypes.HANDLE


class Dock:
    def __init__(self, title, find_roblox=_roblox_hwnd):
        """`title`: the app window's title. `find_roblox`: gives Roblox's window, or None."""
        self.title, self.find_roblox = title, find_roblox
        self.view = None      # (x, y, width, height): where Roblox's inside goes, in pixels from
                              # the top left of the app's inside. None: let Roblox go
        self.behind = False   # True: keep Roblox behind the app, to see what's under it
        self.full_screen = False  # Roblox is in full screen, so it isn't kept
        self._pressed_f11 = False # for this time in full screen
        self._tried_f11 = 0.0     # time.monotonic() F11 last couldn't be pressed
        self._roblox = None   # the window being kept
        self._guarded = set() # windows with a _start_guard helper
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def place(self, view, behind=False):
        self.view, self.behind = view, behind

    def close(self):
        """Stops, giving Roblox its title bar back where it is."""
        self._stop.set()
        self._thread.join()
        self._let_go()

    def _loop(self):
        while not self._stop.wait(TICK):
            self._keep(self.view, self.behind)

    def _keep(self, view, behind):
        app = user32.FindWindowW(None, self.title)
        roblox = self.find_roblox() if app and view else None
        # Full screen won't move: press F11 once, not again if it stays (F11 toggles)
        self.full_screen = bool(roblox) and _fills_screen(roblox)
        if roblox != self._roblox or self.full_screen:
            self._let_go()
        if not self.full_screen:
            self._pressed_f11 = False
        if not roblox or user32.IsIconic(app):
            return
        if self.full_screen:
            if not self._pressed_f11 and time.monotonic() - self._tried_f11 >= F11_RETRY:
                self._pressed_f11 = self.leave_full_screen(roblox)
                self._tried_f11 = time.monotonic()
            return
        if self._roblox is None:
            self._take(roblox)

        x, y, width, height = view
        corner = wintypes.POINT(x, y)
        user32.ClientToScreen(app, ctypes.byref(corner))
        inside = _client_area(roblox)
        if (inside.x, inside.y, inside.w, inside.h) != (corner.x, corner.y, width, height):
            outer = wintypes.RECT()
            user32.GetWindowRect(roblox, ctypes.byref(outer))
            # Whatever border is left sits round the inside, so allow for it
            user32.SetWindowPos(roblox, None, corner.x - (inside.x - outer.left), corner.y - (inside.y - outer.top),
                                width + (outer.right - outer.left) - inside.w,
                                height + (outer.bottom - outer.top) - inside.h, SWP_NOZORDER | SWP_NOACTIVATE)

        order = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        if behind:
            if _above(roblox, app):
                user32.SetWindowPos(roblox, app, 0, 0, 0, 0, order)  # puts Roblox just below the app
            return
        # Whichever is brought to the front, the other comes too
        front = user32.GetForegroundWindow()
        if front in (app, roblox) and _shown_below(roblox) != app:
            if front == app:
                # Windows ignores HWND_TOP for another program's window, not this
                above = user32.GetWindow(app, GW_HWNDPREV)
                if above and user32.GetWindowLongW(above, GWL_EXSTYLE) & WS_EX_TOPMOST:
                    above = HWND_TOP  # under an always-on-top window, Roblox would become one
                user32.SetWindowPos(roblox, above, 0, 0, 0, 0, order)
            else:
                user32.SetWindowPos(app, roblox, 0, 0, 0, 0, order)  # puts the app just below Roblox

    def leave_full_screen(self, roblox):
        """False if Roblox wouldn't come to the front, which it must to take keys."""
        if not focus_window(roblox):
            return False
        time.sleep(KEY_WAIT)
        Controller().press_key("f11")
        return True

    def _take(self, roblox):
        if user32.IsZoomed(roblox):  # a maximised window won't move
            user32.ShowWindow(roblox, SW_RESTORE)
        if roblox not in self._guarded:
            self._guarded.add(roblox)
            _start_guard(roblox)
        self._roblox = roblox
        _set_frame(roblox, False)

    def _let_go(self):
        # The frame, not the style it had when taken: after a force-quit it had none
        if self._roblox is not None and user32.IsWindow(self._roblox) and not _fills_screen(self._roblox):
            _set_frame(self._roblox, True)
        self._roblox = None


def _set_frame(window, on):
    """Gives `window` its title bar and borders, or takes them away."""
    style = user32.GetWindowLongW(window, GWL_STYLE)
    user32.SetWindowLongW(window, GWL_STYLE, style | FRAME if on else style & ~FRAME)
    user32.SetWindowPos(window, None, 0, 0, 0, 0,  # so Windows redraws the frame
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)


def _start_guard(window):
    """Starts a hidden program that gives `window` its title bar back once this
    one ends, as a force-quit app can't."""
    command = [sys.executable, "-m", "macroapp.ui.dock", "--guard", str(os.getpid()), str(window)]
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    # out of a terminal's or debugger's job, which would end it with the app
    for extra in (subprocess.CREATE_BREAKAWAY_FROM_JOB, 0):
        try:
            subprocess.Popen(command, creationflags=flags | extra, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            continue


def _guard(pid, window):
    """The helper's work: once program `pid` ends, gives `window` its title bar back."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    process = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if process:
        kernel32.WaitForSingleObject(process, INFINITE)
    if user32.IsWindow(window) and not _fills_screen(window):
        _set_frame(window, True)


class _MonitorInfo(ctypes.Structure):  # Windows' MONITORINFO
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def _fills_screen(window):
    """Whether `window` covers its whole screen, as in full screen. Not if
    maximised, which can too when the taskbar hides."""
    if user32.IsZoomed(window):
        return False
    outer = wintypes.RECT()
    if not user32.GetWindowRect(window, ctypes.byref(outer)):
        return False  # it's gone
    info = _MonitorInfo(ctypes.sizeof(_MonitorInfo))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), ctypes.byref(info))
    screen = info.rcMonitor
    return outer.left <= screen.left and outer.top <= screen.top and \
        outer.right >= screen.right and outer.bottom >= screen.bottom


def _shown_below(window):
    """The first visible window below `window`: a program's hidden ones sit just above it."""
    below = user32.GetWindow(window, GW_HWNDNEXT)
    while below and not user32.IsWindowVisible(below):
        below = user32.GetWindow(below, GW_HWNDNEXT)
    return below


def _above(window, other):
    """Whether `window` is in front of `other`."""
    below = user32.GetWindow(window, GW_HWNDNEXT)
    while below:
        if below == other:
            return True
        below = user32.GetWindow(below, GW_HWNDNEXT)
    return False


if __name__ == "__main__" and sys.argv[1:2] == ["--guard"]:
    _guard(int(sys.argv[2]), int(sys.argv[3]))
