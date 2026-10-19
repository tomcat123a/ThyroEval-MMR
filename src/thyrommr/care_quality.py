"""Response contracts, conservative temporal masking and gate decisions."""
import copy
import re

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

from .care_source import normalized
from .care_schema import validate_shape, validate_audit_coverage

CATEGORIES = ("diagnosis", "treatment_decision", "prognosis")
CARE_KEYS = ("article", "patient_information", "clinical_findings", "timeline",
             "diagnostic_assessment", "therapeutic_intervention", "follow_up_and_outcomes",
             "patient_perspective", "source_inconsistencies")
VERDICTS = {"supported", "unsupported", "contradicted", "not_reported_ok", "missed"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_record(value):
    validate_shape(value)
    require(all(k in value for k in CARE_KEYS), "P2 missing CARE sections")
    require(isinstance(value["diagnostic_assessment"], dict), "Invalid diagnostic_assessment")
    require(isinstance(value["timeline"], list), "Invalid timeline")
    for key in ("clinical_findings", "therapeutic_intervention", "source_inconsistencies"):
        require(isinstance(value[key], list), f"P2 {key} must be an array")
    require(isinstance(value["patient_information"], dict) and isinstance(value["article"], dict),
            "P2 article/patient_information must be objects")
    da = value["diagnostic_assessment"]
    require(all(k in da for k in ("imaging", "cytology", "histopathology",
                                 "laboratory", "molecular", "final_diagnosis",
                                 "staging_and_risk", "diagnostic_impressions")),
            "P2 missing diagnostic fields")
    for key in ("imaging", "cytology", "histopathology", "laboratory", "molecular"):
        require(isinstance(da[key], list), f"Invalid diagnostic {key}")
    for key in ("timeline", "clinical_findings", "therapeutic_intervention"):
        require(all(isinstance(x, dict) for x in value[key]), f"P2 invalid {key} entry")


def validate_fidelity(value, record=None):
    require(isinstance(value.get("fields"), list) and bool(value["fields"]), "P3 fields missing")
    require(all(isinstance(f, dict) for f in value["fields"]), "P3 field entries must be objects")
    require(isinstance(value.get("summary"), dict), "P3 summary missing")
    require(value.get("action") in ("accept", "re_extract"), "P3 invalid action")
    for field in value["fields"]:
        require(field.get("verdict") in VERDICTS and bool(field.get("path")), "P3 invalid field")
        if field["verdict"] in {"missed", "contradicted", "unsupported"}:
            require("report_quote" in field, "P3 report_quote missing")
    require(all(isinstance(f["path"], str) for f in value["fields"]), "P3 paths must be text")
    require(len({f["path"] for f in value["fields"]}) == len(value["fields"]), "P3 duplicate paths")
    require(isinstance(value.get("anchor_problems"), list), "P3 anchor problems missing")
    require(isinstance(value.get("additional_source_inconsistencies"), list),
            "P3 source inconsistencies missing")
    if record is not None:
        validate_audit_coverage(value, record)
    # Aggregate arithmetic is deterministic; it must not invalidate a valid field audit.
    original = value.get("model_summary", value["summary"])
    require(isinstance(original, dict), "P3 model_summary must be an object")
    computed = {"n_checked": len(value["fields"]),
                **{v: sum(f["verdict"] == v for f in value["fields"]) for v in sorted(VERDICTS)}}
    differences = {
        key: {"model": original.get(key), "computed": count}
        for key, count in computed.items()
        if type(original.get(key)) is not int or original.get(key) != count
    }
    warnings = value.get("validation_warnings", [])
    require(isinstance(warnings, list) and all(isinstance(w, dict) for w in warnings),
            "P3 validation_warnings must be an array of objects")
    warnings = [w for w in warnings if w.get("code") != "P3_SUMMARY_RECOMPUTED"]
    if differences:
        warnings.append({"code": "P3_SUMMARY_RECOMPUTED",
                         "message": "Model summary differs from field verdicts; summary computed by code.",
                         "differences": differences})
    value["model_summary"] = copy.deepcopy(original)
    value["summary"] = computed
    value["summary_source"] = "code"
    value["validation_warnings"] = warnings


def validate_sufficiency(value):
    for section, names in (
        ("pathway_nodes", ("diagnosis", "risk_assessment", "treatment_decision", "response_assessment")),
        ("modalities", ("imaging", "cytology", "histopathology", "laboratory", "molecular")),
    ):
        require(isinstance(value.get(section), dict), f"P4 missing {section}")
        for name in names:
            item = value[section].get(name, {})
            require(type(item.get("value")) is bool and "basis" in item, f"P4 invalid {name}")
    for section in ("temporal", "decision_outcome"):
        score = value.get(section, {}).get("score")
        require(type(score) is int and score in (0, 1, 2), f"P4 invalid {section} score")
    require(isinstance(value.get("limitations"), list), "P4 limitations missing")


def validate_probe(value, point):
    require(value.get("decision_point") == point, "P5 mismatched decision point")
    require(type(value.get("sufficient")) is bool, "P5 sufficient must be boolean")
    require(all(isinstance(value.get(k), list) for k in ("key_evidence", "missing")),
            "P5 evidence/missing must be arrays")
    require(isinstance(value.get("reasoning"), str), "P5 reasoning missing")


def validate_qa(value, case_id, passed):
    require(isinstance(value.get("items"), list) and isinstance(value.get("skipped"), list),
            "P6 items/skipped missing")
    counts, seen = {}, set()
    for item in value["items"]:
        category, qa_id = item.get("category"), item.get("qa_id", "")
        require(category in CATEGORIES and item.get("decision_point") in passed,
                "P6 category or decision point not permitted")
        require(isinstance(qa_id, str) and
                re.fullmatch(re.escape(case_id) + r"-(diagnosis|treatment_decision|prognosis)_\d{2}",
                             qa_id) is not None and qa_id not in seen, "Invalid/duplicate qa_id")
        seen.add(qa_id)
        counts[category] = counts.get(category, 0) + 1
        require(counts[category] <= 3, "P6 exceeds three items per category")
        require(isinstance(item.get("known_information"), list) and
                all(isinstance(x, str) for x in item["known_information"]), "Invalid known_information")
        require(all(isinstance(item.get(k), str) and item[k].strip()
                    for k in ("question", "reference_answer")), "P6 question/answer missing")
        explanation = item.get("reference_answer_explanation", {})
        require(isinstance(explanation.get("quoted_evidence"), list) and
                all(isinstance(explanation.get(k), str) for k in ("rationale", "external_knowledge")),
                "P6 explanation missing")
        require(isinstance(item.get("modalities_used"), list), "P6 modalities missing")


def validate_leakage(value, qa_id):
    require(value.get("qa_id") == qa_id and type(value.get("leakage")) is bool,
            "P7 invalid qa_id/leakage")
    require(isinstance(value.get("partial_cues"), list), "P7 partial_cues missing")
    require(all(isinstance(value.get(k), str) for k in ("leaked_text", "reason")),
            "P7 text fields missing")


def validate_entailment(value, qa_id):
    require(value.get("qa_id") == qa_id and type(value.get("pass")) is bool, "P10 invalid identity/pass")
    claims = value.get("claims")
    require(isinstance(claims, list) and bool(claims), "P10 claims missing")
    for claim in claims:
        require(claim.get("label") in ("entailed", "not_entailed", "contradicted"),
                "P10 invalid claim label")
        require(all(k in claim for k in ("claim", "support", "inference_rule")), "P10 claim incomplete")
    fraction = sum(c["label"] == "entailed" for c in claims) / len(claims)
    require(isinstance(value.get("entailed_fraction"), (int, float)) and
            abs(value["entailed_fraction"] - fraction) <= 0.011, "P10 inconsistent fraction")
    require(value["pass"] == (fraction == 1), "P10 pass conflicts with claims")


def masked_record(record, point):
    """Unspecified timing is excluded rather than silently treated as pre-decision."""
    r = copy.deepcopy(record)
    r.pop("article", None)
    r.pop("source_inconsistencies", None)
    r.pop("patient_perspective", None)
    r.pop("follow_up_and_outcomes", None)
    da = r["diagnostic_assessment"]
    da.pop("diagnostic_impressions", None)
    da.pop("diagnostic_challenges", None)
    da.pop("final_diagnosis", None)
    da.pop("staging_and_risk", None)
    r["clinical_findings"] = [x for x in r.get("clinical_findings", [])
                              if x.get("phase") == "pre-treatment"]
    # P2 does not require phase on clinical_findings: their phase must never be guessed.
    if point in ("diagnosis", "treatment_decision"):
        r.pop("therapeutic_intervention", None)
        r["timeline"] = [x for x in r.get("timeline", []) if x.get("phase") == "pre-treatment"
                         and x.get("event_kind") == "finding"]
        for key, values in list(da.items()):
            if isinstance(values, list):
                da[key] = [x for x in values if isinstance(x, dict)
                           and x.get("phase") == "pre-treatment"]
        # Surgical pathology lacks phase in P2, so it is conservatively absent above.
    else:
        # Prognosis is posed after treatment, before any response/outcome is disclosed.
        r["timeline"] = []
        r["clinical_findings"] = []
        for key, values in list(da.items()):
            if isinstance(values, list):
                da[key] = [x for x in values if isinstance(x, dict)
                           and (x.get("phase") in ("pre-treatment", "intra-operative")
                                or (key == "histopathology" and x.get("phase") == "post-treatment"))]
        r["therapeutic_intervention"] = [
            {k: v for k, v in x.items() if k not in ("rationale", "src")}
            for x in r.get("therapeutic_intervention", []) if isinstance(x, dict)
            and x.get("phase") in ("pre-treatment", "intra-operative")]
    return r


def gate2_decision(record, fidelity, assessment, probes, anchors, threshold):
    verdicts = [f["verdict"] for f in fidelity["fields"]]
    # No repair stage is requested; issues cannot be scored as "minor issues corrected".
    fidelity_score = 2 if not any(v in ("unsupported", "contradicted", "missed") for v in verdicts) else 0
    band = lambda n, hi, mid: 2 if n >= hi else (1 if n >= mid else 0)
    components = {
        "c_pathway": band(sum(x["value"] for x in assessment["pathway_nodes"].values()), 4, 2),
        "c_modality": band(sum(x["value"] for x in assessment["modalities"].values()), 3, 2),
        "c_temporal": assessment["temporal"]["score"],
        "c_decision_outcome": assessment["decision_outcome"]["score"], "c_fidelity": fidelity_score,
    }
    da = record["diagnostic_assessment"]
    diagnosis = da["final_diagnosis"]
    subtype = diagnosis.get("subtype") if isinstance(diagnosis, dict) else diagnosis
    if isinstance(subtype, dict):
        subtype = subtype.get("value")
    rules = {
        "final_diagnosis_present": bool(subtype) and subtype != "not reported",
        "investigations_present": any(da[k] for k in ("imaging", "cytology", "histopathology",
                                                     "laboratory", "molecular")),
        "timeline_present": bool(record["timeline"]),
        "fidelity_accept": fidelity["action"] == "accept" and fidelity_score > 0,
        "anchor_problems_absent": not fidelity["anchor_problems"],
        "anchors_verified": bool(anchors) and all(x["verified"] and x["quote_words"] <= 40 for x in anchors),
    }
    passed = [p["decision_point"] for p in probes if p["sufficient"] is True]
    rss = sum(components.values())
    retained = all(rules.values()) and rss >= threshold and min(components.values()) > 0 and bool(passed)
    return {"status": "retain" if retained else "review", "rss": rss, "rss_components": components,
            "threshold": threshold, "rules": rules, "passed_decision_points": passed,
            "fidelity_verdict_counts": {v: verdicts.count(v) for v in sorted(VERDICTS)},
            "reason": "Eligible for restricted QA generation" if retained else
            "Gate 2 not passed; inspect rules, RSS components and probes; no automatic repair"}


def string_leaves(value):
    if isinstance(value, dict):
        return [s for k, v in value.items() if k != "src" for s in string_leaves(v)]
    if isinstance(value, list):
        return [s for v in value for s in string_leaves(v)]
    return [normalized(value)] if isinstance(value, str) and value != "not reported" else []


def qa_program_checks(item, record, masks):
    available = string_leaves(masks[item["decision_point"]])
    full = string_leaves(record)
    full.extend(normalized(x["quote"]) for x in collect_sources(record))
    known = item["known_information"]
    evidence = item["reference_answer_explanation"]["quoted_evidence"]
    unmatched = [s for s in known if not normalized(s) or
                 not any(normalized(s) in leaf for leaf in available)]
    missing_quotes = [s for s in evidence if not normalized(s) or
                      not any(normalized(s) in leaf for leaf in full)]
    return {"qa_id": item["qa_id"], "known_information_outside_mask": unmatched,
            "unmatched_quoted_evidence": missing_quotes, "pass": bool(known) and bool(evidence)
            and not unmatched and not missing_quotes,
            "note": "Temporal/record checks only; semantic answerability is not independently evaluated"}


def collect_sources(value):
    if isinstance(value, dict):
        own = [value["src"]] if isinstance(value.get("src"), dict) else []
        return own + [s for k, v in value.items() if k != "src" for s in collect_sources(v)]
    if isinstance(value, list):
        return [s for v in value for s in collect_sources(v)]
    return []
