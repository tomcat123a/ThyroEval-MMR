"""Random 10% case-record sample for human review.

Draws 46 case-record JSON files from ``exported_v2/data/cases`` (10% of 458
cases) with a fixed seed, copies each sampled JSON and its original PDF into a
new ``extraction_reviews_10pct`` folder, and writes a flattened CSV and one
table-based DOCX per case.

Pure offline file operation; no LLM calls and no mutation of the source export.
"""
from __future__ import annotations

import csv
import hashlib
import inspect
import json
import os
import random
import re
import shutil
import time
import uuid
from pathlib import Path

if not __package__:
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import find_root, read_json, say

DEFAULT_SAMPLE_SIZE = 46  # 10% of 458 QA-bearing cases, rounded up
DEFAULT_SEED = 20261116
SOURCE_CASES_DIR = "backend/result_v3/exported_v2/data/cases"
SOURCE_PDF_DIR = "backend/result_v3/exported_v2/原始PDF文件合集"
MAPPING_XLSX = "backend/result_v3/exported_v2/metadata/case_pdf_mapping.xlsx"
OUTPUT_DIR = "backend/result_v3/extraction_reviews_10pct"
PDF_SUBDIR = "case_report_pdf"
DOCX_SUBDIR = "docx"
CSV_NAME = "extraction_reviews_sample.csv"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sample_names(files, sample_size, seed):
    """Deterministic random sample of file names."""
    names = sorted(files)
    require(len(names) >= sample_size,
            f"Only {len(names)} case files available; need {sample_size}")
    return sorted(random.Random(seed).sample(names, sample_size))


def load_pdf_mapping(root):
    """Return {case_id: pdf_name} from the export mapping workbook."""
    from openpyxl import load_workbook

    path = root / MAPPING_XLSX
    require(path.is_file(), f"Mapping workbook missing: {path}")
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook["case_pdf_mapping"]
        rows = list(worksheet.iter_rows(values_only=True))
    finally:
        workbook.close()
    require(rows, "Empty case_pdf_mapping sheet")
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    case_idx = header.index("case_id")
    pdf_idx = header.index("pdf_name")
    mapping = {}
    for raw in rows[1:]:
        case_id = str(raw[case_idx]).strip()
        pdf_name = str(raw[pdf_idx]).strip()
        require(case_id and pdf_name, "Empty mapping row")
        mapping[case_id] = pdf_name
    return mapping


def cell_value(value):
    """Keep strings unchanged and represent other JSON values unambiguously."""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def flatten_paths(value, path=()):
    """Yield every leaf, including empty containers, with its original path."""
    if isinstance(value, dict) and value:
        for key, child in value.items():
            yield from flatten_paths(child, path + (key,))
    elif isinstance(value, list) and value:
        for index, child in enumerate(value, 1):
            yield from flatten_paths(child, path + (index,))
    else:
        yield path, cell_value(value)


def path_name(path):
    """Keep familiar dotted object and <list>_<field>_<index> headers."""
    keys = [str(part) for part in path if isinstance(part, str)]
    indices = [str(part) for part in path if isinstance(part, int)]
    separator = "_" if indices else "."
    return separator.join(keys + indices) or "$"


def resolve_fields(paths, reserved=()):
    """Disambiguate headers using the full source path, across all records."""
    paths = list(dict.fromkeys(paths))
    groups = {}
    for path in paths:
        groups.setdefault(path_name(path), []).append(path)
    result = {}
    used = set(reserved)
    # Reserve all ordinary names before generating collision suffixes.
    used.update(groups)
    for name, group in groups.items():
        if len(group) == 1 and name not in reserved:
            result[group[0]] = name
            continue
        for path in group:
            encoded = json.dumps(path, ensure_ascii=True, separators=(",", ":"))
            suffix = hashlib.sha256(encoded.encode("ascii")).hexdigest()
            candidate = f"{name}__path_{suffix}"
            require(candidate not in used, f"Unable to disambiguate CSV field: {path}")
            used.add(candidate)
            result[path] = candidate
    return result


