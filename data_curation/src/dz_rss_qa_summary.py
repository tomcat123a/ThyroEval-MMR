"""RSS 审核与 QA 汇总的数据关联，不调用模型或修改来源数据。"""

from __future__ import annotations

import csv
import json
import re
import time
from collections import defaultdict
from pathlib import Path

FIELDS = (
    "pdf_name", "raw_paper_id", "case_id", "rss", "rss_pass", "qa_eligible",
    "extraction_reviews_10pct", "recheck",
    "qa_type_diagnosis", "manual_confirmed_type_diagnosis",
    "qa_type_treatment", "manual_confirmed_type_treatment",
    "qa_type_prognosis", "manual_confirmed_type_prognosis", "qa_items_number",
    "qa_items_manual_reviewed", "qa_items_manual_reviewed_number",
)
BASE_FIELDS = ("pdf_name", "case_id", "rss", "rss_pass", "qa_eligible")
EXPECTED_ROWS = 741
QA_TYPES = ("diagnosis", "treatment", "prognosis")
TYPE_ALIASES = {"diagnosis": "diagnosis", "treatment_decision": "treatment",
                "treatment": "treatment", "prognosis": "prognosis"}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_raw_paper_ids(root: Path, names: list[str]) -> dict[str, str]:
    """按 PDF 精确匹配 step00 编号，同时检查 step02 的保留文献范围。"""
    exported = root / "data_curation" / "exported"
    tables = {}
    for step in ("step00_raw_papers", "step02_single_case"):
        path = exported / step / "文献列表.csv"
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not {"pdf_name", "raw_paper_id"}.issubset(reader.fieldnames or []):
                raise ValueError(f"文献表缺少 pdf_name/raw_paper_id 列：{path}")
            mapping = {}
            seen_ids = set()
            for row in reader:
                name, raw_id = row.get("pdf_name"), row.get("raw_paper_id")
                if not name or not raw_id or not re.fullmatch(r"[0-9]+", raw_id):
                    raise ValueError(f"文献表编号缺失或格式无效：{path}: {name}")
                if name in mapping or raw_id in seen_ids:
                    raise ValueError(f"文献表 PDF 或 raw_paper_id 重复：{path}: {name}")
                mapping[name] = raw_id
                seen_ids.add(raw_id)
        tables[step] = mapping
    raw, single = tables["step00_raw_papers"], tables["step02_single_case"]
    if set(names) != set(single) or len(names) != len(single):
        raise ValueError("RSS 文献范围与 step02 文献列表不一致")
    for name in names:
        if name not in raw or single[name] != raw[name]:
            raise ValueError(f"step00/step02 编号缺失或不一致：{name}")
    return {name: raw[name] for name in names}


def load_qa_by_pdf(package: Path) -> dict[str, list[tuple[str, str, str]]]:
    """两份导出包分别映射编号，不能假设人工审核包沿用原包编号。"""
    records = load_json(package / "metadata" / "source_records.json")
    questions = load_json(package / "data" / "qa.json")
    if not isinstance(records, list) or not isinstance(questions, list):
        raise ValueError(f"QA 或 source_records 必须为 JSON 数组：{package}")
    mapping = {}
    pdfs = set()
    for row in records:
        case_id, name = str(row["case_id"]), row["pdf_name"]
        if case_id in mapping or name in pdfs:
            raise ValueError(f"QA 包病例映射重复：{package}: {case_id}")
        mapping[case_id] = name
        pdfs.add(name)
    result = defaultdict(list)
    seen = set()
    for row in questions:
        case_id, qa_id = str(row["case_id"]), str(row["qa_id"])
        if case_id not in mapping or not qa_id or ";" in qa_id or qa_id in seen:
            raise ValueError(f"QA 编号缺失、重复或无法映射：{package}: {qa_id}")
        category = TYPE_ALIASES.get(str(row.get("category", "")).strip().lower())
        prefix = f"{case_id}-"
        if category is None or not qa_id.startswith(prefix):
            raise ValueError(f"QA 题型或编号前缀无法识别：{package}: {qa_id}")
        seen.add(qa_id)
        # 去掉包内重编号前缀，以同一 PDF 下的题型及题号关联人工审核题。
        result[mapping[case_id]].append((qa_id, category, qa_id[len(prefix):]))
    return dict(result)


