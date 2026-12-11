"""step01：纳入排除筛选后的文献。

筛选依据：included_singlecase_papers.csv 中 included == yes。

输出（exported/step01_inclusion_screened/）：
- 文献列表.csv            ：保留文献表（pdf_name, raw_paper_id, title, journal, year, doi, licence）
- 纳入排除提示词_en.txt     ：本步筛选所用的英文提示词（源自 prompt/step01_inclusion_screening_en.txt）

该提示词面向“PDF 转图片后的页面”做纳入/排除判断，返回 {"included":"yes"/"no","reason":...}。
"""

from __future__ import annotations

from dz_common import copy_file_atomic, prompt_dir, say
from dz_pipeline import (
    ensure_licence_map,
    included_pdf_names,
    load_context,
    step_build,
    step_dir,
    write_literature,
)

CSV_NAME = "文献列表.csv"
PROMPT_SRC = "step01_inclusion_screening_en.txt"
PROMPT_DST = "纳入排除提示词_en.txt"


def main() -> None:
    ctx = load_context()
    root = ctx["root"]
    pdf_names = included_pdf_names(root, "included")
    say(f"[step01] included=yes 文献数={len(pdf_names)}")

    licence_map = ensure_licence_map(ctx, pdf_names)

    final = step_dir(root, "step01")
    with step_build(final) as build:
        rows = write_literature(build / CSV_NAME, pdf_names, ctx, licence_map=licence_map)
        source = prompt_dir(root) / PROMPT_SRC
        if source.is_file():
            copy_file_atomic(source, build / PROMPT_DST)
        else:
            say(f"[step01][WARN] 缺少提示词文件：{source}")
        say(f"[step01] 文献列表行数={rows} -> {final}")


if __name__ == "__main__":
    main()
