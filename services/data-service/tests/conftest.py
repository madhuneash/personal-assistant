"""Let the tests import the code beside this folder, as the component itself runs it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