LIST_FIELD = re.compile(r"^(?P<base>.+)_(?P<index>\d+)$")


def order_fields(rows):
    """Keep first-seen order; group expanded list columns by field, index ascending."""
    seen = []
    for row in rows:
        for key in row:
            if key not in seen:
                seen.append(key)
    groups = {}
    for key in seen:
        match = LIST_FIELD.match(key)
        if match:
            groups.setdefault(match["base"], []).append(key)
    fields = []
    for key in seen:
        match = LIST_FIELD.match(key)
        if match:
            base = match["base"]
            if base in groups:
                fields.extend(sorted(groups[base], key=lambda name: int(LIST_FIELD.match(name)["index"])))
                del groups[base]
        else:
            fields.append(key)
    return fields


def docx_text(value):
    """Escape control characters that cannot be stored in Word XML."""
    text = cell_value(value)
    return "".join(
        char if ord(char) in (9, 10, 13) or 32 <= ord(char) <= 0xD7FF
        or 0xE000 <= ord(char) <= 0xFFFD or 0x10000 <= ord(char) <= 0x10FFFF
        else f"\\u{ord(char):04x}"
        for char in text
    )


def object_fields(value, path=()):
    """Flatten objects for a table, retaining nested arrays as JSON cells."""
    if isinstance(value, dict) and value:
        for key, child in value.items():
            yield from object_fields(child, path + (key,))
    else:
        yield path, value


def add_table(document, headers, rows):
    table = document.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for cell, header in zip(table.rows[0].cells, headers):
        cell.text = docx_text(header)
    for values in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, values):
            cell.text = docx_text(value)


def render_value(document, value):
    """Render an object or list in tables without discarding nested values."""
    if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
        items = [dict(object_fields(item)) for item in value]
        paths = list(dict.fromkeys(path for item in items for path in item))
        names = resolve_fields(paths, reserved={"序号"})
        add_table(document, ["序号"] + [names[path] for path in paths], [
            [index] + [item[path] if path in item else "" for path in paths]
            for index, item in enumerate(items, 1)
        ])
    elif isinstance(value, dict) and value:
        fields = list(object_fields(value))
        names = resolve_fields(path for path, _ in fields)
        add_table(document, ["字段", "取值"], [
            [names[path], child] for path, child in fields
        ])
    elif isinstance(value, list) and value:
        add_table(document, ["序号", "取值"], [
            [index, item] for index, item in enumerate(value, 1)
        ])
    else:
        add_table(document, ["取值"], [[value]])


def write_docx(path, data):
    from docx import Document

    document = Document()
    case_id = str(data.get("case_id") or "").strip()
    document.add_heading(f"Case Record: {case_id}", level=0)
    for key, value in data.items():
        document.add_heading(docx_text(key), level=1)
        render_value(document, value)
    document.save(path)


