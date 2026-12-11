"""Shared executable/read-only extraction chain, including one scoped repair."""
from __future__ import annotations

if not __package__:
    import inspect
    import sys
    from v3_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(inspect.getsourcefile(get_script_dir)).parent))
    __package__ = "src_v3"

from .v3_data import validate_extraction, validate_extraction_review
from .v3_repair import (
    apply_patches, current_review, repair_scope, repair_values, should_repair, tokens, validate_recheck,
)
from .v3_rss import compute_rss, validate_rss
from .v3_runtime import MAX_PAGES, dump, save_json, say


class IncompleteChain(Exception):
    pass


def initial_values(entry):
    return {
        "case_id": entry["case_id"], "pdf_name": entry["pdf_name"],
        "page_context": dump({
            "pages_supplied": [page["number"] for page in entry["pages"]],
            "max_pdf_page": MAX_PAGES, "total_pages_in_pdf": entry["total_pages_in_pdf"],
            "later_pages": "not supplied",
        }),
    }


def final_structural_issues(issues, scope):
    targets = [tokens(row["path"]) for row in scope]
    result = []
    for row in issues:
        try:
            path = tokens(row["path"])
        except ValueError:
            result.append(row)
            continue
        if not any(path[:len(target)] == target for target in targets):
            result.append(row)
    return result


def extraction_state(client, entry, execute=False):
    """No requests in read-only mode; incomplete required repair means no final state."""
    settings, case_id = client.settings, entry["case_id"]
    values = initial_values(entry)
    refs, issues = [], []

    def get(kind, inputs, validator, spec, images=None):
        relative = f"cache/{case_id}/{kind}.json"
        pages = entry["pages"] if images is None else images
        fingerprint = client.fingerprint(relative, kind, inputs, pages)
        saved = (client.run(relative, kind, inputs, spec, validator, pages) if execute
                 else client.completed(relative, fingerprint, validator))
        if saved is None:
            raise IncompleteChain(kind)
        refs.append({"relative": relative, "kind": kind, "fingerprint": saved["fingerprint"],
                     "result_digest": saved["result_digest"]})
        issues.extend(saved.get("normalization_issues", []))
        return saved["result"]

    def publish_record(record, status):
        if execute:
            save_json(settings["output_dir"] / "extraction" / f"{case_id}.json", {
                "case_id": case_id, "pdf_name": entry["pdf_name"], "record": record,
                "source_digest": entry["source_digest"], "page_count_used": entry["page_count_used"],
                "structural_issues": issues, "audit_status": status,
            })

    try:
        record = get("extraction", values, lambda raw: validate_extraction(raw, case_id),
                     settings["generation_model"])
        publish_record(record, "awaiting_review")
        record_values = {**values, "record": dump(record)}
        review = get("extraction_review", record_values, validate_extraction_review,
                     settings["review_model"])
        assessment = get("rss", record_values, validate_rss, settings["review_model"], images=())
        score = compute_rss(assessment, review)
        repair = {"status": "not_triggered", "rounds": 0}
        if should_repair(score, review):
            try:
                scope = repair_scope(record, review)
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                scope = []
                repair = {"status": "unrepairable_paths", "rounds": 0, "reason": str(exc)}
                if execute:
                    say(f"[REPAIR SKIPPED] {case_id}: {exc}; no out-of-scope changes")
            if scope:
                if execute:
                    say(f"[REPAIR] {case_id}: initial_RSS={score['rss']} "
                        f"targets={len(scope)} round=1")
                original = record
                patch = get("extraction_repair", repair_values(values, original, review, scope),
                            lambda raw: apply_patches(raw, original, scope), settings["repair_model"])
                record = apply_patches(patch, original, scope)
                issues[:] = final_structural_issues(issues, scope)
                publish_record(record, "awaiting_post_repair_review")
                record_values = {**values, "record": dump(record)}
                review = get(
                    "extraction_recheck",
                    {**record_values, "check_paths": dump([row["path"] for row in scope])},
                    lambda raw: validate_recheck(raw, record, scope), settings["review_model"],
                )
                review = current_review(review, record)
                assessment = get("rss_after_repair", record_values, validate_rss,
                                 settings["review_model"], images=())
                score = compute_rss(assessment, review)
                repair = {"status": "applied", "rounds": 1}
                if execute:
                    say(f"[RECHECK] {case_id}: decision={review['decision']} "
                        f"faithful={review['faithful']} RSS={score['rss']} "
                        f"qa_eligible={score['qa_eligible']}")
        state = {
            "record": record, "review": review, "assessment": assessment, "score": score,
            "task_refs": refs, "structural_issues": issues, "repair": repair,
        }
        publish_record(record, review["decision"])
        if execute:
            save_json(settings["output_dir"] / "rss" / f"{case_id}.json", {
                "case_id": case_id, "pdf_name": entry["pdf_name"],
                "source_digest": entry["source_digest"], "page_limit": MAX_PAGES, "score": score,
            })
        return state
    except IncompleteChain:
        return None
