"""按人工确认 QA 清单生成 v2 子集及配套统计的 IDE 入口。"""
from __future__ import annotations

import inspect
import os
import re
import shutil
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

if not __package__:
    from v3_runtime import get_script_dir

    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import atomic_text, digest, find_root, get_script_dir, read_json, save_json, say
from .v3_statistics import cohort_tables
from .v3_stats_workbook import sheet_title

WORKBOOK = "ThyroCaseQA_public_QA_by_name.xlsx"
SHEET = "04_人工确认筛选"
EXPECTED_QUESTIONS = 1210
SOURCE = "backend/result_v3/exported_v2"
QUESTION_SOURCE = "backend/result_v3/.exported_v2_building"
EXPORT_NAME = "exported_v2_manual_confirmed"
STATISTICS_NAME = "结果汇总统计"
PDF_DIR = "原始PDF文件合集"
QA_CORE_FIELDS = ("case_id", "qa_id", "category", "question", "reference_answer")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_sheet(path, name):
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        require(name in book.sheetnames, f"缺少工作表：{name}")
        rows = book[name].iter_rows(values_only=True)
        header = [str(value).strip() if value is not None else "" for value in next(rows)]
        require(len(header) == len(set(header)), f"表头重复：{name}")
        return header, [dict(zip(header, row)) for row in rows]
    finally:
        book.close()


def index_rows(rows, key, label):
    result = {}
    for row in rows:
        value = str(row.get(key) or "").strip()
        require(value and value not in result, f"{label}缺少或重复 {key}: {value}")
        result[value] = row
    return result


def load_selection(root, source, build):
    header, rows = read_sheet(root / WORKBOOK, SHEET)
    require({"qa_id", "case_id", "category"} <= set(header), "筛选表缺少必要列")
    _, mapping = read_sheet(source / "metadata/case_pdf_mapping.xlsx", "case_pdf_mapping")
    old_map = index_rows(mapping, "original_case_id", "原病例映射")
    index_rows(mapping, "case_id", "导出病例映射")
    _, build_mapping = read_sheet(build / "metadata/case_pdf_mapping.xlsx", "case_pdf_mapping")
    build_map = index_rows(build_mapping, "original_case_id", "构建目录映射")
    source_qa = index_rows(read_json(source / "data/qa.json"), "qa_id", "已发布 QA")
    build_qa = index_rows(read_json(build / "metadata/qa_metadata.json"), "qa_id", "逐题元数据")
    selected, counts, categories = {}, Counter(), Counter()
    started = time.monotonic()
    for row in rows:
        old_qa = str(row.get("qa_id") or "").strip()
        if not old_qa:
            continue
        old_case = str(row.get("case_id") or "").strip()
        category = str(row.get("category") or "").strip()
        require(old_case in old_map and old_case in build_map, f"病例无映射：{old_case}")
        new_case = str(old_map[old_case]["case_id"]).strip()
        require(new_case == str(build_map[old_case]["case_id"]).strip(),
                f"构建与发布病例编号不一致：{old_case}")
        require(old_qa.startswith(old_case + "-"), f"病例与 QA 编号不一致：{old_qa}")
        new_qa = new_case + old_qa[len(old_case):]
        require(new_qa not in selected, f"筛选表 QA 重复：{old_qa}")
        require(new_qa in source_qa and new_qa in build_qa, f"QA 不存在：{old_qa}")
        item = source_qa[new_qa]
        require(item.get("case_id") == new_case and item.get("category") == category,
                f"题型或病例不一致：{old_qa}")
        filename = str(build_qa[new_qa].get("qa_file_name") or "")
        require(filename and Path(filename).name == filename, f"逐题文件名无效：{new_qa}")
        question_file = build / "data/qa" / filename
        require(question_file.is_file(), f"缺少逐题文件：{question_file}")
        question = read_json(question_file)
        require(question.get("qa_id") == new_qa and question.get("qa_file_name") == filename,
                f"逐题文件标识不一致：{filename}")
        require(all(question.get(key) == item.get(key) for key in QA_CORE_FIELDS),
                f"逐题文件与已发布 QA 核心内容不同：{filename}")
        selected[new_qa] = {"original_qa_id": old_qa, "case_id": new_case,
                            "category": category, "qa_file_name": filename}
        counts[new_case] += 1
        categories[category] += 1
        done = len(selected)
        if done % 100 == 0 or done == EXPECTED_QUESTIONS:
            elapsed = time.monotonic() - started
            remaining = max(0, EXPECTED_QUESTIONS - done)
            say(f"[逐题核对] {done}/{EXPECTED_QUESTIONS} 耗时={elapsed:.0f}s "
                f"预计剩余={elapsed / done * remaining:.0f}s")
    require(len(selected) == EXPECTED_QUESTIONS,
            f"筛选题数为 {len(selected)}，预期 {EXPECTED_QUESTIONS}")
    retained = [row for row in mapping if str(row["case_id"]).strip() in counts]
    require(len(retained) == len(counts), "病例映射数量不一致")
    say(f"[筛选] QA={len(selected)} 病例={len(counts)} 题型={dict(categories)}")
    return selected, counts, categories, retained


