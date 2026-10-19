"""Provider-neutral OpenAI-compatible Chat Completions transport."""
from urllib.parse import urlparse, urlunparse

import requests


class ChatCompletionError(RuntimeError):
    """Raised when a compatible endpoint returns an invalid response."""


def completion_url(base_url):
    value = str(base_url or "").strip().rstrip("/")
    if not value:
        raise ValueError("Set llm.base_url in config.json")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("llm.base_url must be an absolute HTTP(S) URL")
    if parsed.path.endswith("/chat/completions"):
        return value
    return urlunparse(parsed._replace(path=parsed.path + "/chat/completions"))


class OpenAICompatibleClient:
    """Small synchronous client for the standard non-streaming chat API."""

    def __init__(self, base_url, api_key, timeout=360, proxies=None):
        self.url = completion_url(base_url)
        self.api_key = str(api_key or "").strip()
        if not self.api_key:
            raise ValueError("Set OPENAI_API_KEY or llm.api_key in config.json")
        self.timeout = float(timeout)
        self.proxies = proxies or None

    def complete(self, model, messages, **options):
        payload = {**options, "model": model, "messages": messages, "stream": False}
        try:
            with requests.Session() as session:
                response = session.post(
                    self.url,
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}",
                             "Content-Type": "application/json"},
                    proxies=self.proxies,
                    timeout=self.timeout,
                )
            response.raise_for_status()
            body = response.json()
            choice = body["choices"][0]
            message = choice["message"]
            content = message.get("content")
            if isinstance(content, list):
                content = "\n".join(
                    item.get("text", "") for item in content if isinstance(item, dict))
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Response choices[0].message.content is empty")
            if choice.get("finish_reason") == "length":
                raise ValueError("Response was truncated (finish_reason=length)")
            return {"content": content, "finish_reason": choice.get("finish_reason"),
                    "usage": body.get("usage", {}), "response_id": body.get("id", "")}
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            raise ChatCompletionError(f"Chat Completions request failed: {exc}") from exc
