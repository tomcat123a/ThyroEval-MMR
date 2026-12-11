"""step02：单病例筛选后的文献。

筛选依据：included_singlecase_papers.csv 中 is_single_case == yes，
即剔除“主要讨论病例数 >= 2”的 case report，只保留明确叙述单个病例的报告。

输出（exported/step02_single_case/）：
- 文献列表.csv ：保留文献表（pdf_name, raw_paper_id, title, journal, year, doi, licence）
"""

from __future__ import annotations

from dz_common import say
from dz_pipeline import (
    ensure_licence_map,
    included_pdf_names,
    load_context,
    step_build,
    step_dir,
    write_literature,
)

CSV_NAME = "文献列表.csv"


def main() -> None:
    ctx = load_context()
    root = ctx["root"]
    pdf_names = included_pdf_names(root, "is_single_case")
    say(f"[step02] is_single_case=yes 文献数={len(pdf_names)}")

    licence_map = ensure_licence_map(ctx, pdf_names)

    final = step_dir(root, "step02")
    with step_build(final) as build:
        rows = write_literature(build / CSV_NAME, pdf_names, ctx, licence_map=licence_map)
        say(f"[step02] 文献列表行数={rows} -> {final}")


if __name__ == "__main__":
    main()
