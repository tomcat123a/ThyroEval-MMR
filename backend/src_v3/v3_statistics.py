"""Offline RSS/clinical tables and their consolidated multi-sheet XLSX workbook."""
from __future__ import annotations

import csv
import io
import json
import time
from collections import Counter

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import atomic_text, pipeline_lock, save_json, say
from .v3_rss import COMPONENTS
from .v3_stats_input import inventory, load_stats_settings
from .v3_stats_metrics import (
    LABELS, PHASES, categorical, category_counts, completeness, numeric_summary,
    observations, percentage, report_record, text, subtype_counts, timeline_phase_counts,
)
from .v3_stats_workbook import write_workbook
from .v3_stats_validation import validation_tables


def write_table(output, name, rows, fields=None, *, tables):
    if fields is None:
        fields = list(dict.fromkeys(key for row in rows for key in row))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields or ["no_records"])
    writer.writeheader()
    for row in rows:
        writer.writerow({
            field: json.dumps(row[field], ensure_ascii=False, allow_nan=False)
            if isinstance(row.get(field), (dict, list))
            else str(row[field]).lower() if isinstance(row.get(field), bool)
            else row.get(field, "")
            for field in fields
        })
    atomic_text(output / "csv" / f"{name}.csv", "\ufeff" + buffer.getvalue())
    save_json(output / "json" / f"{name}.json", rows)
    tables[name] = (rows, fields)


def rss_tables(output, rows, tables):
    scored = [row for row in rows if row["rss"] is not None]
    counts = Counter(row["rss"] for row in scored)
    distribution = [{
        "score": score, "reports": counts[score],
        "scored_reports": len(scored), "admitted_reports": len(rows),
        "pct_scored_reports": percentage(counts[score], len(scored)),
        "pct_admitted_reports": percentage(counts[score], len(rows)),
    } for score in range(11)]
    distribution.append({
        "score": "Not scored", "reports": len(rows) - len(scored),
        "scored_reports": len(scored), "admitted_reports": len(rows),
        "pct_scored_reports": None, "pct_admitted_reports": percentage(len(rows) - len(scored), len(rows)),
    })
    write_table(output, "rss_distribution", distribution, tables=tables)
    details = [{key: row[key] for key in (
        "case_id", "pdf_name", "rss", "score_status", "record_status", "snapshot_origin",
        "extraction_review_decision", "faithful", "audit_round", "status", "qa_count",
    )} | {
        "rss_pass": row["rss"] >= 6 if row["rss"] is not None else None,
        "qa_eligible": row["rss"] >= 6 and row["extraction_review_decision"] == "accept"
        if row["rss"] is not None else None,
        **{component: row.get("components", {}).get(component) for component in COMPONENTS},
    } for row in rows]
    write_table(output, "rss_per_report", details, tables=tables)
    components = []
    for component in COMPONENTS:
        values = [row.get("components", {}).get(component) for row in scored]
        for value in (0, 1, 2, "Not available"):
            count = sum(item == value for item in values) if isinstance(value, int) else sum(
                item not in (0, 1, 2) for item in values)
            components.append({
                "component": component, "score": value, "reports": count,
                "scored_reports": len(scored), "pct_scored_reports": percentage(count, len(scored)),
            })
    write_table(output, "rss_component_distribution", components, tables=tables)


def cohort_tables(output, name, source_rows, tables):
    records, exams, events = [], [], []
    for row in source_rows:
        case_exams, case_events = observations(row)
        records.append(report_record(row, case_exams, case_events))
        exams.extend(case_exams)
        events.extend(case_events)
    numeric_fields = (
        "age_years", "timeline_events", "examination_records", "examination_categories_present",
        "clinical_findings_count", "therapeutic_intervention_count", "source_inconsistencies_count",
        "qa_count", *[f"exam_{label.lower().replace(' ', '_')}_count" for label in LABELS],
    )
    metrics = [{"metric": field, "cohort_reports": len(records),
                **numeric_summary([row[field] for row in records])} for field in numeric_fields]
    write_table(output, name + "_per_report", records, tables=tables)
    write_table(output, name + "_numeric_summary", metrics, tables=tables)
    write_table(output, name + "_baseline_categories", categorical(records, (
        "sex", "age_group", "age_parse_status", "country", "year", "subtype", "variant",
        "tnm", "stage", "risk_category", "follow_up_duration", "extraction_review_decision",
    )), tables=tables)
    write_table(output, name + "_examination_categories", category_counts(records, exams, "category", LABELS), tables=tables)
    write_table(output, name + "_examination_sections", category_counts(records, exams, "section"), tables=tables)
    write_table(output, name + "_examination_phases", category_counts(records, exams, "phase", PHASES), tables=tables)
    write_table(output, name + "_examination_details", exams, tables=tables)
    write_table(output, name + "_timeline_phases", category_counts(records, events, "phase", PHASES), tables=tables)
    write_table(output, name + "_timeline_event_types", category_counts(records, events, "event_type"), tables=tables)
    write_table(output, name + "_timeline_details", events, tables=tables)
    write_table(output, name + "_field_completeness", completeness(source_rows), tables=tables)
    if name == "rss_pass":
        write_table(output, "rss_pass_subtype_counts", subtype_counts(source_rows),
                    ["subtype", "report_count"], tables=tables)
        phase_summary, phase_details = timeline_phase_counts(records, events)
        write_table(output, "rss_pass_timeline_phase_summary", phase_summary, tables=tables)
        write_table(output, "rss_pass_timeline_phase_per_case", phase_details,
                    ["case_id", "pdf_name", "rss", "phase", "event_count"], tables=tables)
    treatments = [
        {"case_id": row["case_id"], "type": text(item.get("type"))}
        for row in source_rows for item in row["record"].get("therapeutic_intervention", [])
        if isinstance(item, dict)
    ]
    write_table(output, name + "_treatment_types", category_counts(records, treatments, "type"), tables=tables)
    count_distribution = []
    for field in ("examination_records", "timeline_events"):
        counter = Counter(record[field] for record in records)
        for count, reports in sorted(counter.items()):
            count_distribution.append({
                "metric": field, "count_per_report": count, "reports": reports,
                "cohort_reports": len(records), "pct_reports": percentage(reports, len(records)),
            })
    write_table(output, name + "_count_distribution", count_distribution, tables=tables)
    cross = Counter((exam["category"], exam["phase"]) for exam in exams)
    cross_rows = []
    for (category, phase), count in sorted(cross.items()):
        positive = len({item["case_id"] for item in exams
                        if item["category"] == category and item["phase"] == phase})
        cross_rows.append({
            "category": category, "phase": phase, "records": count,
            "reports_with_combination": positive,
            "pct_reports": percentage(positive, len(records)), "pct_records": percentage(count, len(exams)),
        })
    write_table(output, name + "_examination_category_phase", cross_rows, tables=tables)
    say(f"[STAT cohort] {name}: reports={len(records)} exams={len(exams)} timeline_events={len(events)}")
    return {"reports": len(records), "examination_records": len(exams),
            "timeline_events": len(events), "numeric_summary": metrics}


