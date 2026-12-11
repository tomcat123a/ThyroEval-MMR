"""Offline license-filtered (public QA) export and QA-only statistics rebuild.

Reads the ``06_可公开QA`` sheet of the public QA workbook, keeps the case
reports whose ``case_id`` appears there, and rewrites ``exported_v2`` as a
license-compliant subset (``exported_v2_public``). It then rebuilds
``single_case_statistics_v3.xlsx`` with only the QA sheets, computed for the
retained case reports.

This script makes no LLM calls and never mutates the source ``exported_v2``
package or the original PDF collection.
"""
from __future__ import annotations

import inspect
import os
import shutil
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

if not __package__:
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import atomic_text, digest, dump, read_json, save_json, say

PUBLIC_SHEET = "06_可公开QA"
PUBLIC_WORKBOOK = "ThyroCaseQA_public_QA_by_name.xlsx"
SOURCE_EXPORT = "backend/result_v3/exported_v2"
DEST_EXPORT = "backend/result_v3/exported_v2_public"
STATISTICS_DIR = "backend/result_v3/结果汇总统计"
STATISTICS_XLSX = "single_case_statistics_v3.xlsx"
PDF_COLLECTION = "原始PDF文件合集"
MAPPING_SHEET = "case_pdf_mapping"
QUESTION_TYPES = ("diagnosis", "prognosis", "treatment_decision")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_xlsx_rows(path, sheet):
    """Return (header, records) where records are dicts keyed by header text."""
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook[sheet]
        rows = list(worksheet.iter_rows(values_only=True))
    finally:
        workbook.close()
    require(rows, f"Empty sheet {sheet!r} in {path}")
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    records = []
    for raw in rows[1:]:
        records.append({name: value for name, value in zip(header, raw)})
    return header, records


def load_public_qa(path):
    """Read the 06_可公开QA rows and return identity tuples in sheet order."""
    header, rows = read_xlsx_rows(path, PUBLIC_SHEET)
    require({"case_id", "qa_id", "category"} <= set(header),
            "06_可公开QA is missing case_id/qa_id/category columns")
    items = []
    for row in rows:
        case_id = str(row.get("case_id") or "").strip()
        qa_id = str(row.get("qa_id") or "").strip()
        category = str(row.get("category") or "").strip()
        require(case_id and qa_id and category, "Empty public QA identity")
        require(category in QUESTION_TYPES, f"Unexpected public QA category: {category}")
        items.append({"case_id": case_id, "qa_id": qa_id, "category": category})
    return items


def load_mapping(path):
    header, mapping = read_xlsx_rows(path, MAPPING_SHEET)
    require({"case_id", "original_case_id"} <= set(header),
            "case_pdf_mapping is missing case_id/original_case_id columns")
    return mapping


def build_identity(public_qa, mapping):
    """Resolve old/new identities and the public QA subset.

    ``exported_v2`` renumbers reports as ``001..458`` while the public QA
    workbook still uses ``case_id_XXXX``. The mapping xlsx bridges the two.
    """
    old2new = {}
    for row in mapping:
        new_id = str(row.get("case_id") or "").strip()
        old_id = str(row.get("original_case_id") or "").strip()
        require(new_id and old_id and old_id not in old2new, "Invalid/duplicate mapping row")
        old2new[old_id] = new_id

    public_old_case_ids = []
    seen = set()
    for item in public_qa:
        require(item["case_id"] in old2new, f"Public case not in export mapping: {item['case_id']}")
        if item["case_id"] not in seen:
            seen.add(item["case_id"])
            public_old_case_ids.append(item["case_id"])

    # Keep the original export order (001..458), only dropping non-public cases.
    retained_mapping = [row for row in mapping if row["original_case_id"] in seen]
    require(len(retained_mapping) == len(seen), "Retained mapping count mismatch")
    retained_new = [str(row["case_id"]).strip() for row in retained_mapping]
    retained_new_set = set(retained_new)
    require(len(retained_new_set) == len(retained_new), "Duplicate retained new case id")

    public_new_qa_ids = set()
    public_qa_count_per_new = Counter()
    public_qa_count_per_old = Counter()
    for item in public_qa:
        new_id = old2new[item["case_id"]]
        suffix = item["qa_id"].split("-", 1)[1]
        new_qa_id = f"{new_id}-{suffix}"
        public_new_qa_ids.add(new_qa_id)
        public_qa_count_per_new[new_id] += 1
        public_qa_count_per_old[item["case_id"]] += 1
    require(len(public_new_qa_ids) == len(public_qa), "Public QA id collision after remap")

    category_counts = Counter(item["category"] for item in public_qa)
    return {
        "public_old_case_ids": set(public_old_case_ids),
        "public_qa_count_per_old": public_qa_count_per_old,
        "old2new": old2new,
        "retained_new": retained_new,
        "retained_new_set": retained_new_set,
        "retained_mapping": retained_mapping,
        "public_new_qa_ids": public_new_qa_ids,
        "public_qa_count_per_new": public_qa_count_per_new,
        "category_counts": dict(category_counts),
        "public_qa_questions": len(public_qa),
        "public_case_reports": len(retained_new),
    }


