from macroapp.game_profile import GameProfile, size_key
from macroapp.paths import MACROS_DIR
from macroapp.macro.player import MacroPlayer
from macroapp.macro.compiler import compile_file, made_at, readables_used


class Macro:
    """Main macro class, loads up the info and plays macro"""
    def __init__(self):
        self.commands = []
        self.currentMacroName = ""
        self.game = None
        self.size = None  # the window size it's made at ("1963x1053"), or None for any
        self.readables = []  # the reading areas it reads, as (screen, area)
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
        self.readables = readables_used(MACROS_DIR / gameName, name)
        self.currentMacroName = macroName
        self.game = gameName

    def fit_roblox(self):
        """Makes Roblox the size the macro is made at, if it's made at one
        (see compiler.made_at), so its positions line up, then checks the
        reading areas it reads are drawn at that size. Call it before
        play_macro. Returns why it can't play, or None."""
        from macroapp.vision.roblox_window import get_roblox_area, resize_roblox  # Windows only
        window = get_roblox_area()
        if window is None:
            return "couldn't see Roblox: is it open and not minimised?"
        if self.size is not None and self.size != size_key(window):
            width, height = (int(n) for n in self.size.split("x"))
            window = resize_roblox(width, height)
            if window is None or size_key(window) != self.size:
                return (f"Roblox wouldn't go to {self.size}, the size the macro was made at. If it's "
                        f"full screen, press F11 in Roblox to leave full screen, then try again.")
        return self._undrawn(window)

    def _undrawn(self, window):
        """Why the macro can't play with Roblox `window`'s size: reading areas
        it reads that aren't drawn at that size. None if they all are."""
        if not self.readables:
            return None
        profile = GameProfile.load(self.game)
        size = size_key(window)
        missing = []
        for screen, area in self.readables:
            if profile.get_readable(screen, area, window) is None:
                sizes = [drawn for drawn, screens in profile.readables.items() if area in screens.get(screen, {})]
                missing.append(f"{area} on {screen} (drawn at {', '.join(sizes) or 'no size'})")
        if not missing:
            return None
        return (f"Roblox is {size}, and the macro reads areas that aren't drawn at that size: "
                f"{'; '.join(missing)}. Draw them at {size} in the editor, or make Roblox a size "
                f"they're drawn at.")

    def play_macro(self):
        """Plays the macro from the loaded commands, does nothing if nothing is loaded.

        Returns the playing Task, or None if nothing is loaded.
        """
        if not self.commands:
            return None

        if not self.player.is_running():
            self.player.start()
        return self.player.play(self.commands)
