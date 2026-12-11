"""Separate JSON/CSV within business directories, preserving the figure layout."""
from __future__ import annotations

from collections import Counter
from pathlib import Path


def grouped_path(relative: Path) -> Path:
    extension = relative.suffix.lower().lstrip(".")
    if extension not in {"json", "csv"}:
        return relative
    if (len(relative.parts) >= 5 and relative.parts[0] == "validation"
            and relative.parts[1] in {"answers", "evaluation"}):
        # Keep model slots visible, with case IDs nested inside each format.
        return Path(*relative.parts[:3]) / extension / Path(*relative.parts[3:])
    return relative.parent / extension / relative.name


def group_by_extension(staging: Path) -> dict[str, int]:
    files = sorted(path for path in staging.rglob("*") if path.is_file())
    moves = []
    destinations = set()
    counts: Counter[str] = Counter()
    for source in files:
        extension = source.suffix.lower().lstrip(".") or "other"
        destination = staging / grouped_path(source.relative_to(staging))
        if destination in destinations or (destination != source and destination.exists()):
            raise ValueError(f"Duplicate format-grouped export path: {destination}")
        destinations.add(destination)
        if destination != source:
            moves.append((source, destination))
        counts[extension] += 1
    for source, destination in moves:
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.rename(destination)
    # Only remove empty directories within this unpublished, newly built package.
    directories = sorted(
        (path for path in staging.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts), reverse=True,
    )
    business_directories = {
        Path(name) for name in (
            "data", "data/cases", "data/qa", "raw_cases", "metadata", "qc",
            "splits", "validation", "validation/answers", "validation/evaluation",
            "prompts", "code", "qc/extraction_reviews", "qc/manual_review",
        )
    }
    for directory in directories:
        if directory.relative_to(staging) not in business_directories and not any(directory.iterdir()):
            directory.rmdir()
    for path in staging.rglob("*"):
        if path.is_file():
            extension = path.suffix.lower().lstrip(".")
            if extension in {"json", "csv"} and extension not in path.relative_to(staging).parts[:-1]:
                raise ValueError(f"Export file outside its extension directory: {path}")
    return dict(sorted(counts.items()))
