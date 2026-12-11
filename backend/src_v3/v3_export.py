"""Read-only model tasks; publish figure directories with separate JSON/CSV."""
from __future__ import annotations

import csv
import io
import json
import os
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
    DIMENSIONS, REVIEW_FLAGS, load_entries, validate_answer, validate_evaluation,
    validate_frozen_sample,
)
from .v3_pipeline import answer_descriptor, current_rss, evaluation_descriptor, verified_bundle
from .v3_export_layout import group_by_extension
from .v3_rss import RSS_FIELDS, report_rows, write_report
from .v3_runtime import (
    Client, PROMPTS, REPAIR_CACHE_PROMPT, atomic_text, digest, dump, load_settings,
    pipeline_lock, read_json, save_json, say,
)

CASE_FIELDS = ["case_id", "metadata", "clinical_course", "investigations", "treatment_plan", "outcome"]
METADATA_FIELDS = ["subtype", "year", "country", "age", "sex", "licence"]
QA_FIELDS = ["case_id", "qa_id", "category", "known_information", "question",
             "reference_answer", "quoted_evidence", "rationale"]
QC_FIELDS = ["qa_id", "tier1_pass", "tier2_flags", "reviewer_decision", "reason", "revision_note"]
VALIDATION_FIELDS = [
    "case_id", "qa_id", "category", "model_slot", "model", "actual_model", "vendor",
    "answer", "reasoning", "evidence_basis",
    *[f"{name}_score" for name in DIMENSIONS],
    *[f"{name}_justification" for name in DIMENSIONS],
    "total_score", "status", "evaluator_model", "answer_fingerprint", "evaluation_fingerprint",
]


def write_csv(path, rows, fields):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({
            key: json.dumps(row[key], ensure_ascii=False) if isinstance(row.get(key), (list, dict))
            else str(row[key]).lower() if isinstance(row.get(key), bool) else row.get(key, "")
            for key in fields
        })
    atomic_text(path, "\ufeff" + buffer.getvalue())


def unwrapped(value):
    if isinstance(value, dict):
        if "value" in value and set(value) <= {"value", "src"}:
            return unwrapped(value["value"])
        return {key: unwrapped(child) for key, child in value.items() if key != "src"}
    if isinstance(value, list):
        return [unwrapped(child) for child in value]
    return value


def case_record(bundle):
    record = bundle["stages"]["P2"]
    patient, assessment = record["patient_information"], record["diagnostic_assessment"]
    return {
        "case_id": bundle["case_id"],
        "metadata": {
            "subtype": unwrapped(assessment["final_diagnosis"]["subtype"]),
            "year": unwrapped(record["article"]["year"]),
            "country": unwrapped(patient["country_region"]),
            "age": unwrapped(patient["age"]), "sex": unwrapped(patient["sex"]),
            "licence": unwrapped(record["article"].get("licence", "not reported")),
        },
        "clinical_course": record["timeline"],
        "investigations": [item for category in (
            "imaging", "cytology", "histopathology", "immunohistochemistry", "molecular", "laboratory",
        ) for item in assessment[category]],
        "treatment_plan": record["therapeutic_intervention"],
        "outcome": record["follow_up_and_outcomes"],
    }


def qa_pair(case_id, item):
    explanation = item["reference_answer_explanation"]
    return {
        "case_id": case_id, **{key: item[key] for key in (
            "qa_id", "category", "known_information", "question", "reference_answer")},
        "quoted_evidence": explanation["quoted_evidence"], "rationale": explanation["rationale"],
    }