def manual_case_ids(package: Path) -> dict[str, str]:
    records = load_json(package / "metadata" / "source_records.json")
    result = {}
    seen = set()
    for row in records:
        case_id, name = str(row["case_id"]), row["pdf_name"]
        if not re.fullmatch(r"[0-9]{3}", case_id) or case_id in seen or name in result:
            raise ValueError(f"人工审核病例编号不是唯一的三位文本：{case_id}")
        path = package / "data" / "cases" / f"{case_id}.json"
        if load_json(path).get("case_id") != case_id:
            raise ValueError(f"人工审核病例内容与文件名不一致：{path}")
        seen.add(case_id)
        result[name] = path.stem
    files = {path.stem for path in (package / "data" / "cases").glob("*.json")}
    if files != seen:
        raise ValueError("人工审核病例文件与 source_records 的编号集合不一致")
    return result


def load_sample_names(path: Path) -> set[str]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if "pdf文件名" not in (reader.fieldnames or []):
            raise ValueError(f"抽样表缺少 pdf文件名 列：{path}")
        names = set()
        for row in reader:
            name = row.get("pdf文件名")
            if not name:
                raise ValueError(f"抽样表存在空 PDF 名：{path}")
            names.add(name)
    return names


def boolean(value) -> bool:
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ValueError(f"无效布尔值：{value!r}")


def build_summary(root: Path, rows: list[dict]) -> list[dict]:
    base = root / "backend" / "result_v3"
    samples = load_sample_names(base / "extraction_reviews_10pct" / "extraction_reviews_sample.csv")
    qa = load_qa_by_pdf(base / "exported_v2")
    manual = load_qa_by_pdf(base / "exported_v2_manual_confirmed")
    case_ids = manual_case_ids(base / "exported_v2_manual_confirmed")
    if len(rows) != EXPECTED_ROWS:
        raise ValueError(f"RSS 输入应有 {EXPECTED_ROWS} 条记录，实际 {len(rows)}")
    raw_ids = load_raw_paper_ids(root, [row["pdf_name"] for row in rows])
    seen_names, seen_ids = set(), set()
    output = []
    started = time.monotonic()
    for index, row in enumerate(rows, 1):
        name, case_id = row["pdf_name"], row["case_id"]
        if (
            not isinstance(name, str) or not isinstance(case_id, str)
            or not re.fullmatch(r"case_id_[0-9]{4}", case_id)
            or name in seen_names or case_id in seen_ids
        ):
            raise ValueError(f"RSS 身份列缺失、重复或格式错误：{case_id}")
        seen_names.add(name)
        seen_ids.add(case_id)
        # 缺失或损坏 JSON 不当作 excluded，防止隐藏关联错误。
        extraction = load_json(base / "extraction" / f"{case_id}.json")
        if extraction.get("case_id") != case_id or extraction.get("pdf_name") != name:
            raise ValueError(f"抽取文件与 RSS 身份不一致：{case_id}")
        status = str(extraction.get("audit_status", "")).strip().lower()
        recheck = {
            "accept": "accept", "review": "repaired_then_accept",
            "reivew": "repaired_then_accept",
        }.get(status, "accept")
        ids, reviewed = qa.get(name, []), manual.get(name, [])
        question_keys = {(category, suffix) for _, category, suffix in ids}
        manual_keys = {(category, suffix) for _, category, suffix in reviewed}
        if not manual_keys.issubset(question_keys):
            raise ValueError(f"人工审核 QA 无法关联到原 QA 题目：{name}")
        type_flags = {}
        for category in QA_TYPES:
            type_flags[f"qa_type_{category}"] = int(any(key[0] == category for key in question_keys))
            type_flags[f"manual_confirmed_type_{category}"] = any(
                key[0] == category for key in question_keys & manual_keys
            )
        score = float(row["rss"])
        if not score.is_integer() or not 0 <= score <= 10:
            raise ValueError(f"无效 RSS：{case_id}: {row['rss']}")
        output.append({
            "pdf_name": name, "raw_paper_id": raw_ids[name],
            "case_id": case_ids.get(name, ""), "rss": int(score),
            "rss_pass": boolean(row["rss_pass"]),
            "qa_eligible": boolean(row["qa_eligible"]),
            "extraction_reviews_10pct": name in samples, "recheck": recheck,
            **type_flags, "qa_items_number": len(ids),
            "qa_items_manual_reviewed": ";".join(qa_id for qa_id, _, _ in reviewed),
            "qa_items_manual_reviewed_number": len(reviewed),
        })
        if index % 100 == 0 or index == len(rows):
            remaining = (time.monotonic() - started) / index * (len(rows) - index)
            print(f"[RSS QA汇总] {index}/{len(rows)}，预计剩余 {remaining:.1f} 秒", flush=True)
    for label, names in (("抽样", samples), ("QA", set(qa)),
                         ("人工审核QA", set(manual)), ("人工审核病例", set(case_ids))):
        missing = names - seen_names
        if missing:
            raise ValueError(f"{label}有 {len(missing)} 篇文献不在 RSS 表中：{sorted(missing)[:3]}")
    return output
