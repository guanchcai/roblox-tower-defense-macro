"""Keeps the Roblox window in the app's window: its inside over the app's view
of it, at the size the page asks for, without a title bar, and in front of
the app whenever the app is in front.

Roblox stays its own window (making it part of the app's window would tie the
two programs together, so one freezing would freeze the other): the Dock just
moves it there 50 times a second, following the app when it moves.
"""
import ctypes
import threading
from ctypes import wintypes

from macroapp.vision.roblox_window import _client_area, _roblox_hwnd

TICK = 0.02            # seconds between checks
GWL_STYLE = -16
FRAME = 0x00C00000 | 0x00040000   # WS_CAPTION | WS_THICKFRAME: the title bar and borders
SW_RESTORE = 9
GW_HWNDNEXT = 2        # GetWindow: the window below
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20

user32 = ctypes.WinDLL("user32")  # its own copy, so setting restype here changes nothing elsewhere
user32.GetWindow.restype = user32.FindWindowW.restype = wintypes.HWND


class Dock:
    def __init__(self, title, find_roblox=_roblox_hwnd):
        """`title`: the app window's title. `find_roblox`: gives Roblox's window, or None."""
        self.title, self.find_roblox = title, find_roblox
        self.view = None      # (x, y, width, height): where Roblox's inside goes, in pixels from
                              # the top left of the app's inside. None: let Roblox go
        self.behind = False   # True: keep Roblox behind the app, to see what's under it
        self._roblox = None   # the window being kept, and its style before
        self._style = None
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
        if roblox != self._roblox:
            self._let_go()
        if not roblox or user32.IsIconic(app):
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
        if behind and _above(roblox, app):
            user32.SetWindowPos(roblox, app, 0, 0, 0, 0, order)   # puts Roblox just below the app
        elif not behind and user32.GetForegroundWindow() == app and not _above(roblox, app):
            user32.SetWindowPos(app, roblox, 0, 0, 0, 0, order)   # puts the app just below Roblox

    def _take(self, roblox):
        if user32.IsZoomed(roblox):  # a maximised window won't move
            user32.ShowWindow(roblox, SW_RESTORE)
        self._roblox, self._style = roblox, user32.GetWindowLongW(roblox, GWL_STYLE)
        self._set_style(self._style & ~FRAME)

    def _let_go(self):
        if self._roblox is not None and user32.IsWindow(self._roblox):
            self._set_style(self._style)
        self._roblox = self._style = None

    def _set_style(self, style):
        user32.SetWindowLongW(self._roblox, GWL_STYLE, style)
        user32.SetWindowPos(self._roblox, None, 0, 0, 0, 0,  # so Windows redraws the frame
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)


def _above(window, other):
    """Whether `window` is in front of `other`."""
    below = user32.GetWindow(window, GW_HWNDNEXT)
    while below:
        if below == other:
            return True
        below = user32.GetWindow(below, GW_HWNDNEXT)
    return False