def qc_records(bundle):
    extraction = bundle["extraction_review"]
    tier1 = extraction["decision"] == "accept"
    base = [{"stage": "extraction_review", **issue} for issue in extraction["issues"]]
    base.extend({"stage": "extraction_structure", "path": row["path"],
                 "action": row["action"], "reason": row["reason"]}
                for row in bundle.get("structural_issues", []) if row["stage"] == "extraction")
    if not tier1:
        base.append({"stage": "extraction_review", "decision": extraction["decision"],
                     "reason": extraction["reason"]})
    score = bundle["rss"]
    if not score["rss_pass"]:
        base.append({"stage": "RSS", "rss": score["rss"], "threshold": score["threshold"],
                     "components": score["rss_components"]})
    if bundle.get("qa_review", {}).get("status") == "skipped":
        items = bundle["qa_generated"]["items"]
        return [{
            "qa_id": item["qa_id"] if item else "", "tier1_pass": tier1,
            "tier2_flags": [*base, {"stage": "qa_review", "status": "skipped"}],
            "reviewer_decision": "not_reviewed",
            "reason": bundle["qa_review"]["reason"],
            "revision_note": "LLM QA audit skipped; questions used provisionally, not QC approved.",
        } for item in (items or [None])]
    rows = []
    for review in bundle.get("qa_review", {}).get("items", []):
        flags = [*base, *[{"stage": "qa_review", "criterion": k} for k in REVIEW_FLAGS if not review[k]]]
        rows.append({
            "qa_id": review["qa_id"], "tier1_pass": tier1, "tier2_flags": flags,
            "reviewer_decision": "retain" if review["retain"] else "reject",
            "reason": review["reason"], "revision_note": "Current-record audit and QA review only.",
        })
    if not rows:
        rows.append({
            "qa_id": "", "tier1_pass": tier1, "tier2_flags": base,
            "reviewer_decision": "rss_below_threshold" if not score["rss_pass"] else extraction["decision"],
            "reason": f"RSS={score['rss']}; threshold={score['threshold']}. {extraction['reason']}",
            "revision_note": "No candidate QA; see source_records metadata.",
        })
    return rows


def export_rss_report(settings, client, entries):
    scores = []
    started = time.monotonic()
    for done, entry in enumerate(entries, 1):
        score = current_rss(client, entry)
        if score:
            scores.append(score)
        if done % 25 == 0 or done == len(entries):
            elapsed = time.monotonic() - started
            say(f"[RSS inventory] {done}/{len(entries)} ({done / len(entries):.1%}) "
                f"scored={len(scores)} ETA={elapsed / done * (len(entries) - done):.0f}s")
    rows = report_rows(settings, entries, scores)
    summary = write_report(settings["output_dir"], rows)
    say(f"[RSS summary] scored={summary['scored_reports']} >=6={summary['rss_at_least_6']} "
        f"below6={summary['rss_below_6']} unscored={summary['unscored_reports']}")
    return summary


def sample_manifest(settings, bundles):
    path = settings["output_dir"] / "sample_40_manifest.json"
    if not path.is_file():
        return None
    try:
        return validate_frozen_sample(settings, bundles, read_json(path))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        say(f"[EXPORT] Frozen sample invalid: {exc}; validation omitted")
        return None


