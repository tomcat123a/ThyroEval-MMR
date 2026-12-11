"""v1-compatible 0-10 RSS arithmetic and pdf_name-keyed reporting."""
from __future__ import annotations

import csv
import io
from collections import Counter

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import admitted_rows, normalized_name, require, text
from .v3_runtime import MAX_PAGES, RSS_THRESHOLD, atomic_text, dump, read_json, save_json

PATHWAY_NODES = ("diagnosis", "risk_assessment", "treatment_decision", "response_assessment")
MODALITIES = ("imaging", "cytology", "histopathology", "laboratory", "molecular")
COMPONENTS = ("c_pathway", "c_modality", "c_temporal", "c_decision_outcome", "c_fidelity")
RSS_FIELDS = [
    "pdf_name", "case_id", "status", "rss", "threshold", "rss_pass", "qa_eligible",
    *COMPONENTS, "pathway_count", "modality_count",
    "pathway_nodes", "modalities", "temporal_basis", "decision_outcome_basis",
    "fidelity_basis", "limitations", "extraction_review_decision", "assessment_json", "error",
]


def validate_rss(value):
    """Only structural checks; source fidelity remains the image review's task."""
    for section, names in (("pathway_nodes", PATHWAY_NODES), ("modalities", MODALITIES)):
        rows = value.get(section)
        require(isinstance(rows, dict) and set(rows) == set(names), f"RSS invalid {section}")
        for name in names:
            row = rows[name]
            require(isinstance(row, dict) and type(row.get("value")) is bool
                    and text(row.get("basis")), f"RSS missing {section}.{name} value/basis")
    for section in ("temporal", "decision_outcome"):
        row = value.get(section)
        require(isinstance(row, dict) and type(row.get("score")) is int
                and row["score"] in (0, 1, 2) and text(row.get("basis")),
                f"RSS invalid {section}")
    require(isinstance(value.get("limitations"), list)
            and all(text(item) for item in value["limitations"]), "RSS invalid limitations")


def compute_rss(assessment, review):
    validate_rss(assessment)
    pathway_count = sum(assessment["pathway_nodes"][name]["value"] for name in PATHWAY_NODES)
    modality_count = sum(assessment["modalities"][name]["value"] for name in MODALITIES)
    band = lambda count, high, medium: 2 if count >= high else (1 if count >= medium else 0)
    # v1 gate2_decision currently awards 2 or 0 for fidelity, never 1.
    # Use the final independent image audit, including the post-repair audit.
    fidelity = 2 if review["faithful"] else 0
    components = {
        "c_pathway": band(pathway_count, 4, 2), "c_modality": band(modality_count, 3, 2),
        "c_temporal": assessment["temporal"]["score"],
        "c_decision_outcome": assessment["decision_outcome"]["score"],
        "c_fidelity": fidelity,
    }
    score = sum(components.values())
    return {
        "rss": score, "rss_components": components, "threshold": RSS_THRESHOLD,
        "rss_pass": score >= RSS_THRESHOLD,
        "qa_eligible": score >= RSS_THRESHOLD and review["decision"] == "accept",
        "pathway_count": pathway_count, "modality_count": modality_count,
        "assessment": assessment,
        "fidelity_basis": {
            "policy": "v3 final image audit: 2 when faithful; otherwise 0.",
            "audit_round": review.get("audit_round", 1),
            "decision": review["decision"],
            "faithful": review["faithful"], "issues": review["issues"], "reason": review["reason"],
            "field_checks": review.get("field_checks", []),
        },
        "extraction_review_decision": review["decision"],
    }


def report_rows(settings, entries, scores):
    """Keep unscored reports visible without assigning fabricated zero scores."""
    admitted = admitted_rows(settings)
    registry = read_json(settings["output_dir"] / "source_registry.json")["reports"]
    by_id = {row["case_id"]: row for row in scores}
    errors_path = settings["output_dir"] / "source_errors.json"
    errors = read_json(errors_path) if errors_path.is_file() else []
    source_errors = {row["case_id"]: row["error"] for row in errors}
    entry_ids = {entry["case_id"] for entry in entries}
    source_digests = {entry["case_id"]: entry["source_digest"] for entry in entries}
    rows = []
    for key, source in admitted.items():
        case_id = registry[key]["case_id"]
        row = {
            "pdf_name": source["pdf_name"], "case_id": case_id,
            "status": "not_scored" if case_id in entry_ids else "source_failed",
            "threshold": RSS_THRESHOLD, "error": source_errors.get(case_id, ""),
        }
        saved = by_id.get(case_id)
        if saved:
            score = saved["score"]
            assessment = score["assessment"]
            row.update(
                status="scored", rss=score["rss"], rss_pass=score["rss_pass"],
                qa_eligible=score["qa_eligible"], **score["rss_components"],
                pathway_count=score["pathway_count"], modality_count=score["modality_count"],
                pathway_nodes=assessment["pathway_nodes"], modalities=assessment["modalities"],
                temporal_basis=assessment["temporal"]["basis"],
                decision_outcome_basis=assessment["decision_outcome"]["basis"],
                fidelity_basis=score["fidelity_basis"], limitations=assessment["limitations"],
                extraction_review_decision=score["extraction_review_decision"],
                assessment_json=assessment,
            )
        elif case_id in entry_ids:
            path = settings["output_dir"] / "cases" / f"{case_id}.json"
            try:
                bundle = read_json(path)
                if (bundle.get("status") == "failed" and bundle.get("page_limit") == MAX_PAGES
                        and bundle.get("source_digest") == source_digests[case_id]):
                    row.update(status="failed_before_final_rss", error=bundle.get("error", ""))
            except (OSError, ValueError, AttributeError):
                pass
        rows.append(row)
    require(len({normalized_name(row["pdf_name"]) for row in rows}) == len(rows),
            "RSS report pdf_name keys must be unique")
    return rows


def statistics(rows):
    scores = [row["rss"] for row in rows if row["status"] == "scored"]
    distribution = Counter(scores)
    return {
        "admitted_reports": len(rows), "scored_reports": len(scores),
        "unscored_reports": len(rows) - len(scores),
        "rss_threshold": RSS_THRESHOLD,
        "rss_at_least_6": sum(score >= RSS_THRESHOLD for score in scores),
        "rss_below_6": sum(score < RSS_THRESHOLD for score in scores),
        "qa_eligible_reports": sum(row.get("qa_eligible") is True for row in rows),
        "rss_mean": round(sum(scores) / len(scores), 3) if scores else None,
        "rss_min": min(scores) if scores else None, "rss_max": max(scores) if scores else None,
        "rss_distribution": {str(score): distribution[score] for score in range(11)},
        "status_distribution": dict(Counter(row["status"] for row in rows)),
        "definition": "v1 RSS components; fidelity from v3 image audit; threshold gate plus existing QC.",
    }


def write_report(directory, rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=RSS_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow({
            key: dump(row[key]) if isinstance(row.get(key), (dict, list))
            else str(row[key]).lower() if isinstance(row.get(key), bool) else row.get(key, "")
            for key in RSS_FIELDS
        })
    atomic_text(directory / "rss_scores.csv", "\ufeff" + buffer.getvalue())
    save_json(directory / "rss_scores.json", rows)
    summary = statistics(rows)
    save_json(directory / "rss_statistics.json", summary)
    return summary
