"""Render missing admitted-report page images without extracting PDF text."""
from __future__ import annotations

import csv
import io
import os
import re
import time
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import admitted_rows, normalized_name, require
from .v3_runtime import (
    MAX_PAGES, atomic_text, dump, find_root, pipeline_lock, read_json, save_json, say,
)

DPI = 130
MAX_HEIGHT = 1200
JPEG_QUALITY = 90
WORKERS = 4
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
REPORT_FIELDS = (
    "pdf_name", "status", "pdf_path", "page_folder", "total_pages_in_pdf",
    "required_pages", "added_pages", "added_count", "error",
)


def load_settings(start=None):
    root = find_root(start)
    config_path = Path.cwd() / "config.json"
    if not config_path.is_file():
        config_path = root / "config.json"
    config = read_json(config_path) if config_path.is_file() else {}
    paths = config.get("paths", {})

    def configured(name, default):
        path = Path(str(paths.get(name, default)).replace("\\", "/"))
        return path if path.is_absolute() else root / path

    return {
        "root": root, "config_path": config_path,
        "included_csv": root / "included_singlecase_papers.csv",
        "pages_dir": root / "backend/result/pdf_pages",
        "output_dir": root / "backend/result_v3",
        "pdf_roots": [
            configured("case_reports_dir", "case_reports"),
            configured("case_reports_used_dir", "case-reports-used"),
        ],
    }


def indexed_pages(folder):
    indexed = {}
    if not folder.is_dir():
        return indexed
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        match = re.fullmatch(r"(?:page[_-]?)?(\d+)", path.stem, re.IGNORECASE)
        if match is None or int(match[1]) < 1:
            continue
        number = int(match[1])
        if number > MAX_PAGES:
            continue
        require(number not in indexed, f"Duplicate page {number}: {folder}")
        require(path.stat().st_size > 0, f"Empty existing image; not overwritten: {path}")
        indexed[number] = path
    return indexed


def pdf_indexes(roots):
    groups = []
    for root in roots:
        index = {}
        if root.is_dir():
            for path in root.rglob("*"):
                if path.is_file() and path.suffix.lower() == ".pdf":
                    index.setdefault(normalized_name(path.name), []).append(path)
        groups.append(index)
    return groups


def locate_pdf(row, roots, indexes):
    relative = Path(str(row.get("pdf_rel_path") or "").replace("\\", "/"))
    if str(relative) != "." and not relative.is_absolute() and ".." not in relative.parts:
        for root in roots:
            candidate = root / relative
            if (candidate.is_file() and candidate.suffix.lower() == ".pdf"
                    and normalized_name(candidate.name) == normalized_name(row["pdf_name"])):
                return candidate
    key = normalized_name(row["pdf_name"])
    for index in indexes:
        candidates = index.get(key, [])
        require(len(candidates) <= 1, f"Ambiguous original PDF: {row['pdf_name']}")
        if candidates:
            return candidates[0]
    raise FileNotFoundError(f"Original PDF not found: {row['pdf_name']}")


