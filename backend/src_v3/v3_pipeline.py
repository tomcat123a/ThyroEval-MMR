"""Image-only extraction, optional QA audit and frozen 40-report validation."""
from __future__ import annotations

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import (
    load_entries, sample_cases, validate_answer, validate_evaluation, validate_extraction,
    validate_extraction_review, validate_qa, validate_qa_review,
)
from .v3_runtime import (
    Client, MAX_PAGES, RSS_THRESHOLD, cache_prompt_path, digest, dump, file_digest,
    load_settings, parallel, pipeline_lock, read_json, save_json, say,
)
from .v3_rss import validate_rss
from .v3_tolerance import POLICY_VERSION
from .v3_extraction_flow import extraction_state, initial_values
from .v3_repair import REPAIR_POLICY


def case_signature(settings, entry):
    return digest({
        "schema_version": 3, "case_id": entry["case_id"], "pdf_name": entry["pdf_name"],
        "source_digest": entry["source_digest"], "page_limit": MAX_PAGES,
        "rss_threshold": RSS_THRESHOLD,
        "structural_policy": POLICY_VERSION,
        "repair_policy": REPAIR_POLICY,
        "qa_review_enabled": settings["qa_review_enabled"],
        "total_pages_in_pdf": entry["total_pages_in_pdf"],
        "prompts": {kind: file_digest(cache_prompt_path(settings, kind)) for kind in (
            "extraction", "extraction_review", "rss", "extraction_repair",
            "extraction_recheck", "rss_after_repair", "qa", "qa_review")
            if kind != "qa_review" or settings["qa_review_enabled"]},
    })


def skipped_qa_review():
    return {
        "status": "skipped", "items": [],
        "reason": "LLM QA audit disabled; structural validation only. Not an audit pass.",
    }


def final_qa(qa, reviewed, enabled):
    """Keep unaudited questions without inventing reviewer flags or approval."""
    if not enabled:
        return {
            "items": qa["items"], "rejected": [], "skipped": qa["skipped"],
            "review_status": "skipped",
        }
    retained = {row["qa_id"] for row in reviewed["items"] if row["retain"]}
    return {
        "items": [item for item in qa["items"] if item["qa_id"] in retained],
        "rejected": [row for row in reviewed["items"] if not row["retain"]],
        "skipped": qa["skipped"],
        "review_status": "reviewed" if qa["items"] else "no_items",
    }


def validators(case_id, items=()):
    return {
        "extraction": lambda value: validate_extraction(value, case_id),
        "extraction_review": validate_extraction_review,
        "rss": validate_rss,
        "qa": lambda value: validate_qa(value, case_id),
        "qa_review": lambda value: validate_qa_review(value, items),
    }


def source_values(entry):
    return initial_values(entry)


