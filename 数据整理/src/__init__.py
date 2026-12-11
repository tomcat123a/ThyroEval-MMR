"""Curation modules, available as IDE scripts and package imports."""
import inspect
import sys
from pathlib import Path


def get_script_dir(file=None):
    return Path(file).resolve().parent if file else Path.cwd().resolve()


folder = str(get_script_dir(inspect.getsourcefile(get_script_dir)))
if folder not in sys.path:
    sys.path.insert(0, folder)
