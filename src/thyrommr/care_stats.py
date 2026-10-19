"""Offline English-language statistics for CARE pipeline case bundles."""
import json
import math
import os
import re
import statistics
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

from .care_runtime import load_settings, read_json, say
from .care_schema import EXAMINATION_CATEGORIES
from .care_exports import flatten

STAGES = ("P2", "P3", "P4", "P5", "P6", "P7", "P10")
DEMOGRAPHIC_FIELDS = (
    ("Sex", "sex"), ("Country/Region", "country_region"),
    ("Radiation Exposure", "radiation_exposure"), ("Medical History", "medical_history"),
    ("Family History", "family_history"), ("Lifestyle/Psychosocial", "lifestyle_psychosocial"),
)
AGE_BANDS = (("<18", 0, 18), ("18-29", 18, 30), ("30-39", 30, 40),
             ("40-49", 40, 50), ("50-59", 50, 60), ("60-69", 60, 70),
             ("70-79", 70, 80), ("80+", 80, math.inf))


def stages_of(bundle):
    stages = bundle.get("stages", {})
    return stages if isinstance(stages, dict) else {}


def scalar(value):
    if isinstance(value, dict) and "value" in value:
        return value.get("value")
    return value


def text(value, default="Not reported"):
    value = scalar(value)
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    value = str(value).strip()
    return default if not value or value.casefold() in {"not reported", "unknown", "n/a"} else value


def number(value):
    raw = text(value, "")
    if not raw:
        return None
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", raw)
    if match:
        return float(match.group(1))
    match = re.search(
        r"\b(\d+(?:\.\d+)?)\s*[- ]?\s*(years?|yrs?|y/?o|months?|mos?|year[- ]old)\b",
        raw, re.I)
    if not match:
        return None
    result = float(match.group(1))
    unit = (match.group(2) or "years").casefold()
    return result / 12 if unit.startswith("month") or unit.startswith("mo") else result


def stage_status(bundle, stage):
    value = stages_of(bundle).get(stage)
    if not isinstance(value, dict):
        return "missing"
    status = value.get("status")
    if status in {"complete", "skipped", "running", "failed"}:
        return status
    return "complete"


def final_diagnosis(record):
    diagnostic = record.get("diagnostic_assessment", {})
    if not isinstance(diagnostic, dict):
        return {}
    diagnosis = diagnostic.get("final_diagnosis", {})
    return diagnosis if isinstance(diagnosis, dict) else {}


def source_cases(settings):
    directory = settings["output_dir"] / "cases"
    paths = sorted(p for p in directory.glob("*.json") if p.is_file()) if directory.is_dir() else []
    cases, errors = [], []
    started = time.monotonic()
    total = len(paths)
    for index, path in enumerate(paths, 1):
        try:
            bundle = read_json(path)
            if not isinstance(bundle, dict) or not bundle.get("case_id"):
                raise ValueError("Expected a case bundle with case_id")
            record = stages_of(bundle).get("P2", {})
            if not isinstance(record, dict):
                record = {}
            export_path = settings["output_dir"] / "export_status" / f"{bundle['case_id']}.json"
            try:
                export_state = read_json(export_path) if export_path.is_file() else {}
                if not isinstance(export_state, dict):
                    export_state = {"status": "invalid", "error": "Export status must be a JSON object"}
            except Exception as exc:
                export_state = {"status": "invalid", "error": f"Cannot read export status: {exc}"}
            cases.append({"bundle": bundle, "record": record, "export_state": export_state})
        except Exception as exc:
            errors.append({"file": path.name, "error": str(exc)})
            say(f"[WARN] Cannot read {path.name}: {exc}")
        elapsed = time.monotonic() - started
        remaining = elapsed / index * (total - index) if index else 0
        say(f"Read cases {index}/{total}; errors {len(errors)}; "
            f"elapsed {elapsed:.0f}s; estimated remaining {remaining:.0f}s")
    return cases, errors


