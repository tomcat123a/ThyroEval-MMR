"""CSV admission, whitespace-insensitive page lookup and structural validation."""
from __future__ import annotations

import csv
import random
import re
import time
from pathlib import Path

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import MAX_PAGES, digest, file_digest, read_json, save_json, say

CATEGORIES = ("diagnosis", "prognosis", "treatment_decision")
DIMENSIONS = (
    "medical_accuracy", "clinical_safety", "completeness", "hallucination",
    "relevance_actionability", "reasoning_evidence_quality",
)
OBJECT_FIELDS = {
    "article": "title journal year doi care_statement ethics_approval informed_consent",
    "patient_information": "age sex country_region presenting_concern symptoms medical_history "
                           "family_history radiation_exposure lifestyle_psychosocial past_interventions",
    "diagnostic_assessment.final_diagnosis": "subtype variant metastatic_sites",
    "diagnostic_assessment.staging_and_risk": "tnm stage risk_category",
    "follow_up_and_outcomes": "outcomes follow_up_duration adverse_events adherence_tolerability",
}
ARRAY_FIELDS = {
    "clinical_findings": "finding",
    "timeline": "order time_point phase event",
    "diagnostic_assessment.imaging": "modality examination_category phase site findings from_figure",
    "diagnostic_assessment.cytology": "specimen examination_category phase findings",
    "diagnostic_assessment.histopathology": "specimen method examination_category findings from_figure",
    "diagnostic_assessment.immunohistochemistry": "marker examination_category result",
    "diagnostic_assessment.molecular": "test examination_category result",
    "diagnostic_assessment.laboratory": "test examination_category value unit interpretation phase",
    "diagnostic_assessment.diagnostic_impressions": "stage_of_workup impression",
    "diagnostic_assessment.differential_diagnosis": "entity",
    "diagnostic_assessment.diagnostic_challenges": "challenge",
    "therapeutic_intervention": "type detail dose_or_extent sessions rationale",
    "follow_up_and_outcomes.outcomes": "assessment result",
    "source_inconsistencies": "issue statement_1 statement_2",
}
REVIEW_FLAGS = (
    "synthesis_required", "author_inference_supported", "facts_supported",
    "knowledge_supported", "input_sufficient", "no_answer_leakage",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def normalized_name(value):
    filename = str(value).replace("\\", "/").rsplit("/", 1)[-1].strip()
    filename = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)
    return re.sub(r"\s+", "", filename)


def admitted_rows(settings):
    with settings["included_csv"].open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = reader.fieldnames or []
        require({"pdf_name", "is_single_case"} <= set(fields)
                and len(set(fields)) == len(fields), "Invalid admission CSV headers")
        rows = list(reader)
    selected = {}
    for index, row in enumerate(rows, 2):
        require(None not in row and all(v is not None for v in row.values()),
                f"Malformed CSV row {index}")
        if row["is_single_case"].strip().lower() != "yes":
            continue
        key = normalized_name(row["pdf_name"])
        require(bool(key), f"Empty pdf_name at row {index}")
        # Space-only variations represent the same report, not two patients.
        selected.setdefault(key, row)
    require(bool(selected), "No is_single_case=yes reports")
    return selected


