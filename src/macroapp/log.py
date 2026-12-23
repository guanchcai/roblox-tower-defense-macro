"""What macros say, for the app to show under Roblox: the "log" block, and
log() or print() in a Python macro. Only the last KEEP lines are kept."""
import itertools
import threading
import time
from collections import deque

KEEP = 500

_lines = deque(maxlen=KEEP)
_ids = itertools.count(1)
_lock = threading.Lock()


def write(file, message):
    with _lock:
        _lines.append({"id": next(_ids), "time": time.strftime("%H:%M:%S"), "file": file, "message": str(message)})


def since(after):
    """The lines after the one with id `after` (0 for all)."""
    with _lock:
        return [line for line in _lines if line["id"] > after]


def shown(value):
    """A block macro's value as it reads in the log: 3 not 3.0, a position as "(x, y)"."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (tuple, list)):
        return f"({', '.join(map(shown, value))})"
    return str(value)
