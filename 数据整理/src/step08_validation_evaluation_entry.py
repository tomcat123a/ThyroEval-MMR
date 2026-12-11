"""step08：validation 各模型回答的打分结果。

来源：backend/result_v3/exported_v2_manual_confirmed/validation/evaluation
- evaluation/<slot>/<case_id>/<qa_id>.json（slot 为 ft_01..ft_04，对应被评答案的槽位）

输出（exported/step08_validation_evaluation/）：
- evaluation/<model>/<case_id>/<qa_id>.json ：按被评答案的模型名重组（与 step07 命名一致）
- validation_evaluation.csv                ：全部分数合并成一张表（嵌套字段 JSON 编码）
- evaluation_stats.csv                     ：按模型汇总各维度与总分的均值/标准差（样本标准差）

命名说明：evaluation json 的 model_spec 是“打分模型”，其 model_slot 才是“被评答案的槽位”；
这里通过 answers 目录的槽位->模型映射，把打分结果归到被评答案的模型名下。
本步不输出文献表。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from dz_common import link_or_copy, read_json, say, write_csv_atomic
from dz_eval_stats import column_order, compute_model_stats
from dz_pipeline import (
    load_context,
    slot_model_map,
    step_build,
    step_dir,
    write_records_csv,
)

EVAL_CSV = "validation_evaluation.csv"
STATS_CSV = "evaluation_stats.csv"
EVAL_PRIORITY = (
    "qa_id", "case_id", "model_slot", "model", "total_score",
    "medical_accuracy_score", "clinical_safety_score", "completeness_score",
    "hallucination_score", "relevance_actionability_score",
    "reasoning_evidence_quality_score",
    "evaluation", "dimension_scores",
    "answer_fingerprint", "evaluation_fingerprint", "model_spec",
    "qa_full_prompt", "qa_full_prompt_source",
)


def validation_dir(root: Path) -> Path:
    return (
        Path(root) / "backend" / "result_v3"
        / "exported_v2_manual_confirmed" / "validation"
    )


def _flatten_scores(record: Dict[str, Any]) -> Dict[str, Any]:
    """把 evaluation.total_score 与各维度分提升为顶层列，便于 CSV 直接查看。"""
    flat = dict(record)
    evaluation = record.get("evaluation")
    if not isinstance(evaluation, dict):
        return flat
    if "total_score" not in flat and evaluation.get("total_score") is not None:
        flat["total_score"] = evaluation.get("total_score")
    dimensions = evaluation.get("dimension_scores")
    if isinstance(dimensions, dict):
        flat.setdefault("dimension_scores", dimensions)
        for name, node in dimensions.items():
            if not isinstance(node, dict):
                continue
            if node.get("score") is not None:
                flat.setdefault(f"{name}_score", node.get("score"))
            if node.get("justification") is not None:
                flat.setdefault(f"{name}_justification", node.get("justification"))
    return flat


def collect_evaluations(eval_dir: Path, slot_map: Dict[str, str]) -> Dict[str, Any]:
    files: List[Dict[str, Any]] = []
    records: List[Dict[str, Any]] = []
    for slot_dir in sorted(eval_dir.iterdir()):
        if not slot_dir.is_dir():
            continue
        for path in sorted(slot_dir.rglob("*.json")):
            if not path.is_file():
                continue
            data = read_json(path)
            if not isinstance(data, dict) or data.get("qa_id") != path.stem:
                raise ValueError(f"Invalid evaluation: {path}")
            slot = data.get("model_slot") or slot_dir.name
            if slot != slot_dir.name or slot not in slot_map:
                raise ValueError(f"Unknown or inconsistent answer slot: {path}")
            model = slot_map[slot]
            files.append({"model": model, "relative": path.relative_to(slot_dir), "path": path})
            if isinstance(data, dict):
                flat = _flatten_scores(data)
                flat["model"] = model
                records.append(flat)
    return {"files": files, "records": records}


def main() -> None:
    ctx = load_context()
    root = ctx["root"]
    base = validation_dir(root)
    eval_dir = base / "evaluation"
    answers_dir = base / "answers"
    if not eval_dir.is_dir():
        raise FileNotFoundError(f"缺少 validation evaluation 目录：{eval_dir}")
    slot_map = slot_model_map(answers_dir)
    say(f"[step08] 槽位->模型={slot_map}")

    collected = collect_evaluations(eval_dir, slot_map)
    say(f"[step08] 打分文件数={len(collected['files'])}")

    final = step_dir(root, "step08")
    with step_build(final) as build:
        for item in collected["files"]:
            link_or_copy(
                item["path"], build / "evaluation" / item["model"] / item["relative"],
            )
        csv_rows = write_records_csv(
            build / EVAL_CSV, collected["records"], priority=EVAL_PRIORITY,
        )
        stats_rows = compute_model_stats(collected["records"])
        write_csv_atomic(build / STATS_CSV, column_order(), stats_rows)
        say(f"[step08] 打分 CSV 行数={csv_rows} -> {final}")
        say(f"[step08] 统计 CSV 行数={len(stats_rows)} -> {final / STATS_CSV}")


if __name__ == "__main__":
    main()