def load_entries(settings):
    admitted = admitted_rows(settings)
    output = settings["output_dir"]
    registry_path = output / "source_registry.json"
    registry = read_json(registry_path) if registry_path.is_file() else {"reports": {}}
    known = registry["reports"]
    ids = [row["case_id"] for row in known.values()]
    require(len(set(ids)) == len(ids), "Duplicate source-registry case IDs")
    require(all(re.fullmatch(r"case_id_\d{4,}", item) for item in ids),
            "Invalid source-registry identifier")
    next_id = max([int(item.removeprefix("case_id_")) for item in ids] or [0]) + 1
    for key in admitted:
        if key not in known:
            known[key] = {"case_id": f"case_id_{next_id:04d}", "pdf_name": admitted[key]["pdf_name"]}
            next_id += 1
    save_json(registry_path, registry)
    folders = {}
    for folder in settings["pages_dir"].iterdir():
        if folder.is_dir():
            folders.setdefault(normalized_name(folder.name), []).append(folder)
    entries, errors = [], []
    used_folders = set()
    started = time.monotonic()
    for done, (key, row) in enumerate(admitted.items(), 1):
        case_id = known[key]["case_id"]
        try:
            candidates = folders.get(key, [])
            match_mode = "whitespace_removed"
            if not candidates:
                # Legacy rendering removed filename-final dots from directory names.
                candidates = [folder for name, group in folders.items()
                              if name.rstrip(".") == key.rstrip(".") for folder in group]
                match_mode = "whitespace_removed_and_terminal_dot_alias"
            require(len(candidates) == 1,
                    f"{row['pdf_name']}: expected one page folder, found {len(candidates)}")
            folder = candidates[0]
            require(folder not in used_folders, f"Two admitted reports resolve to the same folder: {folder}")
            used_folders.add(folder)
            total_pages = None
            manifest_path = folder / "render_manifest.json"
            if manifest_path.is_file():
                manifest = read_json(manifest_path)
                total_pages = manifest.get("total_pages_in_pdf")
                require(type(total_pages) is int and total_pages > 0, f"Invalid page-count manifest: {folder}")
            indexed = {}
            for path in folder.iterdir():
                if not path.is_file() or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                    continue
                match = re.fullmatch(r"(?:page[_-]?)?(\d+)", path.stem, re.IGNORECASE)
                if match is None or int(match[1]) < 1:
                    continue
                number = int(match[1])
                if number > MAX_PAGES:
                    continue
                require(number not in indexed, f"Duplicate page {number}: {candidates[0]}")
                indexed[number] = path
            numbers = sorted(indexed)
            require(bool(numbers) and numbers == list(range(1, max(numbers) + 1)),
                    f"Missing leading/intermediate images: {candidates[0]}")
            if total_pages is not None:
                require(numbers == list(range(1, min(total_pages, MAX_PAGES) + 1)),
                        f"Page images do not cover the required first{MAX_PAGES} scope: {folder}")
            pages = [{"number": number, "path": str(indexed[number]),
                      "sha256": file_digest(indexed[number])} for number in numbers]
            entries.append({
                "case_id": case_id, "pdf_name": row["pdf_name"], "source_metadata": row,
                "pages": pages, "page_count_used": len(pages), "page_limit": MAX_PAGES,
                "total_pages_in_pdf": total_pages, "folder_match_mode": match_mode,
                "source_digest": digest([(p["number"], p["sha256"]) for p in pages]),
            })
        except Exception as exc:
            errors.append({"case_id": case_id, "pdf_name": row["pdf_name"], "error": str(exc)})
            say(f"[SOURCE FAILED] {case_id}: {exc}")
        if done % 25 == 0 or done == len(admitted):
            elapsed = time.monotonic() - started
            say(f"[SOURCE] {done}/{len(admitted)} ({done / len(admitted):.1%}) "
                f"failures={len(errors)} elapsed={elapsed:.0f}s "
                f"ETA={elapsed / done * (len(admitted) - done):.0f}s")
    save_json(output / "source_errors.json", errors)
    save_json(output / "source_manifest.json", {
        "schema_version": 3, "admitted_reports": len(admitted), "entries": entries, "errors": errors,
    })
    return entries, errors


def at_path(record, path):
    for part in path.split("."):
        require(isinstance(record, dict) and part in record, f"Extraction missing {path}")
        record = record[part]
    return record


def validate_extraction(value, case_id):
    require(isinstance(value, dict) and value.get("case_id") == case_id, "Extraction ID mismatch")
    for path, keys in OBJECT_FIELDS.items():
        item = at_path(value, path)
        require(isinstance(item, dict) and set(keys.split()) <= set(item),
                f"Extraction object fields missing: {path}")
    for path, keys in ARRAY_FIELDS.items():
        items = at_path(value, path)
        require(isinstance(items, list), f"Extraction array missing: {path}")
        require(all(isinstance(item, dict) and set(keys.split()) <= set(item) for item in items),
                f"Extraction array-item fields missing: {path}")
    require("patient_perspective" in value, "Missing patient_perspective")
    # No quotation matching, length restrictions or page-anchor content checks.
    # Fidelity, source anchors and patient attribution are reviewed by the LLM.


