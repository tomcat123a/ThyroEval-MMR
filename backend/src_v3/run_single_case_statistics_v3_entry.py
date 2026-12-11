"""IDE entry: offline v3 statistics consolidated in one multi-sheet XLSX."""
from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path


def get_script_dir(file=None):
    return Path(file).resolve().parent if file else Path(os.getcwd()).resolve()


def main():
    start = get_script_dir(inspect.getsourcefile(main))
    if str(start.parent) not in sys.path:
        sys.path.insert(0, str(start.parent))
    from src_v3.v3_statistics import main as summarize

    summarize(start)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("[INTERRUPTED] Statistics can be regenerated; pipeline results unchanged.", flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f"[ERROR] {exc}", flush=True)
        raise SystemExit(1)