def case_core(case):
    bundle, record = case["bundle"], case["record"]
    info = record.get("patient_information", {})
    diagnostic = record.get("diagnostic_assessment", {})
    diagnosis = final_diagnosis(record)
    if not isinstance(info, dict):
        info = {}
    timeline = record.get("timeline", [])
    exams = examination_rows(case)
    subtype = text(diagnosis.get("subtype"))
    categories = sorted({row["examination_category"] for row in exams})
    return {
        "case_id": bundle.get("case_id", ""),
        "pdf_name": bundle.get("pdf_name", ""),
        "pipeline_status": bundle.get("status", "unknown"),
        "gate2_status": bundle.get("gate2", {}).get("status", "pending")
            if isinstance(bundle.get("gate2"), dict) else "pending",
        "rss": bundle.get("gate2", {}).get("rss")
            if isinstance(bundle.get("gate2"), dict) else None,
        "age_raw": text(info.get("age")),
        "age_years": number(info.get("age")),
        "sex": text(info.get("sex")),
        "country_region": text(info.get("country_region")),
        "subtype": subtype,
        "variant": text(diagnosis.get("variant")),
        "examination_categories": ", ".join(categories),
        "examination_category_count": len(categories),
        "examination_item_count": len(exams),
        "timeline_event_count": len(timeline) if isinstance(timeline, list) else 0,
        "clinical_finding_count": len(record.get("clinical_findings", []))
            if isinstance(record.get("clinical_findings"), list) else 0,
        "intervention_count": len(record.get("therapeutic_intervention", []))
            if isinstance(record.get("therapeutic_intervention"), list) else 0,
        "qa_candidates": len(stages_of(bundle).get("P6", {}).get("items", []))
            if isinstance(stages_of(bundle).get("P6"), dict)
            and isinstance(stages_of(bundle)["P6"].get("items"), list) else 0,
        "qa_retained": len(bundle.get("qa_final", {}).get("items", []))
            if isinstance(bundle.get("qa_final"), dict)
            and isinstance(bundle["qa_final"].get("items"), list) else 0,
        "export_status": case["export_state"].get("status", "not recorded"),
        **{f"{stage}_status": stage_status(bundle, stage) for stage in STAGES},
    }


def examination_rows(case):
    record = case["record"]
    diagnostic = record.get("diagnostic_assessment", {})
    if not isinstance(diagnostic, dict):
        return []
    mapping = (
        ("imaging", "Imaging"), ("cytology", "Cytology"),
        ("histopathology", "Histopathology"), ("immunohistochemistry", "Immunohistochemistry"),
        ("molecular", "Molecular"), ("laboratory", "Laboratory"),
    )
    rows = []
    for section, label in mapping:
        items = diagnostic.get(section, [])
        if not isinstance(items, list):
            continue
        for index, item in enumerate(items, 1):
            if not isinstance(item, dict):
                continue
            category = text(item.get("examination_category"), "Other")
            if category not in EXAMINATION_CATEGORIES:
                category = "Other"
            rows.append({
                "case_id": case["bundle"].get("case_id", ""),
                "pdf_name": case["bundle"].get("pdf_name", ""),
                "section": label,
                "item_number": index,
                "examination_category": category,
                "examination_name": text(item.get("modality") or item.get("test")
                                          or item.get("method") or item.get("specimen")
                                          or item.get("marker")),
                "phase": text(item.get("phase"), ""),
                "site": text(item.get("site"), ""),
                "findings_or_result": text(item.get("findings") or item.get("result")
                                           or item.get("interpretation"), ""),
            })
    return rows


def timeline_rows(case):
    rows = []
    timeline = case["record"].get("timeline", [])
    if not isinstance(timeline, list):
        return rows
    for item in timeline:
        if not isinstance(item, dict):
            continue
        rows.append({
            "case_id": case["bundle"].get("case_id", ""),
            "pdf_name": case["bundle"].get("pdf_name", ""),
            "order": item.get("order"),
            "time_point": text(item.get("time_point"), ""),
            "phase": text(item.get("phase"), ""),
            "event_kind": text(item.get("event_kind"), "Not specified"),
            "event": text(item.get("event"), ""),
        })
    return rows


def qa_rows(case):
    bundle = case["bundle"]
    stages = stages_of(bundle)
    candidates = stages.get("P6", {}).get("items", []) if isinstance(stages.get("P6"), dict) else []
    final = bundle.get("qa_final", {}).get("items", []) if isinstance(bundle.get("qa_final"), dict) else []
    candidates = candidates if isinstance(candidates, list) else []
    final = final if isinstance(final, list) else []
    retained = {x.get("qa_id") for x in final if isinstance(x, dict)}
    rows = []
    for item in candidates:
        if isinstance(item, dict):
            rows.append({
                "case_id": bundle.get("case_id", ""),
                "qa_id": item.get("qa_id", ""),
                "category": item.get("category", ""),
                "decision_point": item.get("decision_point", ""),
                "retained": item.get("qa_id") in retained,
                "question": item.get("question", ""),
                "reference_answer": item.get("reference_answer", ""),
            })
    return rows


