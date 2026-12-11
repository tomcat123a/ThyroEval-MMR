"""读取 RSS XLSX，关联文献编号、抽取审核及 QA，生成 17 列 XLSX 与 CSV。

在 IDE 直接运行 main()，或导入后调用 main(root=项目目录)。
默认输出：data_curation/exported/step03_rss_filtered/rss_scores_qa_summary.xlsx。
"""

from __future__ import annotations

import inspect
import csv
import os
import sys
import uuid
from pathlib import Path


def get_script_dir(file: str | None = None) -> Path:
    return Path(file).resolve().parent if file else Path.cwd().resolve()


SCRIPT_DIR = get_script_dir(inspect.getsourcefile(get_script_dir))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dz_rss_qa_summary import BASE_FIELDS, FIELDS, build_summary
from dz_common import find_project_root

INPUT_NAME = "rss_scores.xlsx"
OUTPUT_NAME = "rss_scores_qa_summary.xlsx"
CSV_NAME = "rss_scores_qa_summary.csv"


def project_root() -> Path:
    return find_project_root()


def read_rss(path: Path) -> list[dict]:
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = book["RSS评分"]
        values = sheet.iter_rows(values_only=True)
        header = next(values, ())
        if tuple(header[:2]) != BASE_FIELDS[:2]:
            raise ValueError("RSS XLSX 前两列必须为 pdf_name、case_id")
        if len(set(header)) != len(header) or not set(BASE_FIELDS).issubset(header):
            raise ValueError("RSS XLSX 表头重复或缺少必要列")
        positions = {key: header.index(key) for key in BASE_FIELDS}
        result = []
        for row in values:
            if all(value is None for value in row):
                continue
            result.append({key: row[index] for key, index in positions.items()})
        return result
    finally:
        book.close()


def write_summary(path: Path, rows: list[dict]) -> None:
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "RSS_QA汇总"
    sheet.append(FIELDS)
    for record in rows:
        for value in record.values():
            if isinstance(value, str) and len(value) > 32767:
                raise ValueError("汇总字段超出 Excel 单格容量，不允许静默截断")
        sheet.append([record[key] for key in FIELDS])
        # 显式保留三位编号和文本，布尔标志及数量保持原生 Excel 类型。
        for column, key in enumerate(FIELDS, 1):
            if key in {"pdf_name", "raw_paper_id", "case_id", "recheck", "qa_items_manual_reviewed"}:
                cell = sheet.cell(sheet.max_row, column)
                cell.data_type = "s"
                cell.number_format = "@"
    sheet.freeze_panes = "D2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for column, width in (("A", 60), ("B", 20), ("C", 20), ("H", 24), ("P", 60)):
        sheet.column_dimensions[column].width = width
    temporary = path.parent / f".tmp_{uuid.uuid4().hex}.xlsx"
    csv_path = path.with_suffix(".csv")
    csv_temporary = path.parent / f".tmp_{uuid.uuid4().hex}.csv"
    try:
        book.save(temporary)
        check = load_workbook(temporary, read_only=True, data_only=True)
        try:
            values = list(check["RSS_QA汇总"].values)
            if tuple(values[0]) != FIELDS or len(values) != len(rows) + 1:
                raise ValueError("汇总 XLSX 回读表头或行数不符")
            for saved, expected in zip(values[1:], rows):
                wanted = tuple(expected[key] for key in FIELDS)
                # Excel 把空文本单元格读回为 None。
                actual = tuple("" if value is None else value for value in saved)
                if actual != wanted:
                    raise ValueError(f"汇总 XLSX 回读内容不符：{expected['case_id']}")
        finally:
            check.close()
        csv_rows = [
            {key: str(record[key]).lower() if isinstance(record[key], bool) else str(record[key])
             for key in FIELDS}
            for record in rows
        ]
        with csv_temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(csv_rows)
        with csv_temporary.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != FIELDS or list(reader) != csv_rows:
                raise ValueError("汇总 CSV 回读校验不符")
        os.replace(temporary, path)
        os.replace(csv_temporary, csv_path)
    finally:
        book.close()
        temporary.unlink(missing_ok=True)
        csv_temporary.unlink(missing_ok=True)


def main(root: Path | None = None) -> None:
    root = Path(root) if root is not None else project_root()
    directory = root / "data_curation" / "exported" / "step03_rss_filtered"
    if (directory / INPUT_NAME).is_file():
        inputs = read_rss(directory / INPUT_NAME)
    else:
        with (directory / "rss_scores.csv").open(encoding="utf-8-sig", newline="") as stream:
            inputs = [{k: row[k] for k in BASE_FIELDS} for row in csv.DictReader(stream)]
    rows = build_summary(root, inputs)
    write_summary(directory / OUTPUT_NAME, rows)
    print(
        f"[RSS QA汇总] 输出={directory / OUTPUT_NAME}、{directory / CSV_NAME}，文献={len(rows)}，"
        f"QA={sum(row['qa_items_number'] for row in rows)}，"
        f"人工审核QA={sum(row['qa_items_manual_reviewed_number'] for row in rows)}",
        flush=True,
    )


if __name__ == "__main__":
    main()
