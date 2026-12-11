"""Transparent descriptive metrics; no clinical inference or source-text matching."""
from __future__ import annotations

import math
import json
import re
import statistics
from collections import Counter, defaultdict

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import ARRAY_FIELDS, OBJECT_FIELDS

LABELS = ("Ultrasound", "CT", "MRI", "PET", "Cytology", "Pathology",
          "Laboratory Testing", "Other", "Missing", "Unknown")
PHASES = ("pre-treatment", "intra-operative", "post-treatment", "unspecified", "Unknown")
EXAM_ARRAYS = ("imaging", "cytology", "histopathology", "immunohistochemistry",
               "molecular", "laboratory")
MISSING = {"", "not reported", "unknown", "unspecified", "not available", "n/a", "null", "none"}


def unwrap(value):
    while isinstance(value, dict) and "value" in value and set(value) <= {"value", "src"}:
        value = value["value"]
    return value


def present(value):
    value = unwrap(value)
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().casefold() not in MISSING
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def text(value):
    value = unwrap(value)
    return str(value).strip() if present(value) else "Not reported"


def percentage(numerator, denominator):
    return round(100 * numerator / denominator, 3) if denominator else None


def numeric_summary(values):
    values = [v for v in values if isinstance(v, (int, float)) and math.isfinite(v)]
    if not values:
        return dict(n=0, mean=None, sd=None, median=None, q1=None, q3=None, minimum=None, maximum=None)
    ordered = sorted(values)

    def quantile(q):
        position = (len(ordered) - 1) * q
        low, high = math.floor(position), math.ceil(position)
        return ordered[low] + (ordered[high] - ordered[low]) * (position - low)

    return {
        "n": len(values), "mean": round(statistics.mean(values), 3),
        "sd": round(statistics.stdev(values), 3) if len(values) > 1 else None,
        "median": round(statistics.median(values), 3),
        "q1": round(quantile(.25), 3), "q3": round(quantile(.75), 3),
        "minimum": min(values), "maximum": max(values),
    }


def age_years(raw):
    raw = unwrap(raw)
    if not present(raw) or isinstance(raw, bool):
        return None, "missing"
    match = re.fullmatch(
        r"\s*(\d+(?:\.\d+)?)\s*(?:[- ]?(years?|yrs?|y|months?|mos?|days?)"
        r"(?:[- ]old)?)?\s*", str(raw), re.IGNORECASE,
    )
    if not match:
        return None, "unparsed"
    number, unit = float(match[1]), (match[2] or "years").lower()
    if unit.startswith(("month", "mo")):
        number /= 12
    elif unit.startswith("day"):
        number /= 365.25
    return (round(number, 4), "parsed") if 0 <= number <= 120 else (None, "out_of_range")


def sex_label(raw):
    value = text(raw).casefold()
    if value in {"female", "f", "woman", "girl"}:
        return "Female"
    if value in {"male", "m", "man", "boy"}:
        return "Male"
    return "Not reported" if value == "not reported" else "Other/Unparsed"


def exam_label(raw):
    if not present(raw):
        return "Missing"
    key = re.sub(r"[^a-z0-9]", "", text(raw).casefold())
    aliases = {
        "ultrasound": "Ultrasound", "ultrasounf": "Ultrasound", "ultrasonography": "Ultrasound",
        "sonography": "Ultrasound", "us": "Ultrasound", "ct": "CT",
        "computedtomography": "CT", "mri": "MRI", "magneticresonanceimaging": "MRI",
        "pet": "PET", "petct": "PET", "cytology": "Cytology",
        "pathology": "Pathology", "histopathology": "Pathology",
        "laboratorytesting": "Laboratory Testing", "laboratorytests": "Laboratory Testing",
        "laboratorytest": "Laboratory Testing", "other": "Other",
    }
    return aliases.get(key, "Unknown")


def phase_label(raw):
    value = text(raw).lower().replace("_", "-")
    return value if value in PHASES else ("unspecified" if value == "not reported" else "Unknown")