def export_validation(settings, client, bundles, staging):
    manifest = sample_manifest(settings, bundles)
    rows, expected = [], 0
    started = time.monotonic()
    if manifest:
        save_json(staging / "validation/sample_40_manifest.json", manifest)
        by_id = {bundle["case_id"]: bundle for bundle in bundles}
        total = sum(len(by_id[case_id]["qa_final"]["items"]) for case_id in manifest["case_ids"]) * len(settings["models"])
        for case_id in manifest["case_ids"]:
            bundle = by_id[case_id]
            for item in bundle["qa_final"]["items"]:
                for spec in settings["models"]:
                    expected += 1
                    relative, _, fp = answer_descriptor(client, bundle, item, spec)
                    answer = client.completed(relative, fp, validate_answer)
                    score = None
                    row = {
                        "case_id": case_id, "qa_id": item["qa_id"], "category": item["category"],
                        "model_slot": spec["slot"], "model": spec["model"],
                        "actual_model": spec["actual_model"], "vendor": "",
                        "status": "missing_answer", "total_score": None,
                    }
                    if answer:
                        recorded_spec = answer["model_spec"]
                        row.update(
                            model=recorded_spec["model"], actual_model=recorded_spec["actual_model"],
                            vendor=recorded_spec.get("vendor", ""),
                            answer=answer["result"]["answer"],
                            reasoning=answer["result"]["reasoning_process"],
                            evidence_basis=answer["result"]["evidence_basis"],
                            status="answer_only", answer_fingerprint=answer["fingerprint"],
                        )
                        score_relative, _, score_fp = evaluation_descriptor(
                            client, item, spec, bundle, answer)
                        score = client.completed(score_relative, score_fp, validate_evaluation)
                        if score:
                            row.update(status="scored", total_score=score["result"]["total_score"],
                                       evaluator_model=score["model_spec"]["actual_model"],
                                       evaluation_fingerprint=score["fingerprint"])
                            for name in DIMENSIONS:
                                row[f"{name}_score"] = score["result"]["dimension_scores"][name]["score"]
                                row[f"{name}_justification"] = score["result"]["dimension_scores"][name]["justification"]
                        published = {
                            **row, "dimension_scores": score["result"]["dimension_scores"] if score else None,
                            "model_spec": recorded_spec, "single_question_input": {
                                key: item[key] for key in ("question", "known_information")},
                        }
                        destination = staging / "validation/answers" / spec["slot"] / case_id
                        save_json(destination / f"{item['qa_id']}.json", published)
                        write_csv(destination / f"{item['qa_id']}.csv", [row], VALIDATION_FIELDS)
                        if score:
                            score_dir = staging / "validation/evaluation" / spec["slot"] / case_id
                            save_json(score_dir / f"{item['qa_id']}.json", {
                                "qa_id": item["qa_id"], "case_id": case_id, "model_slot": spec["slot"],
                                "evaluation": score["result"], "model_spec": score["model_spec"],
                                "answer_fingerprint": answer["fingerprint"],
                                "evaluation_fingerprint": score["fingerprint"],
                            })
                            write_csv(score_dir / f"{item['qa_id']}.csv", [row], VALIDATION_FIELDS)
                    rows.append(row)
                    if expected % 50 == 0 or expected == total:
                        elapsed = time.monotonic() - started
                        say(f"[EXPORT validation] {expected}/{total} ({expected / total:.1%}) "
                            f"elapsed={elapsed:.0f}s ETA={elapsed / expected * (total - expected):.0f}s")
    write_csv(staging / "validation/scored_summary.csv", rows, VALIDATION_FIELDS)
    save_json(staging / "validation/scored_summary.json", rows)
    stats = {
        "sampled_reports": 40 if manifest else 0, "expected_answers": expected,
        "qa_review_enabled": settings["qa_review_enabled"],
        "qa_status": "audited" if settings["qa_review_enabled"] else "provisional_unaudited",
        "completed_answers": sum(r["status"] != "missing_answer" for r in rows),
        "completed_evaluations": sum(r["status"] == "scored" for r in rows),
        "scores": "Six integer 1-5 scores; total is mean rounded to one decimal; all higher is better.",
        "sample_status": "current" if manifest else "not_created_or_stale",
    }
    save_json(staging / "validation/manifest.json", stats)
    return manifest, stats