def filter_rows_by_case(rows, retained_set):
    return [row for row in rows if str(row.get("case_id") or "").strip() in retained_set]


def filter_rows_by_qa(rows, qa_ids):
    return [row for row in rows if str(row.get("qa_id") or "").strip() in qa_ids]


def copy_per_case_dir(src_dir, dst_dir, retained_set, *, rewrite=None):
    """Copy per-case JSON files whose stem is a retained case id.

    ``rewrite(value)`` optionally returns a rewritten value (e.g. filtered
    QA pairs) before writing.
    """
    dst_dir.mkdir(parents=True, exist_ok=True)
    for path in sorted((src_dir).iterdir()):
        if not path.is_file() or path.stem not in retained_set:
            continue
        if rewrite is None:
            shutil.copy2(path, dst_dir / path.name)
        else:
            value = rewrite(read_json(path))
            save_json(dst_dir / path.name, value)


def write_mapping_xlsx(dest_path, retained_mapping, public_qa_count_per_new):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    fields = ["case_id", "original_case_id", "pdf_name", "csv_pdf_name", "pdf_rel_path",
              "series_number", "csv_record_number", "qa_count", "pdf_export_rel_path"]
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = MAPPING_SHEET
    sheet.append(fields)
    for row in retained_mapping:
        out = {field: row.get(field, "") for field in fields}
        out["qa_count"] = public_qa_count_per_new.get(str(row.get("case_id") or "").strip(), 0)
        sheet.append([out[field] for field in fields])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="24564D")
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
        row[0].number_format = "@"
    temporary = dest_path.with_name(f".{dest_path.stem}.{uuid.uuid4().hex}.xlsx")
    try:
        workbook.save(temporary)
        os.replace(temporary, dest_path)
    finally:
        workbook.close()
        temporary.unlink(missing_ok=True)


def rebuild_statistics_json(src_stats, ident, validation_manifest, qc_records):
    stats = dict(src_stats)
    stats.update({
        "admitted_reports": src_stats.get("admitted_reports"),
        "case_records": ident["public_case_reports"],
        "retained_qa": ident["public_qa_questions"],
        "original_pdf_files": ident["public_case_reports"],
        "qc_records": len(qc_records),
        "category_counts": ident["category_counts"],
        "excluded_from_v2_reports": src_stats.get("case_records", 0) - ident["public_case_reports"],
        "license_filter": "Only case reports present in the 06_可公开QA sheet; "
                          "public QA questions only.",
        "public_qa_questions": ident["public_qa_questions"],
        "public_case_reports": ident["public_case_reports"],
    })
    for key in ("sampled_reports", "expected_answers", "qa_review_enabled", "qa_status",
                "completed_answers", "completed_evaluations", "scores", "sample_status"):
        if key in validation_manifest:
            stats[key] = validation_manifest[key]
    return stats


def rebuild_rss_statistics(src_rss_stats, retained_mapping, retained_new_set):
    from collections import Counter as _Counter

    rss_by_case = {str(row["case_id"]).strip(): row for row in src_rss_stats}
    retained_rss = [rss_by_case[cid] for cid in retained_new_set if cid in rss_by_case]
    return {
        "scope": "License-compliant (public QA) exported cases only",
        "admitted_reports": len(retained_mapping),
        "scored_reports": len(retained_rss),
        "rss_at_least_6": sum(row.get("rss", 0) >= 6 for row in retained_rss),
        "rss_threshold": 6,
        "source_admitted_reports": 741,
        "rss_distribution": dict(_Counter(str(row.get("rss")) for row in retained_rss)),
    }