def observations(row):
    record = row["record"]
    assessment = record.get("diagnostic_assessment") or {}
    exams = []
    for section in EXAM_ARRAYS:
        values = assessment.get(section, [])
        if not isinstance(values, list):
            continue
        for index, item in enumerate(values):
            if not isinstance(item, dict):
                continue
            raw = item.get("examination_category")
            name = next((text(item.get(k)) for k in ("modality", "test", "marker", "specimen")
                         if present(item.get(k))), "Not reported")
            exams.append({
                "case_id": row["case_id"], "pdf_name": row["pdf_name"], "rss": row["rss"],
                "path": f"diagnostic_assessment.{section}[{index}]", "section": section,
                "name": name, "raw_category": unwrap(raw), "category": exam_label(raw),
                "phase": phase_label(item.get("phase")), "record": item,
            })
    events = []
    for index, item in enumerate(record.get("timeline", []) or []):
        if isinstance(item, dict):
            events.append({
                "case_id": row["case_id"], "pdf_name": row["pdf_name"],
                "path": f"timeline[{index}]", "order": item.get("order"),
                "phase": phase_label(item.get("phase")), "time_point": unwrap(item.get("time_point")),
                "raw_phase": unwrap(item.get("phase")),
                "event": unwrap(item.get("event")),
                "event_type": text(item.get("event_type", item.get("type"))),
            })
    return exams, events


def report_record(row, exams, events):
    record = row["record"]
    patient = record.get("patient_information") or {}
    diagnosis = (record.get("diagnostic_assessment") or {}).get("final_diagnosis") or {}
    staging = (record.get("diagnostic_assessment") or {}).get("staging_and_risk") or {}
    age, age_status = age_years(patient.get("age"))
    counts = Counter(exam["category"] for exam in exams)
    phases = Counter(event["phase"] for event in events)
    output = {
        "case_id": row["case_id"], "pdf_name": row["pdf_name"], "rss": row["rss"],
        "extraction_review_decision": row["extraction_review_decision"],
        "qa_eligible": row["rss"] >= 6 and row["extraction_review_decision"] == "accept",
        "faithful": row["faithful"], "audit_round": row["audit_round"],
        "age_raw": unwrap(patient.get("age")), "age_years": age, "age_parse_status": age_status,
        "sex_raw": unwrap(patient.get("sex")), "sex": sex_label(patient.get("sex")),
        "country": text(patient.get("country_region")),
        "year": text((record.get("article") or {}).get("year")),
        "subtype": text(diagnosis.get("subtype")), "variant": text(diagnosis.get("variant")),
        "tnm": text(staging.get("tnm")), "stage": text(staging.get("stage")),
        "risk_category": text(staging.get("risk_category")),
        "follow_up_duration": text((record.get("follow_up_and_outcomes") or {}).get("follow_up_duration")),
        "timeline_events": len(events), "examination_records": len(exams),
        "examination_categories_present": sum(counts[label] > 0 for label in LABELS[:8]),
        "qa_count": row["qa_count"],
    }
    output["age_group"] = (
        "Not parsed" if age is None else "<18" if age < 18 else "18-39" if age < 40
        else "40-59" if age < 60 else "60-79" if age < 80 else ">=80"
    )
    for label in LABELS:
        output[f"exam_{label.lower().replace(' ', '_')}_count"] = counts[label]
    for phase in PHASES:
        output[f"timeline_{phase.lower().replace('-', '_')}_count"] = phases[phase]
    for section in ("clinical_findings", "therapeutic_intervention", "source_inconsistencies"):
        values = record.get(section)
        output[f"{section}_count"] = len(values) if isinstance(values, list) else 0
    return output


def category_counts(records, observations_list, field, labels=()):
    n = len(records)
    totals = Counter(item[field] for item in observations_list)
    by_case = defaultdict(Counter)
    for item in observations_list:
        by_case[item["case_id"]][item[field]] += 1
    output = []
    for label in sorted(set(labels) | set(totals)):
        counts = [by_case[row["case_id"]][label] for row in records]
        reports = sum(value > 0 for value in counts)
        output.append({
            "category": label, "records": totals[label], "reports_with_category": reports,
            "cohort_reports": n, "pct_reports": percentage(reports, n),
            "all_records": len(observations_list), "pct_records": percentage(totals[label], len(observations_list)),
            "mean_records_per_report": round(totals[label] / n, 3) if n else None,
            "mean_records_per_positive_report": round(totals[label] / reports, 3) if reports else None,
            "median_records_per_report": statistics.median(counts) if counts else None,
            "max_records_per_report": max(counts) if counts else None,
        })
    return output


