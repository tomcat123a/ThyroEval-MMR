"""step07：validation 子集与各模型回答。

来源：backend/result_v3/exported_v2_manual_confirmed/validation
- answers/<slot>/<case_id>/<qa_id>.json（slot 为 ft_01..ft_04）

输出（exported/step07_validation/）：
- 用于validation的文献.csv          ：参与 validation 的文献表（pdf_name, raw_paper_id, case_id, title, journal, year, doi, licence）
- answers/<model>/<case_id>/<qa_id>.json ：按答案 json 的 "model" 字段重命名槽位目录后重组
- validation_answers.csv           ：全部回答合并成一张表（含 model 列，嵌套字段 JSON 编码）

注意：文件夹名使用每个答案 json 的 "model" 字段值（如 gpt-5.5），不使用 ft_01 等槽位名。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from dz_common import link_or_copy, read_json, say
from dz_pipeline import (
    case_ids_to_pdf_names,
    ensure_licence_map,
    load_context,
    slot_model_map,
    step_build,
    step_dir,
    write_literature,
    write_records_csv,
)

CSV_NAME = "用于validation的文献.csv"
ANSWERS_CSV = "validation_answers.csv"
ANSWER_PRIORITY = (
    "case_id", "qa_id", "category", "model_slot", "model", "actual_model", "vendor",
    "status", "total_score", "answer", "reasoning",
    "medical_accuracy_score", "clinical_safety_score", "completeness_score",
    "hallucination_score", "relevance_actionability_score",
    "reasoning_evidence_quality_score", "evidence_basis",
    "answer_fingerprint", "evaluation_fingerprint", "evaluator_model",
    "dimension_scores", "single_question_input", "qa_full_prompt", "qa_full_prompt_source",
)


def validation_dir(root: Path) -> Path:
    return (
        Path(root) / "backend" / "result_v3"
        / "exported_v2_manual_confirmed" / "validation"
    )


def collect_answers(answers_dir: Path) -> Dict[str, Any]:
    """返回 {"slot_map": {...}, "files": [(model, rel_path, path)], "records": [...]}。"""
    slot_map = slot_model_map(answers_dir)
    files: List[Dict[str, Any]] = []
    records: List[Dict[str, Any]] = []
    case_ids: set = set()
    for slot_dir in sorted(answers_dir.iterdir()):
        if not slot_dir.is_dir():
            continue
        model = slot_map.get(slot_dir.name, slot_dir.name)
        for path in sorted(slot_dir.rglob("*.json")):
            if not path.is_file():
                continue
            relative = path.relative_to(slot_dir)
            data = read_json(path)
            if not isinstance(data, dict) or data.get("qa_id") != path.stem:
                raise ValueError(f"Invalid answer: {path}")
            files.append({"model": model, "relative": relative, "path": path})
            if isinstance(data, dict):
                records.append({**data, "model": model})
                if data.get("case_id"):
                    case_ids.add(str(data["case_id"]))
    return {"slot_map": slot_map, "files": files, "records": records, "case_ids": case_ids}


def main() -> None:
    ctx = load_context()
    root = ctx["root"]
    answers_dir = validation_dir(root) / "answers"
    if not answers_dir.is_dir():
        raise FileNotFoundError(f"缺少 validation answers 目录：{answers_dir}")

    collected = collect_answers(answers_dir)
    pdf_names, case_map = case_ids_to_pdf_names(root, ctx["registry"], collected["case_ids"])
    say(
        f"[step07] validation 文献={len(pdf_names)} 回答文件={len(collected['files'])} "
        f"槽位->模型={collected['slot_map']}"
    )

    licence_map = ensure_licence_map(ctx, pdf_names)

    final = step_dir(root, "step07")
    with step_build(final) as build:
        rows = write_literature(
            build / CSV_NAME, pdf_names, ctx, licence_map=licence_map, case_ids=case_map,
        )
        for item in collected["files"]:
            link_or_copy(item["path"], build / "answers" / item["model"] / item["relative"])
        csv_rows = write_records_csv(
            build / ANSWERS_CSV, collected["records"], priority=ANSWER_PRIORITY,
        )
        say(f"[step07] 文献列表行数={rows}，回答 CSV 行数={csv_rows} -> {final}")


if __name__ == "__main__":
    main()