def verified_bundle(client, entry):
    """Check case shortcut against live input and every underlying task cache."""
    try:
        bundle = read_json(client.settings["output_dir"] / "cases" / f"{entry['case_id']}.json")
        expected_digest = digest({k: v for k, v in bundle.items() if k != "bundle_digest"})
        if (bundle.get("status") not in {"complete", "excluded"}
                or bundle.get("signature") != case_signature(client.settings, entry)
                or bundle.get("bundle_digest") != expected_digest):
            return None
        items = bundle.get("qa_generated", {}).get("items", [])
        checks = validators(entry["case_id"], items)
        state = extraction_state(client, entry)
        if state is None:
            return None
        if (bundle["stages"]["P2"] != state["record"]
                or bundle["stages"].get("P4") != state["assessment"]
                or bundle["extraction_review"] != state["review"]
                or bundle.get("repair") != state["repair"]
                or bundle.get("rss") != state["score"]
                or bundle["task_refs"][:len(state["task_refs"])] != state["task_refs"]):
            return None
        record_values = {**source_values(entry), "record": dump(state["record"])}
        inputs = {"qa": record_values,
                  "qa_review": {**record_values, "qa": dump(bundle.get("qa_generated", {}))}}
        actual, structural_issues = {}, state["structural_issues"][:]
        for ref in bundle["task_refs"][len(state["task_refs"]):]:
            kind = ref["kind"]
            relative = f"cache/{entry['case_id']}/{kind}.json"
            if (kind not in inputs or kind in actual or ref["relative"] != relative
                    or ref["fingerprint"] != client.fingerprint(
                        relative, kind, inputs[kind], entry["pages"])):
                return None
            saved = client.completed(ref["relative"], ref["fingerprint"], checks[ref["kind"]])
            if not saved or saved["result_digest"] != ref["result_digest"]:
                return None
            actual[ref["kind"]] = saved["result"]
            structural_issues.extend(saved.get("normalization_issues", []))
        if bundle.get("structural_issues", []) != structural_issues:
            return None
        if set(actual) not in (set(), {"qa"}, {"qa", "qa_review"}):
            return None
        score = state["score"]
        if bundle["status"] == "excluded":
            if score["qa_eligible"] or bundle["qa_final"]["items"] or "qa" in actual:
                return None
        else:
            if not score["qa_eligible"] or actual.get("qa") != bundle["qa_generated"]:
                return None
            enabled = client.settings["qa_review_enabled"]
            if enabled:
                review = actual.get("qa_review", {"items": []})
                if items and "qa_review" not in actual:
                    return None
            else:
                if "qa_review" in actual:
                    return None
                review = skipped_qa_review()
            if (review != bundle["qa_review"]
                    or bundle["qa_final"] != final_qa(actual["qa"], review, enabled)):
                return None
        return bundle
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def current_rss(client, entry):
    """Recover final RSS; pending required repair/recheck is not a final result."""
    state = extraction_state(client, entry)
    if state is None:
        return None
    return {
        "case_id": entry["case_id"], "pdf_name": entry["pdf_name"],
        "source_digest": entry["source_digest"], "page_limit": MAX_PAGES,
        "score": state["score"],
    }


def process_case(client, entry):
    settings, case_id = client.settings, entry["case_id"]
    complete = verified_bundle(client, entry)
    if complete:
        say(f"[CASE CACHE] {case_id}: all confirmed tasks skipped")
        return complete
    values = source_values(entry)
    bundle = {
        "schema_version": 3, "case_id": case_id, "pdf_name": entry["pdf_name"],
        "source_metadata": entry["source_metadata"], "source_digest": entry["source_digest"],
        "signature": case_signature(settings, entry), "page_count_used": entry["page_count_used"],
        "page_limit": MAX_PAGES,
        "total_pages_in_pdf": entry["total_pages_in_pdf"],
        "folder_match_mode": entry["folder_match_mode"],
        "status": "running", "stages": {}, "task_refs": [], "qa_final": {"items": []},
        "structural_issues": [],
    }

    def task(kind, task_values, validator, spec, pages=None):
        relative = f"cache/{case_id}/{kind}.json"
        images = entry["pages"] if pages is None else pages
        saved = client.run(relative, kind, task_values, spec, validator, images)
        bundle["structural_issues"].extend(saved.get("normalization_issues", []))
        save_json(settings["output_dir"] / "manual_review" / f"{case_id}.json", {
            "case_id": case_id, "pdf_name": entry["pdf_name"],
            "policy": POLICY_VERSION, "issues": bundle["structural_issues"],
        })
        bundle["task_refs"].append({
            "relative": relative, "kind": kind, "fingerprint": saved["fingerprint"],
            "result_digest": saved["result_digest"],
        })
        return saved["result"]

    try:
        state = extraction_state(client, entry, execute=True)
        record, review, score = state["record"], state["review"], state["score"]
        bundle["task_refs"] = state["task_refs"]
        bundle["structural_issues"] = state["structural_issues"]
        bundle["repair"] = state["repair"]
        bundle["stages"]["P2"] = record
        save_json(settings["output_dir"] / "manual_review" / f"{case_id}.json", {
            "case_id": case_id, "pdf_name": entry["pdf_name"], "record": record,
            "policy": POLICY_VERSION, "issues": bundle["structural_issues"],
        })
        values = {**values, "record": dump(record)}
        bundle["extraction_review"] = review
        bundle["stages"]["P4"] = state["assessment"]
        bundle["rss"] = score
        say(f"[RSS] {case_id} pdf={entry['pdf_name']} score={score['rss']}/10 "
            f"threshold={RSS_THRESHOLD} qa_eligible={score['qa_eligible']}")
        if not score["qa_eligible"]:
            bundle["status"] = "excluded"
            say(f"[QC] {case_id}: review={review['decision']} RSS={score['rss']}; no QA generated")
        else:
            qa = task("qa", values, validators(case_id)["qa"], settings["generation_model"])
            bundle["qa_generated"] = qa
            enabled = settings["qa_review_enabled"]
            if enabled:
                reviewed = task(
                    "qa_review", {**values, "qa": dump(qa)},
                    validators(case_id, qa["items"])["qa_review"], settings["review_model"],
                ) if qa["items"] else {"items": []}
            else:
                reviewed = skipped_qa_review()
                say(f"[QA QC SKIPPED] {case_id}: structural checks only; "
                    f"unaudited_questions={len(qa['items'])}")
            bundle["qa_review"] = reviewed
            bundle["qa_final"] = final_qa(qa, reviewed, enabled)
            bundle["status"] = "complete"
        bundle["bundle_digest"] = digest(bundle)
        save_json(settings["output_dir"] / "cases" / f"{case_id}.json", bundle)
        return bundle
    except Exception as exc:
        bundle.update(status="failed", error=str(exc))
        save_json(settings["output_dir"] / "cases" / f"{case_id}.json", bundle)
        raise


