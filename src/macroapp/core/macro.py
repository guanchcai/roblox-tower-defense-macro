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
        Raises ValueError naming the command if one in the file is invalid.
        """
        folder = MACROS_DIR / gameName
        if map:
            folder = folder / map
        path = folder / f"{macroName}.json"
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)

        commands = []
        for i, entry in enumerate(entries):
            try:
                commands.extend(commands_from_dict(entry))
            except ValueError as error:
                raise ValueError(f"{path.name}, command {i} ({entry}): {error}") from None

        self.commands = commands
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
