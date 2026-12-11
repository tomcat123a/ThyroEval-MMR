"""使用本地配置的多模态聊天接口，从论文首页提取元数据。

约定：
- 永远非流式。
- HTTPAdapter.max_retries=0（避免绕过并发名额静默放大请求）。
- 429 交给共享限流器做全局冷却 + 自适应降并发 + 显式退避。
- 401/403 视为鉴权失败，抛出 FatalLLMError 由上层终止，避免无效消耗。
"""

from __future__ import annotations

import base64
import json
import mimetypes
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from dz_common import load_config, say
from dz_limiter import DEFAULT_LIMITER, SharedLimiter
from llm_connection import connection, read_key

DEFAULT_TIMEOUT = 720


class FatalLLMError(RuntimeError):
    """不可恢复错误（如鉴权失败），上层应终止整批任务。"""


def load_chat_settings(root: Path) -> Dict[str, Any]:
    """Load a user-selected multimodal model and private credentials."""
    config = load_config(root)
    llm = config.get("llm", {}) or {}
    settings = connection(root, llm)
    model = llm.get("model")
    if not isinstance(model, str) or not model.strip() or any(c.isspace() for c in model):
        raise ValueError("Set llm.model to the multimodal model ID")
    timeout = int(llm.get("request_timeout_seconds") or DEFAULT_TIMEOUT)
    return {
        **settings,
        "model": model,
        "api_key": read_key(settings),
        "timeout": timeout,
    }


def encode_image_data_url(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def build_image_content(prompt: str, images: Sequence[Path]) -> List[Dict[str, Any]]:
    content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
    for path in images:
        content.append({"type": "text", "text": f"Page image: {path.stem}"})
        content.append({
            "type": "image_url",
            "image_url": {"url": encode_image_data_url(path), "detail": "high"},
        })
    return content


def _extract_text(data: Dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"响应缺少 choices：{str(data)[:300]}")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError(f"响应缺少文本内容：{str(message)[:300]}")
    return content


def _retry_after(response: Any) -> Optional[float]:
    for header in ("Retry-After", "retry-after", "x-ratelimit-reset"):
        value = response.headers.get(header)
        if value:
            try:
                return float(str(value).strip())
            except ValueError:
                continue
    return None


def chat_image(
    settings: Dict[str, Any],
    prompt: str,
    images: Sequence[Path],
    limiter: SharedLimiter = DEFAULT_LIMITER,
    attempt_log_dir: Optional[Path] = None,
    logger=say,
) -> Dict[str, Any]:
    """Submit page images and return content, raw response and attempt count."""
    import requests
    from requests.adapters import HTTPAdapter

    payload = {
        "model": settings["model"],
        "stream": False,
        "messages": [{"role": "user", "content": build_image_content(prompt, images)}],
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings['api_key']}",
    }
    proxies = {k: settings["proxy_url"] for k in ("http", "https")} if settings["proxy_url"] else {}

    session = requests.Session()
    session.trust_env = False
    adapter = HTTPAdapter(max_retries=0)
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    last_error: Optional[Exception] = None
    try:
        for attempt in range(1, limiter.max_attempts + 1):
            try:
                with limiter.slot():
                    response = session.request(
                        "POST",
                        settings["api_url"],
                        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                        headers=headers,
                        proxies=proxies,
                        timeout=settings["timeout"],
                    )
                    if response.status_code == 429:
                        wait = limiter.cooldown(attempt, _retry_after(response))
            except requests.RequestException as exc:
                last_error = exc
                logger(f"[LLM] 网络异常（第 {attempt} 次）：{exc}")
                if attempt < limiter.max_attempts:
                    time.sleep(min(2 ** attempt, 30))
                continue

            if attempt_log_dir is not None:
                _dump(attempt_log_dir, f"response_{attempt}.txt", response.text)

            if response.status_code == 429:
                last_error = RuntimeError(f"429 限流：{response.text[:200]}")
                logger(f"[LLM] 429 限流，全局冷却 {wait:.1f}s（第 {attempt} 次）")
                continue
            if response.status_code in (401, 403):
                raise FatalLLMError(
                    f"鉴权失败 {response.status_code}：{response.text[:200]}"
                )
            if response.status_code >= 400:
                last_error = RuntimeError(
                    f"HTTP {response.status_code}：{response.text[:300]}"
                )
                logger(f"[LLM] HTTP {response.status_code}（第 {attempt} 次），稍后重试")
                if attempt < limiter.max_attempts:
                    time.sleep(min(2 ** attempt, 30))
                continue

            try:
                data = response.json()
                content = _extract_text(data)
            except (ValueError, RuntimeError) as exc:
                last_error = exc
                logger(f"[LLM] 响应解析失败（第 {attempt} 次）：{exc}")
                if attempt < limiter.max_attempts:
                    time.sleep(min(2 ** attempt, 30))
                continue

            limiter.succeed()
            return {"content": content, "raw": data, "attempts": attempt}

        raise last_error or RuntimeError("LLM 调用失败")
    finally:
        session.close()


def _dump(directory: Path, name: str, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(text, encoding="utf-8")