def run(settings):
    output = settings["statistics_dir"]
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    rows, warnings = inventory(settings)
    tables = {}
    rss_tables(output, rows, tables)
    scored = [row for row in rows if row["rss"] is not None]
    passed = [row for row in scored if row["rss"] >= 6]
    clinical = [row for row in passed if row["record"] is not None]
    eligible = [row for row in clinical if row["extraction_review_decision"] == "accept"]
    cohort_summaries = {}
    for name, cohort in (("rss_pass", clinical), ("qa_eligible", eligible)):
        cohort_summaries[name] = cohort_tables(output, name, cohort, tables)
    validation_summary = validation_tables(settings, output, tables, warnings, write_table)
    summary = {
        "started_at": started_at, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "admitted_reports": len(rows), "scored_reports": len(scored),
        "unscored_reports": len(rows) - len(scored), "rss_threshold": 6,
        "rss_pass_reports": len(passed), "rss_below_threshold_reports": len(scored) - len(passed),
        "rss_pass_pct_scored": percentage(len(passed), len(scored)),
        "rss_pass_pct_admitted": percentage(len(passed), len(rows)),
        "rss_numeric_summary": numeric_summary([row["rss"] for row in scored]),
        "rss_pass_with_available_final_extraction": len(clinical),
        "rss_pass_missing_final_extraction": len(passed) - len(clinical),
        "rss_pass_review_decisions": dict(Counter(row["extraction_review_decision"] for row in passed)),
        "rss_pass_audit_rounds": dict(Counter(str(row["audit_round"]) for row in passed)),
        "qa_eligible_reports": sum(row["extraction_review_decision"] == "accept" for row in passed),
        "qa_eligible_with_available_final_extraction": len(eligible),
        "cohorts": cohort_summaries, "validation": validation_summary, "warnings": len(warnings),
        "definition": "Current published final extraction/RSS snapshots of is_single_case=yes reports. "
                      "No original PDF text, model calls or repeated repair-history counts.",
        "snapshot_note": "Read-only live inventory, not a transaction across all case files. "
                         "Rerun after the pipeline finishes for a stable final report.",
        "record_count_note": "One examination array item is one observation, not one unique procedure. "
                             "Immunohistochemistry markers may contribute multiple Pathology records.",
    }
    write_table(output, "warnings", warnings, ["case_id", "path", "reason"], tables=tables)
    write_table(output, "overview", [{k: v for k, v in summary.items() if k != "cohorts"}], tables=tables)
    save_json(output / "json/summary.json", summary)
    workbook = write_workbook(output, tables)
    say(f"[STAT DONE] RSS>=6={len(passed)}/{len(scored)} scored; "
        f"clinical_records={len(clinical)} QA_eligible={len(eligible)} warnings={len(warnings)} "
        f"validation_scored={validation_summary['completed_evaluations']}/"
        f"{validation_summary['expected_model_questions']} "
        f"workbook={workbook}")


def refresh_statistics(settings):
    """Best-effort offline publication; model task results survive XLSX errors."""
    try:
        main(settings["source_dir"])
    except Exception as exc:
        say(f"[STAT WARNING] {exc}; confirmed tasks unchanged. "
            "Run run_single_case_statistics_v3_entry.py to regenerate the workbook.")


def main(start=None):
    settings = load_stats_settings(start)
    # Separate lock: this read-only inventory never blocks the running LLM pipeline.
    with pipeline_lock(settings["statistics_dir"]):
        run(settings)


if __name__ == "__main__":
    import inspect
    from .v3_runtime import get_script_dir
    main(get_script_dir(inspect.getsourcefile(main)))
