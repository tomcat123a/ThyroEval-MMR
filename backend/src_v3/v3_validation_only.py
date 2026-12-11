"""Frozen final-case snapshots, resumable answers/evaluation, validation export."""
from __future__ import annotations

import shutil
import time
import uuid

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import (
    require, validate_answer, validate_frozen_sample, validate_qa_item,
)
from .v3_export import export_validation
from .v3_export_layout import group_by_extension
from .v3_pipeline import answer_descriptor, answer_question, score_question
from .v3_runtime import (
    Client, PROMPTS, RSS_THRESHOLD, digest, load_settings, parallel, pipeline_lock,
    read_json, safe_name, save_json, say,
)

SUMMARY_PATH = "validation/json/validation_only_summary.json"
EXPORT_NAME = "validation_only_export"


def load_selected(settings):
    """Read only the 40 final bundles, without source scans or extraction tasks."""
    path = settings["output_dir"] / "sample_40_manifest.json"
    require(path.is_file(), "Frozen sample missing; run the full pipeline to create it first")
    manifest = read_json(path)
    require(isinstance(manifest, dict), "Invalid frozen sample manifest")
    chosen = manifest.get("case_ids")
    require(isinstance(chosen, list) and len(chosen) == 40
            and all(isinstance(case_id, str) for case_id in chosen)
            and len(set(chosen)) == 40, "Need exactly 40 unique frozen case IDs")
    bundles, started = [], time.monotonic()
    for done, case_id in enumerate(chosen, 1):
        safe_name(case_id)
        bundle = read_json(settings["output_dir"] / "cases" / f"{case_id}.json")
        require(isinstance(bundle, dict) and bundle.get("case_id") == case_id
                and bundle.get("status") == "complete", f"Final case unavailable: {case_id}")
        expected = digest({key: value for key, value in bundle.items() if key != "bundle_digest"})
        require(bundle.get("bundle_digest") == expected, f"Final case digest mismatch: {case_id}")
        score, review = bundle.get("rss", {}), bundle.get("extraction_review", {})
        require(score.get("qa_eligible") is True and score.get("rss", -1) >= RSS_THRESHOLD
                and review.get("decision") == "accept",
                f"Final QA admission not confirmed: {case_id}")
        final = bundle.get("qa_final", {})
        items = final.get("items")
        require(isinstance(items, list) and bool(items), f"No final QA: {case_id}")
        expected_review = "reviewed" if settings["qa_review_enabled"] else "skipped"
        require(final.get("review_status") == expected_review,
                f"QA review setting differs from frozen final case: {case_id}")
        categories = set()
        for item in items:
            validate_qa_item(item, case_id)
            require(item["category"] not in categories, f"Duplicate QA category: {case_id}")
            categories.add(item["category"])
        bundles.append(bundle)
        elapsed = time.monotonic() - started
        say(f"[VALIDATION INPUT] {done}/40 ({done / 40:.1%}) case={case_id} "
            f"QA={len(items)} elapsed={elapsed:.0f}s ETA={elapsed / done * (40 - done):.0f}s")
    validate_frozen_sample(settings, bundles, manifest)
    say("[SAMPLE CACHE] Original 40 final snapshots verified; no redraw or extraction/repair")
    return manifest, bundles


def publish_validation(settings, client, bundles, summary):
    """Publish a separate package; leave full exported/ and task caches untouched."""
    root = settings["output_dir"]
    staging = root / f".{EXPORT_NAME}_building_{uuid.uuid4().hex}"
    _, stats = export_validation(settings, client, bundles, staging)
    require(stats["sample_status"] == "current" and stats["sampled_reports"] == 40,
            "Validation export refused: frozen sample no longer matches final snapshots")
    summary.update(
        completed_answers=stats["completed_answers"],
        completed_evaluations=stats["completed_evaluations"],
        validation_status=("complete" if stats["completed_answers"] == stats["expected_answers"]
                           and stats["completed_evaluations"] == stats["expected_answers"]
                           else "incomplete"),
    )
    save_json(root / SUMMARY_PATH, summary)
    save_json(staging / "metadata/run_summary.json", summary)
    for kind in ("answer", "evaluation"):
        destination = staging / "prompts" / PROMPTS[kind]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(settings["prompt_dir"] / PROMPTS[kind], destination)
    counts = group_by_extension(staging)
    final = root / EXPORT_NAME
    backup = root / f"{EXPORT_NAME}_previous_{uuid.uuid4().hex}"
    if final.exists():
        final.rename(backup)
    try:
        staging.rename(final)
    except OSError:
        if backup.exists() and not final.exists():
            backup.rename(final)
        raise
    say(f"[VALIDATION EXPORT DONE] {final}: reports=40 answers={stats['completed_answers']} "
        f"scores={stats['completed_evaluations']} files_by_format={counts}")
    return stats


