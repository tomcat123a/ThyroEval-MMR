"""Export the 40-case validation snapshot to one XLSX workbook."""

from __future__ import annotations

import csv
import json
import time
from collections import defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .dz_common import find_project_root
else:
    from dz_common import find_project_root


VALIDATION_DIR = Path("backend/result_v3/exported_v2/validation")
LITERATURE_CSV = Path(
    "\u6570\u636e\u6574\u7406/exported/step00_raw_papers/\u6587\u732e\u5217\u8868.csv"
)
OUTPUT_NAME = "validation_40_cases.xlsx"
MODEL_IDS = {
    "ft_01": "gpt-5.5",
    "ft_02": "glm-5.2",
    "ft_03": "deepseek-v4-flash",
    "ft_04": "qwen3.7-plus",
}
DIMENSIONS = (
    "medical_accuracy", "clinical_safety", "completeness", "hallucination",
    "relevance_actionability", "reasoning_evidence_quality",
)
CASE_COLUMNS = ("case_id", "raw_paper_id", "title", "question_types")
DETAIL_COLUMNS = CASE_COLUMNS + (
    "qa_id", "question_type", "model_id", "qa_full_prompt",
    "qa_full_prompt_source", "answer", "reasoning", "evidence_basis", "total_score",
) + tuple(f"{name}_{field}" for name in DIMENSIONS for field in ("score", "justification"))
TEXT_COLUMNS = {
    "title", "question_types", "qa_full_prompt", "answer", "reasoning", "evidence_basis",
    *(f"{name}_justification" for name in DIMENSIONS),
}


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def load_cases(validation: Path, literature_csv: Path) -> dict[str, dict]:
    sample = read_json(validation / "sample_40_manifest.json")
    case_ids = sample["case_ids"]
    if len(case_ids) != 40 or len(set(case_ids)) != 40 or sample["sample_size"] != 40:
        raise ValueError("The sample manifest must contain 40 unique case IDs.")

    by_pdf, raw_ids = {}, set()
    with literature_csv.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not {"pdf_name", "raw_paper_id", "title"}.issubset(reader.fieldnames or ()):
            raise ValueError(f"Missing literature columns: {literature_csv}")
        for row in reader:
            pdf, raw_id = row["pdf_name"], row["raw_paper_id"]
            if not pdf or not raw_id or not raw_id.isascii() or not raw_id.isdecimal():
                raise ValueError(f"Missing or invalid PDF/raw_paper_id: {row}")
            if pdf in by_pdf or raw_id in raw_ids:
                raise ValueError(f"Duplicate PDF or raw_paper_id: {pdf}, {raw_id}")
            by_pdf[pdf] = row
            raw_ids.add(raw_id)

    cases = {}
    for case_id in sorted(case_ids):
        raw = read_json(validation.parent / "raw_cases" / f"{case_id}.json")
        pdf = raw["pdf_name"]
        if raw["case_id"] != case_id or pdf not in by_pdf:
            raise ValueError(f"Cannot match case {case_id} to the literature table: {pdf}")
        paper = by_pdf[pdf]
        if not paper["title"] or not paper["title"].strip():
            raise ValueError(f"Missing title for case {case_id}: {pdf}")
        cases[case_id] = {
            "case_id": case_id, "raw_paper_id": paper["raw_paper_id"], "title": paper["title"],
        }
    return cases


def index_records(directory: Path) -> dict[tuple[str, str], Path]:
    records = {}
    for path in sorted(directory.glob("*/*.json")):
        records[path.parent.name, path.stem] = path
    if not records:
        raise ValueError(f"No validation records: {directory}")
    return records


def require_matching_keys(expected, actual, label: str) -> None:
    if expected != actual:
        raise ValueError(
            f"{label}: missing={sorted(expected - actual)[:5]}, "
            f"unexpected={sorted(actual - expected)[:5]}"
        )


