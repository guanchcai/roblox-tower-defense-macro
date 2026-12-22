from macroapp.game_profile import size_key
from macroapp.paths import MACROS_DIR
from macroapp.macro.player import MacroPlayer
from macroapp.macro.compiler import compile_file, made_at


class Macro:
    """Main macro class, loads up the info and plays macro"""
    def __init__(self):
        self.commands = []
        self.currentMacroName = ""
        self.game = None
        self.size = None  # the window size it's made at ("1963x1053"), or None for any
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
        the file is invalid, or if it and a macro it runs are made at
        different window sizes (see compiler.made_at).
        """
        name = f"{map}/{macroName}" if map else macroName
        self.commands = compile_file(MACROS_DIR / gameName, name)
        self.size = made_at(MACROS_DIR / gameName, name)
        self.currentMacroName = macroName
        self.game = gameName

    def fit_roblox(self):
        """Makes Roblox the size the macro is made at, if it's made at one
        (see compiler.made_at), so its positions line up. Call it before
        play_macro. Returns why it couldn't, or None."""
        from macroapp.vision.roblox_window import get_roblox_area, resize_roblox  # Windows only
        window = get_roblox_area()
        if window is None:
            return "couldn't see Roblox: is it open and not minimised?"
        size = self.size
        if size is None or size == size_key(window):
            return None
        width, height = (int(n) for n in size.split("x"))
        window = resize_roblox(width, height)
        if window is None or size_key(window) != size:
            return (f"Roblox wouldn't go to {size}, the size the macro was made at. If it's "
                    f"full screen, press F11 in Roblox to leave full screen, then try again.")
        return None

    def play_macro(self):
        """Plays the macro from the loaded commands, does nothing if nothing is loaded.

        Returns the playing Task, or None if nothing is loaded.
        """
        if not self.commands:
            return None

        if not self.player.is_running():
            self.player.start()
        return self.player.play(self.commands)
