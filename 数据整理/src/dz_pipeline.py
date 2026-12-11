"""流水线公共编排：上下文加载、步骤目录/原子发布、文献表写盘、PDF 链接、case_id 映射。

所有 stepXX 入口脚本复用本模块，避免重复。
"""

from __future__ import annotations

import contextlib
import shutil
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from dz_common import (
    ensure_dir,
    exported_dir,
    find_project_root,
    link_or_copy,
    load_config,
    make_build_dir,
    normalize_name,
    publish_dir,
    read_csv,
    read_json,
    say,
    write_csv_atomic,
)
from dz_llm import FatalLLMError
from dz_llm_article import extract_article_map
from dz_llm_licence import extract_licence_map
from dz_literature import ARTICLE_FIELDS, build_rows, column_order
from dz_registry import (
    build_metadata_index,
    build_raw_registry,
    lookup_pdf,
    metadata_lookup,
)

STEP_NAMES = {
    "step00": "step00_raw_papers",
    "step01": "step01_inclusion_screened",
    "step02": "step02_single_case",
    "step03": "step03_rss_filtered",
    "step04": "step04_qa_generated",
    "step05": "step05_manual_confirmed_qa",
    "step06": "step06_public_licence_qa",
    "step07": "step07_validation",
    "step08": "step08_validation_evaluation",
}


def load_context(root: Optional[Path] = None) -> Dict[str, Any]:
    root = Path(root) if root else find_project_root()
    config = load_config(root)
    registry = build_raw_registry(root)
    meta_index = build_metadata_index(root)
    return {
        "root": root,
        "config": config,
        "registry": registry,
        "meta_index": meta_index,
    }


def step_dir(root: Path, step_key: str) -> Path:
    return exported_dir(root) / STEP_NAMES[step_key]


@contextlib.contextmanager
def step_build(final_dir: Path) -> Iterator[Path]:
    """在最终目录同级创建构建目录，成功后整体原子发布，失败则清理。"""
    build = make_build_dir(final_dir)
    try:
        yield build
        publish_dir(build, final_dir)
    except Exception:
        shutil.rmtree(build, ignore_errors=True)
        raise


def ensure_licence_map(
    ctx: Dict[str, Any], pdf_names: Sequence[str], logger=say
) -> Dict[str, str]:
    """只对元数据里 licence 缺失的 pdf_name 走 LLM 首页图片提取。

    鉴权失败（FatalLLMError）向上抛出以终止；其余异常（代理不可用等）降级为
    跳过 licence 补齐，保证文献表仍可正常产出。
    """
    needed = [
        name for name in dict.fromkeys(pdf_names)
        if not metadata_lookup(ctx["meta_index"], name).get("licence")
    ]
    if not needed:
        return {}
    logger(f"[LICENCE] 元数据缺失 licence 的文献数：{len(needed)}，启动首页图片提取。")
    try:
        return extract_licence_map(ctx["root"], needed, logger=logger)
    except FatalLLMError:
        raise
    except Exception as exc:  # noqa: BLE001 - 失败不阻塞文献表产出
        logger(f"[LICENCE] 首页图片提取不可用，跳过 licence 补齐：{exc}")
        return {}


def ensure_article_map(
    ctx: Dict[str, Any], pdf_names: Sequence[str], logger=say
) -> Dict[str, Dict[str, str]]:
    """只对元数据里 title/journal/year/doi 有缺失的 pdf_name 走 LLM 首页图片提取。

    与 ensure_licence_map 一致：鉴权失败（FatalLLMError）向上抛出以终止；
    其余异常（代理不可用等）降级为跳过补齐，保证文献表仍可正常产出。
    成功结果按任务指纹缓存，跨步骤/换模型复用。
    """
    needed = [
        name for name in dict.fromkeys(pdf_names)
        if any(
            not metadata_lookup(ctx["meta_index"], name).get(field)
            for field in ARTICLE_FIELDS
        )
    ]
    if not needed:
        return {}
    logger(
        f"[ARTICLE] 元数据缺失 title/journal/year/doi 的文献数：{len(needed)}，"
        "启动首页图片提取。"
    )
    try:
        return extract_article_map(ctx["root"], needed, logger=logger)
    except FatalLLMError:
        raise
    except Exception as exc:  # noqa: BLE001 - 失败不阻塞文献表产出
        logger(f"[ARTICLE] 首页图片提取不可用，跳过元数据补齐：{exc}")
        return {}


