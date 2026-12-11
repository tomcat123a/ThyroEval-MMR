"""step05：人工审核后保留的 QA 及其对应文献。

来源：backend/result_v3/exported_v2_manual_confirmed/data（人工确认后的保留集）。

输出（exported/step05_manual_confirmed_qa/）：
- 人工审核后保留的qa对应的文献.csv ：保留文献表（pdf_name, raw_paper_id, case_id, title, journal, year, doi, licence）
- cases/                           ：保留文献对应的病例抽取 json（<case_id>.json）
- qa/                              ：保留文献对应的 QA json（<case_id>.json）
"""

from __future__ import annotations

from pathlib import Path

from dz_common import say
from dz_pipeline import (
    copy_case_jsons,
    ensure_licence_map,
    load_context,
    qa_subset,
    step_build,
    step_dir,
    write_literature,
)

CSV_NAME = "人工审核后保留的qa对应的文献.csv"


def data_dir(root: Path) -> Path:
    return Path(root) / "backend" / "result_v3" / "exported_v2_manual_confirmed" / "data"


def main() -> None:
    ctx = load_context()
    root = ctx["root"]
    pdf_names, case_map, case_ids = qa_subset(root, data_dir(root), ctx["registry"])
    say(f"[step05] 人工审核后保留 QA 的文献={len(pdf_names)}")

    licence_map = ensure_licence_map(ctx, pdf_names)

    final = step_dir(root, "step05")
    with step_build(final) as build:
        rows = write_literature(
            build / CSV_NAME, pdf_names, ctx, licence_map=licence_map, case_ids=case_map,
        )
        copied_cases = copy_case_jsons(data_dir(root), build, case_ids, "cases")
        copied_qa = copy_case_jsons(data_dir(root), build, case_ids, "qa")
        say(
            f"[step05] 文献列表行数={rows}，复制病例 json={copied_cases}，"
            f"QA json={copied_qa} -> {final}"
        )


if __name__ == "__main__":
    main()
