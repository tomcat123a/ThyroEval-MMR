"""Configuration, atomic artifacts, stable case identifiers and task caching."""
import hashlib
import json
import math
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROMPTS = {
    "P2": "P2_CARE_extraction.txt", "P3": "P3_gate2_fidelity.txt",
    "P4": "P4_gate2_sufficiency.txt", "P5": "P5_gate2_probe.txt",
    "P6": "P6_QA_generation.txt", "P7": "P7_gate3_leakage.txt",
    "P10": "P10_gate3_entailment.txt",
}
MODELS = {"generator": "gpt-5.5", "assessor": "gemini-3.1-pro"}
PRINT_LOCK = threading.Lock()


def get_script_dir(namespace=None):
    file_path = (namespace or globals()).get("__file__")
    return Path(file_path).resolve().parent if file_path else Path.cwd().resolve()


def find_root(start=None):
    for base in (Path.cwd().resolve(), Path(start or get_script_dir()).resolve()):
        for candidate in (base, *base.parents):
            if ((candidate / "src" / "thyrommr").is_dir()
                    and (candidate / "prompts" / PROMPTS["P2"]).is_file()):
                return candidate
    raise FileNotFoundError("Cannot locate Thyro-MMR repository root")


def load_settings(start=None):
    root = find_root(start)
    config_path = Path.cwd() / "config.json"
    if not config_path.is_file():
        config_path = root / "config.json"
    config = read_json(config_path) if config_path.is_file() else {}
    if not isinstance(config, dict):
        raise ValueError("config.json must contain a JSON object")
    llm = config.get("llm", {})
    pipeline = config.get("pipeline", {})
    if not isinstance(llm, dict) or not isinstance(pipeline, dict):
        raise ValueError("config.json sections llm and pipeline must be JSON objects")
    options = {
        "workers": 10, "timeout": 360, "retries": 3, "window_size": 10,
        "window_overlap": 0, "rss_threshold": 6,
        "output_dir": "results/care_pipeline",
        "export_dir": "results/exported",
        "stats_dir": "results/exported_stat",
        "rerun_completed": False,
        "included_csv": "data/included_papers.csv",
        "pages_dir": "data/pdf_pages", "pdf_dir": "data/pdfs",
        "prompt_dir": "prompts", "log_dir": "logs/agent_data",
        "base_url": llm.get("base_url", ""),
        "api_key": llm.get("api_key", ""),
        "http_proxy": llm.get("http_proxy", ""),
        "https_proxy": llm.get("https_proxy", ""),
        "request_options": llm.get("request_options", {}),
        "models": llm.get("models", MODELS),
    }
    options.update(pipeline)
    options["workers"] = int(options["workers"])
    if not 1 <= options["workers"] <= 20:
        raise ValueError("workers must be between 1 and 20")
    options["timeout"] = float(options["timeout"])
    options["retries"] = int(options["retries"])
    options["rss_threshold"] = int(options["rss_threshold"])
    if not math.isfinite(options["timeout"]) or options["timeout"] <= 0:
        raise ValueError("timeout must be a finite number greater than zero")
    if options["retries"] < 1:
        raise ValueError("retries must be at least 1")
    if options["rss_threshold"] < 0:
        raise ValueError("rss_threshold must not be negative")
    if not isinstance(options["models"], dict) or not all(
            isinstance(options["models"].get(role), str)
            and bool(options["models"][role].strip())
            for role in ("generator", "assessor")):
        raise ValueError("llm.models must define nonempty generator and assessor strings")
    if not isinstance(options["request_options"], dict):
        raise ValueError("llm.request_options must be a JSON object")
    reserved_options = {"model", "messages"} & options["request_options"].keys()
    if reserved_options:
        raise ValueError(f"llm.request_options cannot override {sorted(reserved_options)}")
    width, overlap = int(options["window_size"]), int(options["window_overlap"])
    if not 1 <= width <= 20 or not 0 <= overlap < width:
        raise ValueError("Require 1 <= window_size <= 20 and 0 <= overlap < window_size")
    options.update(root=root, config_path=config_path)
    for key in ("output_dir", "export_dir", "stats_dir", "included_csv", "pages_dir", "pdf_dir",
                "prompt_dir", "log_dir"):
        value = Path(str(options[key]).replace("\\", "/"))
        options[key] = value if value.is_absolute() else root / value
    return options


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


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
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def say(text):
    with PRINT_LOCK:
        print(text, flush=True)


