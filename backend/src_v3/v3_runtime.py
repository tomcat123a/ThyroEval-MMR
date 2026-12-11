"""Independent v3 settings, atomic files and non-streaming task cache."""
from __future__ import annotations

import base64
import hashlib
import inspect
import json
import mimetypes
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path

PRINT_LOCK = threading.Lock()
MAX_PAGES = 40
RSS_THRESHOLD = 6
REPAIR_CACHE_PROMPT = "v3_extraction_repair_cache_baseline.txt"
REPAIR_CACHE_SHA256 = "1ba470821df251d999122438a702f6729a7cff6fbe87688703c4e5f1668246a8"
PROMPTS = {
    "extraction": "v3_extraction_prompt.txt",
    "extraction_review": "v3_extraction_review_prompt.txt",
    "extraction_repair": "v3_extraction_repair_prompt.txt",
    "extraction_recheck": "v3_extraction_recheck_prompt.txt",
    "rss": "v3_rss_prompt.txt",
    "rss_after_repair": "v3_rss_prompt.txt",
    "qa": "v3_qa_prompt.txt",
    "qa_review": "v3_qa_review_prompt.txt",
    "answer": "v3_answer_prompt.txt",
    "evaluation": "v3_evaluation_prompt.txt",
}


def get_script_dir(file=None):
    return Path(file).resolve().parent if file else Path(os.getcwd()).resolve()


def find_root(start=None):
    script_start = start or get_script_dir(inspect.getsourcefile(find_root))
    for base in (Path(script_start).resolve(), Path.cwd().resolve()):
        for candidate in (base, *base.parents):
            if (candidate / "backend/src_v3/v3_runtime.py").is_file() and (
                candidate / "config.example.json"
            ).is_file():
                return candidate
    raise FileNotFoundError("Cannot locate the repository root")


def shared_module(name):
    import sys
    from importlib import import_module
    folder = str(find_root() / "data_curation" / "src")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return import_module(name)


