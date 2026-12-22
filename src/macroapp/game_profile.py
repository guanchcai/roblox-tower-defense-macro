"""What the macro knows about one game's buttons: data/memory/<game>.json.

A file looks like this:

    {
      "buttons": {
        "lobby":   {"play": "Play", "dungeons": "Dungeons"},
        "in_game": {"play": "Play"}
      },
      "positions": {
        "1920x1080": {
          "lobby": {"play": {"x": 812, "y": 640, "w": 120, "h": 48}}
        }
      },
      "readables": {
        "1920x1080": {
          "in_game": {"coins": {"x": 1650, "y": 40, "w": 200, "h": 36}}
        }
      },
      "texts": {
        "1920x1080": {
          "in_game": {"Victory": {"x": 860, "y": 200, "w": 200, "h": 60}}
        }
      }
    }

- buttons:   screen -> button name -> the text on it. Names are ours and are
             unique within a screen; the same name can be on two screens
             (lobby and in_game can both have a "play").
- positions: where each button was last found, per window size and screen,
             relative to the window's top left corner. Filled in as buttons
             are found.
- readables: areas that show a changing value (coins, the wave number), per
             window size and screen, relative to the window. There's no fixed
             text to search for, so they're set by hand (set_readable).
- texts:     where each text a "text on screen" condition looks for was last
             found, per window size and screen ("" if the macro doesn't say).
             Filled in as they're found.

Positions are kept per window size because a game's layout doesn't scale
evenly (lists wrap, things get pushed around), so a position seen at one size
says little about another.
"""
import json
import os

from macroapp.paths import MEMORY_DIR
from macroapp.vision.area import Area, AreaType


def size_key(window):
    """The key positions are stored under for this window's size, e.g. "1920x1080"."""
    return f"{window.w}x{window.h}"


