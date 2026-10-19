"""Standalone entry point for offline Thyro-MMR statistics; no LLM calls."""
import sys

if not __package__:
    from care_runtime import find_root, get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"
else:
    from .care_runtime import find_root, get_script_dir


def main():
    root = find_root(get_script_dir(globals()))
    source_root = str(root / "src")
    if source_root not in sys.path:
        sys.path.insert(0, source_root)
    from thyrommr.care_stats import run_summary
    run_summary(root)


if __name__ == "__main__":
    main()
