"""Run with:  python -m macroapp"""
import time

from macroapp.macro.loader import Macro
from macroapp.macro.player import TaskState


def main():
    macro = Macro()
    macro.load_commands("test", None, "test_macro_1")
    print(f"Loaded {len(macro.commands)} commands from {macro.currentMacroName}.")
    print("Playing... press Ctrl+C here to stop, or slam the mouse into a screen corner.")

    task = macro.play_macro()
    try:
        while task.state != TaskState.DONE:
            if not macro.player.is_running():
                print("The macro player stopped unexpectedly (see the error above).")
                break
            time.sleep(0.1)
    except KeyboardInterrupt:
        print("Stopping.")
        macro.player.stop()
    finally:
        macro.player.shutdown()
    print("Done.")


if __name__ == "__main__":
    main()
