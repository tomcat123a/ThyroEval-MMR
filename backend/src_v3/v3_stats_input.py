"""Read admission and published final snapshots without model calls or PDF reads."""
from __future__ import annotations

import time
import re
from pathlib import Path

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import admitted_rows, normalized_name
from .v3_runtime import MAX_PAGES, find_root, model_spec, read_json, say


def load_stats_settings(start=None):
    root = find_root(start)
    config_path = Path.cwd() / "config.json"
    if not config_path.is_file():
        config_path = root / "config.json"
    # Follow configuration precedence without requiring any API/model settings.
    config = read_json(config_path) if config_path.is_file() else {}
    raw = config.get("single_case_v3", {})
    specs = raw.get("models")
    slot_path = root / "backend/result_v3/model_slots.json"
    if slot_path.is_file():
        specs = read_json(slot_path)
    return {
        "root": root, "included_csv": root / "included_singlecase_papers.csv",
        "output_dir": root / "backend/result_v3",
        "statistics_dir": root / "backend/result_v3" / "结果汇总统计",
        "config_path": str(config_path),
        "prompt_dir": root / "backend/prompt",
        "sample_seed": int(raw.get("sample_seed", 20261027)),
        "models": [model_spec(item, item.get("slot", f"answer_{i:02d}"), config.get("llm", {}).get("model"))
                   for i, item in enumerate(specs or [], 1)],
    }


def read_optional(path, warnings, case_id):
    if not path.is_file():
        return None
    try:
        value = read_json(path)
        if not isinstance(value, dict):
            raise ValueError("Expected JSON object")
        return value
    except (OSError, ValueError) as exc:
        warnings.append({"case_id": case_id, "path": str(path), "reason": str(exc)})
        return None


def inventory(settings):
    admitted = admitted_rows(settings)
    root = settings["output_dir"]
    registry = read_json(root / "source_registry.json")["reports"]
    rows, warnings = [], []
    manifest = read_optional(root / "source_manifest.json", warnings, "")
    sources = {entry["case_id"]: entry for entry in manifest.get("entries", [])} if manifest else {}
    if manifest is None:
        warnings.append({"case_id": "", "path": "source_manifest.json",
                         "reason": "No source manifest; only snapshot identity can be checked"})
    started = time.monotonic()
    for done, (key, source) in enumerate(admitted.items(), 1):
        identity = registry.get(key, {})
        case_id = identity.get("case_id", "")
        row = {
            "case_id": case_id, "pdf_name": source["pdf_name"],
            "rss": None, "score_status": "not_scored", "record": None,
            "record_status": "not_available", "snapshot_origin": "",
            "extraction_review_decision": "", "faithful": None, "audit_round": None,
            "status": "not_available", "qa_count": 0,
        }
        if not isinstance(case_id, str) or not re.fullmatch(r"case_id_\d+", case_id):
            warnings.append({"case_id": case_id, "path": "source_registry.json",
                             "reason": "Missing or unsafe case ID; report retained as unscored"})
            rows.append(row)
            continue
        rss = read_optional(root / "rss" / f"{case_id}.json", warnings, case_id)
        extraction = read_optional(root / "extraction" / f"{case_id}.json", warnings, case_id)
        bundle = read_optional(root / "cases" / f"{case_id}.json", warnings, case_id)
        if bundle:
            row["status"] = bundle.get("status", "unknown")
        # Final extraction/RSS are published independently of QA success.
        score = rss.get("score") if rss else None
        origin = "rss_and_extraction_snapshots"
        if not isinstance(score, dict) and bundle and isinstance(bundle.get("rss"), dict):
            score = bundle["rss"]
            rss = bundle
            origin = "case_bundle"
        valid_identity = (
            rss and rss.get("case_id") == case_id
            and normalized_name(rss.get("pdf_name", "")) == key
            and rss.get("page_limit") == MAX_PAGES
            and (manifest is None or (
                case_id in sources and sources[case_id].get("source_digest") == rss.get("source_digest")))
        )
        if isinstance(score, dict) and valid_identity and type(score.get("rss")) is int and 0 <= score["rss"] <= 10:
            row.update(rss=score["rss"], score_status="scored",
                       components=score.get("rss_components", {}), snapshot_origin=origin)
            basis = score.get("fidelity_basis", {})
            decision = score.get("extraction_review_decision", basis.get("decision", ""))
            row.update(extraction_review_decision=decision,
                       faithful=basis.get("faithful"), audit_round=basis.get("audit_round", 1))
            record = None
            if origin == "rss_and_extraction_snapshots" and extraction:
                pending = str(extraction.get("audit_status", "")).startswith("awaiting")
                if (not pending and extraction.get("case_id") == case_id
                        and normalized_name(extraction.get("pdf_name", "")) == key
                        and extraction.get("source_digest") == rss.get("source_digest")
                        and extraction.get("audit_status") == decision):
                    record = extraction.get("record")
            elif origin == "case_bundle":
                record = (bundle.get("stages") or {}).get("P2")
            if isinstance(record, dict) and record.get("case_id") == case_id:
                row.update(record=record, record_status="available")
            else:
                row["record_status"] = "pending_or_unmatched_final_record"
                warnings.append({"case_id": case_id, "path": f"extraction/{case_id}.json",
                                 "reason": "Final RSS exists but final extraction is pending/unmatched; "
                                           "included in RSS counts, excluded from clinical denominators"})
            if (bundle and bundle.get("source_digest") == rss.get("source_digest")
                    and bundle.get("rss") == score
                    and (bundle.get("stages") or {}).get("P2") == record):
                items = (bundle.get("qa_final") or {}).get("items", [])
                row["qa_count"] = len(items) if isinstance(items, list) else 0
        elif rss:
            warnings.append({"case_id": case_id, "path": f"rss/{case_id}.json",
                             "reason": "Invalid score, report identity, page limit or current manifest digest; "
                                       "retained as unscored"})
        rows.append(row)
        if done % 25 == 0 or done == len(admitted):
            elapsed = time.monotonic() - started
            say(f"[STAT inventory] {done}/{len(admitted)} ({done / len(admitted):.1%}) "
                f"scored={sum(r['rss'] is not None for r in rows)} "
                f"elapsed={elapsed:.0f}s ETA={elapsed / done * (len(admitted) - done):.0f}s")
    return rows, warnings