def run(settings):
    manifest, bundles = load_selected(settings)
    client = Client(settings)
    tasks = [(bundle, item, spec) for bundle in bundles for item in bundle["qa_final"]["items"]
             for spec in settings["models"]]
    summary = {
        "mode": "frozen_40_answers_and_evaluation_only", "sampling_status": "reused",
        "sampled_reports": 40, "sample_fingerprint": manifest["fingerprint"],
        "case_ids": manifest["case_ids"],
        "questions": sum(len(bundle["qa_final"]["items"]) for bundle in bundles),
        "expected_answers": len(tasks), "models": settings["models"],
        "evaluation_model": settings["evaluation_model"],
        "qa_review_enabled": settings["qa_review_enabled"],
        "workers": settings["workers"], "attempts_per_task": settings["retries"],
        "validation_status": "running", "completed_answers": 0, "completed_evaluations": 0,
        "answer_failures": [], "evaluation_failures": [], "total_tokens_this_run": 0,
        "export_dir": EXPORT_NAME, "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    save_json(settings["output_dir"] / SUMMARY_PATH, summary)
    say(f"[VALIDATION ONLY] reports=40 QA={summary['questions']} "
        f"answer_tasks={len(tasks)} concurrency={settings['workers']} "
        f"attempts={settings['retries']} FT proxy; stream=False")
    for spec in settings["models"]:
        say(f"[MODEL] slot={spec['slot']} label={spec['model']} actual={spec['actual_model']}")
    say(f"[EVALUATOR] actual={settings['evaluation_model']['actual_model']}")
    try:
        answers, answer_failures = parallel(
            client, tasks, lambda task: answer_question(client, task), "answers")
        ready = []
        for task in tasks:
            relative, _, fingerprint = answer_descriptor(client, *task)
            if client.completed(relative, fingerprint, validate_answer):
                ready.append(task)
        summary.update(completed_answers=len(answers), answer_failures=answer_failures,
                       total_tokens_this_run=client.tokens)
        save_json(settings["output_dir"] / SUMMARY_PATH, summary)
        say(f"[EVALUATION READY] {len(ready)}/{len(tasks)}; "
            f"missing_answers={len(tasks) - len(ready)}; available answers still scored")
        scores, score_failures = parallel(
            client, ready, lambda task: score_question(client, task), "evaluation")
        summary.update(completed_evaluations=len(scores), evaluation_failures=score_failures,
                       total_tokens_this_run=client.tokens,
                       finished_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        stats = publish_validation(settings, client, bundles, summary)
        from .v3_statistics import refresh_statistics
        refresh_statistics(settings)
        if (answer_failures or score_failures
                or stats["completed_evaluations"] != len(tasks)):
            raise RuntimeError("Validation incomplete; rerun this entry to resume missing tasks")
    except KeyboardInterrupt:
        summary.update(validation_status="interrupted", total_tokens_this_run=client.tokens)
        save_json(settings["output_dir"] / SUMMARY_PATH, summary)
        raise
    say(f"[DONE] Frozen 40-report validation complete; output={settings['output_dir']}")


def main(start=None):
    settings = load_settings(start)
    with pipeline_lock(settings["output_dir"]):
        run(settings)


if __name__ == "__main__":
    import inspect
    from .v3_runtime import get_script_dir
    main(get_script_dir(inspect.getsourcefile(main)))
