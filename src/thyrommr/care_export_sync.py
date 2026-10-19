"""Incremental export mirror and startup repair, without model requests."""
import threading
import queue
import traceback

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

from .care_exports import GROUPS, artifact, copy_artifact, export_case, export_metadata
from .care_runtime import atomic_text, digest, read_json, save_json, say
from .care_quality import CATEGORIES, masked_record

EXPORT_LOCK = threading.Lock()


def mirror_settings(settings):
    return {**settings, "output_dir": settings["export_dir"]}


def sync_case(settings, bundle):
    """Keep nonempty existing case files; fill each missing artifact independently."""
    if bundle.get("status") != "complete":
        return
    target = mirror_settings(settings)
    case_id = bundle["case_id"]
    source = settings["output_dir"] / "stages" / case_id
    results = dict(bundle.get("stages", {}))
    results.update(Gate2_decision=bundle.get("gate2", {}),
                   QA_final=bundle.get("qa_final", {"items": [], "rejected": []}))
    results["P5_masked_records"] = {
        p: masked_record(bundle["stages"]["P2"], p) for p in CATEGORIES}
    for probe in bundle["stages"]["P5"]["probes"]:
        results[f"P5_{probe['decision_point']}"] = probe
    for stage in ("P7", "P10"):
        for row in bundle["stages"][stage]["results"]:
            results[f"{stage}_{row['qa_id']}_{row['reviewer_slot']}"] = row["result"]
    if source.is_dir():
        for path in source.glob("*.json"):
            if path.stem not in results:
                results[path.stem] = read_json(path)
    for name, result in results.items():
        for destination in (settings, target):
            directory = destination["output_dir"] / "stages" / case_id
            paths = [directory / f"{name}.{ext}" for ext in ("json", "xlsx")]
            if any(not p.is_file() or p.stat().st_size == 0 for p in paths):
                artifact(destination, case_id, name, result, preserve_existing=True)
    # The canonical case exports also need repair if an earlier export was interrupted.
    export_case(settings, bundle, preserve_existing=True)
    required = [settings["export_dir"] / group / f"{case_id}.{ext}"
                for group in GROUPS for ext in ("json", "xlsx")]
    required.extend([settings["export_dir"] / "cases" / f"{case_id}.json",
                     settings["export_dir"] / "xlsx" / f"{case_id}_three_gate_results.xlsx"])
    if any(not p.is_file() or p.stat().st_size == 0 for p in required):
        export_case(target, bundle, preserve_existing=True)


def sync_metadata(settings, entries):
    sources = []
    for entry in entries:
        path = settings["output_dir"] / "cases" / f"{entry['case_id']}.json"
        stat = path.stat() if path.is_file() else None
        sources.append((entry, stat.st_mtime_ns if stat else None, stat.st_size if stat else None))
    statuses = []
    for entry in entries:
        path = settings["output_dir"] / "export_status" / f"{entry['case_id']}.json"
        stat = path.stat() if path.is_file() else None
        statuses.append((entry["case_id"], stat.st_mtime_ns if stat else None, stat.st_size if stat else None))
    fingerprint = digest({"sources": sources, "exports": statuses, "format": "metadata-copy-v2"})
    marker = settings["output_dir"] / "metadata_sync.json"
    relative = ["metadata.xlsx", "xlsx/pipeline_summary.xlsx"]
    relative.extend(f"{group}/metadata.xlsx" for group in GROUPS)
    paths = [root / name for root in (settings["output_dir"], settings["export_dir"])
             for name in relative]
    try:
        if (marker.is_file() and read_json(marker).get("fingerprint") == fingerprint
                and all(p.is_file() and p.stat().st_size > 0 for p in paths)):
            return
    except (OSError, ValueError):
        pass
    export_metadata(settings, entries)
    for name in relative:
        copy_artifact(settings["output_dir"] / name, settings["export_dir"] / name)
    save_json(marker, {"fingerprint": fingerprint})


class ExportService:
    """A single export worker merges queued metadata refreshes without blocking LLM workers."""

    def __init__(self, settings, entries):
        self.settings, self.entries = settings, entries
        self.jobs = queue.Queue()
        self.errors = {}
        self.metadata_error = ""
        self.thread = threading.Thread(target=self._run, name="care-export")
        self.thread.start()

    def submit(self, bundle, fresh=False):
        self.jobs.put((bundle, fresh))

    def refresh(self):
        self.jobs.put({})

    def close(self):
        self.jobs.put(None)
        self.thread.join()
        if self.errors or self.metadata_error:
            say(f"Export incomplete: case errors={len(self.errors)}; "
                f"metadata error={bool(self.metadata_error)}. Rerun repairs exports without LLM.")
            return False
        return True

    def _case(self, bundle, fresh):
        case_id = bundle["case_id"]
        path = self.settings["output_dir"] / "export_status" / f"{case_id}.json"
        try:
            if fresh:
                # A resumed failed case can have stale partial canonical case workbooks.
                export_case(self.settings, bundle)
            if bundle["status"] == "complete":
                sync_case(self.settings, bundle)
            elif not fresh:
                export_case(self.settings, bundle)
            status = {"case_id": case_id, "status": "complete" if bundle["status"] == "complete"
                      else "partial", "error": ""}
            if not path.is_file() or read_json(path) != status:
                save_json(path, status)
            self.errors.pop(case_id, None)
            say(f"[{case_id}] Export checked/complete"
                if bundle["status"] == "complete" else f"[{case_id}] Partial outputs exported")
        except Exception as exc:
            self.errors[case_id] = str(exc)
            say(f"[{case_id}] EXPORT FAILED: {exc}")
            try:
                save_json(path, {"case_id": case_id, "status": "failed", "error": str(exc)})
                atomic_text(self.settings["log_dir"] / "care_export" / case_id / "export_error.txt",
                            traceback.format_exc())
            except Exception as log_exc:
                say(f"[{case_id}] Export error logging failed: {log_exc}")

    def _run(self):
        stopping = False
        while not stopping:
            job = self.jobs.get()
            batch = []
            if job is None:
                stopping = True
            elif job:
                batch.append(job)
            # Coalesce only jobs already waiting: no artificial delay or model-worker waits.
            while not stopping:
                try:
                    job = self.jobs.get_nowait()
                except queue.Empty:
                    break
                if job is None:
                    stopping = True
                elif job:
                    batch.append(job)
            with EXPORT_LOCK:
                for bundle, fresh in batch:
                    self._case(bundle, fresh)
                try:
                    sync_metadata(self.settings, self.entries)
                    self.metadata_error = ""
                except Exception as exc:
                    self.metadata_error = str(exc)
                    say(f"METADATA EXPORT FAILED: {exc}")
                    try:
                        atomic_text(self.settings["log_dir"] / "care_export" / "metadata_error.txt",
                                    traceback.format_exc())
                    except Exception as log_exc:
                        say(f"Metadata error logging failed: {log_exc}")
