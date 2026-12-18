import ctypes
import time
from ctypes import wintypes   # Windows struct types: RECT, POINT
import numpy as np
import pygetwindow            # finding windows by title (already installed with pyautogui)
from macroapp.vision.area import Area, AreaType
ROBLOX_NAME = "Roblox"

ctypes.windll.user32.SetProcessDPIAware()

def _roblox_hwnd():
    """The Roblox window's handle, or None if it isn't open or is minimised
    (a minimised window has no usable size, and isn't drawn)."""
    for window in pygetwindow.getWindowsWithTitle(ROBLOX_NAME):
        if window.title == ROBLOX_NAME and not window.isMinimized:
            return window._hWnd
    return None


def _client_area(hwnd):
    """The inside of a window (no title bar or borders), in screen coordinates."""
    rect = wintypes.RECT()
    ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect))
    corner = wintypes.POINT(0, 0)
    ctypes.windll.user32.ClientToScreen(hwnd, ctypes.byref(corner))
    return Area(ROBLOX_NAME, corner.x, corner.y, rect.right, rect.bottom, AreaType.READABLE)


def get_roblox_area():
    """ Returns the area of a roblox window, or none if nothing is found """
    hwnd = _roblox_hwnd()
    return None if hwnd is None else _client_area(hwnd)


PW_CLIENTONLY = 1           # PrintWindow: just the inside, no title bar
PW_RENDERFULLCONTENT = 2    # PrintWindow: works for games drawn with DirectX


class _BitmapHeader(ctypes.Structure):  # Windows' BITMAPINFOHEADER
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def capture_roblox():
    """A picture of the inside of the Roblox window, asked from the window
    itself rather than read off the screen, so it works while other windows
    cover Roblox (not while it's minimised: Windows doesn't draw it then).

    Returns (area, image): the window's area in screen coordinates and a BGR
    numpy array the same size. None if Roblox isn't open or Windows refused.
    Takes about 50-100 ms for a full-screen window.
    """
    hwnd = _roblox_hwnd()
    if hwnd is None:
        return None
    area = _client_area(hwnd)
    if area.w <= 0 or area.h <= 0:
        return None

    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    window_dc = user32.GetDC(hwnd)
    memory_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, area.w, area.h)
    try:
        gdi32.SelectObject(memory_dc, bitmap)
        if not user32.PrintWindow(hwnd, memory_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
            return None
        # 32 bits a pixel; a negative height means the top row comes first
        header = _BitmapHeader(ctypes.sizeof(_BitmapHeader), area.w, -area.h, 1, 32,
                               0, 0, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(area.w * area.h * 4)
        if not gdi32.GetDIBits(memory_dc, bitmap, 0, area.h, pixels, ctypes.byref(header), 0):
            return None
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(hwnd, window_dc)
    image = np.frombuffer(pixels, np.uint8).reshape(area.h, area.w, 4)[:, :, :3]
    return area, image.copy()  # drop the unused 4th byte; copy so it's writable


SW_RESTORE = 9          # ShowWindow: un-minimise
VK_MENU = 0x12          # the Alt key
KEYEVENTF_KEYUP = 0x2
FOCUS_WAIT = 0.5        # seconds to wait for a window to come to the front


def focus_window(hwnd, wait=FOCUS_WAIT):
    """Bring a window to the front. Returns True once it's there, False if it
    still isn't after `wait` seconds (Windows refused).
    """
    user32 = ctypes.windll.user32
    # Windows only lets the app you last used bring a window to the front,
    # and a hotkey heard in the background doesn't count. Tapping Alt first
    # is the usual way round it: it counts as using the keyboard.
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    user32.SetForegroundWindow(hwnd)
    # The switch happens a moment after asking, not straight away
    deadline = time.monotonic() + wait
    while user32.GetForegroundWindow() != hwnd:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)
    return True


SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x2, 0x4, 0x10  # SetWindowPos: only change the size
RESIZE_WAIT = 1.0   # seconds to wait for Roblox to take its new size
SETTLE = 0.5        # ...and then to redraw its screen at that size


def resize_roblox(width, height, wait=RESIZE_WAIT, settle=SETTLE):
    """Makes the inside of the Roblox window `width` x `height`, keeping its
    top left corner where it is. A maximised window is un-maximised first,
    as Windows won't resize it otherwise.

    Returns the inside (an Area) afterwards, which may not be the size asked
    for: Roblox in full screen (F11) keeps its size. None if Roblox isn't
    open or is minimised.
    """
    user32 = ctypes.windll.user32
    hwnd = _roblox_hwnd()
    if hwnd is None:
        return None
    if user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    outer = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(outer))
    inside = _client_area(hwnd)
    # The title bar and borders stay the same size, so add them to the inside's
    extra_w = (outer.right - outer.left) - inside.w
    extra_h = (outer.bottom - outer.top) - inside.h
    user32.SetWindowPos(hwnd, None, 0, 0, width + extra_w, height + extra_h,
                        SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE)

    deadline = time.monotonic() + wait
    inside = _client_area(hwnd)
    while (inside.w, inside.h) != (width, height):
        if time.monotonic() >= deadline:
            return inside
        time.sleep(0.02)
        inside = _client_area(hwnd)
    time.sleep(settle)
    return inside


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
        return focus_window(hwnd)

    return False
