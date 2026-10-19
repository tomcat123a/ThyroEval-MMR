"""Standalone entry point for the complete Thyro-MMR CARE/QA pipeline."""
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
    from thyrommr.care_pipeline import main as run_pipeline
    run_pipeline(root)


if __name__ == "__main__":
    main()
