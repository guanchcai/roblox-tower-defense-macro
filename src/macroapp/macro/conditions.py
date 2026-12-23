import operator
import re
import threading
import time
from contextlib import contextmanager

from macroapp.vision.area import Area, AreaType
from macroapp.game_profile import GameProfile, size_key
from macroapp.vision.text_match import find_phrase, squash

SEARCH_PADDING = 40  # px searched around a stored position, in case the button moved a bit


class Condition:
    def __init__(self):
        pass

    @classmethod
    def from_entry(cls, entry, game):
        return cls()

    def is_met(self, variables=None):
        """Whether it's met now. `variables` is a copy of the macro's variables,
        for the conditions that use them (see value_conditions.py)."""
        return True

    def __str__(self):
        """What's being waited for, for messages like "gave up waiting for ..."."""
        return type(self).__name__

_reader = None
_reader_lock = threading.Lock()  # guards creating the reader


class CutOff(Exception):
    """Raised in an event check that gave way to the macro's read."""


class _ReadTurns:
    """One screen read at a time; the macro's go before event checks'."""

    def __init__(self):
        self._changed = threading.Condition()
        self._reading = False
        self._macro_waiting = 0
        self._thread = threading.local()  # .background, .cuttable

    def __call__(self):
        return self._turn()

    @contextmanager
    def _turn(self):
        background = getattr(self._thread, "background", False)
        with self._changed:
            if not background:
                self._macro_waiting += 1
            try:
                while self._reading or (background and self._macro_waiting):
                    self._changed.wait()
            finally:
                if not background:
                    self._macro_waiting -= 1
            self._reading = True
        try:
            yield
        finally:
            with self._changed:
                self._reading = False
                self._changed.notify_all()

    def give_way(self):
        """Raises CutOff in a cuttable event check while the macro waits."""
        thread = self._thread
        if getattr(thread, "background", False) and thread.cuttable and self._macro_waiting:
            raise CutOff()


_turns = _ReadTurns()


@contextmanager
def background(cuttable=True):
    """Marks this thread's reads as an event check's. An uncuttable one
    finishes even if the macro waits, so a busy macro can't starve events."""
    thread = _turns._thread
    thread.background, thread.cuttable = True, cuttable
    try:
        yield
    finally:
        thread.background = False


def shared_reader():
    """The ScreenReader every FindText uses, made the first time it's asked for.

    Starting RapidOCR takes a few seconds, so it's done once (click_text asks
    for it when the macro loads), not on every check.
    """
    global _reader
    with _reader_lock:
        if _reader is None:
            from macroapp.vision.screen_reader import ScreenReader  # slow import: only when needed
            _reader = ScreenReader()
        return _reader


def _padded(area, window):
    """`area` with SEARCH_PADDING around it, cut to fit inside `window`."""
    left = max(area.x - SEARCH_PADDING, window.x)
    top = max(area.y - SEARCH_PADDING, window.y)
    right = min(area.x + area.w + SEARCH_PADDING, window.x + window.w)
    bottom = min(area.y + area.h + SEARCH_PADDING, window.y + window.h)
    if right <= left or bottom <= top:
        return None
    return Area(area.label, left, top, right - left, bottom - top, AreaType.READABLE)


def _position(area, window):
    """The middle of `area`, from the window's top left, as macros have positions."""
    x, y = area.center
    return x - window.x, y - window.y


