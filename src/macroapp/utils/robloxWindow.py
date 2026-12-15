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