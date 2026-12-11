"""validation 打分统计：按模型汇总各维度与总分的均值、标准差。

被 ``step08_validation_evaluation_entry`` 调用，从该步已收集的打分记录（内存中）
计算统计，产出 ``evaluation_stats.csv``。

输出列顺序：
    model, n,
    <dim>_mean, <dim>_std, ...（六个维度各一组）,
    total_mean, total_std

约定：
- 均值为算术平均；标准差为**样本标准差**（n-1），n<2 时标准差记空。
- 分值取不到（缺失/非数值）的记录不计入该维度；均值、标准差保留 4 位小数。
- ``n`` 为该模型的打分记录条数。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DIMENSIONS: Tuple[str, ...] = (
    "medical_accuracy",
    "clinical_safety",
    "completeness",
    "hallucination",
    "relevance_actionability",
    "reasoning_evidence_quality",
)
ROUND_DIGITS = 4


def _to_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _mean_std(values: Sequence[float]) -> Tuple[Optional[float], Optional[float]]:
    """返回（均值, 样本标准差）；无样本返回 (None, None)，单样本标准差为 None。"""
    count = len(values)
    if count == 0:
        return None, None
    mean = sum(values) / count
    if count < 2:
        return round(mean, ROUND_DIGITS), None
    variance = sum((value - mean) ** 2 for value in values) / (count - 1)
    return round(mean, ROUND_DIGITS), round(math.sqrt(variance), ROUND_DIGITS)


def _dimension_score(record: Dict[str, Any], dimension: str) -> Optional[float]:
    """依次尝试 <dim>_score、<dim>.score、dimension_scores.<dim>.score。"""
    direct = _to_float(record.get(f"{dimension}_score"))
    if direct is not None:
        return direct
    for container in ("dimension_scores",):
        node = record.get(container)
        if isinstance(node, dict):
            child = node.get(dimension)
            if isinstance(child, dict):
                value = _to_float(child.get("score"))
                if value is not None:
                    return value
    node = record.get(dimension)
    if isinstance(node, dict):
        return _to_float(node.get("score"))
    return None


def _total_score(record: Dict[str, Any]) -> Optional[float]:
    direct = _to_float(record.get("total_score"))
    if direct is not None:
        return direct
    evaluation = record.get("evaluation")
    if isinstance(evaluation, dict):
        return _to_float(evaluation.get("total_score"))
    return None


def column_order() -> List[str]:
    """evaluation_stats.csv 的列顺序。"""
    fields = ["model", "n"]
    for dimension in DIMENSIONS:
        fields.append(f"{dimension}_mean")
        fields.append(f"{dimension}_std")
    fields.extend(["total_mean", "total_std"])
    return fields


def compute_model_stats(records: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按模型聚合各维度与总分的均值、样本标准差，返回可写 CSV 的行列表。"""
    buckets: Dict[str, Dict[str, List[float]]] = {}
    counts: Dict[str, int] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        model = str(record.get("model") or "").strip()
        if not model:
            continue
        counts[model] = counts.get(model, 0) + 1
        bucket = buckets.setdefault(model, {dimension: [] for dimension in DIMENSIONS})
        bucket.setdefault("total", [])
        for dimension in DIMENSIONS:
            value = _dimension_score(record, dimension)
            if value is not None:
                bucket[dimension].append(value)
        total = _total_score(record)
        if total is not None:
            bucket["total"].append(total)

    rows: List[Dict[str, Any]] = []
    for model in sorted(counts):
        bucket = buckets.get(model, {})
        row: Dict[str, Any] = {"model": model, "n": counts[model]}
        for dimension in DIMENSIONS:
            mean, std = _mean_std(bucket.get(dimension, []))
            row[f"{dimension}_mean"] = "" if mean is None else mean
            row[f"{dimension}_std"] = "" if std is None else std
        total_mean, total_std = _mean_std(bucket.get("total", []))
        row["total_mean"] = "" if total_mean is None else total_mean
        row["total_std"] = "" if total_std is None else total_std
        rows.append(row)
    return rows
