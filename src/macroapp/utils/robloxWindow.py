import ctypes
from ctypes import wintypes   # Windows struct types: RECT, POINT
import pygetwindow            # finding windows by title (already installed with pyautogui)
from utils.area import Area
from utils.areaTypes import AreaType
ROBLOX_NAME = "Roblox"

ctypes.windll.user32.SetProcessDPIAware()

def get_roblox_area():
    """ Returns the area of a roblox window, or none if nothing is found """
    windows = pygetwindow.getWindowsWithTitle(ROBLOX_NAME)

    for window in windows:
        if window.title != ROBLOX_NAME:
            continue
        if window.isMinimized:
            # a minimised window has no usable size
            continue

        hwnd = window._hWnd
        rect = wintypes.RECT()
        ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect))

        corner = wintypes.POINT(0, 0)
        ctypes.windll.user32.ClientToScreen(hwnd, ctypes.byref(corner))
        return Area(ROBLOX_NAME, corner.x, corner.y, rect.right, rect.bottom, AreaType.READABLE)

    # Not found
    return None

SW_RESTORE = 9          # ShowWindow: un-minimise
VK_MENU = 0x12          # the Alt key
KEYEVENTF_KEYUP = 0x2


def focus_roblox():
    """Bring the Roblox window to the front, un-minimising it if needed.

    Returns True if Roblox is now the window in front, False if it isn't open
    or Windows refused.
    """
    user32 = ctypes.windll.user32
    for window in pygetwindow.getWindowsWithTitle(ROBLOX_NAME):
        if window.title != ROBLOX_NAME:
            continue

        hwnd = window._hWnd
        if user32.IsIconic(hwnd):  # minimised
            user32.ShowWindow(hwnd, SW_RESTORE)
        # Windows only lets the app you last used bring a window to the front,
        # and a hotkey heard in the background doesn't count. Tapping Alt first
        # is the usual way round it: it counts as using the keyboard.
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(hwnd)
        return user32.GetForegroundWindow() == hwnd

    return False
