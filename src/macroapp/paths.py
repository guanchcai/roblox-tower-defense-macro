"""Where the app keeps its data: one place to change when it gets packaged.

data/macros/<game>/   macro files, written by hand or by the recorder
data/memory/          one file per game: its buttons and where they were seen
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the repository folder
DATA_DIR = ROOT / "data"
MACROS_DIR = DATA_DIR / "macros"
MEMORY_DIR = DATA_DIR / "memory"
