"""Inventory current structural warnings without making model requests."""
from __future__ import annotations

import csv
import io
import time

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_runtime import atomic_text, dump, save_json, say
from .v3_tolerance import POLICY_VERSION

FIELDS = (
    "case_id", "pdf_name", "stage", "path", "qa_id", "action", "reason",
    "original_value", "replacement",
)


def write_records(directory, records):
    save_json(directory / "manual_review.json", records)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=FIELDS)
    writer.writeheader()
    for record in records:
        writer.writerow({
            key: dump(record[key]) if isinstance(record.get(key), (dict, list))
            else record.get(key, "") for key in FIELDS
        })
    atomic_text(directory / "manual_review.csv", "\ufeff" + buffer.getvalue())


def inventory(settings, client, entries):
    from .v3_data import validate_qa
    from .v3_extraction_flow import extraction_state, initial_values

    records, cases = [], []
    started = time.monotonic()
    for done, entry in enumerate(entries, 1):
        state = extraction_state(client, entry)
        issues = state["structural_issues"][:] if state else []
        raw_results = {"extraction": state["record"]} if state else {}
        if state:
            values = {**initial_values(entry), "record": dump(state["record"])}
            kind = "qa"
            relative = f"cache/{entry['case_id']}/{kind}.json"
            fingerprint = client.fingerprint(relative, kind, values, entry["pages"])
            saved = client.completed(relative, fingerprint, lambda raw: validate_qa(raw, entry["case_id"]))
            if saved:
                issues.extend(saved.get("normalization_issues", []))
                raw_results[kind] = saved.get("raw_result", saved["result"])
        case = {
            "case_id": entry["case_id"], "pdf_name": entry["pdf_name"],
            "policy": POLICY_VERSION, "issues": issues,
            "raw_results": raw_results if issues else {},
        }
        save_json(settings["output_dir"] / "manual_review" / f"{entry['case_id']}.json", case)
        if issues:
            cases.append(case)
        records.extend({"case_id": entry["case_id"], "pdf_name": entry["pdf_name"], **row}
                       for row in issues)
        if done % 25 == 0 or done == len(entries):
            elapsed = time.monotonic() - started
            say(f"[MANUAL inventory] {done}/{len(entries)} ({done / len(entries):.1%}) "
                f"issues={len(records)} ETA={elapsed / done * (len(entries) - done):.0f}s")
    write_records(settings["output_dir"], records)
    return records, cases
