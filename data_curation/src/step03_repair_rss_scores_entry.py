"""修复 step03/rss_scores.csv 的多行 JSON 单元格，不重新计算 RSS。

可独立直接运行，也可由 step03_rss_filtered_entry 导入。仅更新目标 CSV，
保留原有列顺序、记录顺序和 JSON 数据含义；不会触发模型调用。
"""

from __future__ import annotations

import inspect
import json
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Sequence, Tuple


def _script_dir(file: str | None = None) -> Path:
    """路径解析顺序：调用者提供的 file，然后当前工作目录。"""
    return Path(file).resolve().parent if file else Path.cwd().resolve()


sys.path.insert(0, str(_script_dir(inspect.getsourcefile(_script_dir))))

from dz_common import read_json, say, write_csv_atomic  # noqa: E402
from dz_pipeline import (  # noqa: E402
    included_pdf_names,
    load_rss_rows,
    step_dir,
)

EXPECTED_ROWS = 741
CASE_ID_PATTERN = re.compile(r"case_id_[0-9]{4}\Z")
JSON_FIELDS = (
    "pathway_nodes", "modalities", "fidelity_basis", "limitations", "assessment_json",
)


def _registry_by_pdf(root: Path) -> Dict[str, str]:
    path = root / "backend" / "result_v3" / "source_registry.json"
    registry = read_json(path)
    reports = registry.get("reports") if isinstance(registry, dict) else None
    if not isinstance(reports, dict):
        raise ValueError(f"缺少有效的病例登记表：{path}")
    result: Dict[str, str] = {}
    for item in reports.values():
        if not isinstance(item, dict):
            raise ValueError("病例登记表含无效条目")
        name, case_id = item.get("pdf_name"), item.get("case_id")
        if not isinstance(name, str) or not isinstance(case_id, str) or name in result:
            raise ValueError(f"病例登记表重复或缺少 pdf_name/case_id：{name}")
        result[name] = case_id
    return result


def build_repaired_rows(
    root: Path, fields: Sequence[str], rss_rows: Sequence[Dict[str, str]]
) -> List[Dict[str, str]]:
    """选取 step02 的 741 例，并将多行 JSON 列编码为单行 JSON。"""
    required = {"pdf_name", "case_id", *JSON_FIELDS}
    if len(fields) != len(set(fields)) or not required.issubset(fields):
        raise ValueError(f"RSS 表缺少必要列或列名重复：{required - set(fields)}")
    selected = included_pdf_names(root, "is_single_case")
    if len(selected) != EXPECTED_ROWS or len(set(selected)) != EXPECTED_ROWS:
        raise ValueError(f"step02 应有 {EXPECTED_ROWS} 个不重复文献，实际 {len(selected)}")
    registry = _registry_by_pdf(root)
    by_name: Dict[str, Dict[str, str]] = {}
    for row in rss_rows:
        name = row.get("pdf_name")
        if not name or name in by_name or set(row) != set(fields):
            raise ValueError(f"RSS 表中 pdf_name 重复、缺失或列错位：{name}")
        by_name[name] = row
    missing = set(selected) - set(by_name)
    if missing:
        raise ValueError(f"RSS 表缺少 {len(missing)} 篇 step02 文献：{sorted(missing)[:3]}")

    result: List[Dict[str, str]] = []
    seen_ids: set[str] = set()
    started = time.monotonic()
    for index, name in enumerate(selected, 1):
        row = dict(by_name[name])
        case_id = row["case_id"]
        if not CASE_ID_PATTERN.fullmatch(case_id) or registry.get(name) != case_id:
            raise ValueError(f"病例编号格式错误或与 source_registry 不一致：{name}: {case_id}")
        if case_id in seen_ids:
            raise ValueError(f"病例编号重复：{case_id}")
        seen_ids.add(case_id)
        for field in JSON_FIELDS:
            try:
                value = json.loads(row[field])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{case_id} 的 {field} 不是有效 JSON") from exc
            row[field] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        # 其他字段保持原值；遇到新增的多行文本时中止，避免悄悄改写证据。
        for field in fields:
            if "\n" in row[field] or "\r" in row[field]:
                raise ValueError(f"{case_id} 的 {field} 含换行，不能保证一记录一物理行")
        result.append(row)
        if index % 100 == 0 or index == len(selected):
            rate = index / max(time.monotonic() - started, 0.001)
            say(f"[step03 RSS 修复] {index}/{len(selected)}，预计剩余 {int((len(selected) - index) / rate)} 秒")
    if len(result) != EXPECTED_ROWS:
        raise ValueError(f"RSS 子集行数异常：{len(result)}")
    return result


def repaired_rss_subset(root: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    fields, rss_rows = load_rss_rows(root)
    return fields, build_repaired_rows(root, fields, rss_rows)


def main() -> None:
    from dz_common import find_project_root

    root = find_project_root()
    fields, rows = repaired_rss_subset(root)
    target = step_dir(root, "step03") / "rss_scores.csv"
    if not target.is_file():
        raise FileNotFoundError(f"请先运行 step03，再修复其 CSV：{target}")
    write_csv_atomic(target, fields, rows)
    say(f"[step03 RSS 修复] 已写入 {len(rows)} 条单行记录：{target}")


if __name__ == "__main__":
    main()
