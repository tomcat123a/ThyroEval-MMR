"""Lossless JSON and Excel exports by stage, case and dataset."""
import json
import os
import shutil
import uuid
from pathlib import Path

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

from .care_runtime import read_json, save_json

GROUPS = ("Case record", "QA pair", "QC", "validation")


def copy_artifact(source, destination):
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def flatten(value, path="$"):
    rows = []
    if isinstance(value, dict):
        if not value:
            rows.append({"field": path, "value": "{}"})
        for key, item in value.items():
            rows.extend(flatten(item, f"{path}.{key}"))
    elif isinstance(value, list):
        if not value:
            rows.append({"field": path, "value": "[]"})
        for index, item in enumerate(value):
            rows.extend(flatten(item, f"{path}[{index}]"))
    else:
        rows.append({"field": path, "value": value})
    return rows


def cell_value(value):
    if isinstance(value, (dict, list)):
        return cell_value(json.dumps(value, ensure_ascii=False))
    if value is None:
        return "null"
    if isinstance(value, str):
        # Escape forbidden XML controls and keep Excel formula-like text as text.
        return "".join(c if ord(c) >= 32 or c in "\n\t\r" else f"\\u{ord(c):04x}" for c in value)
    return value


def workbook(path, sheets):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        # Excel limits rows/cells. Split rather than silently truncate.
        expanded = []
        for row in rows:
            row = {k: cell_value(v) for k, v in row.items()}
            parts = max([1] + [((len(v) - 1) // 30000 + 1) for v in row.values()
                         if isinstance(v, str)] or [1])
            for index in range(parts):
                fragment = {k: v[index * 30000:(index + 1) * 30000]
                            if isinstance(v, str) and len(v) > 30000 else v for k, v in row.items()}
                if parts > 1:
                    fragment.update(cell_part=index + 1, cell_parts=parts)
                expanded.append(fragment)
        batches = [expanded[i:i + 1000000] for i in range(0, len(expanded), 1000000)] or [[]]
        for batch_index, batch in enumerate(batches, 1):
            title = name[:25] + (f"_{batch_index}" if len(batches) > 1 else "")
            sheet = book.create_sheet(title)
            headers = list(dict.fromkeys(k for row in batch for k in row)) or ["status"]
            sheet.append(headers)
            for row in batch:
                sheet.append([row.get(k, "") for k in headers])
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="24536B")
            for cells in sheet.iter_rows(min_row=2):
                for cell in cells:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"
                    cell.alignment = Alignment(vertical="top", wrap_text=True)
            from openpyxl.utils import get_column_letter
            for column in range(1, len(headers) + 1):
                sheet.column_dimensions[get_column_letter(column)].width = 36
    temporary = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.xlsx")
    try:
        book.save(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def artifact(settings, case_id, name, result, preserve_existing=False):
    directory = settings["output_dir"] / "stages" / case_id
    json_path = directory / f"{name}.json"
    if not preserve_existing or not json_path.is_file() or json_path.stat().st_size == 0:
        save_json(json_path, result)
    sheets = {"Fields": flatten(result)}
    for key, value in result.items():
        if isinstance(value, list):
            sheets[key[:25]] = [item if isinstance(item, dict) else {"value": item} for item in value]
    xlsx_path = directory / f"{name}.xlsx"
    if not preserve_existing or not xlsx_path.is_file() or xlsx_path.stat().st_size == 0:
        workbook(xlsx_path, sheets)


def qa_rows(items):
    return [{"qa_id": x["qa_id"], "category": x["category"],
             "decision_point": x["decision_point"], "known_information": x["known_information"],
             "question": x["question"], "reference_answer": x["reference_answer"],
             "quoted_evidence": x["reference_answer_explanation"]["quoted_evidence"],
             "rationale": x["reference_answer_explanation"]["rationale"],
             "external_knowledge": x["reference_answer_explanation"]["external_knowledge"],
             "modalities_used": x["modalities_used"]} for x in items]


def export_case(settings, bundle, preserve_existing=False):
    root, case_id = settings["output_dir"], bundle["case_id"]
    if preserve_existing:
        required = [root / group / f"{case_id}.{ext}"
                    for group in GROUPS for ext in ("json", "xlsx")]
        required.extend([root / "cases" / f"{case_id}.json",
                         root / "xlsx" / f"{case_id}_three_gate_results.xlsx"])
        if all(p.is_file() and p.stat().st_size > 0 for p in required):
            return

    def write_book(path, sheets):
        if not preserve_existing or not path.is_file() or path.stat().st_size == 0:
            workbook(path, sheets)

    def write_json(path, data):
        if not preserve_existing or not path.is_file() or path.stat().st_size == 0:
            save_json(path, data)

    stages = bundle.get("stages", {})
    record, candidates = stages.get("P2", {}), stages.get("P6", {"items": [], "skipped": []})
    final = bundle.get("qa_final", {"items": [], "rejected": []})
    validations = bundle.get("validation", [])
    checks, gate = bundle.get("program_checks", []), bundle.get("gate2", {})
    summary = [{"case_id": case_id, "pdf_name": bundle["pdf_name"], "status": bundle["status"],
                "gate2_status": gate.get("status", "pending"), "RSS": gate.get("rss"),
                "qa_candidates": len(candidates["items"]), "qa_retained": len(final["items"]),
                "error": bundle.get("error", ""),
                "validation_scope": "P7 leakage + P10 entailment; no P8/P9/model-answer scoring"}]
    all_sheets = {"Summary": summary}
    for name in ("P2", "P3", "P4", "P5", "P6", "P7", "P10"):
        all_sheets[name] = flatten(stages.get(name, {"status": "not_completed"}))
    all_sheets.update({
        "CARE_record": flatten(record), "G2_fidelity": stages.get("P3", {}).get("fields", []),
        "G2_anchor_check": bundle.get("anchor_checks", []),
        "G2_RSS": [{"component": k, "score": v} for k, v in gate.get("rss_components", {}).items()],
        "G2_probes": stages.get("P5", {}).get("probes", []),
        "QA_candidates": qa_rows(candidates["items"]), "QA_final": qa_rows(final["items"]),
        "G3_validity": validations, "G3_program_checks": checks,
        "QA_rejected": final["rejected"], "Gate2": flatten(gate),
    })
    write_book(root / "xlsx" / f"{case_id}_three_gate_results.xlsx", all_sheets)
    groups = {
        "Case record": ({"case_id": case_id, "pdf_name": bundle["pdf_name"], "record": record},
                        {"Summary": summary, "CARE_record": flatten(record),
                         "Timeline": record.get("timeline", []), "Anchors": bundle.get("anchor_checks", [])}),
        "QA pair": ({"case_id": case_id, "candidates": candidates, "retained": final},
                    {"Summary": summary, "Candidates": qa_rows(candidates["items"]),
                     "Retained": qa_rows(final["items"]), "Skipped": candidates.get("skipped", []),
                     "Rejected": final["rejected"]}),
        "QC": ({"case_id": case_id, "P3": stages.get("P3"), "P4": stages.get("P4"),
                "P5": stages.get("P5"), "gate2": gate,
                "anchors": bundle.get("anchor_checks", []), "program_checks": checks},
               {"Summary": summary, "P3": flatten(stages.get("P3", {})),
                "P4": flatten(stages.get("P4", {})), "P5": flatten(stages.get("P5", {})),
                "Gate2": flatten(gate), "Anchors": bundle.get("anchor_checks", []),
                "Program_checks": checks}),
        "validation": ({"case_id": case_id, "P7": stages.get("P7"), "P10": stages.get("P10"),
                        "results": validations, "scope": "Independent dual-model leakage/entailment checks"},
                       {"Summary": summary, "P7": flatten(stages.get("P7", {})),
                        "P10": flatten(stages.get("P10", {})), "Agreement": validations}),
    }
    for group, (data, sheets) in groups.items():
        write_json(root / group / f"{case_id}.json", data)
        write_book(root / group / f"{case_id}.xlsx", sheets)
    write_json(root / "cases" / f"{case_id}.json", bundle)
    return summary[0]


def export_metadata(settings, entries, source_dir=None):
    root = settings["output_dir"]
    source = source_dir if source_dir is not None else root
    cases, qa, qc, validation, stages, errors, dictionary = [], [], [], [], [], [], {}
    stage_fields = []
    for entry in entries:
        case_id = entry["case_id"]
        path = source / "cases" / f"{case_id}.json"
        bundle = read_json(path) if path.is_file() else {}
        export_path = source / "export_status" / f"{case_id}.json"
        export_state = read_json(export_path) if export_path.is_file() else {}
        case_stages = bundle.get("stages", {})
        candidates = case_stages.get("P6", {}).get("items", [])
        retained = bundle.get("qa_final", {}).get("items", [])
        gate = bundle.get("gate2", {})
        cases.append({**entry, "status": bundle.get("status", "pending"),
                      "gate2_status": gate.get("status", "pending"), "rss": gate.get("rss"),
                      "export_status": export_state.get("status", "pending"),
                      "export_error": export_state.get("error", ""),
                      "qa_candidates": len(candidates), "qa_retained": len(retained)})
        kept = {i["qa_id"] for i in retained}
        qa.extend({"case_id": case_id, **row, "retained": row["qa_id"] in kept}
                  for row in qa_rows(candidates))
        qc.append({"case_id": case_id, **gate})
        validation.extend({"case_id": case_id, **row} for row in bundle.get("validation", []))
        for stage in ("P2", "P3", "P4", "P5", "P6", "P7", "P10"):
            value = case_stages.get(stage)
            stages.append({"case_id": case_id, "stage": stage,
                           "status": value.get("status", "complete") if value is not None else "pending",
                           "json_path": str(source / "stages" / case_id / f"{stage}.json")})
            if value is not None:
                for row in flatten(value):
                    stage_fields.append({"case_id": case_id, "stage": stage, **row})
                    field = row["field"]
                    import re
                    field = re.sub(r"\[\d+\]", "[]", field)
                    dictionary[(stage, field)] = {"stage": stage, "field": field,
                                                  "observed_type": type(row["value"]).__name__}
        if bundle.get("error"):
            errors.append({"case_id": case_id, "pdf_name": entry["pdf_name"], "error": bundle["error"]})
        if export_state.get("error"):
            errors.append({"case_id": case_id, "pdf_name": entry["pdf_name"],
                           "scope": "export", "error": export_state["error"]})
    statistics = [{"metric": "included_reports", "value": len(entries)},
                  {"metric": "completed", "value": sum(c["status"] == "complete" for c in cases)},
                  {"metric": "failed", "value": sum(c["status"] == "failed" for c in cases)},
                  {"metric": "export_failed", "value": sum(c["export_status"] == "failed" for c in cases)},
                  {"metric": "retained_QA", "value": sum(c["qa_retained"] for c in cases)}]
    sheets = {"case_metadata": cases, "qa_metadata": qa, "qc_metadata": qc,
              "validation_metadata": validation, "stage_status": stages,
              "statistics": statistics, "data_dictionary": list(dictionary.values()), "errors": errors,
              "stage_fields": stage_fields}
    workbook(root / "metadata.xlsx", sheets)
    for group, group_rows in zip(GROUPS, (cases, qa, qc, validation)):
        included_stages = {"Case record": ("P2",), "QA pair": ("P6",),
                           "QC": ("P3", "P4", "P5"), "validation": ("P7", "P10")}[group]
        workbook(root / group / "metadata.xlsx",
                 {"Metadata": group_rows, "Statistics": statistics,
                  "Stage_fields": [r for r in stage_fields if r["stage"] in included_stages]})
    copy_artifact(root / "metadata.xlsx", root / "xlsx" / "pipeline_summary.xlsx")
