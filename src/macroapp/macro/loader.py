from macroapp.paths import MACROS_DIR
from macroapp.macro.player import MacroPlayer
from macroapp.macro.compiler import compile_file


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
        """Loads data/macros/<gameName>/<map>/<macroName>.json into self.commands.

        `map` can be None for macros stored straight in the game's folder.
        The file's blocks (run, if, repeat_until) are compiled into one flat
        list (see compiler.py); a run's <name> is relative to the game's
        folder, not the map's. Raises ValueError naming the command if one in
        the file is invalid.
        """
        name = f"{map}/{macroName}" if map else macroName
        self.commands = compile_file(MACROS_DIR / gameName, name)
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
