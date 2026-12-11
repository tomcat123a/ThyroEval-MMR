"""step04：有 QA 的文献（rss>=6 且已生成 QA）。

候选集：step03 保留集（is_single_case=yes 且 rss>=6）。
筛选：候选文献中存在对应 QA（backend/result_v3/exported_v2/data/qa/<case_id>.json）。
本步引入 case_id 概念，通过 pdf_name 与 raw_paper_id 对应。

输出（exported/step04_qa_generated/）：
- 存在qa的文献.csv ：保留文献表（pdf_name, raw_paper_id, case_id, title, journal, year, doi, licence）
- cases/            ：保留文献对应的病例抽取 json（<case_id>.json）
- qa/               ：保留文献对应的 QA json（<case_id>.json）
"""

from __future__ import annotations

from pathlib import Path

from dz_common import say
from dz_pipeline import (
    copy_case_jsons,
    ensure_licence_map,
    load_context,
    retained_rss_ge6,
    select_qa_cases,
    step_build,
    step_dir,
    write_literature,
)

CSV_NAME = "存在qa的文献.csv"


def data_dir(root: Path) -> Path:
    return Path(root) / "backend" / "result_v3" / "exported_v2" / "data"


def main() -> None:
    ctx = load_context()
    root = ctx["root"]
    candidates = retained_rss_ge6(root)[0]
    pdf_names, case_map, case_ids = select_qa_cases(root, data_dir(root), candidates)
    say(
        f"[step04] rss>=6 候选={len(candidates)} 有QA的文献={len(pdf_names)}"
    )

    licence_map = ensure_licence_map(ctx, pdf_names)

    final = step_dir(root, "step04")
    with step_build(final) as build:
        rows = write_literature(
            build / CSV_NAME, pdf_names, ctx, licence_map=licence_map, case_ids=case_map,
        )
        copied_cases = copy_case_jsons(data_dir(root), build, case_ids, "cases")
        copied_qa = copy_case_jsons(data_dir(root), build, case_ids, "qa")
        say(
            f"[step04] 文献列表行数={rows}，复制病例 json={copied_cases}，"
            f"QA json={copied_qa} -> {final}"
        )


if __name__ == "__main__":
    main()