def distribution_rows(counter, denominator, reported_denominator, label):
    rows = []
    for value, count in sorted(counter.items(), key=lambda pair: (-pair[1], str(pair[0]).casefold())):
        rows.append({
            "field": label, "value": value, "count": count,
            "pct_of_all_cases": count / denominator if denominator else 0,
            "pct_of_reported_cases": count / reported_denominator if reported_denominator else 0,
            "all_cases_denominator": denominator,
            "reported_cases_denominator": reported_denominator,
        })
    return rows


def summarize(cases, errors):
    core = [case_core(case) for case in cases]
    total = len(cases) + len(errors)
    usable = sum(bool(case["record"]) for case in cases)
    completed = sum(case["bundle"].get("status") == "complete" for case in cases)
    stage_rows, case_stage_rows = [], []
    for stage in STAGES:
        counts = Counter(stage_status(case["bundle"], stage) for case in cases)
        counts["missing"] += len(errors)
        for status in ("complete", "skipped", "running", "failed", "missing"):
            count = counts[status]
            stage_rows.append({
                "stage": stage, "status": status, "count": count,
                "pct_of_all_cases": count / total if total else 0,
                "denominator": total,
            })
    aggregation_started = time.monotonic()
    for index, case in enumerate(cases, 1):
        elapsed = time.monotonic() - aggregation_started
        remaining = elapsed / index * (len(cases) - index) if index else 0
        if index % 50 == 0 or index == len(cases):
            say(f"Aggregate cases {index}/{len(cases)}; elapsed {elapsed:.0f}s; "
                f"estimated remaining {remaining:.0f}s")
        bundle = case["bundle"]
        for stage in STAGES:
            case_stage_rows.append({"case_id": bundle.get("case_id", ""),
                                    "pdf_name": bundle.get("pdf_name", ""),
                                    "stage": stage, "status": stage_status(bundle, stage)})
    for error in errors:
        case_id = Path(error["file"]).stem
        for stage in STAGES:
            case_stage_rows.append({"case_id": case_id, "pdf_name": "",
                                    "stage": stage, "status": "unreadable"})

    cohort = [c for c in cases if c["record"]]
    cohort_n = len(cohort)
    subtype_cases = Counter()
    age_values, age_groups = [], Counter()
    demographic = defaultdict(Counter)
    case_exams, item_exams = Counter(), Counter()
    exams_all, events_all, qa_all = [], [], []
    timeline_counts = Counter()
    phase_counts, probe_counts, gate_counts = Counter(), Counter(), Counter()
    qa_category_counts, intervention_counts = Counter(), Counter()
    for case in cases:
        bundle, record = case["bundle"], case["record"]
        gate = bundle.get("gate2", {})
        gate_counts[gate.get("status", "pending") if isinstance(gate, dict) else "pending"] += 1
        probes = stages_of(bundle).get("P5", {}).get("probes", []) \
            if isinstance(stages_of(bundle).get("P5"), dict) else []
        probes = probes if isinstance(probes, list) else []
        for probe in probes:
            if isinstance(probe, dict):
                probe_counts[(probe.get("decision_point", "Unknown"),
                              probe.get("sufficient") is True)] += 1
        qa = qa_rows(case)
        qa_all.extend(qa)
        for item in qa:
            qa_category_counts[(item["category"], item["retained"])] += 1
        if not record:
            continue
        info = record.get("patient_information", {}) if isinstance(record, dict) else {}
        info = info if isinstance(info, dict) else {}
        diagnosis = final_diagnosis(record) if isinstance(record, dict) else {}
        for subtype in text(diagnosis.get("subtype")).split(","):
            subtype_cases[subtype.strip()] += 1
        for label, key in DEMOGRAPHIC_FIELDS:
            value = text(info.get(key))
            if key == "sex":
                value = {"m": "Male", "man": "Male", "male": "Male",
                         "f": "Female", "woman": "Female", "female": "Female"}.get(
                             value.casefold(), value)
            demographic[label][value] += 1
        age_raw = number(info.get("age"))
        if age_raw is not None:
            age_values.append(age_raw)
            age_groups[next((label for label, low, high in AGE_BANDS if low <= age_raw < high),
                            "Unclassified")] += 1
        else:
            age_groups["Not reported/Unparseable"] += 1
        exams = examination_rows(case)
        exams_all.extend(exams)
        for category in {item["examination_category"] for item in exams}:
            case_exams[category] += 1
        for item in exams:
            item_exams[item["examination_category"]] += 1
        events = timeline_rows(case)
        events_all.extend(events)
        timeline_counts[len(events)] += 1
        for item in events:
            phase_counts[item["phase"]] += 1
        interventions = record.get("therapeutic_intervention", []) if isinstance(record, dict) else []
        intervention_counts[len(interventions) if isinstance(interventions, list) else 0] += 1
    subtype_rows = []
    for subtype in sorted(subtype_cases, key=lambda x: (-subtype_cases[x], x.casefold())):
        count = subtype_cases[subtype]
        subtype_rows.append({
            "subtype": subtype, "case_count": count,
            "pct_of_cases_with_record": count / cohort_n if cohort_n else 0,
            "case_denominator": cohort_n,
            "note": "Multi-label subtype; a case may occur in multiple rows",
        })
    examination_case_rows = []
    examination_item_rows = []
    for category in ("Laboratory Testing", "Ultrasound", "CT", "MRI", "PET", "Pathology",
                     "Cytology", "Other"):
        examination_case_rows.append({
            "examination_category": category, "case_count": case_exams[category],
            "pct_of_cases_with_record": case_exams[category] / cohort_n if cohort_n else 0,
            "case_denominator": cohort_n,
        })
        examination_item_rows.append({
            "examination_category": category, "item_count": item_exams[category],
            "pct_of_all_examination_items": item_exams[category] / len(exams_all) if exams_all else 0,
            "item_denominator": len(exams_all),
        })
    age_reported = len(age_values)
    age_summary = [{
        "case_count_with_record": cohort_n,
        "age_reported_count": age_reported,
        "age_missing_or_unparseable_count": cohort_n - age_reported,
        "mean_age_years": statistics.mean(age_values) if age_values else None,
        "median_age_years": statistics.median(age_values) if age_values else None,
        "min_age_years": min(age_values) if age_values else None,
        "max_age_years": max(age_values) if age_values else None,
    }]
    all_rows = []
    for field, counts in demographic.items():
        reported = sum(v for k, v in counts.items() if k != "Not reported")
        all_rows.extend(distribution_rows(counts, cohort_n, reported, field))
    age_distribution = [{
        "field": "Age band (years)", "value": band, "count": count,
        "pct_of_all_cases": count / cohort_n if cohort_n else 0,
        "pct_of_reported_cases": count / age_reported if band != "Not reported/Unparseable"
            and age_reported else 0,
        "all_cases_denominator": cohort_n, "reported_cases_denominator": age_reported,
    } for band, count in sorted(age_groups.items(), key=lambda row: row[0])]
    subtype_case_details = []
    for case in cohort:
        for subtype in text(final_diagnosis(case["record"]).get("subtype")).split(","):
            subtype_case_details.append({"case_id": case["bundle"].get("case_id", ""),
                                         "pdf_name": case["bundle"].get("pdf_name", ""),
                                         "subtype": subtype.strip()})
    probe_rows = []
    for point in ("diagnosis", "treatment_decision", "prognosis"):
        available = sum(v for (p, _), v in probe_counts.items() if p == point)
        passed = probe_counts[(point, True)]
        failed = probe_counts[(point, False)]
        probe_rows.append({"decision_point": point, "passed_count": passed, "failed_count": failed,
                           "total_probes": available,
                           "pass_pct_of_available_probes": passed / available if available else 0,
                           "pct_of_case_cohort": passed / cohort_n if cohort_n else 0,
                           "case_cohort_denominator": cohort_n})
    cases_with_candidates = len({row["case_id"] for row in qa_all})
    cases_with_retained = len({row["case_id"] for row in qa_all if row["retained"]})
    overview = [
        {"metric": "case_bundles_read", "count": total, "denominator": total,
         "percentage": 1 if total else 0, "rate_per_case": None},
        {"metric": "case_bundle_read_errors", "count": len(errors), "denominator": total,
         "percentage": len(errors) / total if total else 0, "rate_per_case": None},
        {"metric": "cases_with_P2_record", "count": usable, "denominator": total,
         "percentage": usable / total if total else 0, "rate_per_case": None},
        {"metric": "pipeline_complete", "count": completed, "denominator": total,
         "percentage": completed / total if total else 0, "rate_per_case": None},
        {"metric": "pipeline_failed", "count": sum(c["bundle"].get("status") == "failed" for c in cases),
         "denominator": total,
         "percentage": sum(c["bundle"].get("status") == "failed" for c in cases) / total if total else 0,
         "rate_per_case": None},
        {"metric": "export_failed", "count": sum(c["export_state"].get("status") == "failed"
                                                  for c in cases),
         "denominator": total,
         "percentage": sum(c["export_state"].get("status") == "failed" for c in cases) / total
             if total else 0, "rate_per_case": None},
        {"metric": "Gate2_retain", "count": gate_counts["retain"], "denominator": total,
         "percentage": gate_counts["retain"] / total if total else 0, "rate_per_case": None},
        {"metric": "Gate2_review", "count": gate_counts["review"], "denominator": total,
         "percentage": gate_counts["review"] / total if total else 0, "rate_per_case": None},
        {"metric": "QA_candidates", "count": len(qa_all), "denominator": total,
         "percentage": cases_with_candidates / total if total else 0, "rate_per_case": len(qa_all) / total if total else 0},
        {"metric": "QA_retained", "count": sum(row["retained"] for row in qa_all), "denominator": total,
         "percentage": cases_with_retained / total if total else 0,
         "rate_per_case": sum(row["retained"] for row in qa_all) / total if total else 0},
        {"metric": "clinical_timeline_events", "count": len(events_all), "denominator": cohort_n,
         "percentage": None, "rate_per_case": len(events_all) / cohort_n if cohort_n else 0},
        {"metric": "examination_items", "count": len(exams_all), "denominator": cohort_n,
         "percentage": None, "rate_per_case": len(exams_all) / cohort_n if cohort_n else 0},
    ]
    overview_meta = [
        {"item": "generated_at_utc", "value": datetime.now(timezone.utc).isoformat()},
        {"item": "source_directory", "value": str(settings["output_dir"] / "cases")},
        {"item": "case_denominator", "value": total},
        {"item": "record_denominator", "value": cohort_n},
        {"item": "percentage_scale", "value": "0-1; Excel cells formatted as percent"},
        {"item": "subtype_denominator", "value": "Cases with P2 record; multiple subtype labels count once per subtype"},
        {"item": "examination_case_denominator", "value": "Cases with P2 record; each category counted once per case"},
        {"item": "examination_item_denominator", "value": "All normalized examination entries across six P2 sections"},
        {"item": "age_unit", "value": "Years; values only parsed from explicit numeric age with a unit or scalar"},
    ]
    detailed_errors = [{"error_type": "case_bundle_read", **row} for row in errors]
    detailed_errors.extend({
        "error_type": "case_export",
        "file": f"{case['bundle'].get('case_id', '')}.json",
        "error": case["export_state"].get("error", ""),
        "status": case["export_state"].get("status", ""),
    } for case in cases if case["export_state"].get("status") in {"failed", "invalid"})
    return {
        "overview": overview, "overview_meta": overview_meta, "cases": core,
        "subtype_distribution": subtype_rows, "subtype_case_details": subtype_case_details,
        "exam_case_distribution": examination_case_rows, "exam_item_distribution": examination_item_rows,
        "examinations": exams_all, "demographics": all_rows, "age_summary": age_summary,
        "age_distribution": age_distribution, "timeline_distribution": distribution_rows(
            timeline_counts, cohort_n, cohort_n, "Timeline events per case"),
        "timeline_phase_distribution": distribution_rows(
            phase_counts, len(events_all), len(events_all), "Timeline phase"),
        "timelines": events_all, "intervention_distribution": distribution_rows(
            intervention_counts, cohort_n, cohort_n, "Interventions per case"),
        "stage_summary": stage_rows, "case_stage_status": case_stage_rows,
        "gate2_distribution": distribution_rows(gate_counts, total, total, "Gate 2 status"),
        "probe_summary": probe_rows, "qa_category_summary": [
            {"category": category, "retained": retained, "count": count,
             "pct_of_all_QA_candidates": count / len(qa_all) if qa_all else 0}
            for (category, retained), count in sorted(qa_category_counts.items())
        ],
        "qa_items": qa_all,
        "file_errors": detailed_errors,
    }