def load_detail(answer_path, score_path, case, qa_id, slot, model_id) -> dict:
    answer, scoring = read_json(answer_path), read_json(score_path)
    for record, path in ((answer, answer_path), (scoring, score_path)):
        if (record.get("case_id"), record.get("qa_id"), record.get("model_slot")) != (
            case["case_id"], qa_id, slot,
        ):
            raise ValueError(f"Record identifiers do not match the path: {path}")
    for field in ("answer_fingerprint", "evaluation_fingerprint"):
        if not answer.get(field) or answer[field] != scoring.get(field):
            raise ValueError(f"{field} mismatch: {qa_id}, {model_id}")

    answer_prompt, score_prompt = answer.get("qa_full_prompt"), scoring.get("qa_full_prompt")
    if answer_prompt and score_prompt and answer_prompt != score_prompt:
        raise ValueError(f"Answer and evaluation prompts differ: {qa_id}, {model_id}")
    prompt_record = answer if answer_prompt else scoring
    prompt = prompt_record.get("qa_full_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError(f"Missing complete prompt: {qa_id}, {model_id}")
    evaluation = scoring["evaluation"]
    dimensions = evaluation["dimension_scores"]
    require_matching_keys(set(DIMENSIONS), set(dimensions), f"Scoring dimensions for {qa_id}")
    row = {
        **case, "qa_id": qa_id, "question_type": answer["category"], "model_id": model_id,
        "qa_full_prompt": prompt,
        "qa_full_prompt_source": prompt_record.get("qa_full_prompt_source"),
        "answer": answer["answer"], "reasoning": answer["reasoning"],
        "evidence_basis": json_text(answer["evidence_basis"]),
        "total_score": evaluation["total_score"],
    }
    if type(row["total_score"]) not in (int, float) or not 1 <= row["total_score"] <= 5:
        raise ValueError(f"Invalid total_score: {qa_id}, {model_id}")
    for name, item in dimensions.items():
        score, justification = item["score"], item["justification"]
        if type(score) is not int or not 1 <= score <= 5:
            raise ValueError(f"Invalid {name} score: {qa_id}, {model_id}")
        if not isinstance(justification, str) or not justification.strip():
            raise ValueError(f"Missing {name} justification: {qa_id}, {model_id}")
        row[f"{name}_score"] = score
        row[f"{name}_justification"] = justification
    return row


def collect_details(validation: Path, cases: dict) -> list[dict]:
    manifest = read_json(validation / "manifest.json")
    expected = manifest["expected_answers"]
    if (manifest["sampled_reports"] != len(cases) or manifest["completed_answers"] != expected
            or manifest["completed_evaluations"] != expected):
        raise ValueError("Validation manifest is incomplete or disagrees with the sample.")

    started = time.monotonic()
    rows, categories = [], {}
    question_keys = None
    for slot, model_id in MODEL_IDS.items():
        answers = index_records(validation / "answers" / slot)
        scores = index_records(validation / "evaluation" / slot)
        keys = set(answers)
        require_matching_keys(keys, set(scores), f"Answer/evaluation pairing for {model_id}")
        require_matching_keys(set(cases), {case_id for case_id, _ in keys}, f"Cases for {model_id}")
        if question_keys is None:
            question_keys = keys
            if len(keys) * len(MODEL_IDS) != expected:
                raise ValueError("Question count does not match the validation manifest.")
        else:
            require_matching_keys(question_keys, keys, f"Question coverage for {model_id}")
        for case_id, qa_id in sorted(keys):
            key = case_id, qa_id
            row = load_detail(answers[key], scores[key], cases[case_id], qa_id, slot, model_id)
            category = row["question_type"]
            if not isinstance(category, str) or not category.strip():
                raise ValueError(f"Missing question type: {qa_id}, {model_id}")
            if categories.setdefault(key, category) != category:
                raise ValueError(f"Inconsistent question type across models: {qa_id}")
            rows.append(row)
        done = len(rows)
        remaining = (time.monotonic() - started) / done * (expected - done)
        print(f"[{model_id}] {done}/{expected} rows; ETA {remaining:.1f}s", flush=True)

    types = defaultdict(set)
    for (case_id, _), category in categories.items():
        types[case_id].add(category)
    for case_id, case in cases.items():
        case["question_types"] = json_text(sorted(types[case_id]))
    for row in rows:
        row["question_types"] = cases[row["case_id"]]["question_types"]
    model_order = {model: index for index, model in enumerate(MODEL_IDS.values())}
    return sorted(rows, key=lambda row: (row["case_id"], row["qa_id"], model_order[row["model_id"]]))


def split_text(value: str) -> list[str]:
    # 16,000 code points fit Excel's limit even if every character takes two UTF-16 units.
    parts = []
    while value:
        end = 16_000
        lines = value.split("\n", 250)
        if len(lines) == 251:
            end = min(end, sum(map(len, lines[:250])) + 250)
        parts.append(value[:end])
        value = value[end:]
    return parts or [""]


def add_sheet(workbook, name: str, columns: tuple, rows: list[dict], freeze: str) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheet = workbook.create_sheet(name)
    parts = {
        field: [split_text(row[field]) if isinstance(row[field], str) else [row[field]]
                for row in rows]
        for field in columns if field in TEXT_COLUMNS
    }
    layout = []
    for field in columns:
        count = max(map(len, parts[field]), default=1) if field in parts else 1
        layout.extend((field, index) for index in range(count))
    sheet.append([field if not index else f"{field}_part{index + 1}" for field, index in layout])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="245478")
    wrap = Alignment(vertical="top", wrap_text=True)
    for index, (field, _) in enumerate(layout, 1):
        width = 65 if field in TEXT_COLUMNS else 24
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row_index, row in enumerate(rows):
        for column_index, (field, part) in enumerate(layout, 1):
            values = parts[field][row_index] if field in parts else [row[field]]
            if part >= len(values) or values[part] is None:
                continue
            value = values[part]
            cell = sheet.cell(row_index + 2, column_index, value)
            if isinstance(value, str):
                cell.data_type = "s"
            if field in TEXT_COLUMNS:
                cell.alignment = wrap
            if field == "total_score":
                cell.number_format = "0.0"
        sheet.row_dimensions[row_index + 2].height = 42 if name == "cases" else 72
    sheet.freeze_panes = freeze
    sheet.auto_filter.ref = sheet.dimensions


def write_workbook(output: Path, cases: dict, details: list[dict]) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    add_sheet(workbook, "cases", CASE_COLUMNS, list(cases.values()), "B2")
    add_sheet(workbook, "validation_details", DETAIL_COLUMNS, details, "B2")
    with NamedTemporaryFile(dir=output.parent, prefix=f".{output.stem}.", suffix=".xlsx",
                            delete=False) as handle:
        temporary = Path(handle.name)
    try:
        workbook.save(temporary)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
        workbook.close()


def main(root: Path | None = None) -> Path:
    root = Path(root).resolve() if root is not None else find_project_root()
    validation = root / VALIDATION_DIR
    cases = load_cases(validation, root / LITERATURE_CSV)
    details = collect_details(validation, cases)
    output = root / OUTPUT_NAME
    write_workbook(output, cases, details)
    print(f"[DONE] {len(cases)} cases, {len(details)} model answers: {output}", flush=True)
    return output


if __name__ == "__main__":
    main()
