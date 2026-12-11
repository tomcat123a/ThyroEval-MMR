"""Deterministic structural tolerance; never reconstruct missing clinical facts."""
from __future__ import annotations

from copy import deepcopy

POLICY_VERSION = "aux_fields_and_per_question_v1"
CORE_ITEM_FIELDS = {
    "clinical_findings": {"finding"},
    "timeline": {"order", "time_point", "event"},
    "diagnostic_assessment.imaging": {"modality", "findings"},
    "diagnostic_assessment.cytology": {"specimen", "findings"},
    "diagnostic_assessment.histopathology": {"specimen", "findings"},
    "diagnostic_assessment.immunohistochemistry": {"marker", "result"},
    "diagnostic_assessment.molecular": {"test", "result"},
    "diagnostic_assessment.laboratory": {"test", "value"},
    "diagnostic_assessment.diagnostic_impressions": {"impression"},
    "diagnostic_assessment.differential_diagnosis": {"entity"},
    "diagnostic_assessment.diagnostic_challenges": {"challenge"},
    "therapeutic_intervention": {"type", "detail"},
    "follow_up_and_outcomes.outcomes": {"assessment", "result"},
    "source_inconsistencies": {"issue", "statement_1", "statement_2"},
}


def issue(stage, path, action, reason, original=None, replacement=None, qa_id=""):
    return {
        "stage": stage, "path": path, "action": action, "reason": reason,
        "original_value": deepcopy(original), "replacement": deepcopy(replacement),
        "qa_id": qa_id,
    }


def normalize_extraction(raw):
    from .v3_data import ARRAY_FIELDS, OBJECT_FIELDS, require

    record, issues = deepcopy(raw), []
    require(isinstance(record, dict), "Extraction must be an object")
    for path in ("patient_information", "diagnostic_assessment"):
        require(isinstance(record.get(path), dict), f"Extraction core object missing: {path}")
    diagnosis = record["diagnostic_assessment"].get("final_diagnosis")
    require(isinstance(diagnosis, dict) and "subtype" in diagnosis,
            "Extraction core final_diagnosis/subtype missing")

    def put(parent, name, default, path):
        if name not in parent:
            parent[name] = deepcopy(default)
            issues.append(issue(
                "extraction", path, "filled_missing",
                "Model omitted field; placeholder is not a verified absence in the article.",
                replacement=default,
            ))

    def object_at(path):
        parent = record
        parts = path.split(".")
        for index, name in enumerate(parts):
            current = ".".join(parts[:index + 1])
            put(parent, name, {}, current)
            require(isinstance(parent[name], dict), f"Extraction object invalid: {current}")
            parent = parent[name]
        return parent

    for path, keys in OBJECT_FIELDS.items():
        parent = object_at(path)
        for name in keys.split():
            if f"{path}.{name}" not in ARRAY_FIELDS:
                put(parent, name, "not reported", f"{path}.{name}")
    for path, keys in ARRAY_FIELDS.items():
        parent_path, _, name = path.rpartition(".")
        parent = object_at(parent_path) if parent_path else record
        put(parent, name, [], path)
        items = parent[name]
        require(isinstance(items, list), f"Extraction array invalid: {path}")
        for index, item in enumerate(items):
            require(isinstance(item, dict), f"Extraction item invalid: {path}[{index}]")
            for field in keys.split():
                if field in CORE_ITEM_FIELDS[path]:
                    require(field in item, f"Extraction core field missing: {path}[{index}].{field}")
                else:
                    default = {"phase": "unspecified", "examination_category": "Other",
                               "from_figure": None}.get(field, "not reported")
                    put(item, field, default, f"{path}[{index}].{field}")
    put(record, "patient_perspective", "not reported", "patient_perspective")
    return record, issues


def normalize_qa(raw):
    from .v3_data import CATEGORIES, require, text, validate_qa_item

    qa, issues = deepcopy(raw), []
    require(isinstance(qa, dict) and isinstance(qa.get("items"), list),
            "QA root/items must be an object/array")
    valid, categories, ids = [], set(), set()
    for index, item in enumerate(qa["items"]):
        try:
            validate_qa_item(item, qa.get("case_id"))
            require(item["category"] not in categories and item["qa_id"] not in ids,
                    "Duplicate category/QA ID; first structurally valid question retained")
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            issues.append(issue(
                "qa", f"items[{index}]", "rejected_item", str(exc), item,
                qa_id=item.get("qa_id", "") if isinstance(item, dict) else "",
            ))
            continue
        valid.append(item)
        categories.add(item["category"])
        ids.add(item["qa_id"])
    original_skipped = qa.get("skipped")
    if not isinstance(original_skipped, list):
        issues.append(issue("qa", "skipped", "replaced_skip_list",
                            "Missing/invalid skipped list; category gaps recorded locally.",
                            original_skipped, []))
        original_skipped = []
    skipped = []
    for index, row in enumerate(original_skipped):
        if (not isinstance(row, dict) or row.get("category") not in CATEGORIES
                or row["category"] in categories or not text(row.get("reason"))):
            issues.append(issue("qa", f"skipped[{index}]", "rejected_skip",
                                "Invalid or conflicting category skip.", row))
            continue
        skipped.append(row)
        categories.add(row["category"])
    for category in CATEGORIES:
        if category not in categories:
            row = {
                "category": category,
                "reason": "No structurally usable QA supplied; manual review required.",
            }
            skipped.append(row)
            issues.append(issue("qa", f"skipped.{category}", "added_skip",
                                "Category unrepresented after per-question validation.",
                                replacement=row))
    qa.update(items=valid, skipped=skipped)
    return qa, issues


def normalize_result(kind, raw):
    if kind == "extraction":
        return normalize_extraction(raw)
    if kind == "qa":
        return normalize_qa(raw)
    return raw, []