def parse_json(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start < 0:
            raise
        result, tail = json.JSONDecoder().raw_decode(text[start:])
        if tail < 1:
            raise ValueError("Empty JSON response")
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    return result


def render_prompt(template, values, suffix=""):
    """Keep invariant instructions before any case-specific placeholder."""
    system_marker = re.search(r"(?m)^SYSTEM[ \t]*$", template)
    if system_marker is None:
        raise ValueError("Prompt is missing SYSTEM section")
    body = template[system_marker.end():].lstrip("\r\n")
    user_marker = re.search(r"(?m)^USER[ \t]*$", body)
    if user_marker is None:
        # Legacy P2: its first paragraph is the system role, the rest is user content.
        sections = re.split(r"\r?\n[ \t]*\r?\n", body, maxsplit=1)
        if len(sections) != 2:
            raise ValueError("Prompt has no USER section or legacy paragraph boundary")
        system, user = sections
    else:
        system, user = body[:user_marker.start()], body[user_marker.end():].lstrip("\r\n")
    placeholders = re.compile(r"\{(" + "|".join(map(re.escape, values)) + r")\}")
    if suffix:
        main_dynamic = placeholders.search(user)
        suffix_dynamic = placeholders.search(suffix)
        suffix_boundary = suffix.rfind("\n\n", 0, suffix_dynamic.start()) + 2 if suffix_dynamic else len(suffix)
        fixed_suffix, tail_suffix = suffix[:suffix_boundary], suffix[suffix_boundary:]
        boundary = user.rfind("\n\n", 0, main_dynamic.start()) + 2 if main_dynamic else len(user)
        user = user[:boundary] + "\n" + fixed_suffix + "\n" + user[boundary:] + "\n" + tail_suffix
    replace = lambda text: placeholders.sub(lambda m: str(values[m.group(1)]), text)
    return replace(system).strip(), replace(user)


class TaskClient:
    def __init__(self, settings):
        self.settings = settings
        self.output = settings["output_dir"]
        self.log_root = settings["log_dir"] / ("care_v1_" + uuid.uuid4().hex)
        self._client = None
        self._key_lock = threading.Lock()

    def client(self):
        with self._key_lock:
            if self._client is None:
                from .llm_client import OpenAICompatibleClient
                key = os.environ.get("OPENAI_API_KEY") or self.settings["api_key"]
                proxies = {key: value for key, value in (
                    ("http", self.settings["http_proxy"]),
                    ("https", self.settings["https_proxy"])) if value}
                self._client = OpenAICompatibleClient(
                    self.settings["base_url"], key, self.settings["timeout"], proxies)
            return self._client

    def record_warnings(self, case_id, task, result):
        warnings = result.get("validation_warnings", [])
        if warnings:
            atomic_text(self.log_root / case_id / task / "validation_warnings.txt",
                        json.dumps(warnings, ensure_ascii=False, indent=2))
            for warning in warnings:
                say(f"[{case_id}] {task}: WARNING {warning.get('code', '')}: "
                    f"{warning.get('message', '')}")

    def run(self, case_id, task, role, values, validator, images=None, suffix=""):
        stage = task.split("_")[0]
        template = (self.settings["prompt_dir"] / PROMPTS[stage]).read_text(encoding="utf-8")
        system, user = render_prompt(template, values, suffix)
        image_info = [(number, file_digest(path)) for number, path in (images or [])]
        fingerprint = digest({"version": 1, "task": task, "system": system,
                              "user": user, "images": image_info})
        cache = self.output / "cache" / case_id / f"{task}.json"
        if cache.is_file():
            try:
                saved = read_json(cache)
                if saved.get("fingerprint") == fingerprint and saved.get("complete") is True:
                    previous_result = digest(saved["result"])
                    validator(saved["result"])
                    if digest(saved["result"]) != previous_result:
                        save_json(cache, saved)
                    self.record_warnings(case_id, task, saved["result"])
                    say(f"[{case_id}] {task}: cache reused")
                    return saved["result"]
            except (ValueError, KeyError, TypeError):
                pass
        model = self.settings["models"][role]
        from .care_source import image_content
        content = [{"type": "text", "text": user}] + image_content(images or [])
        messages = [{"role": "system", "content": system.strip()},
                    {"role": "user", "content": content if images else user}]
        log_dir = self.log_root / case_id / task
        log_dir.mkdir(parents=True, exist_ok=True)
        atomic_text(log_dir / "prompt.txt", system + "\n\n" + user)
        atomic_text(log_dir / "request_metadata.txt", json.dumps(
            {"protocol": "openai_chat_completions", "model": model, "fingerprint": fingerprint,
             "images": image_info}, ensure_ascii=False, indent=2))
        last = None
        for attempt in range(1, int(self.settings["retries"]) + 1):
            say(f"[{case_id}] {task}: {model}, attempt {attempt}")
            try:
                response = self.client().complete(
                    model, messages, **self.settings["request_options"])
                raw = response["content"]
                atomic_text(log_dir / f"response_{attempt}.txt", raw)
                result = parse_json(raw)
                validator(result)
                self.record_warnings(case_id, task, result)
                save_json(cache, {"complete": True, "fingerprint": fingerprint,
                                  "protocol": "openai_chat_completions", "model": model,
                                  "completed_at": datetime.now(timezone.utc).isoformat(),
                                  "result": result})
                return result
            except Exception as exc:
                last = exc
                atomic_text(log_dir / f"error_{attempt}.txt", str(exc))
        raise RuntimeError(f"{case_id}/{task} failed: {last}") from last
