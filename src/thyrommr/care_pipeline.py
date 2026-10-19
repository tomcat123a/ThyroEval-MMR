"""Case-parallel, stage-serial P2/P3/P4/P5/P6/P7/P10 pipeline."""
import json
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

from .care_exports import artifact
from .care_export_sync import ExportService
from .care_completion import completed_bundle, validate_complete
from .care_quality import (
    CATEGORIES, gate2_decision, masked_record, qa_program_checks, validate_entailment,
    validate_fidelity, validate_leakage, validate_probe, validate_qa, validate_record,
    validate_sufficiency,
)
from .care_runtime import TaskClient, atomic_text, load_settings, save_json, say
from .care_source import anchor_checks, load_cases, prepare_source, windows
from .care_schema import audit_paths


def serialized(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def supplement(settings, name):
    return (settings["prompt_dir"] / name).read_text(encoding="utf-8")


def process_case(entry, settings, client, exporter=None):
    if not settings.get("rerun_completed", False):
        saved = completed_bundle(settings, entry)
        if saved is not None:
            say(f"[{entry['case_id']}] case complete: pipeline skipped")
            if exporter is not None:
                exporter.submit(saved)
            return saved
    case_id = entry["case_id"]
    bundle = {"case_id": case_id, "pdf_name": entry["pdf_name"], "source_metadata": entry,
              "status": "running", "stages": {}}
    stages = bundle["stages"]

    def publish(stage, result):
        stages[stage] = result
        artifact(settings, case_id, stage, result)

    try:
        pages, texts, report = prepare_source(entry, settings)
        page_windows = windows(pages, settings)
        record = {}
        for number, page_window in enumerate(page_windows, 1):
            first, last = page_window[0][0], page_window[-1][0]
            record = client.run(
                case_id, f"P2_window_{number:03d}", "generator",
                {"report": f"Read attached ordered PDF pages {first}-{last}.",
                 "case_id": case_id, "previous_record": serialized(record)},
                validate_record, images=page_window,
                suffix=supplement(settings, "P2_batch_context.txt"))
        record["case_id"] = case_id
        publish("P2", record)
        bundle["anchor_checks"] = anchor_checks(record, texts)
        fidelity = {}
        # The full extracted text is always available; each image window is examined too.
        for number, page_window in enumerate(page_windows, 1):
            fidelity = client.run(
                case_id, f"P3_window_{number:03d}", "assessor",
                {"record": serialized(record), "report": report,
                 "previous_audit": serialized(fidelity), "expected_paths": serialized(audit_paths(record))},
                lambda value: validate_fidelity(value, record),
                images=page_window,
                suffix=supplement(settings, "P3_batch_context.txt"))
        publish("P3", fidelity)
        assessment = client.run(case_id, "P4", "assessor", {"record": serialized(record)},
                                validate_sufficiency)
        publish("P4", assessment)
        masks = {point: masked_record(record, point) for point in CATEGORIES}
        artifact(settings, case_id, "P5_masked_records", masks)
        probes = []
        for point in CATEGORIES:
            probe = client.run(
                case_id, f"P5_{point}", "assessor",
                {"decision_point": point, "masked_record": serialized(masks[point])},
                lambda value, p=point: validate_probe(value, p))
            probes.append(probe)
            # A completed probe has its own cache and output even if a later probe fails.
            artifact(settings, case_id, f"P5_{point}", probe)
        publish("P5", {"probes": probes})
        gate = gate2_decision(record, fidelity, assessment, probes,
                             bundle["anchor_checks"], int(settings["rss_threshold"]))
        bundle["gate2"] = gate
        artifact(settings, case_id, "Gate2_decision", gate)
        if gate["status"] == "retain":
            passed = gate["passed_decision_points"]
            candidates = client.run(
                case_id, "P6", "generator",
                {"case_id": case_id, "passed_decision_points": serialized(passed),
                 "record": serialized(record), "masked_records": serialized({p: masks[p] for p in passed})},
                lambda v: validate_qa(v, case_id, passed),
                suffix=supplement(settings, "P6_masked_context.txt"))
        else:
            candidates = {"status": "skipped", "items": [],
                          "skipped": [{"decision_point": p, "reason": gate["reason"]} for p in CATEGORIES]}
        publish("P6", candidates)
        p7, p10, validation, checks = [], [], [], []
        reviews = {}
        bundle["validation"], bundle["program_checks"] = validation, checks
        # No nested model concurrency: at most one request per active case.
        for item in candidates["items"]:
            check = qa_program_checks(item, record, masks)
            checks.append(check)
            qa_id = item["qa_id"]
            item_reviews = {"qa_id": qa_id, "P7": {}, "P10": {}}
            reviews[qa_id] = item_reviews
            for role in ("generator", "assessor"):
                result = client.run(
                    case_id, f"P7_{qa_id}_{role}", role, {"item": serialized(item)},
                    lambda v, q=qa_id: validate_leakage(v, q))
                item_reviews["P7"][role] = result
                p7.append({"qa_id": qa_id, "reviewer_slot": role,
                           "configured_model": settings["models"][role],
                           "protocol": "openai_chat_completions", "result": result})
                artifact(settings, case_id, f"P7_{qa_id}_{role}", result)
                publish("P7", {"status": "running", "results": p7})
        publish("P7", {"status": "complete" if candidates["items"] else "skipped", "results": p7,
                       "reason": "" if candidates["items"] else "No QA candidates"})
        # Complete the entire P7 stage before starting the P10 stage.
        for item, check in zip(candidates["items"], checks):
            qa_id = item["qa_id"]
            item_reviews = reviews[qa_id]
            for role in ("generator", "assessor"):
                result = client.run(
                    case_id, f"P10_{qa_id}_{role}", role, {"item": serialized(item)},
                    lambda v, q=qa_id: validate_entailment(v, q))
                item_reviews["P10"][role] = result
                p10.append({"qa_id": qa_id, "reviewer_slot": role,
                            "configured_model": settings["models"][role],
                            "protocol": "openai_chat_completions", "result": result})
                artifact(settings, case_id, f"P10_{qa_id}_{role}", result)
                publish("P10", {"status": "running", "results": p10})
            leakage = [item_reviews["P7"][r]["leakage"] for r in ("generator", "assessor")]
            entailment = [item_reviews["P10"][r]["pass"] for r in ("generator", "assessor")]
            retained = check["pass"] and not any(leakage) and all(entailment)
            validation.append({
                "qa_id": qa_id, "category": item["category"],
                "reviewer_results": item_reviews,
                "P7_generator_leakage": leakage[0], "P7_assessor_leakage": leakage[1],
                "P10_generator_pass": entailment[0], "P10_assessor_pass": entailment[1],
                "leakage_agreement": leakage[0] == leakage[1],
                "entailment_agreement": entailment[0] == entailment[1],
                "program_checks_pass": check["pass"], "retained": retained,
                "action": "retain" if retained else "review",
            })
        stage_status = "complete" if candidates["items"] else "skipped"
        publish("P7", {"status": stage_status, "results": p7,
                       "reason": "" if candidates["items"] else "No QA candidates"})
        publish("P10", {"status": stage_status, "results": p10,
                        "reason": "" if candidates["items"] else "No QA candidates"})
        bundle["validation"], bundle["program_checks"] = validation, checks
        kept_ids = {r["qa_id"] for r in validation if r["retained"]}
        bundle["qa_final"] = {
            "items": [i for i in candidates["items"] if i["qa_id"] in kept_ids],
            "rejected": [r for r in validation if not r["retained"]],
        }
        artifact(settings, case_id, "QA_final", bundle["qa_final"])
        bundle["completion_window_count"] = len(page_windows)
        bundle["status"] = "complete"
        validate_complete(settings, entry, bundle)
    except Exception as exc:
        bundle["status"], bundle["error"] = "failed", str(exc)
        atomic_text(client.log_root / case_id / "pipeline_error.txt", traceback.format_exc())
        say(f"[{case_id}] FAILED: {exc}")
    # Export partial outputs on failure; a rerun reuses all completed fine-grained calls.
    save_json(settings["output_dir"] / "cases" / f"{case_id}.json", bundle)
    if exporter is not None:
        exporter.submit(bundle, fresh=True)
    return bundle


def main(start=None):
    settings = load_settings(start)
    settings["output_dir"].mkdir(parents=True, exist_ok=True)
    entries = load_cases(settings)
    pending, finished = [], []
    for entry in entries:
        saved = completed_bundle(settings, entry)
        if not settings.get("rerun_completed", False) and saved is not None:
            finished.append(saved)
            say(f"[{entry['case_id']}] case complete: pipeline skipped; checking exports only")
        else:
            pending.append(entry)
    say(f"Included {len(entries)}; already complete {len(entries) - len(pending)}; "
        f"pending {len(pending)}")
    client = TaskClient(settings) if pending else None
    if client is not None:
        client.client()
    exporter = ExportService(settings, entries)
    for bundle in finished:
        exporter.submit(bundle)
    exporter.refresh()
    started, completed, failures = time.monotonic(), 0, 0
    interrupted = False
    try:
        if pending:
            workers = int(settings["workers"])
            say(f"Included cases: {len(entries)}; case concurrency: {workers}; "
                "protocol=openai_chat_completions; stream=False")
            say(f"Outputs: {settings['output_dir']}")
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(process_case, entry, settings, client, exporter): entry
                           for entry in pending}
                try:
                    for future in as_completed(futures):
                        result = future.result()
                        completed += 1
                        failures += result["status"] == "failed"
                        elapsed = time.monotonic() - started
                        eta = elapsed / completed * (len(pending) - completed)
                        say(f"Progress {completed}/{len(pending)} pending; failed {failures}; "
                            f"elapsed {elapsed:.0f}s; estimated remaining {eta:.0f}s; "
                            "exports queued separately")
                except KeyboardInterrupt:
                    interrupted = True
                    for future in futures:
                        future.cancel()
                    say("Interrupted: pending cases cancelled; running cases finish and retain caches.")
        else:
            say("All LLM cases confirmed complete; only repairing exports, no model client created.")
    finally:
        say("Waiting for queued case exports and final metadata synchronization.")
        export_ok = exporter.close()
    if interrupted:
        raise KeyboardInterrupt
    if failures or not export_ok:
        say(f"Finished with LLM failures={failures}; export errors={len(exporter.errors)}; "
            f"metadata error={bool(exporter.metadata_error)}. Rerun to resume.")
    else:
        say("Finished: stage artifacts, four record folders and metadata workbooks exported.")


if __name__ == "__main__":
    main()
