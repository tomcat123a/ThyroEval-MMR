"""Local connection settings for a non-streaming chat-completions endpoint."""
from pathlib import Path
from urllib.parse import urlsplit


def connection(root, llm):
    url = str(llm.get("api_url") or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Set llm.api_url to the complete HTTPS chat-completions endpoint")
    key = Path(llm.get("api_key_file") or ".secrets/api_key.txt")
    return {"api_url": url, "api_key_file": Path(root) / key,
            "proxy_url": str(llm.get("proxy_url") or "").strip()}


def read_key(settings):
    path = settings["api_key_file"]
    if not path.is_file():
        raise ValueError("Create the private key file configured by llm.api_key_file")
    key = path.read_text(encoding="utf-8-sig").strip()
    if not key or any(c.isspace() for c in key):
        raise ValueError("The API key file must contain one nonempty token")
    return key