def sample_and_export(root, sample_size=DEFAULT_SAMPLE_SIZE, seed=DEFAULT_SEED):
    source_cases = root / SOURCE_CASES_DIR
    source_pdf = root / SOURCE_PDF_DIR
    output = root / OUTPUT_DIR
    require(source_cases.is_dir(), f"Source cases dir missing: {source_cases}")
    require(source_pdf.is_dir(), f"Source PDF dir missing: {source_pdf}")

    pdf_map = load_pdf_mapping(root)
    files = [path.name for path in source_cases.iterdir() if path.suffix.lower() == ".json"]
    require(files, f"No case JSON files in {source_cases}")
    names = sample_names(files, sample_size, seed)

    # Build into a temporary folder, then swap, so a locked existing file
    # (e.g. the CSV open in Excel) cannot destroy the previous results.
    build_dir = output.parent / f".{output.name}.{uuid.uuid4().hex}.building"
    require(not build_dir.exists(), f"Stale build folder exists: {build_dir}")
    build_dir.mkdir(parents=True, exist_ok=False)
    pdf_dir = build_dir / PDF_SUBDIR
    pdf_dir.mkdir(parents=True, exist_ok=True)

    try:
        path_rows, records, missing = [], [], []
        started = time.monotonic()
        for done, name in enumerate(names, 1):
            data = read_json(source_cases / name)
            case_id = str(data.get("case_id") or "").strip()
            require(case_id, f"Sampled case missing case_id: {name}")
            require(case_id in pdf_map, f"No PDF mapping for case {case_id}")
            pdf_name = pdf_map[case_id]

            shutil.copy2(source_cases / name, build_dir / name)
            pdf_path = source_pdf / pdf_name
            if pdf_path.is_file():
                shutil.copy2(pdf_path, pdf_dir / pdf_name)
            else:
                missing.append((case_id, pdf_name))

            path_rows.append((dict(flatten_paths(data)), pdf_name))
            records.append(data)

            elapsed = time.monotonic() - started
            say(f"[SAMPLE] {done}/{len(names)} ({done / len(names):.1%}) "
                f"missing_pdf={len(missing)} elapsed={elapsed:.0f}s "
                f"ETA={elapsed / done * (len(names) - done):.0f}s")

        # Column order: the actual case_id path, PDF name, then all other fields.
        names_by_path = resolve_fields(
            (path for row, _ in path_rows for path in row), reserved={"pdf文件名"}
        )
        rows = [
            {**{names_by_path[path]: value for path, value in row.items()},
             "pdf文件名": pdf_name}
            for row, pdf_name in path_rows
        ]
        ordered = order_fields(rows)
        case_id_field = names_by_path[("case_id",)]
        fields = [case_id_field, "pdf文件名"] + [
            key for key in ordered if key not in {case_id_field, "pdf文件名"}
        ]

        csv_path = build_dir / CSV_NAME
        with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)

        # Per-case DOCX: one section per top-level field.
        docx_dir = build_dir / DOCX_SUBDIR
        docx_dir.mkdir(parents=True, exist_ok=True)
        docx_started = time.monotonic()
        for done, data in enumerate(records, 1):
            case_id = str(data.get("case_id") or "").strip()
            write_docx(docx_dir / f"{case_id}.docx", data)
            elapsed = time.monotonic() - docx_started
            say(f"[DOCX] {done}/{len(records)} ({done / len(records):.1%}) "
                f"elapsed={elapsed:.0f}s ETA={elapsed / done * (len(records) - done):.0f}s")

        require(not missing, f"Missing PDFs for sampled cases: {missing}")

        backup = output.parent / f".{output.name}.{uuid.uuid4().hex}.backup"
        had_output = output.exists()
        if had_output:
            os.replace(output, backup)
        try:
            os.replace(build_dir, output)
        except BaseException:
            if had_output:
                try:
                    os.replace(backup, output)
                except OSError as exc:
                    say(f"[WARNING] Could not restore previous output; "
                        f"it remains at {backup}: {exc}")
            raise
        if had_output:
            try:
                shutil.rmtree(backup)
            except OSError as exc:
                say(f"[WARNING] Previous output retained at {backup}: {exc}")
    except BaseException:
        shutil.rmtree(build_dir, ignore_errors=True)
        raise

    say(f"[SAMPLE DONE] {output}: sampled={len(rows)} columns={len(fields)} "
        f"csv={CSV_NAME} docx={len(records)} pdfs={len(rows)}")
    return {"output": str(output), "sampled": len(rows), "seed": seed,
            "csv": str(output / CSV_NAME), "docx_dir": str(output / DOCX_SUBDIR),
            "pdf_dir": str(output / PDF_SUBDIR)}


def main(start=None):
    root = find_root(start)
    return sample_and_export(root)


if __name__ == "__main__":
    import inspect

    from .v3_runtime import get_script_dir

    try:
        main(get_script_dir(inspect.getsourcefile(main)))
    except KeyboardInterrupt:
        print("[INTERRUPTED] Sample incomplete; rerun to rebuild from scratch.", flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f"[ERROR] {exc}", flush=True)
        raise SystemExit(1)