class GameProfile:
    def __init__(self, game, buttons=None, positions=None, readables=None, texts=None):
        self.game = game
        self.buttons = {screen: dict(names) for screen, names in (buttons or {}).items()}
        self.positions = _copy_sizes(positions)
        self.readables = _copy_sizes(readables)
        self.texts = _copy_sizes(texts)

    @staticmethod
    def path_for(game):
        return MEMORY_DIR / f"{game}.json"

    @classmethod
    def load(cls, game):
        """Load data/memory/<game>.json, or an empty profile if there isn't one yet.

        Raises ValueError naming the file if it isn't a valid profile.
        """
        path = cls.path_for(game)
        if not path.exists():
            return cls(game)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            profile = cls(game, data.get("buttons"), data.get("positions"),
                          data.get("readables"), data.get("texts"))
            profile._check()
        except (json.JSONDecodeError, AttributeError, TypeError, ValueError) as error:
            raise ValueError(f"{path.name}: {error}") from None
        return profile

    def save(self):
        """Write data/memory/<game>.json.

        Writes to a temporary file first and then swaps it in, so a crash
        halfway through can't leave a half-written file.
        """
        path = self.path_for(self.game)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"buttons": self.buttons, "positions": self.positions,
                "readables": self.readables, "texts": self.texts}
        temp = path.with_suffix(".json.tmp")
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, path)

    def add_button(self, screen, name, text):
        """Add a button to a screen, or change the text of one."""
        if not screen or not name or not text:
            raise ValueError("a button needs a screen, a name and a text")
        self.buttons.setdefault(screen, {})[name] = text

    def remove_button(self, screen, name):
        """Forget a button and everywhere it was found. Doesn't save."""
        self.text_of(screen, name)  # check it exists
        _remove(self.buttons, screen, name)
        for screens in self.positions.values():
            _remove(screens, screen, name)

    def text_of(self, screen, name):
        if name not in self.buttons.get(screen, {}):
            raise KeyError(f"no button called {name!r} on screen {screen!r} in {self.game}")
        return self.buttons[screen][name]

    def get_button(self, screen, name, window):
        """Where `name` on `screen` was last found in a window this size, in
        screen coordinates.

        `window` is the game's Area (from get_roblox_area). Returns None if the
        button has never been found at this window size.
        """
        text = self.text_of(screen, name)
        found = self.positions.get(size_key(window), {}).get(screen, {}).get(name)
        if found is None:
            return None
        return Area(name, window.x + found["x"], window.y + found["y"],
                    found["w"], found["h"], AreaType.READABLE_BUTTON, text)

    def update_button(self, screen, name, area, window):
        """Remember that `name` on `screen` was found at `area` (screen
        coordinates) in `window`.

        Doesn't save: call save() when you want it on disk.
        """
        self.text_of(screen, name)  # check it exists
        screens = self.positions.setdefault(size_key(window), {})
        screens.setdefault(screen, {})[name] = _relative(area, window)

    def get_text(self, screen, text, window):
        """Where `text` was last found in a window this size, in screen
        coordinates, or None if it never was."""
        box = self.texts.get(size_key(window), {}).get(screen, {}).get(text)
        if box is None:
            return None
        return Area(text, window.x + box["x"], window.y + box["y"], box["w"], box["h"],
                    AreaType.READABLE, text)

    def update_text(self, screen, text, area, window):
        """Remember that `text` was found at `area` in `window`. Doesn't save."""
        screens = self.texts.setdefault(size_key(window), {})
        screens.setdefault(screen, {})[text] = _relative(area, window)

    def has_readable(self, screen, name):
        """Whether `name` on `screen` has an area set at any window size."""
        return any(name in screens.get(screen, {}) for screens in self.readables.values())

    def get_readable(self, screen, name, window):
        """The area `name` on `screen` is read from in a window this size, in
        screen coordinates, or None if it hasn't been set for this size."""
        box = self.readables.get(size_key(window), {}).get(screen, {}).get(name)
        if box is None:
            return None
        return Area(name, window.x + box["x"], window.y + box["y"], box["w"], box["h"],
                    AreaType.READABLE)

    def set_readable(self, screen, name, area, window):
        """Read `name` on `screen` from `area` (screen coordinates) in windows
        the size of `window`. Doesn't save."""
        if not screen or not name:
            raise ValueError("a readable needs a screen and a name")
        screens = self.readables.setdefault(size_key(window), {})
        screens.setdefault(screen, {})[name] = _relative(area, window)

    def remove_readable(self, screen, name):
        """Forget a readable's area at every window size. Doesn't save."""
        if not self.has_readable(screen, name):
            raise KeyError(f"no readable called {name!r} on screen {screen!r} in {self.game}")
        for screens in self.readables.values():
            _remove(screens, screen, name)

    def _check(self):
        """Check a loaded file makes sense: texts are strings, positions are only
        for buttons that exist and have x, y, w and h."""
        for screen, names in self.buttons.items():
            for name, text in names.items():
                if not isinstance(text, str) or not text:
                    raise ValueError(f"button {name!r} on {screen!r} has no text")
        for size, screens in self.positions.items():
            for screen, found in screens.items():
                for name, box in found.items():
                    if name not in self.buttons.get(screen, {}):
                        raise ValueError(f"position at {size} for unknown button "
                                         f"{name!r} on {screen!r}")
                    if set(box) != {"x", "y", "w", "h"}:
                        raise ValueError(f"position of {name!r} on {screen!r} at {size} "
                                         f"needs x, y, w and h")
        for kind, sizes in (("readable", self.readables), ("text", self.texts)):
            for size, screens in sizes.items():
                for screen, areas in screens.items():
                    for name, box in areas.items():
                        if set(box) != {"x", "y", "w", "h"}:
                            raise ValueError(f"{kind} {name!r} on {screen!r} at {size} "
                                             f"needs x, y, w and h")


def _remove(screens, screen, name):
    """Removes screens[screen][name], and the screen too if that empties it."""
    names = screens.get(screen, {})
    names.pop(name, None)
    if not names:
        screens.pop(screen, None)


def _copy_sizes(sizes):
    """A copy of window size -> screen -> name -> box, so edits don't change the original."""
    return {size: {screen: dict(boxes) for screen, boxes in screens.items()}
            for size, screens in (sizes or {}).items()}


def _relative(area, window):
    """`area` (screen coordinates) as a box relative to the window's top left."""
    return {"x": area.x - window.x, "y": area.y - window.y, "w": area.w, "h": area.h}
