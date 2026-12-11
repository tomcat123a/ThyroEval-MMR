"""One-round, image-grounded field patches restricted to review issue paths."""
from __future__ import annotations

import re
from copy import deepcopy

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import require, text, validate_extraction, validate_extraction_review
from .v3_runtime import RSS_THRESHOLD, dump

REPAIR_POLICY = "review_unfaithful_rss6_single_field_patch_v1"


def should_repair(score, review):
    return (score["rss"] >= RSS_THRESHOLD and review["decision"] == "review"
            and review["faithful"] is False)


def tokens(path):
    require(isinstance(path, str) and re.fullmatch(
        r"[A-Za-z_]\w*(?:\[\d+\]|\.[A-Za-z_]\w*)*", path, flags=re.ASCII),
        f"Unsupported repair path: {path!r}")
    return [int(index) if index else name
            for name, index in re.findall(r"([A-Za-z_]\w*)|\[(\d+)\]", path, re.ASCII)]


def parent_at(record, parts):
    parent = record
    for key in parts[:-1]:
        if isinstance(key, int):
            require(isinstance(parent, list) and key < len(parent), "Repair array path missing")
        else:
            require(isinstance(parent, dict) and key in parent, "Repair parent path missing")
        parent = parent[key]
    leaf = parts[-1]
    require((isinstance(leaf, int) and isinstance(parent, list) and leaf < len(parent))
            or (isinstance(leaf, str) and isinstance(parent, dict)), "Invalid repair target")
    return parent, leaf


def repair_scope(record, review):
    require(review["issues"], "No explicit issue paths available for repair")
    paths = {}
    for row in review["issues"]:
        parts = tokens(row["path"])
        require(parts[0] in record and parts[0] != "case_id", "Non-CARE/identity path cannot be repaired")
        parent_at(record, parts)
        paths[row["path"]] = parts
    # Parent patches already cover descendant paths and avoid conflicting writes.
    selected = {path: parts for path, parts in paths.items()
                if not any(other != parts and len(other) < len(parts)
                           and parts[:len(other)] == other for other in paths.values())}
    scope = []
    for path in sorted(selected):
        parts = selected[path]
        parent, leaf = parent_at(record, parts)
        present = isinstance(parent, list) or leaf in parent
        reasons = [row for row in review["issues"]
                   if paths[row["path"]][:len(parts)] == parts]
        scope.append({
            "path": path, "field_present": present,
            "current_value": deepcopy(parent[leaf]) if present else None,
            "feedback": reasons,
        })
    return scope


def apply_patches(raw, record, scope):
    require(isinstance(raw, dict) and raw.get("case_id") == record["case_id"],
            "Repair case ID mismatch")
    patches = raw.get("patches")
    require(isinstance(patches, list), "Repair patches must be an array")
    allowed = {row["path"] for row in scope}
    require(all(isinstance(row, dict) and row.get("path") in allowed and "value" in row
                and text(row.get("reason")) for row in patches), "Repair patch outside allowed scope")
    require(len(patches) == len(allowed) and {row["path"] for row in patches} == allowed,
            "Repair must address each allowed target exactly once")
    result = deepcopy(record)
    for patch in patches:
        parent, leaf = parent_at(result, tokens(patch["path"]))
        parent[leaf] = deepcopy(patch["value"])
    validate_extraction(result, record["case_id"])
    return result


def repair_values(initial_values, record, review, scope):
    return {
        **initial_values, "record": dump(record), "review_feedback": dump(review),
        "allowed_fields": dump(scope),
    }


def validate_recheck(value, record, scope):
    validate_extraction_review(value)
    require(value.get("audit_round") == 2, "Post-repair audit must be marked round 2")
    checks = value.get("field_checks")
    require(isinstance(checks, list), "Post-repair field checks missing")
    allowed = {row["path"] for row in scope}
    require(len(checks) == len(allowed) and all(isinstance(row, dict) for row in checks),
            "Post-repair audit must cover all target fields")
    require(all(isinstance(row.get("path"), str) for row in checks)
            and {row["path"] for row in checks} == allowed, "Post-repair check paths mismatch")
    for row in [*checks, *value["issues"]]:
        require("current_value" in row and "source_value" in row
                and (row.get("source_page") is None or type(row["source_page"]) is int)
                and isinstance(row.get("source_quote"), str) and text(row.get("reason")),
                "Audit requires current value, source value/page/quote and error explanation")
    for row in checks:
        require(row.get("verdict") in {"pass", "review"}, "Invalid field audit verdict")
    if value["decision"] == "accept":
        require(all(row["verdict"] == "pass" for row in checks),
                "Accept conflicts with post-repair field checks")


def current_review(value, record):
    """Use actual supplied node snapshots without rechecking source quotations."""
    result = deepcopy(value)
    for row in [*result["field_checks"], *result["issues"]]:
        row["source_page"] = row.get("source_page")
        try:
            parent, leaf = parent_at(record, tokens(row["path"]))
            present = isinstance(parent, list) or leaf in parent
            row["current_value"] = deepcopy(parent[leaf]) if present else None
        except (ValueError, KeyError, TypeError, IndexError):
            pass
    return result