def answer_descriptor(client, bundle, item, spec):
    single_input = {key: item[key] for key in ("question", "known_information")}
    relative = f"validation/answers/{spec['slot']}/{bundle['case_id']}/{item['qa_id']}.json"
    values = {"user_input_json": dump(single_input)}
    return relative, values, client.fingerprint(relative, "answer", values)


def evaluation_descriptor(client, item, spec, bundle, answer):
    relative = f"validation/evaluation/{spec['slot']}/{bundle['case_id']}/{item['qa_id']}.json"
    values = {"evaluation_input_json": dump({
        "question": item["question"], "known_information": item["known_information"],
        "reference_answer": item["reference_answer"],
        "reference_answer_explanation": item["reference_answer_explanation"],
        "candidate_answer": answer["result"],
    })}
    return relative, values, client.fingerprint(relative, "evaluation", values)


def answer_question(client, task):
    bundle, item, spec = task
    relative, values, _ = answer_descriptor(client, bundle, item, spec)
    saved = client.run(relative, "answer", values, spec, validate_answer)
    return {"case_id": bundle["case_id"], "qa_id": item["qa_id"], "model_slot": spec["slot"],
            "answer_fingerprint": saved["fingerprint"]}


def score_question(client, task):
    bundle, item, spec = task
    answer_relative, _, fingerprint = answer_descriptor(client, bundle, item, spec)
    answer = client.completed(answer_relative, fingerprint, validate_answer)
    if not answer:
        raise ValueError(f"Missing current answer: {answer_relative}")
    relative, values, _ = evaluation_descriptor(client, item, spec, bundle, answer)
    saved = client.run(relative, "evaluation", values, client.settings["evaluation_model"],
                       validate_evaluation)
    return {"case_id": bundle["case_id"], "qa_id": item["qa_id"], "model_slot": spec["slot"],
            "evaluation_fingerprint": saved["fingerprint"]}


