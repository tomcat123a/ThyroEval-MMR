"""Strict completion verification using structured outputs and successful task caches."""
import copy

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

from .care_quality import (
    CATEGORIES, gate2_decision, masked_record, qa_program_checks, require,
    validate_entailment, validate_fidelity, validate_leakage, validate_probe,
    validate_qa, validate_record, validate_sufficiency,
)
from .care_runtime import digest, read_json
from .care_source import anchor_checks


def cached_result(settings, case_id, task):
    saved = read_json(settings["output_dir"] / "cache" / case_id / f"{task}.json")
    require(isinstance(saved, dict) and saved.get("complete") is True,
            f"{task}: no successful cache")
    require(isinstance(saved.get("fingerprint"), str) and bool(saved["fingerprint"])
            and bool(saved.get("completed_at")), f"{task}: incomplete cache provenance")
    require(isinstance(saved.get("result"), dict), f"{task}: invalid cache result")
    return copy.deepcopy(saved["result"])


def matches_cache(settings, case_id, task, result, validator):
    saved = cached_result(settings, case_id, task)
    validator(saved)
    require(digest(saved) == digest(result), f"{task}: bundle does not match successful cache")


def window_tasks(settings, case_id, stage, count):
    directory = settings["output_dir"] / "cache" / case_id
    names = [f"{stage}_window_{n:03d}" for n in range(1, count + 1)]
    require(all((directory / f"{name}.json").is_file() for name in names),
            f"{stage}: missing window cache")
    return names


def historical_window_count(settings, case_id, record, fidelity):
    matches = {}
    for stage in ("P2", "P3"):
        numbers = []
        for path in (settings["output_dir"] / "cache" / case_id).glob(f"{stage}_window_*.json"):
            try:
                value = cached_result(settings, case_id, path.stem)
                if stage == "P2":
                    validate_record(value)
                    value["case_id"] = case_id
                    expected = record
                else:
                    validate_fidelity(value, record)
                    expected = copy.deepcopy(fidelity)
                    validate_fidelity(expected, record)
                if digest(value) == digest(expected):
                    numbers.append(int(path.stem.rsplit("_", 1)[1]))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
        matches[stage] = set(numbers)
    common = matches["P2"] & matches["P3"]
    require(bool(common), "Cannot confirm historical final window")
    return max(common)