def write_qa_workbook(directory, tables):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from .v3_stats_workbook import sheet_title

    workbook = Workbook(write_only=True)
    notes = workbook.create_sheet("Readme")
    contents = workbook.create_sheet("Contents")
    fill = PatternFill("solid", fgColor="255E67")
    header_font = Font(color="FFFFFF", bold=True)

    def value(raw):
        if isinstance(raw, (dict, list)):
            raw = dump(raw)
        if isinstance(raw, str):
            raw = ILLEGAL_CHARACTERS_RE.sub("", raw)
            if len(raw) > 32767:
                raw = raw[:32740] + " [truncated]"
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
                if isinstance(raw, str):
                    cell.data_type = "s"
                if isinstance(raw, float):
                    cell.number_format = "0.000"
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                cells.append(cell)
            sheet.append(cells)
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(fields))}{len(rows) + 1}"

    descriptions = [
        ("Scope", "QA sheets describe the license-compliant (public QA) case reports only. "
         "Only the reports whose case_id appears in the 06_可公开QA sheet are counted; "
         "the retained QA questions are the 632 public questions."),
        ("Percentages", "pct columns are percentages on a 0-100 scale. Case coverage may sum above 100 "
         "because one report can have several examination categories or phases."),
        ("Examinations", "One examination array element is one record, not one distinct clinical procedure. "
         "Multiple immunohistochemistry markers can count as several Pathology records."),
        ("Mean denominator", "Mean events per report uses all retained reports, including reports with "
         "zero events of that type."),
        ("qa_count", "qa_count is the number of retained public QA questions per report; "
         "it sums to the public QA question total across the cohort."),
    ]
    write_sheet(notes, [{"topic": t, "explanation": e} for t, e in descriptions],
                ["topic", "explanation"])

    index_rows = []
    qa_names = [name for name in tables if name.startswith("qa_eligible_")]
    for name in qa_names:
        rows, fields = tables[name]
        title = sheet_title(name)
        sheet = workbook.create_sheet(title)
        write_sheet(sheet, rows, fields)
        index_rows.append({"worksheet": title, "source_table": name, "data_rows": len(rows)})
    write_sheet(contents, index_rows, ["worksheet", "source_table", "data_rows"])

    destination = directory / STATISTICS_XLSX
    temporary = directory / f".statistics_{uuid.uuid4().hex}.tmp.xlsx"
    try:
        workbook.save(temporary)
        os.replace(temporary, destination)
    finally:
        workbook.close()
        temporary.unlink(missing_ok=True)
    return destination