def export_results(settings, client, entries, bundles=None):
    rss_summary = export_rss_report(settings, client, entries)
    from .v3_manual_review import inventory, write_records
    manual_records, manual_cases = inventory(settings, client, entries)
    # Re-read verified snapshots rather than trusting complete flags or globbing stale cases.
    accepted, errors = [], []
    started = time.monotonic()
    for done, entry in enumerate(entries, 1):
        bundle = verified_bundle(client, entry)
        if bundle is None:
            errors.append({"case_id": entry["case_id"], "reason": "No current verified complete case bundle."})
        else:
            accepted.append(bundle)
        if done % 25 == 0 or done == len(entries):
            elapsed = time.monotonic() - started
            say(f"[EXPORT inventory] {done}/{len(entries)} ({done / len(entries):.1%}) "
                f"invalid={len(errors)} ETA={elapsed / done * (len(entries) - done):.0f}s")
    if not accepted:
        say("[EXPORT] No verified cases; existing export unchanged")
        return
    root = settings["output_dir"]
    staging = root / (".exported_building_" + uuid.uuid4().hex)
    for folder in ("data/cases", "data/qa", "raw_cases", "metadata", "qc", "splits",
                   "validation/answers", "validation/evaluation", "prompts", "code"):
        (staging / folder).mkdir(parents=True, exist_ok=True)
    for filename in ("rss_scores.csv", "rss_scores.json", "rss_statistics.json"):
        shutil.copy2(root / filename, staging / "qc" / filename)
    write_records(staging / "qc", manual_records)
    for case in manual_cases:
        save_json(staging / "qc/manual_review" / f"{case['case_id']}.json", case)
    cases, pairs, reviews, metadata, provenance, extraction_audits = [], [], [], [], [], []
    started = time.monotonic()
    for done, bundle in enumerate(sorted(accepted, key=lambda b: b["case_id"]), 1):
        case_id = bundle["case_id"]
        record = case_record(bundle)
        if set(record) != set(CASE_FIELDS) or set(record["metadata"]) != set(METADATA_FIELDS):
            raise ValueError(f"Figure case fields mismatch: {case_id}")
        current_pairs = [qa_pair(case_id, item) for item in bundle["qa_final"]["items"]]
        if any(set(pair) != set(QA_FIELDS) for pair in current_pairs):
            raise ValueError(f"Figure QA fields mismatch: {case_id}")
        qc = qc_records(bundle)
        final_audit = {
            "case_id": case_id, "pdf_name": bundle["pdf_name"],
            "rss": bundle["rss"]["rss"], "extraction_review": bundle["extraction_review"],
            "fidelity_basis": bundle["rss"]["fidelity_basis"],
        }
        extraction_audits.append(final_audit)
        save_json(staging / "qc/extraction_reviews" / f"{case_id}.json", final_audit)
        write_csv(staging / "qc/extraction_reviews" / f"{case_id}.csv", [final_audit],
                  ["case_id", "pdf_name", "rss", "extraction_review", "fidelity_basis"])
        save_json(staging / "data/cases" / f"{case_id}.json", record)
        write_csv(staging / "data/cases" / f"{case_id}.csv", [record], CASE_FIELDS)
        save_json(staging / "data/qa" / f"{case_id}.json", {"case_id": case_id, "qa_pairs": current_pairs})
        write_csv(staging / "data/qa" / f"{case_id}.csv", current_pairs, QA_FIELDS)
        save_json(staging / "raw_cases" / f"{case_id}.json", {
            "case_id": case_id, "pdf_name": bundle["pdf_name"], "record": bundle["stages"]["P2"],
        })
        write_csv(staging / "raw_cases" / f"{case_id}.csv", [{
            "case_id": case_id, "pdf_name": bundle["pdf_name"], "record": bundle["stages"]["P2"],
        }], ["case_id", "pdf_name", "record"])
        metadata.append({"case_id": case_id, **record["metadata"]})
        provenance.append({
            "case_id": case_id, "pdf_name": bundle["pdf_name"], "status": bundle["status"],
            "rss": bundle["rss"]["rss"], "qa_eligible": bundle["rss"]["qa_eligible"],
            "qa_review_status": bundle["qa_final"].get("review_status", "not_generated"),
            "page_count_used": bundle["page_count_used"], "qa_count": len(current_pairs),
            "qc_row_start": len(reviews) + 1, "qc_row_count": len(qc),
        })
        cases.append(record)
        pairs.extend(current_pairs)
        reviews.extend(qc)
        if done % 25 == 0 or done == len(accepted):
            elapsed = time.monotonic() - started
            say(f"[EXPORT files] {done}/{len(accepted)} ({done / len(accepted):.1%}) "
                f"case={case_id} elapsed={elapsed:.0f}s ETA={elapsed / done * (len(accepted) - done):.0f}s")
    require_ids = {pair["qa_id"] for pair in pairs}
    if len(require_ids) != len(pairs) or not require_ids <= {row["qa_id"] for row in reviews}:
        raise ValueError("Exported QA IDs must be unique and have QC records")
    for folder, name, rows, fields in (
        ("data", "cases", cases, CASE_FIELDS), ("data", "qa", pairs, QA_FIELDS),
        ("qc", "qc_log", reviews, QC_FIELDS),
        ("qc", "extraction_reviews", extraction_audits,
         ["case_id", "pdf_name", "rss", "extraction_review", "fidelity_basis"]),
        ("metadata", "case_metadata", metadata, ["case_id", *METADATA_FIELDS]),
        ("metadata", "qa_metadata", [{k: p[k] for k in ("case_id", "qa_id", "category")} for p in pairs],
         ["case_id", "qa_id", "category"]),
        ("metadata", "source_records", provenance,
         ["case_id", "pdf_name", "status", "rss", "qa_eligible",
          "qa_review_status", "page_count_used", "qa_count", "qc_row_start", "qc_row_count"]),
        ("metadata", "source_licences", [{
            "case_id": b["case_id"], "source_pdf": b["pdf_name"],
            "licence": case_record(b)["metadata"]["licence"],
        } for b in accepted], ["case_id", "source_pdf", "licence"]),
        ("metadata", "export_errors", errors, ["case_id", "reason"]),
    ):
        write_csv(staging / folder / f"{name}.csv", rows, fields)
        save_json(staging / folder / f"{name}.json", rows)
    atomic_text(staging / "data/thyrocaseqa.jsonl",
                "".join(json.dumps(pair, ensure_ascii=False) + "\n" for pair in pairs))
    manifest, stats = export_validation(settings, client, accepted, staging)
    eligible = {b["case_id"] for b in accepted if b["qa_final"]["items"]}
    test = manifest["case_ids"] if manifest else []
    for group, ids in (("train", sorted(eligible - set(test))), ("dev", []), ("test", test)):
        atomic_text(staging / "splits" / f"{group}_cases.txt", "".join(f"{i}\n" for i in ids))
        save_json(staging / "splits" / f"{group}_cases.json", ids)
        write_csv(staging / "splits" / f"{group}_cases.csv", [{"case_id": i} for i in ids], ["case_id"])
    dictionary = [
        {"record": name, "field": field, "meaning": meaning}
        for name, fields, meaning in (
            ("cases", CASE_FIELDS, "Image-only CARE extraction mapped to figure fields."),
            ("metadata", METADATA_FIELDS, "Reported facts only; no inferred country/licence."),
            ("qa", QA_FIELDS, "Retained inference QA and gold explanation."),
            ("qc", QC_FIELDS, "tier1=extraction image audit; tier2=six QA criteria or explicit not_reviewed."),
            ("rss", RSS_FIELDS, "v1 0-10 RSS; five components, bases and threshold; key=pdf_name."),
            ("validation", VALIDATION_FIELDS, "Current sampled answer and six-dimension evaluation."),
        ) for field in fields
    ]
    write_csv(staging / "metadata/data_dictionary.csv", dictionary, ["record", "field", "meaning"])
    save_json(staging / "metadata/data_dictionary.json", dictionary)
    source_errors = read_json(root / "source_errors.json") if (root / "source_errors.json").is_file() else []
    save_json(staging / "metadata/statistics.json", {
        "case_records": len(cases), "retained_qa": len(pairs), "qc_records": len(reviews),
        "invalid_or_incomplete_cases": len(errors), "source_errors": source_errors, **stats,
        "rss_statistics": rss_summary,
        "structural_manual_review_issues": len(manual_records),
        "structural_manual_review_cases": len(manual_cases),
        "split_definition": "test is validation sample; train is remaining QA-bearing cases; dev empty.",
        "raw_cases": "Final v3 CARE record and final audit only; no pre-repair record/history.",
        "export_layout": "Figure business directories first; JSON/CSV subdirectories within each collection. "
                         "Validation: <section>/<model_slot>/<extension>/<case_id>/<qa_id>."
                         " JSONL, prompts and code retain their original business paths.",
    })
    for filename in (*PROMPTS.values(), REPAIR_CACHE_PROMPT):
        shutil.copy2(settings["prompt_dir"] / filename, staging / "prompts" / filename)
    for pattern in ("*.py", "*.md"):
        for path in settings["source_dir"].glob(pattern):
            shutil.copy2(path, staging / "code" / path.name)
    guide = settings["source_dir"] / "人类专家检查说明.txt"
    if guide.is_file():
        shutil.copy2(guide, staging / "code" / guide.name)
    format_counts = group_by_extension(staging)
    # No keys, config, private request logs, PDFs or page images are exported.
    destination = root / "exported"
    backup = None
    if destination.exists():
        backup = root / ("exported_previous_" + uuid.uuid4().hex)
        os.replace(destination, backup)
    try:
        os.replace(staging, destination)
    except OSError:
        if backup and not destination.exists():
            os.replace(backup, destination)
        raise
    say(f"[EXPORT DONE] {destination}: cases={len(cases)} QA={len(pairs)} "
        f"answers={stats['completed_answers']} scores={stats['completed_evaluations']} "
        f"files_by_format={format_counts}")


def main(start=None):
    settings = load_settings(start)
    with pipeline_lock(settings["output_dir"]):
        entries, _ = load_entries(settings)
        export_results(settings, Client(settings), entries)


if __name__ == "__main__":
    import inspect
    from .v3_runtime import get_script_dir
    main(get_script_dir(inspect.getsourcefile(main)))
