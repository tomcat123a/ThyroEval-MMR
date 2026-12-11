"""IDE entry: random 10% extraction-review sample for human review."""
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
    from src_v3.v3_extraction_review_sample import main as run

    return run(start)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("[INTERRUPTED] Sample incomplete; rerun this entry to rebuild.", flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f"[ERROR] {exc}", flush=True)
        raise SystemExit(1)
