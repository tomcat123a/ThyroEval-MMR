"""文献元数据(title/journal/year/doi)提取模块。

对缺失 title/journal/year/doi 的 PDF，用配置的多模态模型读首页图片提取。
与 dz_llm_licence 同款机制：同一套限流器、缓存、断点续跑、并发与 ETA 打印。

要点：
- 图片来源：backend/result/pdf_pages/<pdf_stem>/page_001.jpg（复用 dz_common.first_page_image）。
- 目标：仅处理元数据(v1/v3)里 title/journal/year/doi 有缺失的 pdf_name。
- 缓存/断点续跑：cache/article/tasks/<任务指纹>.json，指纹只依赖任务内容
  （prompt + pdf_name + 首页图片字节），与模型/vendor 无关，换模型仍可复用成功结果。
- 并发 + 全局冷却 + 自适应降并发：统一走 dz_limiter。
- 进度/剩余时间：循环中打印进度与 ETA。
"""

from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dz_common import (
    cache_dir,
    ensure_dir,
    first_page_image,
    parse_json_object,
    prompt_dir,
    read_json,
    say,
    write_json_atomic,
)
from dz_limiter import DEFAULT_LIMITER, SharedLimiter, current_concurrency
from dz_llm import chat_image, load_chat_settings

PROMPT_NAME = "article_metadata_extraction_en.txt"
FIELDS: Tuple[str, ...] = ("title", "journal", "year", "doi")
_EMPTY_VALUES = {"", "not reported", "none", "null", "nan", "n/a", "unknown"}


def task_fingerprint(pdf_name: str, image: Path, prompt: str) -> str:
    digest = hashlib.sha256()
    digest.update(b'{"task":"article_extract_v1"}')
    digest.update(pdf_name.encode("utf-8"))
    digest.update(prompt.encode("utf-8"))
    digest.update(image.name.encode("utf-8"))
    digest.update(image.read_bytes())
    return digest.hexdigest()


def _cache_task_path(root: Path, fingerprint: str) -> Path:
    return cache_dir(root) / "article" / "tasks" / f"{fingerprint}.json"


def _cache_map_path(root: Path) -> Path:
    return cache_dir(root) / "article" / "article_map.json"


def _clean_field(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text.lower() in _EMPTY_VALUES else text


def _load_cached(root: Path, fingerprint: str) -> Optional[Dict[str, str]]:
    record = read_json(_cache_task_path(root, fingerprint))
    if (
        isinstance(record, dict)
        and record.get("status") == "complete"
        and record.get("fingerprint") == fingerprint
    ):
        article = record.get("article")
        if isinstance(article, dict):
            return {field: _clean_field(article.get(field)) for field in FIELDS}
    return None


def _normalize(parsed: Optional[Dict[str, Any]], content: str) -> Dict[str, str]:
    data = parsed if isinstance(parsed, dict) else {}
    if not data and content.strip():
        # 解析失败时退化为整体文本无法拆分字段，仅记录到 title 便于人工排查
        data = {"title": content.strip()}
    return {field: _clean_field(data.get(field)) for field in FIELDS}


def _extract_one(
    root: Path, pdf_name: str, image: Path, fingerprint: str,
    prompt: str, settings: Dict[str, Any], limiter: SharedLimiter,
) -> Tuple[str, Dict[str, str], bool]:
    attempt_dir = root / "agent_data" / "article" / f"{fingerprint}_{time.time_ns()}"
    try:
        result = chat_image(
            settings, prompt, [image], limiter=limiter, attempt_log_dir=attempt_dir,
        )
        article = _normalize(parse_json_object(result["content"]), result["content"])
        write_json_atomic(_cache_task_path(root, fingerprint), {
            "status": "complete",
            "fingerprint": fingerprint,
            "pdf_name": pdf_name,
            "article": article,
            "model": settings["model"],
            "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        })
        return pdf_name, article, True
    except Exception as exc:  # noqa: BLE001 - 失败不阻塞续跑
        ensure_dir(attempt_dir)
        (attempt_dir / "errors.txt").write_text(
            f"stage=article model={settings['model']} responses={attempt_dir}/response_*.txt\n{exc}",
            encoding="utf-8",
        )
        say(f"[ARTICLE][FAILED] {pdf_name}: {exc}")
        return pdf_name, {field: "" for field in FIELDS}, False


def extract_article_map(
    root: Path,
    pdf_names: Sequence[str],
    limiter: Optional[SharedLimiter] = None,
    logger=say,
) -> Dict[str, Dict[str, str]]:
    """对给定 pdf_name 列表提取 title/journal/year/doi，返回 {pdf_name: {字段: 值}}。"""
    limiter = limiter or DEFAULT_LIMITER
    prompt_path = prompt_dir(root) / PROMPT_NAME
    if not prompt_path.is_file():
        raise FileNotFoundError(f"缺少文献元数据提示词：{prompt_path}")
    prompt = prompt_path.read_text(encoding="utf-8")

    results: Dict[str, Dict[str, str]] = {}
    pending: List[Tuple[str, Path, str]] = []
    missing_image: List[str] = []

    unique_names = list(dict.fromkeys(pdf_names))
    for name in unique_names:
        try:
            image = first_page_image(root, name)
        except FileNotFoundError:
            results[name] = {field: "" for field in FIELDS}
            missing_image.append(name)
            continue
        fingerprint = task_fingerprint(name, image, prompt)
        cached = _load_cached(root, fingerprint)
        if cached is not None:
            results[name] = cached
        else:
            pending.append((name, image, fingerprint))

    logger(
        f"[ARTICLE] 目标={len(unique_names)} 命中缓存={len(unique_names) - len(pending) - len(missing_image)} "
        f"待提取={len(pending)} 缺首页图={len(missing_image)} 并发={current_concurrency()}"
    )
    if not pending:
        _write_map(root, results)
        return results

    settings = load_chat_settings(root)
    started = time.monotonic()
    done = 0
    with ThreadPoolExecutor(max_workers=current_concurrency()) as executor:
        futures = {
            executor.submit(
                _extract_one, root, name, image, fingerprint, prompt, settings, limiter,
            ): name
            for name, image, fingerprint in pending
        }
        for future in as_completed(futures):
            name, article, ok = future.result()
            results[name] = article if ok else {field: "" for field in FIELDS}
            done += 1
            if done % 20 == 0 or done == len(pending):
                elapsed = time.monotonic() - started
                eta = elapsed / done * (len(pending) - done)
                logger(
                    f"[ARTICLE] {done}/{len(pending)} ({done / len(pending):.1%}) "
                    f"elapsed={elapsed:.0f}s ETA={eta:.0f}s {limiter.snapshot()}"
                )
    _write_map(root, results)
    return results


def _write_map(root: Path, results: Dict[str, Dict[str, str]]) -> None:
    write_json_atomic(_cache_map_path(root), results)
