"""Pytest configuration: make the entry root importable as ``src``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