def plan(settings, run_dir):
    admitted = admitted_rows(settings)
    folders = {}
    if settings["pages_dir"].is_dir():
        for folder in settings["pages_dir"].iterdir():
            if folder.is_dir():
                folders.setdefault(normalized_name(folder.name), []).append(folder)
    indexes = None
    used = set()
    jobs, rows = [], []
    started = time.monotonic()
    for done, (key, source) in enumerate(admitted.items(), 1):
        row = {"pdf_name": source["pdf_name"], "added_pages": [], "added_count": 0}
        try:
            candidates = folders.get(key, [])
            if not candidates:
                candidates = [folder for name, group in folders.items()
                              if name.rstrip(".") == key.rstrip(".") for folder in group]
            require(len(candidates) <= 1, f"Ambiguous page folder: {source['pdf_name']}")
            filename = source["pdf_name"].replace("\\", "/").rsplit("/", 1)[-1].strip()
            folder = candidates[0] if candidates else settings["pages_dir"] / Path(filename).stem.rstrip()
            require(folder not in used, f"Two reports resolve to the same folder: {folder}")
            used.add(folder)
            row["page_folder"] = str(folder)
            indexed = indexed_pages(folder)
            manifest_path = folder / "render_manifest.json"
            manifest = {}
            if manifest_path.is_file():
                try:
                    value = read_json(manifest_path)
                    manifest = value if isinstance(value, dict) else {}
                except (OSError, ValueError):
                    pass
            total = manifest.get("total_pages_in_pdf")
            required = min(total, MAX_PAGES) if type(total) is int and total > 0 else None
            listed = manifest.get("page_image_paths")
            manifest_current = (
                manifest.get("rendered_pages") == len(indexed)
                and isinstance(listed, list)
                and all(isinstance(path, str) for path in listed)
                and {path.replace("\\", "/").rsplit("/", 1)[-1] for path in listed}
                == {path.name for path in indexed.values()}
            )
            if (required is not None and set(indexed) == set(range(1, required + 1))
                    and manifest_current):
                row.update(status="already_complete", total_pages_in_pdf=total,
                           required_pages=required)
                rows.append(row)
            else:
                if indexes is None:
                    indexes = pdf_indexes(settings["pdf_roots"])
                pdf = locate_pdf(source, settings["pdf_roots"], indexes)
                jobs.append({**row, "pdf_path": str(pdf), "run_dir": str(run_dir)})
        except Exception as exc:
            row.update(status="failed", error=str(exc))
            rows.append(row)
            say(f"[PREPARE FAILED] {source['pdf_name']}: {exc}")
        if done % 25 == 0 or done == len(admitted):
            elapsed = time.monotonic() - started
            say(f"[PREPARE] {done}/{len(admitted)} ({done / len(admitted):.1%}) "
                f"pending={len(jobs)} elapsed={elapsed:.0f}s "
                f"ETA={elapsed / done * (len(admitted) - done):.0f}s")
    return jobs, rows


