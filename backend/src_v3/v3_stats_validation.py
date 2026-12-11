"""Read-only frozen-sample scoring tables, with explicit missing denominators."""
from __future__ import annotations

import time
from collections import Counter

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import (
    CATEGORIES, DIMENSIONS, require, validate_answer, validate_evaluation,
    validate_frozen_sample, validate_qa_item,
)
from .v3_pipeline import answer_descriptor, evaluation_descriptor
from .v3_runtime import Client, digest, read_json, safe_name, say
from .v3_stats_metrics import numeric_summary, percentage

METRICS = (*DIMENSIONS, "total_score")
DETAIL_FIELDS = (
    "case_id", "qa_id", "category", "model_slot", "model", "actual_model", "status",
    "evaluator_model", "answer_fingerprint", "evaluation_fingerprint",
    *DIMENSIONS, "total_score", "reason",
)
SUMMARY_FIELDS = (
    "model_slot", "model", "actual_models_observed", "evaluator_models_observed",
    "category", "metric", "expected_questions", "expected_reports", "completed_answers",
    "scored_questions", "scored_reports", "missing_scores", "scoring_pct",
    "n", "mean", "sd", "median", "q1", "q3", "minimum", "maximum",
)


class OfflineScores(Client):
    def run(self, *args, **kwargs):
        raise RuntimeError("Statistics cannot invoke model tasks")


def selected_bundles(settings):
    path = settings["output_dir"] / "sample_40_manifest.json"
    manifest = read_json(path)
    require(isinstance(manifest, dict), "Invalid frozen sample manifest")
    chosen = manifest.get("case_ids")
    require(isinstance(chosen, list) and len(chosen) == 40
            and all(isinstance(case_id, str) for case_id in chosen)
            and len(set(chosen)) == 40, "Invalid frozen 40-report selection")
    bundles = []
    for case_id in chosen:
        safe_name(case_id)
        bundle = read_json(settings["output_dir"] / "cases" / f"{case_id}.json")
        require(isinstance(bundle, dict) and bundle.get("case_id") == case_id,
                f"Final case identity mismatch: {case_id}")
        require(bundle.get("bundle_digest") == digest({
            key: value for key, value in bundle.items() if key != "bundle_digest"
        }), f"Final case digest mismatch: {case_id}")
        categories = set()
        for item in bundle.get("qa_final", {}).get("items", []):
            validate_qa_item(item, case_id)
            require(item["category"] not in categories, f"Duplicate QA category: {case_id}")
            categories.add(item["category"])
        bundles.append(bundle)
    validate_frozen_sample(settings, bundles, manifest)
    return manifest, bundles


def cache_status(path):
    return "missing" if not path.is_file() else "invalid_or_stale"


def collect_scores(settings, warnings):
    path = settings["output_dir"] / "sample_40_manifest.json"
    base = {
        "sampled_reports": 0, "questions": 0, "expected_model_questions": 0,
        "completed_answers": 0, "completed_evaluations": 0,
        "missing_scores": 0, "sample_status": "not_created",
        "unit": "One QA per answering-model slot; all retained QA in the original 40 reports.",
        "sd_definition": "Sample standard deviation (n-1); blank for n<2.",
        "total_definition": "Stored mean of six 1-5 dimensions rounded to one decimal.",
        "missing_policy": "Only current structurally valid scores enter means/SD; no zero imputation.",
        "snapshot_note": "Read-only live cache snapshot; rerun after validation finishes.",
    }
    if not path.is_file():
        return [], base
    try:
        manifest, bundles = selected_bundles(settings)
        models = settings["models"]
        require(bool(models) and len({spec["slot"] for spec in models}) == len(models),
                "Missing or duplicate answering-model slots for validation statistics")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        warnings.append({"case_id": "", "path": str(path), "reason": str(exc)})
        return [], {**base, "sample_status": "invalid", "reason": str(exc)}
    client = OfflineScores(settings)
    rows, started = [], time.monotonic()
    expected = sum(len(bundle["qa_final"]["items"]) for bundle in bundles) * len(models)
    for bundle in bundles:
        for item in bundle["qa_final"]["items"]:
            for spec in models:
                row = {
                    "case_id": bundle["case_id"], "qa_id": item["qa_id"],
                    "category": item["category"], "model_slot": spec["slot"],
                    "model": spec["model"], "actual_model": spec["actual_model"],
                    "status": "missing_answer", "reason": "",
                    **{metric: None for metric in METRICS},
                }
                relative = ""
                try:
                    relative, _, fp = answer_descriptor(client, bundle, item, spec)
                    answer = client.completed(relative, fp, validate_answer)
                    if answer:
                        recorded = answer["model_spec"]
                        require(recorded["slot"] == spec["slot"],
                                "Answer model-slot identity mismatch")
                        row.update(model=recorded["model"], actual_model=recorded["actual_model"],
                                   status="answer_only", answer_fingerprint=answer["fingerprint"])
                        relative, _, fp = evaluation_descriptor(client, item, spec, bundle, answer)
                        score = client.completed(relative, fp, validate_evaluation)
                        if score:
                            row.update(
                                status="scored", evaluator_model=score["model_spec"]["actual_model"],
                                evaluation_fingerprint=score["fingerprint"],
                                total_score=score["result"]["total_score"],
                                **{name: score["result"]["dimension_scores"][name]["score"]
                                   for name in DIMENSIONS},
                            )
                        else:
                            row["reason"] = "evaluation_" + cache_status(settings["output_dir"] / relative)
                    else:
                        row["reason"] = "answer_" + cache_status(settings["output_dir"] / relative)
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    row.update(status="invalid_task", reason=str(exc),
                               **{metric: None for metric in METRICS})
                if row["reason"]:
                    warnings.append({"case_id": bundle["case_id"],
                                     "path": relative, "reason": row["reason"]})
                rows.append(row)
                if len(rows) % 50 == 0 or len(rows) == expected:
                    elapsed = time.monotonic() - started
                    say(f"[STAT validation] {len(rows)}/{expected} ({len(rows) / expected:.1%}) "
                        f"scored={sum(r['status'] == 'scored' for r in rows)} "
                        f"elapsed={elapsed:.0f}s ETA={elapsed / len(rows) * (expected - len(rows)):.0f}s")
    scores = sum(row["status"] == "scored" for row in rows)
    return rows, {
        **base, "sample_status": "current", "sampled_reports": 40,
        "sample_fingerprint": manifest["fingerprint"],
        "questions": sum(len(bundle["qa_final"]["items"]) for bundle in bundles),
        "expected_model_questions": expected,
        "completed_answers": sum(row["status"] in {"answer_only", "scored"} for row in rows),
        "completed_evaluations": scores, "missing_scores": expected - scores,
    }