def filtered(rows, key, allowed):
    return [row for row in rows if str(row.get(key) or "").strip() in allowed]


def copy_case_files(src, dst, cases):
    dst.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.glob("*.json")):
        if path.stem in cases:
            shutil.copy2(path, dst / path.name)


def write_mapping(source, destination, counts):
    from openpyxl import load_workbook

    book = load_workbook(source)
    try:
        sheet = book["case_pdf_mapping"]
        headers = {str(cell.value): cell.column for cell in sheet[1]}
        require({"case_id", "qa_count"} <= set(headers), "病例映射缺少字段")
        for number in range(sheet.max_row, 1, -1):
            case_id = str(sheet.cell(number, headers["case_id"]).value or "").strip()
            if case_id not in counts:
                sheet.delete_rows(number)
            else:
                sheet.cell(number, headers["qa_count"]).value = counts[case_id]
        sheet.auto_filter.ref = sheet.dimensions
        for name in list(book.sheetnames):
            if name != "case_pdf_mapping":
                del book[name]
        book.save(destination)
    finally:
        book.close()


def write_validation(src, dst, selected, cases):
    summary = filtered(read_json(src / "validation/scored_summary.json"), "qa_id", selected)
    save_json(dst / "validation/scored_summary.json", summary)
    sample = read_json(src / "validation/sample_40_manifest.json")
    sample["source_fingerprint"] = sample.get("source_fingerprint", sample.get("fingerprint"))
    sample["population"] = filtered(sample.get("population", []), "case_id", cases)
    sample["case_ids"] = [case for case in sample.get("case_ids", []) if case in cases]
    sample["sample_size"] = len(sample["case_ids"])
    sample["fingerprint"] = digest({key: sample[key] for key in ("population", "sample_size", "seed")})
    sample["identity_scope"] = "原抽样名单的人工确认 QA 子集，不是重新随机抽样"
    save_json(dst / "validation/sample_40_manifest.json", sample)
    manifest = read_json(src / "validation/manifest.json")
    manifest.update(sampled_reports=len(sample["case_ids"]), expected_answers=len(summary),
                    completed_answers=sum(row.get("status") != "missing_answer" for row in summary),
                    completed_evaluations=sum(row.get("status") == "scored" for row in summary),
                    sample_status="filtered_subset_of_original_sample")
    save_json(dst / "validation/manifest.json", manifest)
    for section in ("answers", "evaluation"):
        base = src / "validation" / section
        target = dst / "validation" / section
        target.mkdir(parents=True, exist_ok=True)
        for path in base.rglob("*.json"):
            relative = path.relative_to(base)
            if len(relative.parts) == 3 and relative.parts[1] in cases and path.stem in selected:
                out = target / relative
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, out)
    return manifest