def build_export(root, ident):
    src = root / SOURCE_EXPORT
    dest = root / DEST_EXPORT
    require(src.is_dir(), f"Source export missing: {src}")

    retained_set = ident["retained_new_set"]
    public_qa_ids = ident["public_new_qa_ids"]

    build_dir = src.parent / f".{dest.name}.{uuid.uuid4().hex}.building"
    require(not build_dir.exists(), f"Stale build dir exists: {build_dir}")
    build_dir.mkdir(parents=True, exist_ok=False)

    try:
        # Static business directories and provenance files are copied unchanged.
        for name in ("code", "prompts"):
            shutil.copytree(src / name, build_dir / name)
        for name in ("metadata/data_dictionary.json", "metadata/export_errors.json",
                     "metadata/admission_audit.json"):
            dst = build_dir / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / name, dst)

        # Per-case records and reviews: keep retained cases only.
        for dirname in ("data/cases", "raw_cases", "qc/extraction_reviews", "qc/manual_review"):
            copy_per_case_dir(src / dirname, build_dir / dirname, retained_set)

        # Per-case QA: keep retained cases and only their public questions.
        def rewrite_qa(value):
            value = dict(value)
            value["qa_pairs"] = [p for p in value.get("qa_pairs", [])
                                 if str(p.get("qa_id") or "").strip() in public_qa_ids]
            return value

        copy_per_case_dir(src / "data/qa", build_dir / "data/qa", retained_set, rewrite=rewrite_qa)

        # Combined JSON files.
        combined_cases = filter_rows_by_case(read_json(src / "data/cases.json"), retained_set)
        save_json(build_dir / "data/cases.json", combined_cases)

        combined_qa = filter_rows_by_qa(read_json(src / "data/qa.json"), public_qa_ids)
        save_json(build_dir / "data/qa.json", combined_qa)

        for name, mode in (
            ("metadata/case_metadata.json", "case"),
            ("metadata/source_licences.json", "case"),
            ("qc/rss_scores.json", "case"),
            ("qc/extraction_reviews.json", "case"),
            ("qc/manual_review.json", "case"),
            ("metadata/qa_metadata.json", "qa"),
            ("qc/qc_log.json", "qa"),
        ):
            source_value = read_json(src / name)
            value = filter_rows_by_case(source_value, retained_set) if mode == "case" \
                else filter_rows_by_qa(source_value, public_qa_ids)
            save_json(build_dir / name, value)

        # Source records: filter, then fix QC offsets and QA counts for the
        # shortened qc_log.
        filtered_qc = read_json(build_dir / "qc/qc_log.json")
        source_records = filter_rows_by_case(read_json(src / "metadata/source_records.json"), retained_set)
        position = 1
        for record in source_records:
            cid = str(record.get("case_id") or "").strip()
            count = sum(1 for row in filtered_qc
                        if str(row.get("qa_id") or "").startswith(cid + "-"))
            record["qa_count"] = count
            record["qc_row_start"] = position
            record["qc_row_count"] = count
            position += count
        save_json(build_dir / "metadata/source_records.json", source_records)

        # Validation section: keep retained sample cases only.
        scored_summary = filter_rows_by_case(
            read_json(src / "validation/scored_summary.json"), retained_set)
        save_json(build_dir / "validation/scored_summary.json", scored_summary)

        sample = read_json(src / "validation/sample_40_manifest.json")
        sample["case_ids"] = [c for c in sample.get("case_ids", []) if c in retained_set]
        sample["population"] = [p for p in sample.get("population", [])
                                if str(p.get("case_id") or "") in retained_set]
        sample["sample_size"] = len(sample["case_ids"])
        sample["fingerprint"] = digest({key: sample[key] for key in ("population", "sample_size", "seed")})
        save_json(build_dir / "validation/sample_40_manifest.json", sample)

        manifest = dict(read_json(src / "validation/manifest.json"))
        manifest.update({
            "sampled_reports": len(sample["case_ids"]),
            "expected_answers": len(scored_summary),
            "completed_answers": sum(row.get("status") != "missing_answer" for row in scored_summary),
            "completed_evaluations": sum(row.get("status") == "scored" for row in scored_summary),
        })
        save_json(build_dir / "validation/manifest.json", manifest)

        for subdir in ("validation/answers", "validation/evaluation"):
            dst_root = build_dir / subdir
            dst_root.mkdir(parents=True, exist_ok=True)
            for slot_dir in (src / subdir).iterdir():
                if not slot_dir.is_dir():
                    continue
                dst_slot = dst_root / slot_dir.name
                dst_slot.mkdir(parents=True, exist_ok=True)
                for case_dir in slot_dir.iterdir():
                    if not case_dir.is_dir() or case_dir.name not in retained_set:
                        continue
                    shutil.copytree(case_dir, dst_slot / case_dir.name)

        # PDFs: keep the retained reports' originals.
        pdf_src = src / PDF_COLLECTION
        pdf_dst = build_dir / PDF_COLLECTION
        pdf_dst.mkdir(parents=True, exist_ok=True)
        for row in ident["retained_mapping"]:
            rel = row.get("pdf_export_rel_path") or row.get("pdf_name")
            require(rel, "Missing pdf export path in mapping")
            rel_path = Path(rel)
            src_pdf = src / rel_path
            require(src_pdf.is_file(), f"Missing source PDF: {src_pdf}")
            shutil.copy2(src_pdf, pdf_dst / rel_path.name)

        # Regenerated metadata.
        write_mapping_xlsx(build_dir / "metadata/case_pdf_mapping.xlsx",
                           ident["retained_mapping"], ident["public_qa_count_per_new"])
        src_stats = read_json(src / "metadata/statistics.json")
        save_json(build_dir / "metadata/statistics.json",
                  rebuild_statistics_json(src_stats, ident, manifest, filtered_qc))
        save_json(build_dir / "qc/rss_statistics.json",
                  rebuild_rss_statistics(read_json(src / "qc/rss_scores.json"),
                                         ident["retained_mapping"], retained_set))
        write_readme(build_dir / "导出内容清单.md", ident, manifest, len(scored_summary))

        # Atomic publish with a backup of any previous run.
        if dest.exists():
            backup = src.parent / f"{dest.name}_previous_{uuid.uuid4().hex}"
            os.replace(dest, backup)
        os.replace(build_dir, dest)
    except Exception:
        shutil.rmtree(build_dir, ignore_errors=True)
        raise

    say(f"[EXPORT PUBLIC] {dest}: reports={ident['public_case_reports']} "
        f"QA={ident['public_qa_questions']} PDFs={ident['public_case_reports']}")
    return dest


