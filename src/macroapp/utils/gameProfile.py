"""What the macro knows about one game's buttons: memory/<game>.json.

A file looks like this:

    {
      "buttons":   {"play": "Play", "dungeons": "Dungeons"},
      "positions": {"1920x1080": {"play": {"x": 812, "y": 640, "w": 120, "h": 48}}}
    }

- buttons:   button name -> the text on it. Names are ours and must be unique;
             texts don't have to be (two buttons can both say "Play").
- positions: where each button was last found, per window size, relative to
             the window's top left corner. Filled in as buttons are found.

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
        self.buttons = dict(buttons or {})
        self.positions = {size: dict(found) for size, found in (positions or {}).items()}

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

    def add_button(self, name, text):
        """Add a button, or change the text of one."""
        if not name or not text:
            raise ValueError("a button needs a name and a text")
        self.buttons[name] = text

    def text_of(self, name):
        if name not in self.buttons:
            raise KeyError(f"no button called {name!r} in {self.game}")
        return self.buttons[name]

    def get_button(self, name, window):
        """Where `name` was last found in a window this size, in screen coordinates.

        `window` is the game's Area (from get_roblox_area). Returns None if the
        button has never been found at this window size.
        """
        text = self.text_of(name)
        found = self.positions.get(size_key(window), {}).get(name)
        if found is None:
            return None
        return Area(name, window.x + found["x"], window.y + found["y"],
                    found["w"], found["h"], AreaType.READABLE_BUTTON, text)

    def update_button(self, name, area, window):
        """Remember that `name` was found at `area` (screen coordinates) in `window`.

        Doesn't save: call save() when you want it on disk.
        """
        self.text_of(name)  # check it exists
        self.positions.setdefault(size_key(window), {})[name] = {
            "x": area.x - window.x, "y": area.y - window.y, "w": area.w, "h": area.h,
        }

    def _check(self):
        """Check a loaded file makes sense: texts are strings, positions are only
        for buttons that exist and have x, y, w and h."""
        for name, text in self.buttons.items():
            if not isinstance(text, str) or not text:
                raise ValueError(f"button {name!r} has no text")
        for size, found in self.positions.items():
            for name, box in found.items():
                if name not in self.buttons:
                    raise ValueError(f"position at {size} for unknown button {name!r}")
                if set(box) != {"x", "y", "w", "h"}:
                    raise ValueError(f"position of {name!r} at {size} needs x, y, w and h")
