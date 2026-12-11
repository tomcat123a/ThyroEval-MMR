"""step03：RSS 过滤（保留 RSS >= 6）后的文献。

口径：step02 保留集（is_single_case == yes）∩ backend/result_v3/rss_scores.csv 中 rss >= 6。

输出（exported/step03_rss_filtered/）：
- rss>=6文献列表.csv   ：保留文献表（pdf_name, raw_paper_id, title, journal, year, doi, licence）
- rss_scores.csv        ：step02 保留集对应的 rss 打分结果（JSON 列压缩为单行）
- rss_statistics.json   ：针对 rss>=6 子集的打分统计（字段对齐 result_v3/rss_statistics.json）
- rss打分提示词.txt      ：本步 RSS 打分所用提示词（源自 exported_v2/prompts/v3_rss_prompt.txt）
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Sequence

from dz_common import copy_file_atomic, say, write_csv_atomic, write_json_atomic
from dz_pipeline import (
    ensure_licence_map,
    load_context,
    rss_value,
    step_build,
    step_dir,
    write_literature,
)
from step03_repair_rss_scores_entry import repaired_rss_subset

CSV_NAME = "rss>=6文献列表.csv"
RSS_CSV_NAME = "rss_scores.csv"
STATS_NAME = "rss_statistics.json"
PROMPT_DST = "rss打分提示词.txt"
THRESHOLD = 6
DEFINITION = (
    "v1 RSS components; fidelity from v3 image audit; "
    "threshold gate plus existing QC."
)


def _rss_prompt_source(root: Path) -> Path:
    return (
        Path(root) / "backend" / "result_v3" / "exported_v2" / "prompts" / "v3_rss_prompt.txt"
    )


def build_rss_statistics(subset: Sequence[Dict[str, Any]], threshold: int = THRESHOLD) -> Dict[str, Any]:
    """对给定 rss 子集行计算统计，字段对齐 rss_statistics.json。"""
    scores: List[int] = []
    distribution = {str(i): 0 for i in range(0, 11)}
    status_distribution: Dict[str, int] = {}
    at_least = 0
    below = 0
    scored = 0
    qa_eligible = 0
    for row in subset:
        status = str(row.get("status", "")).strip()
        status_distribution[status] = status_distribution.get(status, 0) + 1
        if status == "scored":
            scored += 1
        if str(row.get("qa_eligible", "")).strip().lower() in {"yes", "true", "1"}:
            qa_eligible += 1
        value = rss_value(row)
        if value is None:
            continue
        scores.append(value)
        if str(value) in distribution:
            distribution[str(value)] += 1
        if value >= threshold:
            at_least += 1
        else:
            below += 1
    mean = round(sum(scores) / len(scores), 3) if scores else 0.0
    return {
        "admitted_reports": len(subset),
        "scored_reports": scored,
        "unscored_reports": len(subset) - scored,
        "rss_threshold": threshold,
        "rss_at_least_6": at_least,
        "rss_below_6": below,
        "qa_eligible_reports": qa_eligible,
        "rss_mean": mean,
        "rss_min": min(scores) if scores else 0,
        "rss_max": max(scores) if scores else 0,
        "rss_distribution": distribution,
        "status_distribution": status_distribution,
        "definition": DEFINITION,
    }


def main() -> None:
    ctx = load_context()
    root = ctx["root"]

    fields, subset = repaired_rss_subset(root)
    kept = [
        row["pdf_name"] for row in subset
        if (rss_value(row) is not None and rss_value(row) >= THRESHOLD)
    ]
    say(f"[step03] step02={len(subset)} 有rss打分={len(subset)} rss>={THRESHOLD}={len(kept)}")

    licence_map = ensure_licence_map(ctx, kept)
    stats = build_rss_statistics(subset, THRESHOLD)

    final = step_dir(root, "step03")
    with step_build(final) as build:
        rows = write_literature(build / CSV_NAME, kept, ctx, licence_map=licence_map)
        write_csv_atomic(build / RSS_CSV_NAME, fields, subset)
        write_json_atomic(build / STATS_NAME, stats)
        source = _rss_prompt_source(root)
        if source.is_file():
            copy_file_atomic(source, build / PROMPT_DST)
        else:
            say(f"[step03][WARN] 缺少 rss 提示词：{source}")
        say(f"[step03] 文献列表行数={rows} -> {final}")


if __name__ == "__main__":
    main()
