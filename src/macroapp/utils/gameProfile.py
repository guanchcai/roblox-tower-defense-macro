"""What the macro knows about one game's buttons: memory/<game>.json.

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
      }
    }

- buttons:   screen -> button name -> the text on it. Names are ours and are
             unique within a screen; the same name can be on two screens
             (lobby and in_game can both have a "play").
- positions: where each button was last found, per window size and screen,
             relative to the window's top left corner. Filled in as buttons
             are found.

Positions are kept per window size because a game's layout doesn't scale
evenly (lists wrap, things get pushed around), so a position seen at one size
says little about another.
"""
import json
import os
from pathlib import Path

from utils.area import Area
from utils.areaTypes import AreaType

MEMORY_DIR = Path(__file__).resolve().parent.parent / "memory"


def size_key(window):
    """The key positions are stored under for this window's size, e.g. "1920x1080"."""
    return f"{window.w}x{window.h}"


class GameProfile:
    def __init__(self, game, buttons=None, positions=None):
        self.game = game
        self.buttons = {screen: dict(names) for screen, names in (buttons or {}).items()}
        self.positions = {size: {screen: dict(found) for screen, found in screens.items()}
                          for size, screens in (positions or {}).items()}

    @staticmethod
    def path_for(game):
        return MEMORY_DIR / f"{game}.json"

    @classmethod
    def load(cls, game):
        """Load memory/<game>.json, or an empty profile if there isn't one yet.

        Raises ValueError naming the file if it isn't a valid profile.
        """
        path = cls.path_for(game)
        if not path.exists():
            return cls(game)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            profile = cls(game, data.get("buttons"), data.get("positions"))
            profile._check()
        except (json.JSONDecodeError, AttributeError, TypeError, ValueError) as error:
            raise ValueError(f"{path.name}: {error}") from None
        return profile

    def save(self):
        """Write memory/<game>.json.

        Writes to a temporary file first and then swaps it in, so a crash
        halfway through can't leave a half-written file.
        """
        path = self.path_for(self.game)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"buttons": self.buttons, "positions": self.positions}
        temp = path.with_suffix(".json.tmp")
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(temp, path)

    def add_button(self, screen, name, text):
        """Add a button to a screen, or change the text of one."""
        if not screen or not name or not text:
            raise ValueError("a button needs a screen, a name and a text")
        self.buttons.setdefault(screen, {})[name] = text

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
        screens.setdefault(screen, {})[name] = {
            "x": area.x - window.x, "y": area.y - window.y, "w": area.w, "h": area.h,
        }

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