def build_export(src, dst, selected, counts, categories, mapping):
    cases = set(counts)
    for name in ("code", "prompts"):
        shutil.copytree(src / name, dst / name)
    for name in ("metadata/data_dictionary.json", "metadata/export_errors.json",
                 "metadata/admission_audit.json"):
        target = dst / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / name, target)
    for name in ("data/cases", "raw_cases", "qc/extraction_reviews", "qc/manual_review"):
        copy_case_files(src / name, dst / name, cases)

    all_qa = filtered(read_json(src / "data/qa.json"), "qa_id", selected)
    require(len(all_qa) == len(selected), "合并 QA 数量不一致")
    save_json(dst / "data/qa.json", all_qa)
    save_json(dst / "data/cases.json", filtered(read_json(src / "data/cases.json"), "case_id", cases))
    question_ids = set()
    for case_id in sorted(cases):
        data = read_json(src / "data/qa" / f"{case_id}.json")
        data["qa_pairs"] = filtered(data["qa_pairs"], "qa_id", selected)
        require(len(data["qa_pairs"]) == counts[case_id], f"逐病例 QA 数量错误：{case_id}")
        save_json(dst / "data/qa" / f"{case_id}.json", data)
        for item in data["qa_pairs"]:
            qa_id = item["qa_id"]
            require(isinstance(qa_id, str) and
                    re.fullmatch(r"[A-Za-z0-9_-]+", qa_id) and qa_id not in question_ids,
                    f"逐题 QA 编号无效或重复：{qa_id}")
            question_ids.add(qa_id)
            save_json(dst / "data/qa_by_qaid" / f"{qa_id}.json", item)
    require(question_ids == set(selected), "逐题 QA 集合与筛选结果不一致")
    for name, key, allowed in (
        ("metadata/case_metadata.json", "case_id", cases),
        ("metadata/source_licences.json", "case_id", cases),
        ("qc/rss_scores.json", "case_id", cases),
        ("qc/extraction_reviews.json", "case_id", cases),
        ("qc/manual_review.json", "case_id", cases),
        ("metadata/qa_metadata.json", "qa_id", selected),
        ("qc/qc_log.json", "qa_id", selected),
    ):
        save_json(dst / name, filtered(read_json(src / name), key, allowed))

    qc = read_json(dst / "qc/qc_log.json")
    require(len(qc) == len(selected), "QC 数量与筛选 QA 数量不一致")
    records = filtered(read_json(src / "metadata/source_records.json"), "case_id", cases)
    for record in records:
        case_id = str(record["case_id"])
        positions = [index for index, row in enumerate(qc, 1)
                     if str(row.get("qa_id", "")).startswith(case_id + "-")]
        require(len(positions) == counts[case_id] and
                positions == list(range(positions[0], positions[-1] + 1)),
                f"QC 索引不连续：{case_id}")
        record.update(qa_count=counts[case_id], qc_row_start=positions[0],
                      qc_row_count=len(positions))
    require(len(records) == len(cases), "来源记录与病例数量不一致")
    save_json(dst / "metadata/source_records.json", records)
    manifest = write_validation(src, dst, selected, cases)
    pdf_dst = dst / PDF_DIR
    pdf_dst.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    for done, row in enumerate(mapping, 1):
        relative = Path(str(row.get("pdf_export_rel_path") or ""))
        require(not relative.is_absolute() and ".." not in relative.parts and
                relative.parts and relative.parts[0] == PDF_DIR, "PDF 路径不安全")
        pdf = src / relative
        require(pdf.is_file(), f"缺少 PDF：{pdf}")
        target = dst / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf, target)
        if done % 25 == 0 or done == len(mapping):
            elapsed = time.monotonic() - started
            say(f"[PDF] {done}/{len(mapping)} 耗时={elapsed:.0f}s "
                f"预计剩余={elapsed / done * (len(mapping) - done):.0f}s")
    write_mapping(src / "metadata/case_pdf_mapping.xlsx",
                  dst / "metadata/case_pdf_mapping.xlsx", counts)
    stats = read_json(src / "metadata/statistics.json")
    source_case_count = stats["case_records"]
    stats.update(case_records=len(cases), retained_qa=len(selected),
                 original_pdf_files=len(mapping), qc_records=len(qc),
                 category_counts=dict(categories),
                 excluded_from_v2_reports=source_case_count - len(cases),
                 excluded_from_admitted_reports=stats["admitted_reports"] - len(cases),
                 structural_manual_review_issues=len(read_json(dst / "qc/manual_review.json")),
                 selection_sheet=SHEET, selection_workbook=WORKBOOK)
    for key in ("sampled_reports", "expected_answers", "completed_answers",
                "completed_evaluations", "sample_status"):
        stats[key] = manifest[key]
    save_json(dst / "metadata/statistics.json", stats)
    rss = read_json(dst / "qc/rss_scores.json")
    require(len(rss) == len(cases), "RSS 数量与病例不一致")
    save_json(dst / "qc/rss_statistics.json", {
        "scope": "人工确认 QA 子集病例", "admitted_reports": len(cases),
        "scored_reports": len(rss), "rss_at_least_6": sum(row["rss"] >= 6 for row in rss),
        "rss_threshold": 6, "source_admitted_reports": stats["admitted_reports"],
        "rss_distribution": dict(Counter(str(row["rss"]) for row in rss)),
    })
    atomic_text(dst / "导出内容清单.md", (
        f"# 人工确认 QA 子集\n\n来源：`{WORKBOOK}` 的 `{SHEET}`，"
        f"仅保留 `qa_id` 有值的 {len(selected)} 题，涉及 {len(cases)} 篇病例。\n\n"
        "病例编号和 QA 编号保持 `exported_v2` 原值，不重新排序编号。"
        "`data/qa/<case_id>.json` 和 `data/qa.json` 均只含入选题目。\n\n"
        "`data/qa_by_qaid/<qa_id>.json` 每个文件保存一条完整 QA，"
        "内容与逐病例文件中对应的 `qa_pairs` 条目一致。\n\n"
        "业务目录和逐病例 QA 格式与 `exported_v2_public` 一致；"
        "映射工作簿只包含 `case_pdf_mapping` 工作表。\n\n"
        "病例、原始抽取、PDF、病例元数据及审核记录按入选病例保留；"
        "QA 元数据、QC、验证问答和评分按入选 QA 筛选。"
        "验证名单是原抽样名单的子集，并非重新抽样。\n\n"
        "`metadata/admission_audit.json` 与 `code/`、`prompts/` 是原始总体审计和历史代码，"
        "不表示均属于本子集。`source_incomplete_cases` 为原总体口径；"
        "原始任务指纹仅供溯源。\n\n"
        "**人工确认筛选不等于许可证审查或公开授权，PDF 和其他内容不得据此假定可公开。**\n"
    ))


