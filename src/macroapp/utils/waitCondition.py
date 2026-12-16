import threading

from utils.area import Area
from utils.areaTypes import AreaType
from utils.gameProfile import GameProfile

SEARCH_PADDING = 40  # px searched around a stored position, in case the button moved a bit


class Condition:
    def __init__(self):
        pass

    @classmethod
    def from_entry(cls, entry, game):
        return cls()

    def is_met(self):
        return True

    def __str__(self):
        """What's being waited for, for messages like "gave up waiting for ..."."""
        return type(self).__name__

_reader = None
_reader_lock = threading.Lock()  # guards creating the reader
_read_lock = threading.Lock()    # one read at a time: the player checks on two worker threads


def shared_reader():
    """The ScreenReader every FindText uses, made the first time it's asked for.

    Starting RapidOCR takes a few seconds, so it's done once (click_text asks
    for it when the macro loads), not on every check.
    """
    global _reader
    with _reader_lock:
        if _reader is None:
            from utils.screenReader import ScreenReader  # slow import: only when needed
            _reader = ScreenReader()
        return _reader


def _same_text(read, wanted):
    """Whole-text match, ignoring case and spacing"""
    return " ".join(read.split()).casefold() == " ".join(wanted.split()).casefold()


def _padded(area, window):
    """`area` with SEARCH_PADDING around it, cut to fit inside `window`."""
    left = max(area.x - SEARCH_PADDING, window.x)
    top = max(area.y - SEARCH_PADDING, window.y)
    right = min(area.x + area.w + SEARCH_PADDING, window.x + window.w)
    bottom = min(area.y + area.h + SEARCH_PADDING, window.y + window.h)
    if right <= left or bottom <= top:
        return None
    return Area(area.label, left, top, right - left, bottom - top, AreaType.READABLE)


class FindText(Condition):
    """Met once a button from memory/<game>.json is on screen. `found` is then
    the Area its text was read in, for the click that follows (see click_text
    in macroCommand.commands_from_dict).

    Each check takes a new screenshot (the last click may have changed the
    screen) and looks in one place:
      - if the button was found before at this window size: only there, plus
        a margin. Not there means not met; the player checks again until
        its time runs out.
      - if it never was: the whole window, storing where it was found so
        later checks only look there.

    Registered as "button_visible", and also made by click_text.
    """

    def __init__(self, game, screen, button):
        super().__init__()
        self.game = game
        self.screen = screen
        self.button = button
        self.found = None

    def __str__(self):
        return f"button {self.button!r} on screen {self.screen!r}"

    @classmethod
    def from_entry(cls, entry, game):
        """From an entry with a "screen" and a "button" in memory/<game>.json.

        Checks the button exists now, so a typo shows when the macro loads
        rather than mid-game, and starts the OCR, which takes a few seconds.
        """
        kind = entry.get("condition", entry.get("type"))
        if not game:
            raise ValueError(f"{kind!r} needs to know the game (load it with Macro.load_commands)")
        screen, button = entry.get("screen"), entry.get("button")
        if not isinstance(screen, str) or not screen or not isinstance(button, str) or not button:
            raise ValueError(f'{kind!r} needs a "screen" and a "button"')
        try:
            GameProfile.load(game).text_of(screen, button)
        except KeyError as error:
            raise ValueError(error.args[0]) from None
        shared_reader()
        return cls(game, screen, button)

    def is_met(self):
        self.found = None
        # Windows only, and sets DPI awareness when imported: only import it here
        from utils.robloxWindow import get_roblox_area
        window = get_roblox_area()
        if window is None:
            return False  # not open or minimised: keep trying until time runs out

        profile = GameProfile.load(self.game)
        text = profile.text_of(self.screen, self.button)
        stored = profile.get_button(self.screen, self.button, window)

        if stored is None:
            found = self._look(text, window, None)
        else:
            region = _padded(stored, window)
            found = self._look(text, region, stored) if region is not None else None
        if found is None:
            return False

        if stored is None or (stored.x, stored.y, stored.w, stored.h) != \
                (found.x, found.y, found.w, found.h):
            profile.update_button(self.screen, self.button, found, window)
            profile.save()
        self.found = found
        return True

    def _look(self, text, region, stored):
        """The box in `region` reading exactly `text`, or None.

        If more than one does, the one closest to where the button was last
        found; with nowhere stored yet, the first one read.
        """
        reader = shared_reader()
        with _read_lock:
            boxes = reader.read(region.x, region.y, region.w, region.h)
        matches = [box for box in boxes if _same_text(box.content, text)]
        if not matches:
            return None
        if stored is None:
            return matches[0]
        sx, sy = stored.center

        def distance(box):
            x, y = box.center
            return (x - sx) ** 2 + (y - sy) ** 2

        return min(matches, key=distance)


# Names a wait_until command in a macro file can use as its "condition".
# Register new Condition classes here; each builds itself with from_entry.
CONDITIONS = {
    "always": Condition,           # met straight away
    "button_visible": FindText,    # needs "screen" and "button"
}


def condition_from_entry(entry, game=None):
    """Creates the Condition a wait_until entry names in "condition".

    Raises ValueError if it's unknown or its settings are wrong.
    """
    name = entry["condition"]
    if name not in CONDITIONS:
        raise ValueError(f"unknown condition {name!r}, expected one of {list(CONDITIONS)}")
    return CONDITIONS[name].from_entry(entry, game)