def write_workbook(path, sheets):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets.items():
        sheet = book.create_sheet(title[:31])
        headers = list(dict.fromkeys(key for row in rows for key in row)) if rows else ["status"]
        expanded = []
        for row in rows:
            values = {}
            for key in headers:
                value = row.get(key)
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False, sort_keys=True)
                if value is None:
                    value = ""
                values[key] = value
            parts = max([1] + [(len(v) + 29999) // 30000
                                for v in values.values() if isinstance(v, str)])
            for part in range(parts):
                fragment = {key: (value[part * 30000:(part + 1) * 30000]
                                  if isinstance(value, str) and len(value) > 30000 else value)
                            for key, value in values.items()}
                if parts > 1:
                    fragment.update(cell_part=part + 1, cell_parts=parts)
                expanded.append(fragment)
        if expanded:
            if any("cell_part" in row for row in expanded):
                for name in ("cell_part", "cell_parts"):
                    if name not in headers:
                        headers.append(name)
        sheet.append(headers)
        if expanded:
            for row in expanded:
                sheet.append([row.get(key, "") for key in headers])
        sheet.freeze_panes = "A2"
        if sheet.max_row > 1:
            sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="24536B")
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                if str(headers[cell.column - 1]).startswith("pct_") or str(headers[cell.column - 1]) in {
                        "percentage", "pct_of_all_cases", "pct_of_reported_cases",
                        "pct_of_cases_with_record", "pct_of_all_examination_items",
                        "pass_pct_of_available_probes", "case_percentage"}:
                    cell.number_format = "0.00%"
        for col, header in enumerate(headers, 1):
            width = min(48, max(14, len(str(header)) + 2))
            sheet.column_dimensions[get_column_letter(col)].width = width
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.xlsx")
    try:
        book.save(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def export_statistics(settings, data):
    out = settings["stats_dir"]
    out.mkdir(parents=True, exist_ok=True)
    care_fields = []
    for case in data["_source_cases"]:
        if not case["record"]:
            continue
        for item in flatten(case["record"]):
            care_fields.append({"case_id": case["bundle"].get("case_id", ""),
                                "field": item["field"], "value": item["value"]})
    workbooks = [
        ("01_overview.xlsx", {
            "Overview": data["overview"], "Definitions": data["overview_meta"],
            "File_Errors": data["file_errors"],
        }),
        ("02_subtype_examinations.xlsx", {
            "Subtype_Distribution": data["subtype_distribution"],
            "Subtype_Cases": data["subtype_case_details"],
            "Exam_Cases": data["exam_case_distribution"],
            "Exam_Items": data["exam_item_distribution"],
            "Exam_Item_Details": data["examinations"],
        }),
        ("03_demographics.xlsx", {
            "Age_Summary": data["age_summary"],
            "Age_Distribution": data["age_distribution"],
            "Demographic_Distribution": data["demographics"],
        }),
        ("04_clinical_course.xlsx", {
            "Events_Per_Case": data["timeline_distribution"],
            "Event_Phase": data["timeline_phase_distribution"],
            "Timeline_Events": data["timelines"],
            "Interventions_Per_Case": data["intervention_distribution"],
        }),
        ("05_stage_and_QA.xlsx", {
            "Stage_Summary": data["stage_summary"],
            "Case_Stage_Status": data["case_stage_status"],
            "Gate2_Distribution": data["gate2_distribution"],
            "P5_Probe_Summary": data["probe_summary"],
            "QA_Category_Summary": data["qa_category_summary"],
            "QA_Items": data["qa_items"],
        }),
        ("06_merged_dataset.xlsx", {
            "Cases": data["cases"], "CARE_Fields": care_fields,
            "Examination_Items": data["examinations"],
            "Timeline_Events": data["timelines"], "QA_Items": data["qa_items"],
        }),
    ]
    started = time.monotonic()
    for index, (name, sheets) in enumerate(workbooks, 1):
        write_workbook(out / name, sheets)
        elapsed = time.monotonic() - started
        remaining = elapsed / index * (len(workbooks) - index)
        say(f"Write workbooks {index}/{len(workbooks)}; elapsed {elapsed:.0f}s; "
            f"estimated remaining {remaining:.0f}s")
    say(f"Statistics workbooks written: {out}")


def run_summary(start=None):
    settings = load_settings(start)
    cases, errors = source_cases(settings)
    data = summarize(cases, errors)
    data["_source_cases"] = cases
    export_statistics(settings, data)