def validate_export(dst, selected, counts):
    from openpyxl import load_workbook

    cases = set(counts)
    expected = set(selected)
    for name in ("code", "prompts", "data/cases", "data/qa", "data/qa_by_qaid", "metadata",
                 "qc/extraction_reviews", "qc/manual_review", "raw_cases",
                 "validation/answers", "validation/evaluation", PDF_DIR):
        require((dst / name).is_dir(), f"导出目录缺失：{name}")
    for name in ("导出内容清单.md", "metadata/data_dictionary.json",
                 "metadata/export_errors.json", "metadata/admission_audit.json",
                 "metadata/statistics.json", "qc/manual_review.json",
                 "qc/rss_statistics.json", "validation/manifest.json",
                 "validation/sample_40_manifest.json"):
        require((dst / name).is_file(), f"导出文件缺失：{name}")
    book = load_workbook(dst / "metadata/case_pdf_mapping.xlsx", read_only=True, data_only=True)
    try:
        require(book.sheetnames == ["case_pdf_mapping"], "病例映射工作簿格式不一致")
    finally:
        book.close()
    combined_cases = index_rows(read_json(dst / "data/cases.json"), "case_id", "导出病例")
    combined_qa = index_rows(read_json(dst / "data/qa.json"), "qa_id", "导出 QA")
    require(set(combined_cases) == cases and set(combined_qa) == expected, "导出病例或 QA 集合不一致")
    for name in ("metadata/case_metadata.json", "metadata/source_licences.json",
                 "qc/rss_scores.json", "qc/extraction_reviews.json"):
        rows = index_rows(read_json(dst / name), "case_id", name)
        require(set(rows) == cases, f"病例集合不一致：{name}")
    for name in ("metadata/qa_metadata.json", "qc/qc_log.json"):
        rows = index_rows(read_json(dst / name), "qa_id", name)
        require(set(rows) == expected, f"QA 集合不一致：{name}")
    require({path.stem for path in (dst / "data/qa").glob("*.json")} == cases,
            "逐病例 QA 文件集合不一致")
    require({path.stem for path in (dst / "data/qa_by_qaid").glob("*.json")} == expected,
            "逐题 QA 文件集合不一致")
    require({path.stem for path in (dst / "data/cases").glob("*.json")} == cases,
            "逐病例文件集合不一致")
    for case_id in cases:
        case = read_json(dst / "data/cases" / f"{case_id}.json")
        require(case == combined_cases[case_id], f"单病例与合并病例不一致：{case_id}")
        per_case = read_json(dst / "data/qa" / f"{case_id}.json")
        require(per_case.get("case_id") == case_id, f"逐病例 QA 编号错误：{case_id}")
        qa = index_rows(per_case.get("qa_pairs", []), "qa_id", f"{case_id} QA")
        require(len(qa) == counts[case_id] and
                all(combined_qa.get(key) == value for key, value in qa.items()),
                f"逐病例与合并 QA 不一致：{case_id}")
        require(all(read_json(dst / "data/qa_by_qaid" / f"{key}.json") == value
                    for key, value in qa.items()), f"逐题 QA 内容不一致：{case_id}")
    summary = read_json(dst / "validation/scored_summary.json")
    require(all(row.get("qa_id") in expected and row.get("case_id") in cases for row in summary),
            "验证汇总包含未选中 QA")
    for section in ("answers", "evaluation"):
        for path in (dst / "validation" / section).rglob("*.json"):
            require(path.stem in expected, f"验证文件包含未选中 QA：{path}")
    require(sum(counts.values()) == len(expected) == EXPECTED_QUESTIONS, "最终题数不一致")
    say(f"[核对] 病例={len(cases)} QA={len(expected)}，病例与题目关联一致")