class FindText(Condition):
    """Met once a button from data/memory/<game>.json is on screen. `found` is then
    the Area its text was read in, for the click that follows (see click_text
    in command.commands_from_dict), and `position` its middle in the window.

    Each check looks in one place:
      - if the button was found before at this window size: only there, plus
        a margin, in a new screenshot (the last click may have changed the
        screen). Not there means not met; the player checks again until its
        time runs out.
      - if it never was: the whole window (which may be up to WINDOW_TEXT_AGE
        seconds old, see read_window_biggest_first), storing where it was found.

    Registered as "button_visible", and also made by click_text.
    """

    def __init__(self, game, screen, button):
        super().__init__()
        self.game = game
        self.screen = screen
        self.button = button
        self.found = None
        self.position = None
        # How it went, to see what saving positions saves (the test UI shows these)
        self.reads = 0               # screen reads so far
        self.searched = None         # "saved spot" or "whole window", in the last check
        self.last_read = []          # every text the last read saw
        self.seconds_to_find = None  # from its first check to finding it
        self._first_check = None

    def __str__(self):
        return f"button {self.button!r} on screen {self.screen!r}"

    @classmethod
    def from_entry(cls, entry, game):
        """From an entry with a "screen" and a "button" in data/memory/<game>.json.

        Checks the button exists now, so a typo shows when the macro loads
        rather than mid-game, and starts the OCR, which takes a few seconds.
        """
        kind = entry.get("condition") or entry.get("reporter") or entry.get("type")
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

    def is_met(self, variables=None):
        self.found = None
        if self._first_check is None:
            self._first_check = time.monotonic()
        # Windows only, and sets DPI awareness when imported: only import it here
        from macroapp.vision.roblox_window import get_roblox_area
        window = get_roblox_area()
        if window is None:
            return False  # not open or minimised: keep trying until time runs out

        profile = GameProfile.load(self.game)
        text = profile.text_of(self.screen, self.button)
        stored = profile.get_button(self.screen, self.button, window)

        if stored is None:
            self.searched = "whole window"
            found = self._look(text, window, None)
        else:
            self.searched = "saved spot"
            region = _padded(stored, window)
            found = self._look(text, region, stored) if region is not None else None
        if found is None:
            return False

        if stored is None or (stored.x, stored.y, stored.w, stored.h) != \
                (found.x, found.y, found.w, found.h):
            profile.update_button(self.screen, self.button, found, window)
            profile.save()
        self.found = found
        self.position = _position(found, window)
        self.seconds_to_find = time.monotonic() - self._first_check
        self._first_check = None  # so playing it again times from scratch
        return True

    def _look(self, text, region, stored):
        """Where `region` reads `text` (see textMatch.find_phrase), or None.

        With nowhere stored yet (a whole-window search) it stops reading at
        the first match: boxes come biggest text first, and a button's text is
        usually among the biggest, so most of the window is never read. With a
        stored place the region is small, so it reads it all and picks the
        match closest to where the button was last found. There the match is
        loose (see text_match), as the place already says it's the button and
        OCR misreads small pictures more ("Play" as "lay").
        """
        boxes = []
        with _turns():
            reading = _reading(region, whole_window=stored is None)
            try:
                for box in reading:
                    _turns.give_way()
                    boxes.append(box)
                    if stored is None and find_phrase(boxes, text):
                        break
            finally:
                reading.close()
        self.reads += 1
        self.last_read = [box.content for box in boxes]
        if stored is None:
            matches = find_phrase(boxes, text)
            return matches[0] if matches else None
        matches = find_phrase(boxes, text, loose=True)
        if not matches:
            return None
        sx, sy = stored.center

        def distance(box):
            x, y = box.center
            return (x - sx) ** 2 + (y - sy) ** 2

        # the closest of the best matches: an exact one beats a nearer misread
        best = [m for m in matches if squash(m.content) == squash(text)] or matches
        return min(best, key=distance)


def find_anywhere(text):
    """The position of `text` in the Roblox window (see text_match.find_phrase):
    its middle, from the window's top left. None if it isn't there.

    Reads the whole window like FindText's first search, but saves nothing:
    the text can be anything, so there's no button to save it for.
    """
    from macroapp.vision.roblox_window import get_roblox_area  # see FindText.is_met
    window = get_roblox_area()
    found = None if window is None else _find_in(window, text, whole_window=True)
    return None if found is None else _position(found, window)


def _reading(region, whole_window=False):
    """The text boxes in `region`, biggest first."""
    reader = shared_reader()
    read = reader.read_window_biggest_first if whole_window else reader.read_biggest_first
    return read(region.x, region.y, region.w, region.h)


def _find_in(region, text, loose=False, whole_window=False):
    """The Area `region` reads `text` in, or None. Stops at the first match."""
    boxes = []
    with _turns():
        reading = _reading(region, whole_window)
        try:
            for box in reading:
                _turns.give_way()
                boxes.append(box)
                matches = find_phrase(boxes, text, loose=loose)
                if matches:
                    return matches[0]
        finally:
            reading.close()
    return None


LOOK_EVERYWHERE_EVERY = 30.0  # seconds


class RememberedText:
    """Looks for a text whose place isn't known: in the whole window until it's
    found once, then only where that was (saved in data/memory/<game>.json),
    which is much quicker. In case it shows somewhere else now, it still looks
    everywhere after every LOOK_EVERYWHERE_EVERY seconds of not finding it."""

    def __init__(self, game, screen, text):
        self.game = game
        self.screen = screen
        self.text = text
        self._missing_since = None  # when it was first not there, or last looked for everywhere

    def is_there(self):
        from macroapp.vision.roblox_window import get_roblox_area  # see FindText.is_met
        window = get_roblox_area()
        if window is None:
            return False
        spot = GameProfile.load(self.game).get_text(self.screen, self.text, window)
        if spot is not None:
            region = _padded(spot, window)
            if region is not None and _find_in(region, self.text, loose=True):
                self._missing_since = None
                return True
            if self._missing_since is None:
                self._missing_since = time.monotonic()
            if time.monotonic() - self._missing_since < LOOK_EVERYWHERE_EVERY:
                return False

        found = _find_in(window, self.text, whole_window=True)
        self._missing_since = time.monotonic() if found is None else None
        if found is None:
            return False
        profile = GameProfile.load(self.game)  # again: the search took a while
        profile.update_text(self.screen, self.text, found, window)
        profile.save()
        return True