def summarize_scores(rows, specs, by_category=False):
    """Each completed QA is one observation, never impute absent model scores."""
    summaries = []
    for spec in specs:
        model_rows = [row for row in rows if row["model_slot"] == spec["slot"]]
        for category in CATEGORIES if by_category else ("all",):
            group = [row for row in model_rows if category == "all" or row["category"] == category]
            scored = [row for row in group if row["status"] == "scored"]
            identity = {
                "model_slot": spec["slot"], "model": spec["model"], "category": category,
                "actual_models_observed": sorted({row["actual_model"] for row in group
                                                 if row["status"] in {"answer_only", "scored"}}),
                "evaluator_models_observed": sorted({row["evaluator_model"] for row in scored}),
                "expected_questions": len(group),
                "expected_reports": len({row["case_id"] for row in group}),
                "completed_answers": sum(row["status"] in {"answer_only", "scored"} for row in group),
                "scored_questions": len(scored),
                "scored_reports": len({row["case_id"] for row in scored}),
                "missing_scores": len(group) - len(scored),
                "scoring_pct": percentage(len(scored), len(group)),
            }
            for metric in METRICS:
                summaries.append({**identity, "metric": metric,
                                  **numeric_summary([row[metric] for row in scored])})
    return summaries


def validation_tables(settings, output, tables, warnings, write_table):
    rows, overview = collect_scores(settings, warnings)
    specs = settings["models"] if overview["sample_status"] == "current" else []
    write_table(output, "validation_scores", rows, DETAIL_FIELDS, tables=tables)
    write_table(output, "validation_model_summary", summarize_scores(rows, specs),
                SUMMARY_FIELDS, tables=tables)
    write_table(output, "validation_category_summary", summarize_scores(rows, specs, True),
                SUMMARY_FIELDS, tables=tables)
    coverage = []
    for spec in specs:
        for category in ("all", *CATEGORIES):
            group = [row for row in rows if row["model_slot"] == spec["slot"]
                     and (category == "all" or row["category"] == category)]
            counts = Counter(row["status"] for row in group)
            coverage.append({
                "model_slot": spec["slot"], "model": spec["model"], "category": category,
                "expected_questions": len(group), "scored": counts["scored"],
                "answer_only": counts["answer_only"], "missing_answer": counts["missing_answer"],
                "invalid_task": counts["invalid_task"],
                "scoring_pct": percentage(counts["scored"], len(group)),
            })
    write_table(output, "validation_coverage", coverage, [
        "model_slot", "model", "category", "expected_questions", "scored",
        "answer_only", "missing_answer", "invalid_task", "scoring_pct",
    ], tables=tables)
    write_table(output, "validation_overview", [overview], list(overview), tables=tables)
    return overview
