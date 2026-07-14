"""Birthday lock puzzle tooling.

The package deliberately does not import the Azure client at import time.  This
keeps validation, fixture generation, and PDF builds usable on an offline
machine.
"""

from pathlib import Path

__version__ = "0.1.0"
PACKAGE_DIR = Path(__file__).resolve().parent
PACKAGE_DATA_DIR = PACKAGE_DIR / "data"
PACKAGE_SYMBOLS_DIR = PACKAGE_DIR / "assets" / "symbols"
DEFAULT_OUTPUT_DIR = Path("output") / "birthday-lock-puzzle"
DEFAULT_SYMBOLS_DIR = PACKAGE_SYMBOLS_DIR
DEFAULT_MANIFEST_PATH = PACKAGE_DATA_DIR / "symbol-manifest.json"
DEFAULT_PUZZLE_PATH = PACKAGE_DATA_DIR / "puzzle.json"

__all__ = [
    "DEFAULT_OUTPUT_DIR",
    "DEFAULT_MANIFEST_PATH",
    "DEFAULT_PUZZLE_PATH",
    "DEFAULT_SYMBOLS_DIR",
    "PACKAGE_DATA_DIR",
    "__version__",
]
