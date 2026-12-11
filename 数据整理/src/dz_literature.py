"""标准文献表生成。

统一列顺序：
    pdf_name, raw_paper_id, [case_id], title, journal, year, doi, licence

字段来源：
- pdf_name / raw_paper_id：来自 raw 映射（dz_registry）。
- title / journal / year / doi：来自 backend/result_v1/exported/cases（缺失回退 v3）。
- licence：来自 backend/result_v3/cases；若为空，回退到 licence_map（LLM 首页图片提取）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from dz_registry import lookup_pdf, metadata_lookup

BASE_FIELDS = ["pdf_name", "raw_paper_id", "title", "journal", "year", "doi", "licence"]
ARTICLE_FIELDS = ("title", "journal", "year", "doi")


def column_order(with_case_id: bool = False) -> List[str]:
    fields = ["pdf_name", "raw_paper_id"]
    if with_case_id:
        fields.append("case_id")
    fields += ["title", "journal", "year", "doi", "licence"]
    return fields


def build_row(
    pdf_name: str,
    registry: Dict[str, Any],
    meta_index: Dict[str, Any],
    licence_map: Optional[Dict[str, str]] = None,
    case_id: Optional[str] = None,
    article_map: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, str]:
    entry = lookup_pdf(registry, pdf_name)
    meta = metadata_lookup(meta_index, pdf_name)
    filled = (article_map or {}).get(pdf_name) or {}
    article = {
        field: (meta.get(field) or filled.get(field) or "")
        for field in ARTICLE_FIELDS
    }
    licence = meta.get("licence", "")
    if not licence and licence_map:
        licence = licence_map.get(pdf_name, "") or ""
    row: Dict[str, str] = {
        "pdf_name": pdf_name,
        "raw_paper_id": entry["raw_paper_id"] if entry else "",
    }
    if case_id is not None:
        row["case_id"] = case_id
    row.update({**article, "licence": licence})
    return row


def build_rows(
    pdf_names: Sequence[str],
    registry: Dict[str, Any],
    meta_index: Dict[str, Any],
    licence_map: Optional[Dict[str, str]] = None,
    case_ids: Optional[Dict[str, str]] = None,
    article_map: Optional[Dict[str, Dict[str, str]]] = None,
) -> List[Dict[str, str]]:
    return [
        build_row(
            name,
            registry,
            meta_index,
            licence_map,
            case_id=(case_ids or {}).get(name),
            article_map=article_map,
        )
        for name in pdf_names
    ]