def validate_complete(settings, entry, bundle):
    case_id = entry["case_id"]
    require(bundle.get("status") == "complete" and bundle.get("case_id") == case_id
            and bundle.get("pdf_name") == entry["pdf_name"], "Case is not complete or identity changed")
    stages = bundle["stages"]
    require(all(isinstance(stages.get(p), dict) for p in ("P2", "P3", "P4", "P5", "P6", "P7", "P10")),
            "Missing stage outputs")
    record = stages["P2"]
    validate_record(record)
    require(record.get("case_id") == case_id, "P2 case identity mismatch")
    source = read_json(settings["output_dir"] / "source" / case_id / "source.json")
    pages = source["page_count"]
    require(type(pages) is int and pages > 0, "Missing source page count")
    # Legacy completion must use historical results, never today's window settings.
    count = bundle.get("completion_window_count")
    if count is None:
        count = historical_window_count(settings, case_id, record, stages["P3"])
    require(type(count) is int and count > 0, "Invalid completion window count")
    p2 = window_tasks(settings, case_id, "P2", count)
    p3 = window_tasks(settings, case_id, "P3", count)
    for task in p2:
        validate_record(cached_result(settings, case_id, task))
    final_record = cached_result(settings, case_id, p2[-1])
    final_record["case_id"] = case_id
    require(digest(final_record) == digest(record), "P2 final window does not match bundle")
    for task in p3:
        validate_fidelity(cached_result(settings, case_id, task), record)
    fidelity = copy.deepcopy(stages["P3"])
    validate_fidelity(fidelity, record)
    matches_cache(settings, case_id, p3[-1], fidelity, lambda v: validate_fidelity(v, record))
    validate_sufficiency(stages["P4"])
    matches_cache(settings, case_id, "P4", stages["P4"], validate_sufficiency)
    probes = stages["P5"]["probes"]
    require(len(probes) == len(CATEGORIES)
            and {p["decision_point"] for p in probes} == set(CATEGORIES), "P5 coverage incomplete")
    for probe in probes:
        point = probe["decision_point"]
        validate_probe(probe, point)
        matches_cache(settings, case_id, f"P5_{point}", probe, lambda v: validate_probe(v, point))
    gate = bundle["gate2"]
    require(digest(bundle["anchor_checks"]) == digest(anchor_checks(record, source["page_texts"])),
            "Anchor checks incomplete")
    require(digest(gate2_decision(record, fidelity, stages["P4"], probes,
                                 bundle["anchor_checks"], gate["threshold"])) == digest(gate),
            "Gate 2 differs from completed evidence")
    qa = stages["P6"]
    validate_qa(qa, case_id, gate["passed_decision_points"])
    if gate["status"] == "retain":
        require(qa.get("status") != "skipped", "P6 skipped despite Gate 2 retain")
        matches_cache(settings, case_id, "P6", qa,
                      lambda v: validate_qa(v, case_id, gate["passed_decision_points"]))
    else:
        require(qa.get("status") == "skipped" and not qa["items"] and bool(qa["skipped"]),
                "Invalid Gate 2 skip")
    items = qa["items"]
    expected_pairs = {(i["qa_id"], role) for i in items for role in ("generator", "assessor")}
    reviewers = {}
    for stage, validator in (("P7", validate_leakage), ("P10", validate_entailment)):
        output = stages[stage]
        require(output.get("status") == ("complete" if items else "skipped"), f"{stage}: unfinished")
        rows = output["results"]
        require(len(rows) == len(expected_pairs)
                and {(r["qa_id"], r["reviewer_slot"]) for r in rows} == expected_pairs,
                f"{stage}: missing/duplicate dual-model review")
        for row in rows:
            qa_id, role = row["qa_id"], row["reviewer_slot"]
            validator(row["result"], qa_id)
            matches_cache(settings, case_id, f"{stage}_{qa_id}_{role}", row["result"],
                          lambda v: validator(v, qa_id))
            reviewers[(stage, qa_id, role)] = row["result"]
    validations, checks = bundle["validation"], bundle["program_checks"]
    require(len(validations) == len(items) and len(checks) == len(items), "Incomplete QA decisions")
    require(len({v["qa_id"] for v in validations}) == len(items)
            and len({v["qa_id"] for v in checks}) == len(items), "Duplicate QA decisions")
    masks = {p: masked_record(record, p) for p in CATEGORIES}
    kept = []
    for item in items:
        qa_id = item["qa_id"]
        check = next(c for c in checks if c["qa_id"] == qa_id)
        require(digest(check) == digest(qa_program_checks(item, record, masks)), "QA checks inconsistent")
        decision = next(v for v in validations if v["qa_id"] == qa_id)
        leakage = [reviewers[("P7", qa_id, r)]["leakage"] for r in ("generator", "assessor")]
        entailment = [reviewers[("P10", qa_id, r)]["pass"] for r in ("generator", "assessor")]
        retained = check["pass"] and not any(leakage) and all(entailment)
        expected_review = {"qa_id": qa_id,
                           **{s: {r: reviewers[(s, qa_id, r)] for r in ("generator", "assessor")}
                              for s in ("P7", "P10")}}
        require(digest(decision["reviewer_results"]) == digest(expected_review)
                and decision["retained"] is retained
                and decision["program_checks_pass"] == check["pass"]
                and decision["category"] == item["category"]
                and decision["P7_generator_leakage"] is leakage[0]
                and decision["P7_assessor_leakage"] is leakage[1]
                and decision["P10_generator_pass"] is entailment[0]
                and decision["P10_assessor_pass"] is entailment[1]
                and decision["leakage_agreement"] == (leakage[0] == leakage[1])
                and decision["entailment_agreement"] == (entailment[0] == entailment[1])
                and decision["action"] == ("retain" if retained else "review"),
                "Final review inconsistent")
        if retained:
            kept.append(item)
    expected_final = {"items": kept,
                      "rejected": [v for v in validations if not v["retained"]]}
    require(digest(bundle["qa_final"]) == digest(expected_final), "QA final inconsistent")


def completed_bundle(settings, entry):
    path = settings["output_dir"] / "cases" / f"{entry['case_id']}.json"
    if not path.is_file():
        return None
    try:
        bundle = read_json(path)
        validate_complete(settings, entry, bundle)
        return bundle
    except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
        return None