def write_readme(path, ident, manifest, scored_count):
    text = f"""# exported_v2_public 导出说明

本包是 `exported_v2` 的许可证合规子集：仅保留 `{PUBLIC_WORKBOOK}` 中
`{PUBLIC_SHEET}` 子表 `case_id` 列出现的 {ident['public_case_reports']} 篇病例，
以及它们的 {ident['public_qa_questions']} 道可公开问题。

- 纳入排除口径：在 `is_single_case=yes` 基础上，只保留许可证符合要求
  （可公开）的论文；对应 `{PUBLIC_SHEET}` 的 case_id 子集。
- 保留原 exported_v2 的 case_id 序号不变；未出现在该子表的 case_id 已剔除。
- 数据目录结构、JSON-only 布局与原包一致；每个保留病例/问题的完整内容均保留。
- `data/qa/<case_id>.json` 的 `qa_pairs` 仅保留可公开问题；`data/qa.json` 同理。
- `metadata/case_pdf_mapping.xlsx` 仅含保留病例，`qa_count` 为该病例的可公开问题数。
- `{PDF_COLLECTION}/` 保留 {ident['public_case_reports']} 份原始 PDF。
- 验证部分保留仍属于公开子集的抽样病例（{manifest.get('sampled_reports')} 篇），
  共 {scored_count} 条评分记录。
- `metadata/statistics.json`、`qc/rss_statistics.json` 已按公开子集重新统计。
- 本脚本离线执行，不发起模型调用，不改动源包和原始 PDF。
"""
    atomic_text(path, text)


def rebuild_statistics(root, ident):
    """Rebuild the QA-only workbook for the retained case reports."""
    from .v3_stats_input import inventory
    from .v3_statistics import cohort_tables

    settings = {
        "included_csv": root / "included_singlecase_papers.csv",
        "output_dir": root / "backend/result_v3",
    }
    rows, _warnings = inventory(settings)
    retained_old = ident["public_old_case_ids"]
    retained_rows = [row for row in rows if row["case_id"] in retained_old]
    for row in retained_rows:
        row["qa_count"] = ident["public_qa_count_per_old"].get(row["case_id"], 0)

    eligible = [row for row in retained_rows
                if row["rss"] is not None and row["rss"] >= 6
                and row["record"] is not None
                and row["extraction_review_decision"] == "accept"]
    require(len(eligible) == ident["public_case_reports"],
            f"Eligible reports {len(eligible)} != retained {ident['public_case_reports']}")
    require(sum(row["qa_count"] for row in eligible) == ident["public_qa_questions"],
            "Retained QA count does not sum to the public QA questions")

    tables = {}
    with tempfile.TemporaryDirectory(prefix="qa_stats_") as tmp:
        cohort_tables(Path(tmp), "qa_eligible", eligible, tables)

    statistics_dir = root / STATISTICS_DIR
    statistics_dir.mkdir(parents=True, exist_ok=True)
    say(f"[STAT QA] reports={len(eligible)} questions={ident['public_qa_questions']} "
        f"tables={len([k for k in tables if k.startswith('qa_eligible_')])}")
    return write_qa_workbook(statistics_dir, tables)


def main(start=None):
    from .v3_runtime import find_root

    root = find_root(start)

    public_path = root / PUBLIC_WORKBOOK
    require(public_path.is_file(), f"Public QA workbook missing: {public_path}")
    public_qa = load_public_qa(public_path)
    mapping = load_mapping(root / SOURCE_EXPORT / "metadata/case_pdf_mapping.xlsx")
    ident = build_identity(public_qa, mapping)
    say(f"[PUBLIC QA] questions={ident['public_qa_questions']} "
        f"reports={ident['public_case_reports']} categories={ident['category_counts']}")

    started = time.monotonic()
    dest = build_export(root, ident)
    workbook = rebuild_statistics(root, ident)
    elapsed = time.monotonic() - started
    say(f"[PUBLIC EXPORT DONE] {dest} workbook={workbook} elapsed={elapsed:.1f}s")
    return {"export": str(dest), "workbook": str(workbook),
            "reports": ident["public_case_reports"],
            "questions": ident["public_qa_questions"]}


if __name__ == "__main__":
    import inspect

    from .v3_runtime import get_script_dir

    try:
        main(get_script_dir(inspect.getsourcefile(main)))
    except KeyboardInterrupt:
        print("[INTERRUPTED] Offline build; rerun to rebuild from scratch.", flush=True)
        raise SystemExit(130)
    except Exception as exc:
        print(f"[ERROR] {exc}", flush=True)
        raise SystemExit(1)