def validate_extraction_review(value):
    require(value.get("decision") in {"accept", "review", "exclude"}, "Invalid extraction decision")
    require(all(type(value.get(k)) is bool for k in (
        "single_patient", "thyroid_cancer", "faithful", "sufficient")), "Missing extraction flags")
    require(text(value.get("reason")) and isinstance(value.get("issues"), list),
            "Missing extraction review reason/issues")
    require(all(isinstance(i, dict) and text(i.get("path")) and text(i.get("reason"))
                for i in value["issues"]), "Invalid extraction issues")
    if value["decision"] == "accept":
        require(all(value[k] for k in ("single_patient", "thyroid_cancer", "faithful", "sufficient"))
                and not value["issues"], "Accept conflicts with extraction review")


def evidence(items):
    require(isinstance(items, list), "Evidence must be an array")
    require(all(isinstance(i, dict) and type(i.get("page")) is int and text(i.get("quote"))
                for i in items), "Evidence JSON structure invalid")


def sources(items):
    require(isinstance(items, list), "Medical sources must be an array")
    require(all(isinstance(i, dict) and i.get("source_type") in {"guideline", "article", "textbook"}
                and text(i.get("title")) and text(i.get("relevance")) for i in items),
            "Invalid source structure")


def validate_qa_item(item, case_id):
    require(isinstance(item, dict), "QA must be an object")
    category = item.get("category")
    require(category in CATEGORIES, "Invalid QA category")
    require(item.get("qa_id") == f"{case_id}-{category}_01", "Invalid QA ID")
    require(all(text(item.get(k)) for k in ("question", "reference_answer", "decision_time")),
            "QA required text missing")
    known = item.get("known_information")
    require(isinstance(known, list) and len(known) >= 2 and all(text(x) for x in known),
            "QA needs at least two known facts")
    evidence(item.get("known_information_evidence"))
    explanation = item.get("reference_answer_explanation")
    require(isinstance(explanation, dict)
            and all(text(explanation.get(k)) for k in ("rationale", "external_knowledge")),
            "Missing concise rationale or medical rule")
    for name in ("quoted_evidence", "inference_evidence"):
        evidence(explanation.get(name))
    sources(explanation.get("medical_knowledge_sources"))


def validate_qa(value, case_id):
    require(value.get("case_id") == case_id, "QA ID mismatch")
    require(isinstance(value.get("items"), list) and isinstance(value.get("skipped"), list),
            "QA items/skipped missing")
    seen = set()
    for item in value["items"]:
        validate_qa_item(item, case_id)
        category = item["category"]
        require(category not in seen, "At most one QA per category")
        seen.add(category)
    for row in value["skipped"]:
        require(isinstance(row, dict) and row.get("category") in CATEGORIES
                and row["category"] not in seen and text(row.get("reason")), "Invalid skipped category")
        seen.add(row["category"])
    require(seen == set(CATEGORIES), "Each category needs one QA or an explicit skip")


def validate_qa_review(value, items):
    rows = value.get("items")
    require(isinstance(rows, list), "Missing QA review items")
    expected = {item["qa_id"] for item in items}
    ids = [row.get("qa_id") for row in rows if isinstance(row, dict)]
    require(len(ids) == len(rows) == len(set(ids)) and set(ids) == expected,
            "QA review must cover every question once")
    for row in rows:
        require(all(type(row.get(k)) is bool for k in (*REVIEW_FLAGS, "retain"))
                and text(row.get("reason")), "Missing QA review flags/reason")
        require(row["retain"] == all(row[k] for k in REVIEW_FLAGS), "QA retain/flags conflict")
        evidence(row.get("verified_inference_evidence"))


def validate_answer(value):
    require(all(text(value.get(k)) for k in ("answer", "reasoning_process")),
            "Missing candidate answer or rationale")
    basis = value.get("evidence_basis")
    require(isinstance(basis, dict) and isinstance(basis.get("case_report_evidence"), list)
            and all(text(x) for x in basis["case_report_evidence"]), "Invalid case evidence")
    sources(basis.get("external_sources"))


