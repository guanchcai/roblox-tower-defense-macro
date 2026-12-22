"""Where the app keeps its data: one place to change when it gets packaged.

data/macros/<game>/   macro files, written by hand or by the recorder
data/memory/          one file per game: its buttons and where they were seen
data/settings/        one file per game: the values picked for its macros' settings
data/trash/<game>/    macros deleted in the app, in case they're wanted back
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the repository folder
DATA_DIR = ROOT / "data"
MACROS_DIR = DATA_DIR / "macros"
MEMORY_DIR = DATA_DIR / "memory"
SETTINGS_DIR = DATA_DIR / "settings"
TRASH_DIR = DATA_DIR / "trash"