def readable_from_entry(entry, game):
    """The "screen" and "area" of an entry naming one of the game's readables.
    Checks the area exists now, so a typo shows when the macro loads."""
    kind = entry.get("condition") or entry.get("reporter")
    if not game:
        raise ValueError(f"{kind!r} needs to know the game (load it with Macro.load_commands)")
    screen, area = entry.get("screen"), entry.get("area")
    if not isinstance(screen, str) or not screen or not isinstance(area, str) or not area:
        raise ValueError(f'{kind!r} needs a "screen" and an "area"')
    if not GameProfile.load(game).has_readable(screen, area):
        raise ValueError(f"no readable called {area!r} on screen {screen!r} in {game}")
    shared_reader()
    return screen, area


def read_readable(game, screen, area):
    """The text boxes in one of the game's readables, left to right, read now.
    None if Roblox isn't open or is minimised."""
    from macroapp.vision.roblox_window import get_roblox_area  # see FindText.is_met
    window = get_roblox_area()
    if window is None:
        return None
    region = GameProfile.load(game).get_readable(screen, area, window)
    if region is None:
        raise ValueError(f"{area!r} on screen {screen!r} has no area set "
                         f"for a {size_key(window)} window")
    with _turns():
        boxes = shared_reader().read_area(region)
    boxes.sort(key=lambda box: box.x)
    return boxes


class ReadArea(Condition):
    """Reads one of the game's readables (an area set by hand in
    data/memory/<game>.json, see GameProfile.set_readable) and compares what it
    says with `value`. ReadNumber and ReadText say how.

    Each check takes a new screenshot of just that area. The area should hold
    one line: its text is read left to right. A window size the area hasn't
    been set for is an error, since the check could never be met.
    """
    OPS = ()  # the "op"s it accepts

    def __init__(self, game, screen, area, op, value):
        super().__init__()
        self.game = game
        self.screen = screen
        self.area = area
        self.op = op
        self.value = value
        self.last_read = None  # the text the last check read, to see what it saw

    def __str__(self):
        return f"{self.area} on screen {self.screen!r} {self.op} {self.value!r}"

    @classmethod
    def from_entry(cls, entry, game):
        """From an entry with a "screen", an "area", an "op" and a "value".
        Checks the area exists now, so a typo shows when the macro loads."""
        kind = entry.get("condition")
        screen, area = readable_from_entry(entry, game)
        op = entry.get("op")
        if op not in cls.OPS:
            raise ValueError(f'{kind!r} needs "op": one of {list(cls.OPS)}, not {op!r}')
        value = cls.check_value(entry.get("value"), kind)
        return cls(game, screen, area, op, value)

    @staticmethod
    def check_value(value, kind):
        """`value` if it's the right kind for this condition, else ValueError."""
        raise NotImplementedError

    def compare(self, boxes):
        """Whether the boxes read (left to right; their text is in last_read) meet it."""
        raise NotImplementedError

    def is_met(self, variables=None):
        boxes = read_readable(self.game, self.screen, self.area)
        if boxes is None:
            return False  # not open or minimised
        self.last_read = " ".join(box.content for box in boxes)
        return self.compare(boxes)


_NUMBER = re.compile(r"\d[\d,]*")  # 1250 or 1,250


def first_number(text):
    """The first number in `text` ("1,250" is 1250, "Wave 12/30" is 12), or None."""
    found = _NUMBER.search(text)
    return None if found is None else int(found.group().replace(",", ""))


class ReadNumber(ReadArea):
    """Registered as "number": the first number in the area ("1,250" is 1250,
    "Wave 12/30" is 12) compared with "op" and "value". Nothing readable as a
    number means not met: it may not be showing yet."""
    OPS = {"==": operator.eq, "!=": operator.ne, "<": operator.lt,
           "<=": operator.le, ">": operator.gt, ">=": operator.ge}

    @staticmethod
    def check_value(value, kind):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f'{kind!r} needs "value": a number, not {value!r}')
        return value

    def compare(self, boxes):
        number = first_number(self.last_read)
        if number is None:
            return False
        return self.OPS[self.op](number, self.value)


class ReadText(ReadArea):
    """Registered as "text". Ignoring case, spacing and punctuation:
      - "contains": the area has `value`'s words, whole and in order (as
        click_text matches buttons, so "Play" isn't in "Replay")
      - "equals":   the area says exactly `value`
    """
    OPS = ("contains", "equals")

    @staticmethod
    def check_value(value, kind):
        if not isinstance(value, str) or not squash(value):
            raise ValueError(f'{kind!r} needs "value": some text, not {value!r}')
        return value

    def compare(self, boxes):
        if self.op == "contains":
            return bool(find_phrase(boxes, self.value))
        return squash(self.last_read) == squash(self.value)