def request_limiter():
    return shared_module("dz_limiter").DEFAULT_LIMITER


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def digest(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


def file_digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def cache_prompt_path(settings, kind):
    """Use the immutable pre-schema repair template only for cache identity."""
    if kind != "extraction_repair":
        return settings["prompt_dir"] / PROMPTS[kind]
    path = settings["prompt_dir"] / REPAIR_CACHE_PROMPT
    if file_digest(path) != REPAIR_CACHE_SHA256:
        raise ValueError("Repair cache baseline changed; restore it before resuming existing results")
    return path


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save_json(path, value):
    atomic_text(path, dump(value))


def say(text):
    with PRINT_LOCK:
        print(text, flush=True)


def safe_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError(f"Unsafe artifact identifier: {value!r}")
    return value


def model_spec(raw, slot=None, default_model=None):
    actual = raw.get("actual_model") or raw.get("model") or default_model
    if not isinstance(actual, str) or not actual.strip() or any(c.isspace() for c in actual):
        raise ValueError("Set llm.model or the model ID for this role")
    local_slot = safe_name(slot or raw.get("slot"))
    label = raw.get("model") or actual
    result = {"model": label if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", label) else local_slot,
              "slot": local_slot, "actual_model": actual}
    for key in ("model_reasoning_effort", "reasoning_effort", "web_search"):
        if raw.get(key) is not None:
            result[key] = raw[key]
    return result


def load_settings(start=None):
    root = find_root(start)
    path = Path.cwd() / "config.json"
    if not path.is_file():
        path = root / "config.json"
    config = read_json(path) if path.is_file() else {}
    raw = config.get("single_case_v3", {})
    llm = config.get("llm", {})
    options = {
        "root": root, "config_path": path, "workers": request_limiter().ceiling, "sample_size": 40,
        "output_dir": root / "backend/result_v3",
        "source_dir": root / "backend/src_v3",
        "prompt_dir": root / "backend/prompt",
        "pages_dir": root / "backend/result/pdf_pages",
        "included_csv": root / "included_singlecase_papers.csv",
        "timeout": float(raw.get("timeout", 720)),
        "retries": min(request_limiter().max_attempts, int(raw.get("retries", 4))),
        "sample_seed": int(raw.get("sample_seed", 20261027)),
        "qa_review_enabled": raw.get("qa_review_enabled", False),
        **shared_module("llm_connection").connection(root, llm),
    }
    if options["timeout"] <= 0 or options["retries"] < 1:
        raise ValueError("Positive timeout and retry count required")
    if type(options["qa_review_enabled"]) is not bool:
        raise ValueError("single_case_v3.qa_review_enabled must be a JSON boolean")
    for role in ("generation_model", "repair_model", "review_model", "evaluation_model"):
        options[role] = model_spec(raw.get(role, {}), role, llm.get("model"))
    specs = raw.get("models", [{}])
    if not specs:
        raise ValueError("Configure at least one answering slot in single_case_v3.models")
    options["models"] = [model_spec(item, item.get("slot", f"answer_{i:02d}"), llm.get("model"))
                         for i, item in enumerate(specs, 1)]
    slots = [item["slot"] for item in options["models"]]
    if len(set(slots)) != len(slots):
        raise ValueError("Duplicate model slots")
    return options


@contextmanager
def pipeline_lock(output):
    """Use native process locks on Windows and Linux; release on process exit."""
    import errno

    output.mkdir(parents=True, exist_ok=True)
    with (output / ".pipeline.lock").open("a+b", buffering=0) as handle:
        if os.name == "nt":
            import msvcrt

            def acquire():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

            def release():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release():
                fcntl.flock(handle, fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as exc:
            if exc.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise RuntimeError("Another v3 pipeline is running") from exc
            raise
        try:
            yield
        finally:
            release()


def render(template, values):
    if "\nUSER\n" not in template:
        raise ValueError("Prompt must have SYSTEM and USER sections")
    system, user = template.split("\nUSER\n", 1)
    system = system.removeprefix("SYSTEM").strip()
    # Replace only template placeholders, never placeholders inside inserted JSON.
    pattern = re.compile(r"\{(" + "|".join(map(re.escape, values)) + r")\}")
    return system, pattern.sub(lambda match: str(values[match.group(1)]), user).strip()


def parse_json(text):
    if isinstance(text, list):
        text = "\n".join(item.get("text", "") for item in text if isinstance(item, dict))
    if not isinstance(text, str):
        raise ValueError("Model content must be text")
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)[:-3].strip()
    result = json.loads(text)
    if not isinstance(result, dict):
        raise ValueError("Expected one JSON object")
    return result


class Client:
    def __init__(self, settings):
        self.settings = settings
        self.log_root = settings["output_dir"] / "agent_data" / uuid.uuid4().hex
        self.limit = request_limiter()
        self.tokens = 0
        self.token_lock = threading.Lock()

    def prompt(self, kind, values):
        template = (self.settings["prompt_dir"] / PROMPTS[kind]).read_text(encoding="utf-8-sig")
        return render(template, values)

    def fingerprint(self, relative, kind, values, pages=()):
        template = cache_prompt_path(self.settings, kind).read_text(encoding="utf-8-sig")
        system, user = render(template, values)
        return digest({"schema": 3, "task": relative, "system": system, "user": user,
                       "images": [(p["number"], p["sha256"]) for p in pages]})

    def completed(self, relative, fingerprint, validator):
        try:
            saved = read_json(self.settings["output_dir"] / relative)
            if (saved.get("complete") is True and saved.get("fingerprint") == fingerprint
                    and saved.get("result_digest") == digest(saved["result"])):
                kind = Path(relative).stem
                if kind in {"extraction", "qa"}:
                    from .v3_tolerance import POLICY_VERSION, normalize_result
                    raw = saved.get("raw_result", saved["result"])
                    if "raw_result" in saved and saved.get("raw_result_digest") != digest(raw):
                        return None
                    result, issues = normalize_result(kind, raw)
                    saved = {**saved, "raw_result": raw, "raw_result_digest": digest(raw),
                             "result": result, "result_digest": digest(result),
                             "normalization_issues": issues, "normalization_version": POLICY_VERSION}
                validator(saved["result"])
                return saved
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return None

    def run(self, relative, kind, values, spec, validator, pages=()):
        system, user = self.prompt(kind, values)
        fingerprint = self.fingerprint(relative, kind, values, pages)
        cached = self.completed(relative, fingerprint, validator)
        if cached:
            say(f"[CACHE] {relative}")
            return cached
        content = [{"type": "text", "text": user}]
        for page in pages:
            path = Path(page["path"])
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != page["sha256"]:
                raise ValueError(f"Page image changed during run: {path}")
            mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
            content.extend([
                {"type": "text", "text": f"PDF page {page['number']}"},
                {"type": "image_url", "image_url": {
                    "url": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}",
                    "detail": "high",
                }},
            ])
        payload = {
            "model": spec["actual_model"], "stream": False,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": content if pages else user}],
        }
        effort = spec.get("model_reasoning_effort", spec.get("reasoning_effort"))
        if effort is not None:
            payload["model_reasoning_effort"] = effort
        if spec.get("web_search") is not None:
            payload["web_search"] = spec["web_search"]
        log = self.log_root / uuid.uuid5(uuid.NAMESPACE_URL, relative).hex
        atomic_text(log / "prompt.txt", system + "\n\n" + user)
        atomic_text(log / "request.txt", dump({
            "task": relative, "fingerprint": fingerprint, "spec": spec,
            "pages": list(pages), "stream": False, "output_token_cap": "omitted",
        }))
        import requests

        key = shared_module("llm_connection").read_key(self.settings)
        last = None
        with requests.Session() as session:
            session.trust_env = False
            for scheme in ("http://", "https://"):
                session.mount(scheme, requests.adapters.HTTPAdapter(max_retries=0))
            for attempt in range(1, self.settings["retries"] + 1):
                try:
                    say(f"[CALL] {relative} model={spec['actual_model']} attempt={attempt}")
                    with self.limit.slot():
                        response = session.post(
                            self.settings["api_url"], json=payload,
                            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                            proxies=({k: self.settings["proxy_url"] for k in ("http", "https")}
                                     if self.settings["proxy_url"] else {}),
                            timeout=self.settings["timeout"],
                        )
                        if response.status_code == 429:
                            try:
                                delay = float(response.headers["Retry-After"])
                            except (KeyError, ValueError):
                                delay = None
                            wait = self.limit.cooldown(attempt, delay)
                            say(f"[429] {relative} attempt={attempt} cooldown={wait:.1f}s")
                        elif response.ok:
                            self.limit.succeed()
                    atomic_text(log / f"response_{attempt}.txt", response.text)
                    response.raise_for_status()
                    body = response.json()
                    usage = body.get("usage") or {}
                    with self.token_lock:
                        self.tokens += int(usage.get("total_tokens") or 0)
                    choice = body["choices"][0]
                    if choice.get("finish_reason") not in (None, "stop"):
                        raise ValueError(f"Incomplete response: {choice.get('finish_reason')}")
                    raw_result = parse_json(choice["message"]["content"])
                    from .v3_tolerance import POLICY_VERSION, normalize_result
                    result, issues = normalize_result(kind, raw_result)
                    validator(result)
                    saved = {
                        "schema_version": 3, "complete": True, "fingerprint": fingerprint,
                        "result_digest": digest(result), "result": result, "model_spec": spec,
                        "usage": usage, "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    }
                    if kind in {"extraction", "qa"}:
                        saved.update(raw_result=raw_result, raw_result_digest=digest(raw_result),
                                     normalization_issues=issues, normalization_version=POLICY_VERSION)
                        if issues:
                            atomic_text(log / "structural_issues.txt", dump(issues))
                            say(f"[STRUCTURE WARNING] {relative}: issues={len(issues)}; "
                                "usable content retained; manual review required")
                    path = self.settings["output_dir"] / relative
                    if path.is_file():
                        atomic_text(log / "previous_output.txt", path.read_text(encoding="utf-8-sig"))
                    save_json(path, saved)
                    return saved
                except Exception as exc:
                    last = exc
                    atomic_text(log / f"error_{attempt}.txt", dump({
                        "stage": kind, "model": spec["actual_model"], "error": str(exc),
                        "response_path": str(log / f"response_{attempt}.txt"),
                    }))
                    if attempt < self.settings["retries"]:
                        time.sleep(min(2 ** attempt, 8))
        raise RuntimeError(f"{relative}: {last}") from last


def parallel(client, tasks, function, label):
    results, failures = [], []
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=client.limit.ceiling) as pool:
        futures = {pool.submit(function, task): task for task in tasks}
        try:
            for done, future in enumerate(as_completed(futures), 1):
                try:
                    results.append(future.result())
                except Exception as exc:
                    task = futures[future]
                    identity = (task["case_id"] if isinstance(task, dict)
                                else f"{task[0]['case_id']}/{task[1]['qa_id']}/{task[2]['slot']}")
                    failures.append({"task": identity, "error": str(exc)})
                    say(f"[FAILED] {label} {identity}: {exc}")
                elapsed = time.monotonic() - started
                say(f"[{label}] {done}/{len(tasks)} ({done / len(tasks):.1%}) "
                    f"failures={len(failures)} tokens={client.tokens} elapsed={elapsed:.0f}s "
                    f"ETA={elapsed / done * (len(tasks) - done):.0f}s")
        except KeyboardInterrupt:
            for future in futures:
                future.cancel()
            say("Interrupted; running requests save results, queued tasks cancelled.")
            raise
    atomic_text(client.log_root / f"{label}_summary.txt", dump({
        "total": len(tasks), "completed": len(results), "failures": failures,
    }))
    return results, failures
