"""IDE entry: supplement missing first-40 PDF page images, without text extraction."""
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
    from src_v3.v3_page_backfill import main as backfill

    backfill(start)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("[INTERRUPTED] Published page images preserved; rerun to resume.", flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f"[ERROR] {exc}", flush=True)
        raise SystemExit(1)
