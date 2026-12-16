import json
from pathlib import Path

from core.macroPlayer import MacroPlayer
from utils.macroCommand import commands_from_dict

MACROS_DIR = Path(__file__).resolve().parent.parent / "macros"


class Macro:
    """Main macro class, loads up the info and plays macro"""
    def __init__(self):
        self.commands = []
        self.currentMacroName = ""
        self.player = MacroPlayer()

    def _get_game_info(self, gameName):
        """Gets the positions of buttons of different games and different screens
        stored inside memory. If the game updates? then reset
        Most games have these in common:
        fields: Stores the specific fields this game have
        lobby: {Play, Areas, X, Accept, Decline, Summon, Inventory/Towers}
        game_selection: {[GameModes], Start, Play, Cancel}
        game_end: {Next, Replay, Return/Back, Victory, Defeat}
        in_game: {Upgrade<key>, Sell<key>, Ability<key>, [Hotbar towers], Coins}
        """
        pass

    def load_commands(self, gameName, map, macroName):
        """Loads macros/<gameName>/<map>/<macroName>.json into self.commands.

        `map` can be None for macros stored straight in the game's folder.
        {"type": "run", "macro": "<name>"} entries pull in another macro's
        commands; <name> is relative to the game's folder, not the map's.
        Raises ValueError naming the command if one in the file is invalid.
        """
        name = f"{map}/{macroName}" if map else macroName
        self.commands = self._expand(MACROS_DIR / gameName, name, [])
        self.currentMacroName = macroName

    def play_macro(self):
        """Plays the macro from the loaded commands, does nothing if nothing is loaded.

        Returns the playing Task, or None if nothing is loaded.
        """
        if not self.commands:
            return None

        if not self.player.is_running():
            self.player.start()
        return self.player.play(self.commands)

    def _expand(self, game_folder, name, chain):
        """Loads game_folder/<name>.json and returns its commands, with every
        {"type": "run", "macro": "<other>"} replaced by <other>'s commands.

        `name` is relative to the game folder ("lobby" or "dungeon1/place_towers").
        `chain` is the names being expanded above this one, to catch loops.
        Raises ValueError naming the chain of files and the command at fault.
        """
        if name in chain:
            raise ValueError(f"loop: {' > '.join(chain + [name])}")

        path = game_folder / f"{name}.json"
        try:
            with open(path, encoding="utf-8") as f:
                entries = json.load(f)
        except FileNotFoundError:
            raise ValueError(f"no macro called {name!r}") from None
        except json.JSONDecodeError as error:
            raise ValueError(f"{name} isn't valid JSON: {error}") from None
        if not isinstance(entries, list):
            raise ValueError(f"{name} should be a list of commands")

        commands = []
        for i, entry in enumerate(entries):
            is_run = isinstance(entry, dict) and entry.get("type") == "run"
            try:
                if is_run:
                    other = entry.get("macro")
                    if not isinstance(other, str) or not other:
                        raise ValueError('"run" needs a "macro" naming the macro to run')
                    commands.extend(self._expand(game_folder, other, chain + [name]))
                else:
                    commands.extend(commands_from_dict(entry, game_folder.name))
            except ValueError as error:
                # a run's own file and command are already in the message
                shown = "" if is_run else f" ({entry})"
                raise ValueError(f"{name}, command {i}{shown}: {error}") from None
        return commands