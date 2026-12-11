"""step00：原始文献全集。

输出（exported/step00_raw_papers/）：
- pdf/                 ：case-reports-used 下全部原始 PDF（硬链接，失败自动复制）
- 文献列表.csv          ：全量文献表（pdf_name, raw_paper_id, title, journal, year, doi, licence）

说明：raw_paper_id 由 dz_registry 按文件名前缀数字自然排序后从 001 连续编号，
与本步 PDF 一一对应，后续所有步骤共用同一映射。
"""

from __future__ import annotations

from dz_pipeline import (
    ensure_licence_map,
    link_step_pdfs,
    load_context,
    step_build,
    step_dir,
    write_literature,
)
from dz_common import say

CSV_NAME = "文献列表.csv"


def main() -> None:
    ctx = load_context()
    root = ctx["root"]
    pdf_names = [entry["pdf_name"] for entry in ctx["registry"]["ordered"]]
    say(f"[step00] 原始 PDF 数={len(pdf_names)}")

    licence_map = ensure_licence_map(ctx, pdf_names)

    final = step_dir(root, "step00")
    with step_build(final) as build:
        count = link_step_pdfs(ctx, build, pdf_names)
        rows = write_literature(build / CSV_NAME, pdf_names, ctx, licence_map=licence_map)
        say(f"[step00] 已链接 PDF={count}，文献列表行数={rows} -> {final}")


if __name__ == "__main__":
    main()