def save_page(page, destination):
    import fitz
    from PIL import Image

    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(DPI / 72.0, DPI / 72.0),
                             colorspace=fitz.csRGB, alpha=False)
        with Image.frombytes("RGB", [pix.width, pix.height], pix.samples) as image:
            if image.height > MAX_HEIGHT:
                width = max(1, round(image.width * MAX_HEIGHT / image.height))
                resampling = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
                resized = image.resize((width, MAX_HEIGHT), resampling)
                try:
                    resized.save(temporary, format="JPEG", quality=JPEG_QUALITY)
                finally:
                    resized.close()
            else:
                image.save(temporary, format="JPEG", quality=JPEG_QUALITY)
        # Atomic publication without replacing an existing image.
        os.link(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def render_report(job):
    row = {key: value for key, value in job.items() if key != "run_dir"}
    log_dir = Path(job["run_dir"]) / uuid.uuid5(uuid.NAMESPACE_URL, row["pdf_name"]).hex
    folder = Path(job["page_folder"])
    try:
        import fitz

        folder.mkdir(parents=True, exist_ok=True)
        manifest_path = folder / "render_manifest.json"
        old = manifest_path.read_text(encoding="utf-8-sig") if manifest_path.is_file() else ""
        atomic_text(log_dir / "request.txt", dump({
            **row, "dpi": DPI, "max_height": MAX_HEIGHT, "max_pages": MAX_PAGES,
            "existing_manifest": old,
        }))
        with fitz.open(job["pdf_path"]) as document:
            require(not document.needs_pass, "PDF is password protected")
            total = len(document)
            require(total > 0, "PDF has no pages")
            required = min(total, MAX_PAGES)
            row.update(total_pages_in_pdf=total, required_pages=required)
            indexed = indexed_pages(folder)
            require(not any(number > total for number in indexed),
                    "Existing page numbers exceed actual PDF length")
            missing = [number for number in range(1, required + 1) if number not in indexed]
            page_started = time.monotonic()
            for done, number in enumerate(missing, 1):
                save_page(document.load_page(number - 1), folder / f"{number:03d}.jpg")
                row["added_pages"].append(number)
                row["added_count"] = len(row["added_pages"])
                atomic_text(log_dir / "progress.txt", dump(row))
                elapsed = time.monotonic() - page_started
                print(f"[PAGE] {row['pdf_name']} PDF_page={number} "
                      f"added={done}/{len(missing)} ({done / len(missing):.1%}) "
                      f"elapsed={elapsed:.0f}s "
                      f"ETA={elapsed / done * (len(missing) - done):.0f}s", flush=True)
            indexed = indexed_pages(folder)
            require(set(indexed) == set(range(1, required + 1)), "Required page scope incomplete")
            try:
                manifest = read_json(manifest_path) if manifest_path.is_file() else {}
                if not isinstance(manifest, dict):
                    manifest = {}
            except (OSError, ValueError):
                manifest = {}
            manifest.update(
                pdf_name=row["pdf_name"], total_pages_in_pdf=total,
                rendered_pages=len(indexed),
                page_image_paths=[str(indexed[n]) for n in sorted(indexed)],
                backfill={
                    "max_pages": MAX_PAGES, "new_page_dpi": DPI,
                    "new_page_max_height": MAX_HEIGHT, "new_page_jpeg_quality": JPEG_QUALITY,
                    "added_pages_this_attempt": row["added_pages"],
                    "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                },
            )
            save_json(manifest_path, manifest)
        row["status"] = "rendered" if row["added_count"] else "manifest_updated"
    except Exception as exc:
        row.update(status="failed", error=str(exc))
    atomic_text(log_dir / "result.txt", dump(row))
    return row


def write_summary(settings, rows, elapsed, run_dir):
    rows = sorted(rows, key=lambda row: normalized_name(row["pdf_name"]))
    summary = {
        "admitted_reports": len(rows), "max_pages": MAX_PAGES, "dpi": DPI,
        "max_height": MAX_HEIGHT, "workers": WORKERS,
        "already_complete": sum(row["status"] == "already_complete" for row in rows),
        "processed_reports": sum(row["status"] in {"rendered", "manifest_updated"} for row in rows),
        "failed_reports": sum(row["status"] == "failed" for row in rows),
        "added_pages": sum(row["added_count"] for row in rows),
        "elapsed_seconds": round(elapsed, 2), "log_dir": str(run_dir), "reports": rows,
    }
    save_json(settings["output_dir"] / "pdf_page_backfill_summary.json", summary)
    atomic_text(run_dir / "summary.txt", dump(summary))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=REPORT_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: dump(row[key]) if isinstance(row.get(key), list)
                         else row.get(key, "") for key in REPORT_FIELDS})
    atomic_text(settings["output_dir"] / "pdf_page_backfill_summary.csv", "\ufeff" + buffer.getvalue())
    return summary


def main(start=None):
    settings = load_settings(start)
    started = time.monotonic()
    with pipeline_lock(settings["output_dir"]):
        run_dir = settings["output_dir"] / "agent_data/pdf_page_backfill" / uuid.uuid4().hex
        jobs, rows = plan(settings, run_dir)
        say(f"[START] pending={len(jobs)} workers={WORKERS} first{MAX_PAGES} "
            f"dpi={DPI} max_height={MAX_HEIGHT}; existing images preserved")
        if jobs:
            call_started = time.monotonic()
            with ProcessPoolExecutor(max_workers=WORKERS) as pool:
                futures = {pool.submit(render_report, job): job for job in jobs}
                for done, future in enumerate(as_completed(futures), 1):
                    try:
                        row = future.result()
                    except Exception as exc:
                        row = {k: v for k, v in futures[future].items() if k != "run_dir"}
                        row.update(status="failed", error=str(exc))
                    rows.append(row)
                    elapsed = time.monotonic() - call_started
                    say(f"[PROGRESS] {done}/{len(jobs)} ({done / len(jobs):.1%}) "
                        f"pdf={row['pdf_name']} status={row['status']} added={row['added_count']} "
                        f"failures={sum(r['status'] == 'failed' for r in rows)} "
                        f"elapsed={elapsed:.0f}s ETA={elapsed / done * (len(jobs) - done):.0f}s")
        summary = write_summary(settings, rows, time.monotonic() - started, run_dir)
        say(f"[DONE] added_pages={summary['added_pages']} "
            f"failures={summary['failed_reports']} summary={settings['output_dir']}")
        if summary["failed_reports"]:
            raise RuntimeError("Some PDFs could not be backfilled; see summary and rerun to resume")