def write_literature(
    path: Path,
    pdf_names: Sequence[str],
    ctx: Dict[str, Any],
    licence_map: Optional[Dict[str, str]] = None,
    case_ids: Optional[Dict[str, str]] = None,
    article_map: Optional[Dict[str, Dict[str, str]]] = None,
) -> int:
    if article_map is None:
        article_map = ensure_article_map(ctx, pdf_names)
    rows = build_rows(
        pdf_names, ctx["registry"], ctx["meta_index"], licence_map, case_ids, article_map,
    )
    fields = column_order(with_case_id=case_ids is not None)
    write_csv_atomic(path, fields, rows)
    return len(rows)


def link_step_pdfs(ctx: Dict[str, Any], dest_dir: Path, pdf_names: Sequence[str]) -> int:
    """把保留文献的原始 PDF 硬链接到 <dest_dir>/pdf/（失败则复制）。"""
    dest = ensure_dir(Path(dest_dir) / "pdf")
    count = 0
    for name in pdf_names:
        entry = lookup_pdf(ctx["registry"], name)
        if not entry:
            continue
        source = Path(entry["pdf_path"])
        if source.is_file():
            link_or_copy(source, dest / source.name)
            count += 1
    return count


def read_included_rows(root: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    return read_csv(Path(root) / "included_singlecase_papers.csv")


def filter_yes(rows: Iterable[Dict[str, str]], column: str) -> List[Dict[str, str]]:
    return [
        row for row in rows
        if str(row.get(column, "")).strip().lower() == "yes"
    ]


def load_case_pdf_map(root: Path) -> Dict[str, str]:
    """case_id -> pdf_name（来源 backend/result_v3/exported_v2/raw_cases/*.json）。"""
    base = Path(root) / "backend" / "result_v3" / "exported_v2" / "raw_cases"
    mapping: Dict[str, str] = {}
    if not base.is_dir():
        return mapping
    for path in sorted(base.glob("*.json")):
        data = read_json(path)
        if isinstance(data, dict) and data.get("case_id") and data.get("pdf_name"):
            mapping[str(data["case_id"])] = str(data["pdf_name"])
    return mapping


def _case_by_pdf(package: Path) -> Dict[str, str]:
    """Resolve IDs only inside the export that owns the QA records."""
    path = package / "metadata/source_records.json"
    records = read_json(path)
    if not isinstance(records, list) or not records:
        raise ValueError(f"Missing source registry: {path}")
    result = {row["pdf_name"]: row["case_id"] for row in records}
    if len(result) != len(records) or len(set(result.values())) != len(records):
        raise ValueError(f"Duplicate PDF name or case ID: {path}")
    return result


def _case_for_pdf(index: Dict[str, str], pdf_name: str) -> Optional[str]:
    return index.get(pdf_name)


def case_ids_with_qa(data_dir: Path) -> set:
    qa_dir = Path(data_dir) / "qa"
    if not qa_dir.is_dir():
        raise FileNotFoundError(qa_dir)
    return {path.stem for path in qa_dir.glob("*.json")}


def select_qa_cases(
    root: Path, data_dir: Path, candidate_pdf_names: Sequence[str]
) -> Tuple[List[str], Dict[str, str], List[str]]:
    """从候选 pdf_name 中筛出“在 data_dir 中有 QA”的文献。

    返回 (保留的 pdf_name 列表, {pdf_name: case_id}, [case_id, ...])。
    以 case_id 为主键（通过 raw_cases 的 pdf_name 建立对应关系）。
    """
    qa_ids = case_ids_with_qa(data_dir)
    if not qa_ids:
        return [], {}, []
    index = _case_by_pdf(Path(data_dir).parent)
    pdf_names: List[str] = []
    case_map: Dict[str, str] = {}
    for name in candidate_pdf_names:
        case_id = _case_for_pdf(index, name)
        if case_id is not None and case_id in qa_ids:
            pdf_names.append(name)
            case_map[name] = case_id
    return pdf_names, case_map, [case_map[name] for name in pdf_names]


def qa_subset(
    root: Path, data_dir: Path, registry: Dict[str, Any]
) -> Tuple[List[str], Dict[str, str], List[str]]:
    """取某个 data 目录中全部有 QA 的文献，pdf_name 按 raw_paper_id 顺序排列。

    返回 (pdf_name 列表, {pdf_name: case_id}, [case_id, ...])。
    """
    qa_ids = case_ids_with_qa(data_dir)
    if not qa_ids:
        return [], {}, []
    index = _case_by_pdf(Path(data_dir).parent)
    pdf_names: List[str] = []
    case_map: Dict[str, str] = {}
    for entry in registry["ordered"]:
        name = entry["pdf_name"]
        case_id = _case_for_pdf(index, name)
        if case_id is not None and case_id in qa_ids:
            pdf_names.append(name)
            case_map[name] = case_id
    if set(case_map.values()) != qa_ids:
        raise ValueError(f"Unmapped QA files in {data_dir}")
    return pdf_names, case_map, [case_map[name] for name in pdf_names]


def case_ids_to_pdf_names(
    root: Path, registry: Dict[str, Any], case_ids: Iterable[str]
) -> Tuple[List[str], Dict[str, str]]:
    """把 case_id 集合转成按 raw_paper_id 排序的 pdf_name 列表与 {pdf_name: case_id}。"""
    index = _case_by_pdf(Path(root) / "backend/result_v3/exported_v2_manual_confirmed")
    wanted = set(str(cid) for cid in case_ids)
    pdf_names: List[str] = []
    case_map: Dict[str, str] = {}
    for entry in registry["ordered"]:
        name = entry["pdf_name"]
        case_id = _case_for_pdf(index, name)
        if case_id in wanted:
            pdf_names.append(name)
            case_map[name] = case_id
    if set(case_map.values()) != wanted:
        raise ValueError("Unmapped validation case ID")
    return pdf_names, case_map


def write_records_csv(path: Path, records: Sequence[Dict[str, Any]], priority: Sequence[str] = ()) -> int:
    """把一组 json 记录写成 CSV：嵌套结构由 write_csv_atomic 自动 JSON 编码。"""
    keys: List[str] = []
    for record in records:
        for key in record:
            if key not in keys:
                keys.append(key)
    fields = [key for key in priority if key in keys] + [key for key in keys if key not in priority]
    write_csv_atomic(path, fields, records)
    return len(records)


def copy_case_jsons(src_data_dir: Path, dest_dir: Path, case_ids: Sequence[str], sub: str) -> int:
    """把 <src_data_dir>/<sub>/<case_id>.json 复制到 <dest_dir>/<sub>/。"""
    src = Path(src_data_dir) / sub
    dest = ensure_dir(Path(dest_dir) / sub)
    count = 0
    for case_id in case_ids:
        source = src / f"{case_id}.json"
        if not source.is_file():
            raise FileNotFoundError(source)
        link_or_copy(source, dest / source.name)
        count += 1
    return count


def included_pdf_names(root: Path, column: str) -> List[str]:
    """included_singlecase_papers.csv 中 column==yes 的 pdf_name（保持原序）。"""
    _, rows = read_included_rows(root)
    return [row["pdf_name"] for row in filter_yes(rows, column)]


def load_rss_rows(root: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    return read_csv(Path(root) / "backend" / "result_v3" / "rss_scores.csv")


def rss_value(row: Dict[str, str]) -> Optional[int]:
    try:
        return int(float(str(row.get("rss", "")).strip()))
    except (TypeError, ValueError):
        return None


def retained_rss_ge6(
    root: Path, threshold: int = 6
) -> Tuple[List[str], List[Dict[str, str]], Dict[str, Dict[str, str]]]:
    """step03 口径：step02(is_single_case=yes) ∩ rss>=threshold。

    返回 (保留的 pdf_name 列表, rss_scores 子集行, pdf_name->rss 行)。
    """
    step02 = included_pdf_names(root, "is_single_case")
    _, rss_rows = load_rss_rows(root)
    by_name = {row["pdf_name"]: row for row in rss_rows}
    kept: List[str] = []
    subset: List[Dict[str, str]] = []
    for name in step02:
        row = by_name.get(name)
        if row is None:
            continue
        subset.append(row)
        value = rss_value(row)
        if value is not None and value >= threshold:
            kept.append(name)
    return kept, subset, by_name


def slot_model_map(answers_dir: Path) -> Dict[str, str]:
    """answers/<slot>/... -> {slot: model}（从答案 json 的 "model" 字段读取）。"""
    mapping: Dict[str, str] = {}
    answers_dir = Path(answers_dir)
    if not answers_dir.is_dir():
        return mapping
    for slot_dir in sorted(answers_dir.iterdir()):
        if not slot_dir.is_dir():
            continue
        sample = next(slot_dir.rglob("*.json"), None)
        data = read_json(sample) if sample else None
        model = (data or {}).get("model") if isinstance(data, dict) else None
        if not model or Path(str(model)).name != model or model in {".", ".."}:
            raise ValueError(f"Invalid answer model: {slot_dir}")
        mapping[slot_dir.name] = "glm-5.2" if model == "glm-5.2-auto" else model
    return mapping