def run(settings):
    entries, source_errors = load_entries(settings)
    client = Client(settings)
    say(f"v3: admitted={len(entries) + len(source_errors)} image-only first{MAX_PAGES}; RSS>={RSS_THRESHOLD}; "
        f"qa_review_enabled={settings['qa_review_enabled']}; "
        "concurrency=10; FT proxy; stream=False; output token cap omitted")
    save_json(settings["output_dir"] / "model_slots.json", settings["models"])
    bundles, failures = parallel(client, entries, lambda entry: process_case(client, entry), "cases")
    from .v3_export import export_results, export_rss_report

    rss_summary = export_rss_report(settings, client, entries)
    eligible_count = sum(b["status"] == "complete" and bool(b["qa_final"]["items"]) for b in bundles)
    source_names = {entry["case_id"]: entry["pdf_name"] for entry in entries}
    skipped = [
        {"stage": "source", "case_id": row["case_id"], "pdf_name": row["pdf_name"],
         "reason": row["error"]} for row in source_errors
    ] + [
        {"stage": "cases", "case_id": row["task"], "pdf_name": source_names.get(row["task"], ""),
         "reason": row["error"]} for row in failures
    ]
    save_json(settings["output_dir"] / "validation_skipped_reports.json", skipped)
    summary = {
        "admitted_reports": len(entries) + len(source_errors), "source_failures": len(source_errors),
        "case_failures": len(failures), "completed_cases": len(bundles),
        "accepted_extractions": sum(b["extraction_review"]["decision"] == "accept" for b in bundles),
        "rss_statistics": rss_summary,
        "qa_review_enabled": settings["qa_review_enabled"],
        "unaudited_qa": sum(len(b["qa_final"]["items"]) for b in bundles
                           if b["qa_final"].get("review_status") == "skipped"),
        "reports_with_qa": sum(bool(b["qa_final"]["items"]) for b in bundles),
        "retained_qa": sum(len(b["qa_final"]["items"]) for b in bundles),
        "sampling_eligible_reports": eligible_count,
        "excluded_reports": sum(b["status"] == "excluded" for b in bundles),
        "completed_reports_without_qa": sum(
            b["status"] == "complete" and not b["qa_final"]["items"] for b in bundles),
        "sampling_status": "pending",
        "validation_skipped_reports_file": "validation_skipped_reports.json",
    }
    save_json(settings["output_dir"] / "summary.json", summary)
    if source_errors or failures:
        say(f"[SAMPLING WARNING] source_failures={len(source_errors)} case_failures={len(failures)}; "
            "skip failed reports, continue with current usable QA")
    say(f"[SAMPLING] eligible_reports={eligible_count} required=40 "
        f"excluded={summary['excluded_reports']} no_qa={summary['completed_reports_without_qa']} "
        f"qa_review_enabled={settings['qa_review_enabled']}")
    try:
        sampled = sample_cases(settings, bundles)
    except ValueError as exc:
        summary.update(sampling_status="postponed", sampling_error=str(exc))
        save_json(settings["output_dir"] / "summary.json", summary)
        export_results(settings, client, entries, bundles)
        raise
    tasks = [(bundle, item, spec) for bundle in sampled for item in bundle["qa_final"]["items"]
             for spec in settings["models"]]
    answers, answer_failures = parallel(client, tasks, lambda task: answer_question(client, task), "answers")
    # Scoring available answers is resumable even if another model slot fails.
    ready = []
    for task in tasks:
        relative, _, fp = answer_descriptor(client, *task)
        if client.completed(relative, fp, validate_answer):
            ready.append(task)
    scores, score_failures = parallel(
        client, ready, lambda task: score_question(client, task), "evaluation")
    summary.update(
        sampling_status="complete",
        validation_status="incomplete" if answer_failures or score_failures else "complete",
        sampled_reports=40, expected_answers=len(tasks), completed_answers=len(answers),
        answer_failures=len(answer_failures), completed_evaluations=len(scores),
        evaluation_failures=len(score_failures), total_tokens_this_run=client.tokens,
    )
    save_json(settings["output_dir"] / "summary.json", summary)
    export_results(settings, client, entries, bundles)
    from .v3_statistics import refresh_statistics
    refresh_statistics(settings)
    if answer_failures or score_failures:
        raise RuntimeError("Validation incomplete; rerun to reuse confirmed completed fine-grained tasks")
    say(f"[DONE] v3 validation complete; skipped_source={len(source_errors)} "
        f"skipped_cases={len(failures)} output={settings['output_dir']}")


def main(start=None):
    settings = load_settings(start)
    with pipeline_lock(settings["output_dir"]):
        run(settings)


if __name__ == "__main__":
    import inspect
    from .v3_runtime import get_script_dir
    main(get_script_dir(inspect.getsourcefile(main)))