def make_workbook(directory, tables):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font, PatternFill

    book = Workbook(write_only=True)
    for name, (rows, fields) in tables.items():
        title = sheet_title(name)
        require("QA" in title.upper(), f"非 QA 工作表：{title}")
        sheet = book.create_sheet(title)
        sheet.freeze_panes = "A2"
        header = []
        for field in fields or ["no_records"]:
            cell = WriteOnlyCell(sheet, value=field)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="24564D")
            header.append(cell)
        sheet.append(header)
        for row in rows:
            values = []
            for field in fields:
                raw = row.get(field)
                if isinstance(raw, (dict, list)):
                    import json
                    raw = json.dumps(raw, ensure_ascii=False, allow_nan=False)
                if isinstance(raw, str):
                    raw = ILLEGAL_CHARACTERS_RE.sub("", raw)
                    if len(raw) > 32767:
                        raw = raw[:32740] + " [truncated; see JSON/CSV]"
                cell = WriteOnlyCell(sheet, value=raw)
                if isinstance(raw, str):
                    cell.data_type = "s"
                values.append(cell)
            sheet.append(values)
    book.save(directory / "single_case_statistics_v3.xlsx")
    book.close()


def build_statistics(src, output, selected, counts, categories):
    rss = index_rows(read_json(src / "qc/rss_scores.json"), "case_id", "RSS")
    reviews = index_rows(read_json(src / "qc/extraction_reviews.json"), "case_id", "审核")
    sources = index_rows(read_json(src / "metadata/source_records.json"), "case_id", "病例来源")
    rows = []
    for case_id in sorted(counts):
        require(case_id in rss and case_id in reviews and case_id in sources,
                f"统计病例缺少来源、评分或审核：{case_id}")
        raw = read_json(src / "raw_cases" / f"{case_id}.json")
        review = reviews[case_id]
        basis = review.get("fidelity_basis") or {}
        decision = (review.get("extraction_review") or {}).get("decision")
        require(raw.get("case_id") == case_id and isinstance(raw.get("record"), dict)
                and raw["record"].get("case_id") == case_id, f"抽取快照不一致：{case_id}")
        require(rss[case_id]["rss"] >= 6 and decision == "accept",
                f"病例不符合原 QA 准入条件：{case_id}")
        rows.append({
            "case_id": case_id, "pdf_name": sources[case_id]["pdf_name"],
            "rss": rss[case_id]["rss"], "record": raw["record"],
            "extraction_review_decision": decision, "faithful": basis.get("faithful"),
            "audit_round": basis.get("audit_round"), "qa_count": counts[case_id],
        })
    require(sum(row["qa_count"] for row in rows) == EXPECTED_QUESTIONS, "统计 QA 总数不一致")
    tables = {}
    cohort_tables(output, "qa_eligible", rows, tables)
    make_workbook(output, tables)
    atomic_text(output / "统计说明.md", (
        f"# 人工确认 QA 子集统计\n\n"
        f"筛选表：`{WORKBOOK}` / `{SHEET}`；以非空 `qa_id` 为准。"
        f"共 {len(selected)} 题，涉及 {len(rows)} 篇不同病例。\n\n"
        f"题型数量：{dict(categories)}。病例编号沿用 `exported_v2`；"
        "`qa_count` 是每篇病例入选的题数，求和为题目总数。\n\n"
        "统计使用同一导出快照的 `raw_cases` 原始抽取、RSS 和审核记录；"
        "每个病例计数一次。检查和时间线按原始数组条目统计，"
        "不是去重后的临床操作数。百分比以对应表所列分母为准。\n\n"
        "工作簿仅含名称带 QA 的统计表；`csv/` 与 `json/` 是同一批表的完整附件。"
        "Excel 过长单元格可能截断，完整内容见 JSON/CSV。"
        "该筛选不是许可证合规或公开授权判断。\n"
    ))


