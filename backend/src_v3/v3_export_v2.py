"""Resumable offline conversion of exported/ to a checked JSON-only exported_v2/."""
from __future__ import annotations

import inspect
import os
import shutil
import time
import uuid
from collections import Counter
from pathlib import Path

if not __package__:
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import (
    atomic_text, digest, dump, file_digest, find_root, pipeline_lock, read_json,
    render, save_json, say,
)
from .v3_export_v2_data import (
    OLD_ID, admission_evidence, exported_sample, filter_records, flat_path,
    identities, json_value, load_snapshot, normalized_name, remap, require,
)

VERSION = 2
PDF_COLLECTION = "原始PDF文件合集"


class Build:
    """Only unchanged, hash-confirmed files count as completed checkpoints."""

    def __init__(self, output, fingerprint):
        self.folder = output / ".exported_v2_building"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / ".checkpoint.json"
        saved = read_json(self.path) if self.path.is_file() else {}
        self.state = saved if saved.get("fingerprint") == fingerprint else {
            "fingerprint": fingerprint, "files": {},
        }
        self.expected = set()
        self.started = time.monotonic()

    def write(self, relative, content=None, source=None, writer=None, signature=None):
        relative = Path(relative)
        name = relative.as_posix()
        require(name not in self.expected, f"Duplicate output path: {name}")
        self.expected.add(name)
        path = self.folder / relative
        input_digest = signature or (file_digest(source) if source else digest(content))
        completed = self.state["files"].get(name, {})
        if not (completed.get("input_digest") == input_digest and path.is_file()
                and completed.get("sha256") == file_digest(path)):
            path.parent.mkdir(parents=True, exist_ok=True)
            if writer:
                writer(path)
            elif source:
                shutil.copy2(source, path)
            else:
                atomic_text(path, content)
            self.state["files"][name] = {
                "input_digest": input_digest, "sha256": file_digest(path),
            }
            save_json(self.path, self.state)

    def json(self, relative, value):
        self.write(relative, dump(value))

    def clean_stale(self):
        for path in self.folder.rglob("*"):
            if path.is_file() and path != self.path:
                if path.relative_to(self.folder).as_posix() not in self.expected:
                    path.unlink()
        for path in sorted(self.folder.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir() and not any(path.iterdir()):
                path.rmdir()


def write_mapping(path, mappings, audit):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "case_pdf_mapping"
    fields = list(mappings[0])
    sheet.append(fields)
    for row in mappings:
        sheet.append([row[field] for field in fields])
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
    for column, width in (("A", 12), ("B", 22), ("C", 80), ("D", 80), ("E", 90),
                          ("F", 18), ("G", 22), ("H", 12), ("I", 90)):
        sheet.column_dimensions[column].width = width
    counts = workbook.create_sheet("admission_check")
    counts.append(["field", "value"])
    for field in ("source_file", "source_sha256", "selection_field", "selection_value",
                  "total_csv_records", "selected_csv_records", "admitted_reports",
                  "duplicate_selected_records"):
        counts.append([field, audit[field]])
    counts.append(["exported_qa_reports", len(mappings)])
    counts.append(["exported_qa_questions", sum(row["qa_count"] for row in mappings)])
    counts.append(["exported_original_pdfs", len(mappings)])
    temporary = path.with_name(f".{path.stem}.{uuid.uuid4().hex}.xlsx")
    try:
        workbook.save(temporary)
        os.replace(temporary, path)
    finally:
        workbook.close()
        temporary.unlink(missing_ok=True)


def add_prompt(row, template, qa):
    if not isinstance(row, dict) or not row.get("qa_id") or row.get("qa_full_prompt"):
        return row
    item = qa.get(row["qa_id"])
    if item is None:
        return row
    system, user = render(template, {
        "user_input_json": dump({key: item[key] for key in ("question", "known_information")}),
    })
    return {**row, "qa_full_prompt": f"SYSTEM\n{system}\n\nUSER\n{user}",
            "qa_full_prompt_source": "reconstructed_from_exported_answer_template"}


def validation_counts(summary, manifest):
    return {
        **manifest,
        "expected_answers": len(summary),
        "completed_answers": sum(row["status"] != "missing_answer" for row in summary),
        "completed_evaluations": sum(row["status"] == "scored" for row in summary),
    }


def convert(files, ids, qa, template):
    converted = {}
    source_records = json_value(files, "metadata/source_records.json")
    source_qc = json_value(files, "qc/qc_log.json")
    retained_qc = []
    used_positions = set()
    for row in source_records:
        if row["case_id"] not in ids:
            continue
        first = row["qc_row_start"] - 1
        count = row["qc_row_count"]
        require(first >= 0 and count > 0 and first + count <= len(source_qc),
                f"Invalid source QC range: {row['case_id']}")
        positions = set(range(first, first + count))
        require(not positions & used_positions, "Overlapping source QC ranges")
        used_positions.update(positions)
        retained_qc.extend(source_qc[first:first + count])
    for relative, (_, value) in files.items():
        # Per-case files and model/case subdirectories share the same identity filter.
        filename_id = OLD_ID.match(relative.stem)
        path_ids = [part for part in relative.parts[:-1] if OLD_ID.fullmatch(part)]
        if any(old not in ids for old in path_ids):
            continue
        if filename_id and filename_id.group() not in ids:
            continue
        if isinstance(value, dict) and value.get("case_id") and value["case_id"] not in ids:
            continue
        if relative == Path("metadata/statistics.json"):
            continue
        if relative == Path("qc/qc_log.json"):
            value = retained_qc
        value = filter_records(value, ids)
        if relative == Path("validation/sample_40_manifest.json"):
            value = exported_sample(value, ids)
        else:
            if relative == Path("data/qa.json") or relative == Path("validation/scored_summary.json"):
                value = [add_prompt(row, template, qa) for row in value]
            elif relative.parts[:2] == ("data", "qa") and isinstance(value, dict):
                value["qa_pairs"] = [add_prompt(row, template, qa) for row in value["qa_pairs"]]
            elif relative.parts[0] == "validation" and isinstance(value, dict):
                value = add_prompt(value, template, qa)
            value = remap(value, ids)
        destination = Path(remap(relative.as_posix(), ids))
        require(destination not in converted, f"Remapped path collision: {destination}")
        converted[destination] = value
    # QC offsets must address the new combined log, after discarded cases are removed.
    qc = converted[Path("qc/qc_log.json")]
    for row in converted[Path("metadata/source_records.json")]:
        positions = [i for i, item in enumerate(qc, 1)
                     if str(item.get("qa_id", "")).startswith(row["case_id"] + "-")]
        require(positions and positions == list(range(positions[0], positions[-1] + 1)),
                f"Noncontiguous QC records: {row['case_id']}")
        row.update(qc_row_start=positions[0], qc_row_count=len(positions))
    rss = converted[Path("qc/rss_scores.json")]
    source_rss = json_value(files, "qc/rss_statistics.json")
    converted[Path("qc/rss_statistics.json")] = {
        "scope": "QA-bearing exported cases only", "admitted_reports": len(ids),
        "scored_reports": len(rss), "rss_at_least_6": sum(row["rss"] >= 6 for row in rss),
        "rss_threshold": 6, "source_admitted_reports": source_rss["admitted_reports"],
        "rss_distribution": dict(Counter(str(row["rss"]) for row in rss)),
    }
    if Path("validation/manifest.json") in converted:
        converted[Path("validation/manifest.json")] = validation_counts(
            converted.get(Path("validation/scored_summary.json"), []),
            converted[Path("validation/manifest.json")],
        )
    return converted


def collect_pdfs(root, mappings):
    hashes, names = {}, set()
    started = time.monotonic()
    for done, row in enumerate(mappings, 1):
        name = row["pdf_name"]
        require(name.casefold() not in names, f"Duplicate original PDF filename: {name}")
        names.add(name.casefold())
        row["pdf_export_rel_path"] = (Path(PDF_COLLECTION) / name).as_posix()
        hashes[row["pdf_export_rel_path"]] = file_digest(root / row["pdf_rel_path"])
        if done % 25 == 0 or done == len(mappings):
            elapsed = time.monotonic() - started
            say(f"[PDF INVENTORY] {done}/{len(mappings)} ({done / len(mappings):.1%}) "
                f"elapsed={elapsed:.0f}s ETA={elapsed / done * (len(mappings) - done):.0f}s")
    return hashes


def check_output(build, ids, mappings, root, pdf_hashes):
    folder = build.folder
    cases = read_json(folder / "data/cases.json")
    qa = read_json(folder / "data/qa.json")
    expected = set(ids.values())
    require({row["case_id"] for row in cases} == expected and len(cases) == len(expected),
            "Final case collection mismatch")
    require({row["case_id"] for row in qa} == expected, "Final QA case collection mismatch")
    qa_ids = {row["qa_id"] for row in qa}
    require(len(qa_ids) == len(qa), "Duplicate final QA identifiers")
    qc_ids = {row.get("qa_id") for row in read_json(folder / "qc/qc_log.json")}
    require(qa_ids <= qc_ids, "Final QA missing associated QC record")
    require(len(list((folder / "data/qa").glob("*.json"))) == len(expected),
            "Per-case QA file count mismatch")
    for row in mappings:
        case_id = row["case_id"]
        value = read_json(folder / "data/qa" / f"{case_id}.json")
        require(value["case_id"] == case_id and len(value["qa_pairs"]) == row["qa_count"] > 0,
                f"Empty or inconsistent per-case QA file: {case_id}")
        require(value["qa_pairs"] == [item for item in qa if item["case_id"] == case_id],
                f"Final combined/per-case QA mismatch: {case_id}")
        pdf = folder / row["pdf_export_rel_path"]
        expected_hash = pdf_hashes[row["pdf_export_rel_path"]]
        require(pdf.is_file() and file_digest(pdf) == expected_hash,
                f"Copied original PDF missing or altered: {case_id}")
        require(file_digest(root / row["pdf_rel_path"]) == expected_hash,
                f"Source PDF changed during build: {case_id}")
    pdf_files = list((folder / PDF_COLLECTION).iterdir())
    require(len(pdf_files) == len(mappings)
            and {path.name for path in pdf_files} == {row["pdf_name"] for row in mappings}
            and all(path.is_file() and path.suffix.lower() == ".pdf" for path in pdf_files),
            "Original PDF collection does not match the QA-bearing cases")
    for path in folder.rglob("*"):
        relative = path.relative_to(folder)
        require(not (path.is_dir() and path.name.lower() in {"json", "csv", "splits"}),
                f"Forbidden directory: {relative}")
        require(path.suffix.lower() not in {".csv", ".jsonl"}, f"Forbidden format: {relative}")
        if path.suffix == ".json" and path != build.path:
            value = read_json(path)
            if relative.parts[0] not in {"code", "prompts"} and relative.name != "admission_audit.json":
                require(not OLD_ID.search(dump(value)), f"Unmapped source identifier: {relative}")
            if relative.parts[:2] == ("validation", "answers"):
                require(value.get("qa_id") in qa_ids and value.get("case_id") in expected,
                        f"Validation answer does not belong to final QA: {relative}")
            if relative.parts[:2] == ("validation", "evaluation"):
                require(value.get("qa_id") in qa_ids and value.get("case_id") in expected,
                        f"Validation evaluation does not belong to final QA: {relative}")
    from openpyxl import load_workbook
    workbook = load_workbook(folder / "metadata/case_pdf_mapping.xlsx", read_only=True)
    try:
        rows = list(workbook["case_pdf_mapping"].values)
        require(len(rows) == len(mappings) + 1
                and [row[0] for row in rows[1:]] == [row["case_id"] for row in mappings],
                "XLSX mapping verification failed")
    finally:
        workbook.close()


def main(start=None):
    root = find_root(start)
    config_path = Path.cwd() / "config.json"
    config = read_json(config_path if config_path.is_file() else root / "config.json")
    expected = config.get("single_case_export_v2", {}).get("expected_admitted_reports", 741)
    output = root / "backend/result_v3"
    source = output / "exported"
    destination = output / "exported_v2"
    with pipeline_lock(output):
        require(source.is_dir(), f"Source export missing: {source}")
        admitted, audit = admission_evidence(root / "included_singlecase_papers.csv", expected)
        files = load_snapshot(source)
        source_rss = json_value(files, "qc/rss_scores.json")
        require(len(source_rss) == len(admitted)
                and {normalized_name(row["pdf_name"]) for row in source_rss} == set(admitted),
                "Source RSS inventory does not match the CSV-admitted report population")
        audit["source_rss_reports"] = len(source_rss)
        audit["source_rss_at_least_6"] = sum(
            isinstance(row.get("rss"), (int, float)) and row["rss"] >= 6 for row in source_rss
        )
        ids, mappings, qa = identities(files, admitted, root)
        pdf_hashes = collect_pdfs(root, mappings)
        say(f"[ADMISSION] CSV={audit['total_csv_records']} yes={audit['selected_csv_records']} "
            f"unique={audit['admitted_reports']} QA_cases={len(ids)} questions={len(qa)}")
        template = (source / "prompts/v3_answer_prompt.txt").read_text(encoding="utf-8-sig")
        source_files = sorted(path for path in source.rglob("*") if path.is_file())
        source_hashes = {path.relative_to(source).as_posix(): file_digest(path) for path in source_files}
        code_dir = Path(inspect.getsourcefile(main)).resolve().parent
        code_files = [code_dir / name for name in (
            "run_export_single_case_v3_v2_entry.py", "v3_export_v2.py",
            "v3_export_v2_data.py", "README_EXPORT_SINGLE_CASE_V3_V2.md",
        )]
        fingerprint = digest({
            "version": VERSION, "csv": audit["source_sha256"], "source": source_hashes,
            "mapping": mappings, "pdfs": pdf_hashes,
            "code": {path.name: file_digest(path) for path in code_files},
        })
        build = Build(output, fingerprint)
        converted = convert(files, ids, qa, template)
        stats = {
            "export_version": VERSION, "admitted_reports": audit["admitted_reports"],
            "case_records": len(ids), "retained_qa": len(qa),
            "original_pdf_files": len(mappings), "original_pdf_directory": PDF_COLLECTION,
            "qc_records": len(converted[Path("qc/qc_log.json")]),
            "category_counts": dict(Counter(row["category"] for row in qa.values())),
            "excluded_from_v2_reports": audit["admitted_reports"] - len(ids),
            "structural_manual_review_issues": len(converted.get(Path("qc/manual_review.json"), [])),
            "identity_format": "001, 002, ...; numeric order of original case IDs",
            "source_export": "exported", "source_snapshot_sha256": digest(source_hashes),
            "source_incomplete_cases": json_value(files, "metadata/statistics.json").get(
                "invalid_or_incomplete_cases", 0),
            "export_layout": "Business directories retained; JSON only; no format directories or splits.",
            "qa_full_prompt_note": "Missing prompts reconstructed from the source export template "
                                   "and marked; existing recorded prompts retained.",
            **converted.get(Path("validation/manifest.json"), {}),
        }
        converted[Path("metadata/statistics.json")] = stats
        converted[Path("metadata/admission_audit.json")] = audit
        started = time.monotonic()
        for done, (path, value) in enumerate(sorted(converted.items()), 1):
            build.json(path, value)
            if done % 50 == 0 or done == len(converted):
                elapsed = time.monotonic() - started
                say(f"[EXPORT V2] {done}/{len(converted)} ({done / len(converted):.1%}) "
                    f"elapsed={elapsed:.0f}s ETA={elapsed / done * (len(converted) - done):.0f}s")
        for path in source_files:
            relative = path.relative_to(source)
            if relative.parts[0] in {"code", "prompts"} and path.suffix.lower() not in {
                ".csv", ".jsonl",
            } and path.name not in {item.name for item in code_files}:
                build.write(flat_path(relative), source=path)
        for path in code_files:
            build.write(Path("code") / path.name, source=path)
        started = time.monotonic()
        for done, row in enumerate(mappings, 1):
            build.write(row["pdf_export_rel_path"], source=root / row["pdf_rel_path"],
                        signature=pdf_hashes[row["pdf_export_rel_path"]])
            if done % 25 == 0 or done == len(mappings):
                elapsed = time.monotonic() - started
                say(f"[PDF COPY] {done}/{len(mappings)} ({done / len(mappings):.1%}) "
                    f"elapsed={elapsed:.0f}s ETA={elapsed / done * (len(mappings) - done):.0f}s")
        build.write("metadata/case_pdf_mapping.xlsx",
                    writer=lambda path: write_mapping(path, mappings, audit),
                    signature=digest({"mapping": mappings, "audit": audit, "version": VERSION}))
        build.write("导出内容清单.md", f"""# exported_v2 导出说明

纳入依据：`included_singlecase_papers.csv` 的 `is_single_case=yes`，
共 {audit['admitted_reports']} 篇。CSV 共 {audit['total_csv_records']} 条记录。
本包仅保留最终有 QA 的 {len(ids)} 篇病例、{len(qa)} 题。

- `data/cases/<001>.json`：病例；`data/cases.json`：合并病例。
- `data/qa/<001>.json`：非空 QA；`data/qa.json`：合并 QA。
- `raw_cases/`、`metadata/`、`qc/`、`validation/`、`prompts/`、`code/` 保留业务结构。
- 所有数据用 JSON；没有 CSV、JSONL、格式子目录或 splits。
- 病例 ID 从 `001` 连续编号；QA ID 如 `001-diagnosis_01`。
- `metadata/case_pdf_mapping.xlsx`：新 ID、旧 ID、原 PDF 文件名和路径、CSV 记录序号。
- `{PDF_COLLECTION}/`：有 QA 病例对应的 {len(mappings)} 份原始 PDF，保留原文件名；
  对应表的 pdf_export_rel_path 指向本包内文件。
- `metadata/admission_audit.json`：741 篇纳入报告的逐条 CSV 依据和源文件 SHA256。
- `metadata/statistics.json`：本包实际数量；`qc/rss_statistics.json` 仅统计本包病例。
- 原抽样名单不重抽；导出名单的 fingerprint 重新计算，source_fingerprint 保留原值。
- 历史请求/结果指纹保留为来源依据，不用于对重编号后的数据进行流水线续跑。
- 缺失的 qa_full_prompt 按本源包模板补全并标明 reconstructed 来源。

这是既有 exported 快照的离线转换，不发起模型调用。源包及原始 PDF 保留。
使用 `code/README_EXPORT_SINGLE_CASE_V3_V2.md` 查看入口和断点续跑说明。
""")
        build.clean_stale()
        check_output(build, ids, mappings, root, pdf_hashes)
        require(file_digest(root / "included_singlecase_papers.csv") == audit["source_sha256"],
                "Admission CSV changed during export")
        require({path.relative_to(source).as_posix(): file_digest(path)
                 for path in source.rglob("*") if path.is_file()} == source_hashes,
                "Source export changed during build; rerun to use a consistent snapshot")
        build.path.unlink(missing_ok=True)
        backup = None
        if destination.exists():
            backup = output / ("exported_v2_previous_" + uuid.uuid4().hex)
            os.replace(destination, backup)
        try:
            os.replace(build.folder, destination)
        except OSError:
            if backup and not destination.exists():
                os.replace(backup, destination)
            raise
        say(f"[EXPORT V2 DONE] {destination}: reports={len(ids)} QA={len(qa)} "
            f"PDFs={len(mappings)} mapping=metadata/case_pdf_mapping.xlsx")
        return destination


if __name__ == "__main__":
    from .v3_runtime import get_script_dir
    main(get_script_dir(inspect.getsourcefile(main)))