def categorical(records, fields):
    rows = []
    for field in fields:
        counter = Counter(text(record.get(field)) for record in records)
        for label, count in sorted(counter.items()):
            rows.append({"field": field, "category": label, "reports": count,
                         "cohort_reports": len(records), "pct_reports": percentage(count, len(records))})
    return rows


def field_values(record):
    result = defaultdict(list)

    def walk(value, path):
        if isinstance(value, dict) and "value" in value and set(value) <= {"value", "src"}:
            result[path].append(value["value"])
        elif isinstance(value, dict):
            for key, child in value.items():
                if key != "src":
                    walk(child, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            result[path].append(value)
            for child in value:
                walk(child, path + "[]")
        else:
            result[path].append(value)

    walk(record, "")
    return result


def completeness(source_rows):
    expected = {f"{base}.{name}" for base, fields in OBJECT_FIELDS.items() for name in fields.split()}
    expected |= {base for base in ARRAY_FIELDS}
    expected |= {f"{base}[].{name}" for base, fields in ARRAY_FIELDS.items() for name in fields.split()}
    expected.add("patient_perspective")
    values = [field_values(row["record"]) for row in source_rows]
    fields = expected | set().union(*(set(value) for value in values))
    result = []
    for field in sorted(fields):
        observed = [item for record in values for item in record.get(field, [])]
        reported = sum(any(present(item) for item in record.get(field, [])) for record in values)
        result.append({
            "field": field, "cohort_reports": len(values),
            "reports_with_field": sum(field in record for record in values),
            "reports_with_reported_value": reported,
            "pct_reports_with_reported_value": percentage(reported, len(values)),
            "observations": len(observed), "reported_observations": sum(present(item) for item in observed),
            "missing_observations": sum(not present(item) for item in observed),
        })
    return result


def subtype_counts(source_rows):
    """Count full reported subtype values once per RSS-qualified report."""
    values = []
    for row in source_rows:
        diagnosis = (row["record"].get("diagnostic_assessment") or {}).get("final_diagnosis") or {}
        raw = unwrap(diagnosis.get("subtype"))
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            value = "Not reported"
        elif isinstance(raw, (dict, list)):
            value = json.dumps(raw, ensure_ascii=False, sort_keys=True)
        else:
            value = str(raw).strip()
        values.append(value)
    return [{"subtype": value, "report_count": count}
            for value, count in sorted(Counter(values).items())]


def timeline_phase_counts(records, events):
    """Use actual phase values, not the normalized phase buckets."""
    actual = []
    for event in events:
        raw = event["raw_phase"]
        phase = str(raw).strip() if raw is not None and str(raw).strip() else "Missing"
        actual.append({"case_id": event["case_id"], "phase": phase})
    labels = PHASES[:4]
    summary = []
    for row in category_counts(records, actual, "phase", labels):
        summary.append({
            "phase": row["category"], "total_events": row["records"],
            "cohort_reports": row["cohort_reports"],
            "mean_events_per_report": row["mean_records_per_report"],
            "reports_with_phase": row["reports_with_category"],
            "pct_reports": row["pct_reports"], "pct_events": row["pct_records"],
            "median_events_per_report": row["median_records_per_report"],
            "max_events_per_report": row["max_records_per_report"],
        })
    counts = Counter((event["case_id"], event["phase"]) for event in actual)
    details = [{
        "case_id": record["case_id"], "pdf_name": record["pdf_name"], "rss": record["rss"],
        "phase": phase["phase"], "event_count": counts[record["case_id"], phase["phase"]],
    } for record in records for phase in summary]
    return summary, details
