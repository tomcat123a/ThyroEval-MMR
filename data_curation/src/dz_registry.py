"""文献登记与元数据索引模块。

两个核心产物：
1) raw_paper_id 映射：扫描 case-reports-used 下的全部 PDF，按“文件名前缀数字”自然排序后
   从 001 连续编号，建立 pdf_name <-> raw_paper_id 的稳定映射（全流水线共用）。
2) 元数据索引：从 backend/result_v1/exported/cases 读取 title/journal/year/doi，
   从 backend/result_v3/cases 读取 licence（缺失时留空，交由 LLM 提取补齐）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from dz_common import PDF_SUFFIX, normalize_name, say

RAW_ID_WIDTH = 3
_LEAD_NUMBER = re.compile(r"\s*(\d+)")


def _leading_number(name: str) -> Optional[int]:
    match = _LEAD_NUMBER.match(name)
    return int(match.group(1)) if match else None


def _sort_key(name: str) -> tuple:
    number = _leading_number(name)
    # 无数字前缀的排在最后，再按名称字典序，保证结果稳定可复现
    return (0, number, name.lower()) if number is not None else (1, 0, name.lower())


def build_raw_registry(root: Path) -> Dict[str, Any]:
    """扫描 case-reports-used，生成 raw_paper_id 映射。"""
    source = Path(root) / "case-reports-used"
    pdfs = sorted(
        (p for p in source.rglob("*") if p.is_file() and p.suffix.lower() == PDF_SUFFIX),
        key=lambda p: _sort_key(p.name),
    )
    by_name: Dict[str, Dict[str, Any]] = {}
    if not pdfs:
        raise FileNotFoundError(f"No source PDFs in {source}")
    by_norm: Dict[str, Dict[str, Any]] = {}
    ordered: List[Dict[str, Any]] = []
    for index, path in enumerate(pdfs, start=1):
        if path.name in by_name:
            raise ValueError(f"Duplicate PDF filename: {path.name}")
        entry = {
            "raw_paper_id": f"{index:0{RAW_ID_WIDTH}d}",
            "pdf_name": path.name,
            "pdf_path": str(path),
        }
        by_name[path.name] = entry
        by_norm.setdefault(normalize_name(path.name), entry)
        ordered.append(entry)
    say(f"[REGISTRY] case-reports-used PDF={len(ordered)}，已建立 raw_paper_id 映射。")
    return {"by_name": by_name, "by_norm": by_norm, "ordered": ordered}


def lookup_pdf(registry: Dict[str, Any], pdf_name: str) -> Optional[Dict[str, Any]]:
    """按 pdf_name 查 raw_paper_id；先精确匹配，再归一化匹配。"""
    entry = registry["by_name"].get(pdf_name)
    if entry is not None:
        return entry
    return registry["by_norm"].get(normalize_name(pdf_name))


def _article(record: Any) -> Optional[Dict[str, Any]]:
    try:
        article = record["stages"]["P2"]["article"]
    except (TypeError, KeyError):
        return None
    return article if isinstance(article, dict) else None


def _value(node: Any) -> Any:
    if isinstance(node, dict):
        value = node.get("value")
        return value if value is not None else ""
    return node if node is not None else ""


def _clean(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in {"none", "null", "nan"}:
        return ""
    return text


def _load_case_articles(cases_dir: Path, progress_label: str) -> Dict[str, Dict[str, Any]]:
    """读取某个 cases 目录下所有 json 的 P2.article，返回 pdf_name -> article。"""
    result: Dict[str, Dict[str, Any]] = {}
    if not cases_dir.is_dir():
        say(f"[METADATA] 跳过不存在的目录：{cases_dir}")
        return result
    files = sorted(cases_dir.glob("*.json"))
    for index, path in enumerate(files, start=1):
        record = None
        try:
            import json

            record = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            record = None
        if not isinstance(record, dict):
            continue
        pdf_name = record.get("pdf_name")
        article = _article(record)
        if not pdf_name or article is None:
            continue
        result[pdf_name] = article
        if index % 200 == 0 or index == len(files):
            say(f"[METADATA] {progress_label} {index}/{len(files)}")
    return result


EMPTY_META: Dict[str, str] = {
    "title": "", "journal": "", "year": "", "doi": "", "licence": "",
}


def build_metadata_index(root: Path) -> Dict[str, Dict[str, Dict[str, str]]]:
    """合并 v1（书名信息）与 v3（licence）元数据索引。

    返回：{"by_name": {pdf_name: meta}, "by_norm": {归一化名: meta}}
    meta = {title, journal, year, doi, licence}
    """
    v1_articles = _load_case_articles(
        Path(root) / "backend" / "result_v1" / "exported" / "cases", "v1 cases"
    )
    v3_articles = _load_case_articles(
        Path(root) / "backend" / "result_v3" / "cases", "v3 cases"
    )
    by_name: Dict[str, Dict[str, str]] = {}
    by_norm: Dict[str, Dict[str, str]] = {}
    names = set(v1_articles) | set(v3_articles)
    for name in names:
        v1 = v1_articles.get(name, {})
        v3 = v3_articles.get(name, {})
        meta = {
            "title": _clean(_value(v1.get("title"))) or _clean(_value(v3.get("title"))),
            "journal": _clean(_value(v1.get("journal"))) or _clean(_value(v3.get("journal"))),
            "year": _clean(_value(v1.get("year"))) or _clean(_value(v3.get("year"))),
            "doi": _clean(_value(v1.get("doi"))) or _clean(_value(v3.get("doi"))),
            "licence": _clean(_value(v3.get("licence"))),
        }
        by_name[name] = meta
        by_norm.setdefault(normalize_name(name), meta)
    say(f"[METADATA] 元数据覆盖 pdf_name 数：{len(by_name)}")
    return {"by_name": by_name, "by_norm": by_norm}


def metadata_lookup(
    index: Dict[str, Dict[str, Dict[str, str]]], pdf_name: str
) -> Dict[str, str]:
    meta = index["by_name"].get(pdf_name)
    if meta is not None:
        return meta
    meta = index["by_norm"].get(normalize_name(pdf_name))
    if meta is not None:
        return meta
    return dict(EMPTY_META)
