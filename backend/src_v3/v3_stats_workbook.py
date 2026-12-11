"""Atomic, English-labelled XLSX workbook for all tables in one statistics run."""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import say


def sheet_title(name):
    validation_titles = {
        "validation_scores": "Validation_Scores",
        "validation_model_summary": "Validation_Model_Summary",
        "validation_category_summary": "Validation_Category_Summary",
        "validation_coverage": "Validation_Coverage",
        "validation_overview": "Validation_Overview",
    }
    if name in validation_titles:
        return validation_titles[name]
    name = name.replace("rss_pass_", "RSS6_").replace("qa_eligible_", "QA_")
    name = "_".join(word if word in {"RSS6", "QA"} else word.capitalize()
                    for word in name.split("_"))
    if len(name) > 31:
        name = name[:24] + "_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:6]
    return name


def write_workbook(directory, tables):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook(write_only=True)
    notes = workbook.create_sheet("Readme")
    contents = workbook.create_sheet("Contents")
    fill = PatternFill("solid", fgColor="255E67")
    header_font = Font(color="FFFFFF", bold=True)

    def value(raw):
        if isinstance(raw, (dict, list)):
            raw = json.dumps(raw, ensure_ascii=False, allow_nan=False)
        if isinstance(raw, str):
            raw = ILLEGAL_CHARACTERS_RE.sub("", raw)
            if len(raw) > 32767:
                raw = raw[:32740] + " [truncated; see JSON/CSV]"
        return raw

    def write_sheet(sheet, rows, fields):
        fields = fields or ["no_records"]
        sheet.freeze_panes = "A2"
        for index, field in enumerate(fields, 1):
            sheet.column_dimensions[get_column_letter(index)].width = min(48, max(16, len(field) + 3))
        if sheet.title == "Readme":
            sheet.column_dimensions["B"].width = 105
        header = []
        for field in fields:
            cell = WriteOnlyCell(sheet, value=field)
            cell.fill, cell.font = fill, header_font
            header.append(cell)
        sheet.append(header)
        for row in rows:
            cells = []
            for field in fields:
                raw = value(row.get(field))
                cell = WriteOnlyCell(sheet, value=raw)
                # Clinical text beginning with "=" must remain text, not a formula.
                if isinstance(raw, str):
                    cell.data_type = "s"
                if isinstance(raw, float):
                    cell.number_format = "0.000"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cells.append(cell)
            sheet.append(cells)
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(fields))}{len(rows) + 1}"

    descriptions = [
        ("Scope", "RSS6 sheets use final RSS >= 6 reports with available matched final extraction. "
         "They do not require extraction review accept. QA sheets are a separate comparison cohort."),
        ("Subtypes", "RSS6_Subtype_Counts counts final_diagnosis.subtype values once per report. "
         "Full values are retained; FTC,PTC is one value, not two diagnoses."),
        ("Timeline phases", "RSS6_Timeline_Phase_Summary counts actual timeline.phase values. "
         "Missing phases are separate; no event types are inferred from clinical text."),
        ("Mean denominator", "Mean events per report = total events for that phase / all RSS6 reports "
         "with matched extraction, including reports with zero events of that phase."),
        ("Missing extraction", "Reports with RSS but no matched final extraction remain in RSS totals, "
         "not in subtype/phase/clinical denominators. See Overview and Warnings."),
        ("Percentages", "pct columns are percentages on a 0-100 scale. Case coverage may sum above 100 "
         "because one report can have several examination categories or phases."),
        ("Examinations", "One examination array element is one record, not one distinct clinical procedure. "
         "Multiple immunohistochemistry markers can count as several Pathology records."),
        ("Snapshot", "Final published records only; no repeated repair-history counts. A live run is not "
         "a transaction across all reports. Rerun after the main pipeline finishes."),
        ("Validation scope", "The original frozen 40 reports, with every retained QA, not 40 questions. "
         "Validation_Scores contains one row per QA and answering-model slot, including missing statuses."),
        ("Validation means and SD", "Validation_Model_Summary pools scored QA per model; "
         "Validation_Category_Summary separates diagnosis, prognosis and treatment_decision. "
         "Each of six dimensions and total_score has n, mean and sample SD (n-1). Missing scores "
         "are excluded, never zero-filled; n<2 has blank SD. No case-level averaging."),
        ("Validation score integrity", "Only scores matching current question/reference/answer prompts, "
         "candidate answer, result hashes and schema are counted. Invalid frozen selected content "
         "omits validation scores and explains why in Validation_Overview and Warnings."),
        ("Validation score scale", "All six dimensions are 1-5, higher is better including hallucination. "
         "total_score is the saved mean of six dimensions rounded to one decimal. Actual answering "
         "and evaluator model names are retained; mixed actual models within a slot are listed."),
        ("Text limits", "Excel cells have a 32767-character limit. Very long text is marked as truncated; "
         "full JSON/CSV companions are retained. Clinical text is not executed as an Excel formula."),
    ]
    write_sheet(notes, [{"topic": topic, "explanation": explanation} for topic, explanation in descriptions],
                ["topic", "explanation"])
    index_rows = []
    started = time.monotonic()
    for done, (name, table) in enumerate(tables.items(), 1):
        rows, fields = table
        if name == "overview":
            rows = [{"metric": field, "value": raw} for row in rows for field, raw in row.items()]
            fields = ["metric", "value"]
        # Split oversized detail tables rather than exceeding Excel's row limit.
        parts = max(1, (len(rows) + 1048574) // 1048575)
        for part in range(parts):
            title = sheet_title(name)
            if parts > 1:
                title = title[:25] + f"_{part + 1}"
            data = rows[part * 1048575:(part + 1) * 1048575]
            sheet = workbook.create_sheet(title)
            write_sheet(sheet, data, fields)
            index_rows.append({"worksheet": title, "source_table": name, "data_rows": len(data)})
        elapsed = time.monotonic() - started
        say(f"[STAT XLSX] {done}/{len(tables)} ({done / len(tables):.1%}) "
            f"elapsed={elapsed:.0f}s ETA={elapsed / done * (len(tables) - done):.0f}s")
    write_sheet(contents, index_rows, ["worksheet", "source_table", "data_rows"])
    destination = directory / "single_case_statistics_v3.xlsx"
    temporary = directory / f".statistics_{uuid.uuid4().hex}.tmp.xlsx"
    try:
        workbook.save(temporary)
        os.replace(temporary, destination)
    except PermissionError as exc:
        raise PermissionError(f"Cannot publish {destination}; close this workbook in Excel and rerun") from exc
    finally:
        workbook.close()
        temporary.unlink(missing_ok=True)
    return destination
