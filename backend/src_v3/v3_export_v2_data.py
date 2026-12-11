"""Admission evidence, identity mapping and JSON snapshot checks for export v2."""
from __future__ import annotations

import csv
import inspect
import re
from pathlib import Path

if not __package__:
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import digest, file_digest, read_json

OLD_ID = re.compile(r"case_id_\d{4,}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def normalized_name(value):
    name = str(value).replace("\\", "/").rsplit("/", 1)[-1].strip()
    return re.sub(r"\s+", "", re.sub(r"\.pdf$", "", name, flags=re.I))


def flat_path(path):
    return Path(*(part for part in path.parts if part.lower() not in {"csv", "json"}))


def load_snapshot(source):
    files = {}
    for path in sorted(source.rglob("*.json")):
        relative = path.relative_to(source)
        if relative.parts[0] in {"splits", "code", "prompts"}:
            continue
        destination = flat_path(relative)
        require(destination not in files, f"Flattened path collision: {destination}")
        files[destination] = (path, read_json(path))
    require(files, f"No exported JSON files: {source}")
    return files


def admission_evidence(csv_path, expected):
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        require({"pdf_name", "is_single_case", "pdf_rel_path"} <= set(reader.fieldnames or []),
                "Admission CSV headers missing")
        rows = list(reader)
    admitted, selected_rows = {}, []
    for number, row in enumerate(rows, 2):
        require(None not in row and all(value is not None for value in row.values()),
                f"Malformed admission CSV record: {number}")
        if row["is_single_case"].strip().lower() == "yes":
            key = normalized_name(row["pdf_name"])
            require(key, f"Empty admitted PDF name: {number}")
            evidence = {"csv_record_number": number - 1, **row}
            selected_rows.append(evidence)
            admitted.setdefault(key, evidence)
    require(len(admitted) == expected,
            f"Admission mismatch: expected {expected}, found {len(admitted)} unique reports")
    return admitted, {
        "source_file": csv_path.name, "source_sha256": file_digest(csv_path),
        "selection_field": "is_single_case", "selection_value": "yes",
        "normalization": "PDF basename; remove .pdf and all whitespace; keep first duplicate.",
        "total_csv_records": len(rows), "selected_csv_records": len(selected_rows),
        "admitted_reports": len(admitted),
        "duplicate_selected_records": len(selected_rows) - len(admitted),
        "reports": selected_rows,
    }


def json_value(files, name):
    require(Path(name) in files, f"Required export file missing: {name}")
    return files[Path(name)][1]


def unique_index(rows, key, label):
    require(isinstance(rows, list), f"{label} must be a JSON array")
    indexed = {}
    for row in rows:
        require(isinstance(row, dict) and key in row, f"Invalid {label} row")
        require(row[key] not in indexed, f"Duplicate {label} key: {row[key]}")
        indexed[row[key]] = row
    return indexed


def identities(files, admitted, root):
    pairs = json_value(files, "data/qa.json")
    qa_index = unique_index(pairs, "qa_id", "QA")
    cases = unique_index(json_value(files, "data/cases.json"), "case_id", "case")
    sources = unique_index(json_value(files, "metadata/source_records.json"), "case_id", "source")
    grouped = {}
    for item in qa_index.values():
        old_id = item.get("case_id")
        require(OLD_ID.fullmatch(str(old_id)) and item["qa_id"].startswith(old_id + "-"),
                f"QA identity mismatch: {item.get('qa_id')}")
        require(all(isinstance(item.get(k), str) and item[k].strip()
                    for k in ("question", "reference_answer")), "Empty final QA text")
        grouped.setdefault(old_id, []).append(item)
    require(grouped, "No cases with final QA; existing v2 package preserved")
    ids, mappings, used_pdfs = {}, [], set()
    for number, old_id in enumerate(sorted(grouped, key=lambda value: int(value[8:])), 1):
        require(old_id in cases and old_id in sources, f"Missing case/source: {old_id}")
        source = sources[old_id]
        key = normalized_name(source["pdf_name"])
        require(key in admitted, f"QA case not admitted by CSV: {old_id}")
        require(key not in used_pdfs, f"Duplicate exported PDF: {source['pdf_name']}")
        used_pdfs.add(key)
        require(source["status"] == "complete" and source["qa_eligible"]
                and source["rss"] >= 6 and source["qa_count"] == len(grouped[old_id]),
                f"Final QA admission/provenance mismatch: {old_id}")
        per_case = json_value(files, f"data/qa/{old_id}.json")
        require(per_case.get("case_id") == old_id and per_case.get("qa_pairs") == grouped[old_id],
                f"Combined/per-case QA mismatch: {old_id}")
        require(json_value(files, f"data/cases/{old_id}.json") == cases[old_id],
                f"Combined/per-case record mismatch: {old_id}")
        raw = json_value(files, f"raw_cases/{old_id}.json")
        require(raw.get("case_id") == old_id
                and normalized_name(raw.get("pdf_name")) == key, f"Raw source mismatch: {old_id}")
        review = json_value(files, f"qc/extraction_reviews/{old_id}.json")
        require(review.get("extraction_review", {}).get("decision") == "accept",
                f"Final extraction review not accepted: {old_id}")
        row = admitted[key]
        relative = Path(row["pdf_rel_path"].replace("\\", "/"))
        require(not relative.is_absolute() and ".." not in relative.parts,
                f"Unsafe source PDF relative path: {relative}")
        candidates = [root / folder / relative for folder in ("case_reports", "case-reports-used")]
        matches = [path for path in candidates if path.is_file()]
        if not matches:
            matches = [path for folder in ("case_reports", "case-reports-used")
                       for path in (root / folder).rglob("*.pdf")
                       if normalized_name(path.name) == key]
        require(matches, f"Original PDF not found: {row['pdf_name']}")
        pdf = matches[0]
        require(normalized_name(pdf.name) == key, f"Original PDF filename mismatch: {pdf}")
        new_id = f"{number:03d}"
        ids[old_id] = new_id
        mappings.append({
            "case_id": new_id, "original_case_id": old_id, "pdf_name": pdf.name,
            "csv_pdf_name": row["pdf_name"], "pdf_rel_path": pdf.relative_to(root).as_posix(),
            "series_number": row.get("series_number", ""),
            "csv_record_number": row["csv_record_number"], "qa_count": len(grouped[old_id]),
        })
    return ids, mappings, qa_index


def filter_records(value, ids):
    """Remove excluded case rows and their nested case collections before remapping."""
    if isinstance(value, list):
        result = []
        for child in value:
            if isinstance(child, dict):
                case_id = child.get("case_id")
                qa_id = child.get("qa_id", "")
                if case_id and OLD_ID.fullmatch(str(case_id)) and case_id not in ids:
                    continue
                match = OLD_ID.match(str(qa_id))
                if match and match.group() not in ids:
                    continue
            if isinstance(child, str) and OLD_ID.fullmatch(child) and child not in ids:
                continue
            result.append(filter_records(child, ids))
        return result
    if isinstance(value, dict):
        return {key: filter_records(child, ids) for key, child in value.items()}
    return value


def remap(value, ids):
    if isinstance(value, dict):
        return {remap(key, ids): remap(child, ids) for key, child in value.items()}
    if isinstance(value, list):
        return [remap(child, ids) for child in value]
    if isinstance(value, str):
        return OLD_ID.sub(lambda match: ids.get(match.group(), match.group()), value)
    return value


def exported_sample(value, ids):
    """Retain draw provenance, but never present a remapped sample as the cache original."""
    selected = value.get("case_ids", [])
    require(len(selected) == value.get("sample_size") and set(selected) <= set(ids),
            "Frozen validation cases are not all in the final QA export")
    result = remap(filter_records(value, ids), ids)
    result["source_fingerprint"] = result.pop("fingerprint", None)
    result["fingerprint"] = digest({key: result[key] for key in ("population", "sample_size", "seed")})
    result["identity_scope"] = "exported_v2; original draw retained; not a pipeline resume manifest"
    result["source_digest_scope"] = "Original pipeline source/QA digests; not remapped JSON digests."
    return result


if __name__ == "__main__":
    from .v3_export_v2 import main
    main()