def validate_evaluation(value):
    scores = value.get("dimension_scores")
    require(isinstance(scores, dict) and set(scores) == set(DIMENSIONS), "Exactly six dimensions")
    for name, row in scores.items():
        require(isinstance(row, dict) and type(row.get("score")) is int and 1 <= row["score"] <= 5
                and text(row.get("justification")), f"Invalid score/justification: {name}")
    mean = round(sum(row["score"] for row in scores.values()) / 6, 1)
    require(type(value.get("total_score")) in (int, float) and value["total_score"] == mean,
            "total_score must equal rounded six-dimension mean")


def validate_frozen_sample(settings, bundles, saved):
    """Keep the original draw; only selected content can invalidate validation."""
    require(isinstance(saved, dict) and set(saved) == {
        "population", "sample_size", "seed", "fingerprint", "case_ids",
    }, "Invalid frozen sample manifest")
    require(saved["sample_size"] == 40 and type(saved["seed"]) is int
            and saved["seed"] == settings["sample_seed"], "Frozen sample size/seed changed")
    population, chosen = saved["population"], saved["case_ids"]
    require(isinstance(population, list) and len(population) >= 40
            and all(isinstance(row, dict) and set(row) == {
                "case_id", "source_digest", "qa_digest",
            } and all(text(row[key]) for key in row) for row in population),
            "Invalid frozen sample population")
    original = {row["case_id"]: row for row in population}
    require(len(original) == len(population), "Duplicate frozen population case IDs")
    descriptor = {key: saved[key] for key in ("population", "sample_size", "seed")}
    require(saved["fingerprint"] == digest(descriptor), "Frozen sample manifest digest mismatch")
    require(isinstance(chosen, list) and len(chosen) == 40
            and all(text(case_id) and case_id in original for case_id in chosen)
            and len(set(chosen)) == 40, "Invalid frozen 40-case selection")
    expected = random.Random(saved["seed"]).sample([row["case_id"] for row in population], 40)
    require(chosen == expected, "Frozen selection differs from its original population/seed")
    by_id = {bundle["case_id"]: bundle for bundle in bundles}
    require(len(by_id) == len(bundles), "Duplicate current case IDs")
    for case_id in chosen:
        bundle = by_id.get(case_id)
        require(bundle is not None and bundle["status"] == "complete"
                and bool(bundle["qa_final"]["items"]),
                f"Frozen selected case unavailable: {case_id}; restore it before resuming")
        require(bundle["source_digest"] == original[case_id]["source_digest"]
                and digest(bundle["qa_final"]) == original[case_id]["qa_digest"],
                f"Frozen selected source/QA changed: {case_id}; archive before a new experiment")
    return saved


def sample_cases(settings, bundles):
    path = settings["output_dir"] / "sample_40_manifest.json"
    if path.is_file():
        manifest = validate_frozen_sample(settings, bundles, read_json(path))
        by_id = {bundle["case_id"]: bundle for bundle in bundles}
        say("[SAMPLE CACHE] Reuse original 40 reports; selected source/QA verified; no redraw")
        return [by_id[case_id] for case_id in manifest["case_ids"]]
    eligible = sorted((b for b in bundles if b["status"] == "complete" and b["qa_final"]["items"]),
                      key=lambda b: b["case_id"])
    require(len(eligible) >= 40, f"Only {len(eligible)} reports have retained QA; need exactly 40")
    population = [{"case_id": b["case_id"], "source_digest": b["source_digest"],
                   "qa_digest": digest(b["qa_final"])} for b in eligible]
    descriptor = {"population": population, "sample_size": 40, "seed": settings["sample_seed"]}
    fingerprint = digest(descriptor)
    chosen = random.Random(settings["sample_seed"]).sample([b["case_id"] for b in eligible], 40)
    manifest = {**descriptor, "fingerprint": fingerprint, "case_ids": chosen}
    save_json(path, manifest)
    by_id = {b["case_id"]: b for b in eligible}
    return [by_id[case_id] for case_id in chosen]
