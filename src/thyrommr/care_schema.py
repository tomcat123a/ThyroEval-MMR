"""CARE shape, anchor coverage and deterministic P3 audit units."""
import re

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

PHASES = {"pre-treatment", "intra-operative", "post-treatment", "unspecified"}
EVENT_KINDS = {"finding", "decision", "outcome", "mixed", "unspecified"}
EXAMINATION_CATEGORIES = {
    "Laboratory Testing", "Ultrasound", "CT", "MRI", "PET", "Pathology", "Cytology", "Other",
}
OBJECT_FIELDS = {
    "article": "title journal year doi care_statement ethics_approval informed_consent",
    "patient_information": "age sex country_region presenting_concern symptoms medical_history "
                           "family_history radiation_exposure lifestyle_psychosocial past_interventions",
    "diagnostic_assessment.final_diagnosis": "subtype variant metastatic_sites",
    "diagnostic_assessment.staging_and_risk": "tnm stage risk_category",
    "follow_up_and_outcomes": "outcomes follow_up_duration adverse_events adherence_tolerability",
}
ARRAY_FIELDS = {
    "clinical_findings": "finding",
    "timeline": "order time_point phase event",
    "diagnostic_assessment.imaging": "modality examination_category phase site findings from_figure",
    "diagnostic_assessment.cytology": "specimen examination_category phase findings",
    "diagnostic_assessment.histopathology": "specimen method examination_category findings from_figure",
    "diagnostic_assessment.immunohistochemistry": "marker examination_category result",
    "diagnostic_assessment.molecular": "test examination_category result",
    "diagnostic_assessment.laboratory": "test examination_category value unit interpretation phase",
    "diagnostic_assessment.diagnostic_impressions": "stage_of_workup impression",
    "diagnostic_assessment.differential_diagnosis": "entity",
    "diagnostic_assessment.diagnostic_challenges": "challenge",
    "therapeutic_intervention": "type detail dose_or_extent sessions rationale",
    "follow_up_and_outcomes.outcomes": "assessment result",
    "source_inconsistencies": "issue statement_1 statement_2",
}
STRUCTURAL = {"order", "phase", "event_kind", "from_figure", "case_id", "examination_category"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def at_path(record, path):
    value = record
    for key in path.split("."):
        require(isinstance(value, dict) and key in value, f"P2 missing {path}")
        value = value[key]
    return value


def require_keys(value, keys, path):
    require(isinstance(value, dict), f"P2 {path} must be an object")
    missing = sorted(set(keys.split()) - set(value))
    require(not missing, f"P2 {path} missing fields: {missing}")


def validate_src(src, path):
    require(isinstance(src, dict), f"P2 {path}.src must be an object")
    require(type(src.get("page")) is int and src["page"] > 0,
            f"P2 {path}.src.page must be a positive integer")
    quote = src.get("quote")
    require(isinstance(quote, str) and bool(quote.strip()) and len(quote.split()) <= 40,
            f"P2 {path}.src.quote must contain 1-40 words")


def validate_shape(record):
    require(isinstance(record, dict), "P2 must be an object")
    for path, keys in OBJECT_FIELDS.items():
        require_keys(at_path(record, path), keys, path)
    for path, keys in ARRAY_FIELDS.items():
        values = at_path(record, path)
        require(isinstance(values, list), f"P2 {path} must be an array (empty if absent)")
        for index, value in enumerate(values):
            require_keys(value, keys, f"{path}[{index}]")
    require("patient_perspective" in record, "P2 missing patient_perspective")
    for item in record["diagnostic_assessment"]["laboratory"]:
        require(not isinstance(item["value"], dict),
                "P2 laboratory.value must be a scalar; use the observation src")
    subtype = record["diagnostic_assessment"]["final_diagnosis"]["subtype"]
    subtype = subtype.get("value") if isinstance(subtype, dict) else subtype
    require(isinstance(subtype, str) and bool(subtype.strip()), "P2 subtype must be text")
    if subtype != "not reported":
        labels = subtype.split(",")
        require(all(label and label == label.strip() for label in labels) and
                labels == sorted(set(labels)),
                "P2 subtype labels must be unique, alphabetically sorted and comma-separated without spaces")

    def walk(value, path="$", inherited=False, key=""):
        if key in STRUCTURAL:
            if key == "phase":
                require(isinstance(value, str) and value in PHASES, f"P2 {path}: invalid plain phase")
            elif key == "event_kind":
                require(isinstance(value, str) and value in EVENT_KINDS,
                        f"P2 {path}: invalid plain event_kind")
            elif key == "order":
                require(type(value) is int and value > 0, f"P2 {path}: order must be a positive integer")
            elif key == "from_figure":
                require(type(value) is bool, f"P2 {path}: from_figure must be boolean")
            elif key == "examination_category":
                require(isinstance(value, str) and value in EXAMINATION_CATEGORIES,
                        f"P2 {path}: invalid plain examination_category")
            else:
                require(isinstance(value, str), f"P2 {path}: case_id must be text")
            return
        if isinstance(value, dict):
            require(bool(value), f"P2 {path}: empty object; use not reported or an empty array")
            own = value.get("src")
            if own is not None:
                validate_src(own, path)
            anchored = inherited or own is not None
            for child, item in value.items():
                if child != "src":
                    # A source-inconsistency issue is a generated description of anchored statements.
                    if key == "source_inconsistencies" and child == "issue":
                        require(isinstance(item, str) and bool(item.strip()), f"P2 {path}.issue missing")
                        continue
                    walk(item, f"{path}.{child}", anchored, child)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]", inherited, key)
        else:
            require(value is not None or key in {"unit", "sessions"},
                    f"P2 {path}: use not reported instead of null for missing facts")
            require(value is None or type(value) in (str, int, float, bool),
                    f"P2 {path}: unsupported value type")
            require(value is None or value == "not reported" or inherited,
                    f"P2 {path}: populated fact has no src anchor")
            if isinstance(value, str):
                require(bool(value.strip()), f"P2 {path}: empty string; use not reported")

    walk(record)
    orders = [x["order"] for x in record["timeline"]]
    require(orders == sorted(set(orders)), "P2 timeline order must be unique and increasing")


def audit_paths(record):
    """Value/src wrappers form one audit unit; src is separately checked as an anchor."""
    paths = []

    def walk(value, path=""):
        if isinstance(value, dict):
            if "value" in value and set(value) <= {"value", "src"}:
                paths.append(path)
            else:
                for key, item in value.items():
                    if key not in ("src", "case_id"):
                        walk(item, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            if not value:
                paths.append(path)
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")
        else:
            paths.append(path)
    walk(record)
    return paths


def canonical_path(path):
    require(isinstance(path, str) and bool(path), "P3 path must be a nonempty string")
    # Only accept optional JSON root notation, not fuzzy or parent-level coverage.
    return re.sub(r"^\$\.?", "", path)


def validate_audit_coverage(value, record):
    expected = set(audit_paths(record))
    actual = [canonical_path(field["path"]) for field in value["fields"]]
    require(len(actual) == len(set(actual)), "P3 duplicate canonical paths")
    missing, unknown = sorted(expected - set(actual)), sorted(set(actual) - expected)
    require(not missing and not unknown,
            f"P3 audit coverage mismatch; missing={missing}; unknown={unknown}")