def publish(staged_pairs):
    published = []
    try:
        for staged, destination in staged_pairs:
            backup = None
            if destination.exists():
                backup = destination.with_name(f"{destination.name}_previous_{uuid.uuid4().hex}")
                os.replace(destination, backup)
            try:
                os.replace(staged, destination)
            except Exception:
                if backup is not None:
                    os.replace(backup, destination)
                raise
            published.append((destination, backup))
    except Exception:
        for destination, backup in reversed(published):
            os.replace(destination, destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.unpublished"))
            if backup is not None:
                os.replace(backup, destination)
        raise
    for destination, backup in published:
        if backup:
            say(f"[备份] {destination} 原结果保留在 {backup}")


def main(start=None):
    root = find_root(start)
    src = root / SOURCE
    build = root / QUESTION_SOURCE
    require(src.is_dir() and build.is_dir(), "缺少原始导出或逐题构建快照")
    selected, counts, categories, mapping = load_selection(root, src, build)
    parent = src.parent
    token = uuid.uuid4().hex
    export_tmp = parent / f".{EXPORT_NAME}.{token}.building"
    stats_tmp = parent / f".manual_qa_statistics.{token}.building"
    export_tmp.mkdir()
    stats_tmp.mkdir()
    try:
        build_export(src, export_tmp, selected, counts, categories, mapping)
        validate_export(export_tmp, selected, counts)
        build_statistics(src, stats_tmp, selected, counts, categories)
        publish([(export_tmp, parent / EXPORT_NAME),
                 (stats_tmp, parent / STATISTICS_NAME)])
    except Exception:
        shutil.rmtree(export_tmp, ignore_errors=True)
        shutil.rmtree(stats_tmp, ignore_errors=True)
        raise
    say(f"[完成] 病例={len(counts)} QA={len(selected)}；导出={parent / EXPORT_NAME}；"
        f"统计={parent / STATISTICS_NAME}")
    return {"reports": len(counts), "questions": len(selected),
            "export": str(parent / EXPORT_NAME), "statistics": str(parent / STATISTICS_NAME)}


if __name__ == "__main__":
    try:
        main(get_script_dir(inspect.getsourcefile(main)))
    except Exception as exc:
        print(f"[错误] {exc}", flush=True)
        raise
