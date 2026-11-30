import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hwpconv.web import ConverterHandler as handler  # noqa: E402,F401
