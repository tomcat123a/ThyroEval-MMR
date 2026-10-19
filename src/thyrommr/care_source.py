"""Complete PDF pages, text provenance and bounded multimodal windows."""
import base64
import csv
import io
import re
from pathlib import Path

if not __package__:
    import sys
    from care_runtime import get_script_dir
    sys.path.insert(0, str(get_script_dir(globals()).parent))
    __package__ = "thyrommr"

from .care_runtime import read_json, save_json


def load_cases(settings):
    with settings["included_csv"].open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    registry_path = settings["output_dir"] / "case_id_registry.json"
    registry = read_json(registry_path) if registry_path.is_file() else {}
    next_id = max([int(v.rsplit("_", 1)[-1]) for v in registry.values()] or [0]) + 1
    entries, seen = [], set()
    for row in rows:
        name = str(row.get("pdf_name", "")).strip()
        if not name or not name.lower().endswith(".pdf"):
            raise ValueError(f"Invalid pdf_name in included CSV: {name!r}")
        if name in seen:
            continue
        seen.add(name)
        if name not in registry:
            registry[name] = f"case_id_{next_id:04d}"
            next_id += 1
        entries.append({**row, "pdf_name": name, "pdf_stem": Path(name).stem,
                        "case_id": registry[name]})
    save_json(registry_path, registry)
    return entries


def locate_pdf(entry, settings):
    relative = Path(entry.get("pdf_rel_path", "").replace("\\", "/"))
    root = settings["pdf_dir"].resolve()
    candidate = (root / relative).resolve()
    if relative.is_absolute() or not candidate.is_relative_to(root):
        raise ValueError("pdf_rel_path must stay inside pdf_dir")
    if candidate.is_file() and candidate.name == entry["pdf_name"]:
        return candidate
    matches = list(root.rglob(entry["pdf_name"]))
    if len(matches) != 1:
        raise FileNotFoundError(f"Expected exactly one PDF for {entry['pdf_name']}")
    return matches[0]


def prepare_source(entry, settings):
    import fitz
    from PIL import Image
    pdf_path = locate_pdf(entry, settings)
    original = settings["pages_dir"] / entry["pdf_stem"]
    generated = settings["output_dir"] / "source" / entry["case_id"] / "pages"
    pages, texts = [], {}
    manifest_path = original / "render_manifest.json"
    manifest = read_json(manifest_path) if manifest_path.is_file() else {}
    with fitz.open(pdf_path) as document:
        for index, page in enumerate(document, 1):
            texts[str(index)] = page.get_text("text") or ""
            candidates = [original / f"page_{index:03d}.jpg",
                          original / f"{index}.jpg", original / f"page_{index}.jpg"]
            existing = next((p for p in candidates if p.is_file()), None)
            # Existing page images are preferred; absent pages are rendered without truncation.
            if existing is None:
                generated.mkdir(parents=True, exist_ok=True)
                existing = generated / f"{index}.jpg"
                if not existing.is_file() or existing.stat().st_mtime < pdf_path.stat().st_mtime:
                    pixmap = page.get_pixmap(matrix=fitz.Matrix(130 / 72, 130 / 72), alpha=False)
                    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                    if image.height > 1200:
                        image = image.resize((round(image.width * 1200 / image.height), 1200))
                    image.save(existing, format="JPEG", quality=90)
            pages.append((index, existing))
    if not pages:
        raise ValueError("PDF contains no pages")
    report = "\n\n".join(f"[PDF page {number}]\n{text}" for number, text in texts.items())
    save_json(settings["output_dir"] / "source" / entry["case_id"] / "source.json",
              {"pdf_name": entry["pdf_name"], "page_count": len(pages),
               "page_texts": texts, "render_dpi_fallback": 130,
               "existing_render_manifest": manifest})
    return pages, texts, report


def image_content(pages):
    from PIL import Image
    content = []
    for number, path in pages:
        with Image.open(path) as image:
            image = image.convert("RGB")
            if image.height > 1200:
                image = image.resize((max(1, round(image.width * 1200 / image.height)), 1200))
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=90)
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        content.extend([{"type": "text", "text": f"PDF page {number}"},
                        {"type": "image_url", "image_url": {
                            "url": f"data:image/jpeg;base64,{encoded}"}}])
    return content


def windows(pages, settings):
    if len(pages) <= 20:
        return [pages]
    width = int(settings["window_size"])
    step = width - int(settings["window_overlap"])
    result = []
    for start in range(0, len(pages), step):
        result.append(pages[start:start + width])
        if start + width >= len(pages):
            break
    return result


def normalized(text):
    # Preserve non-Latin text instead of dropping Chinese/Japanese evidence.
    import unicodedata
    text = unicodedata.normalize("NFKC", str(text)).casefold()
    text = re.sub(r"-\s*\n\s*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def anchor_checks(record, texts):
    rows = []

    def walk(value, path="$"):
        if isinstance(value, dict):
            src = value.get("src")
            if isinstance(src, dict):
                quote, page = src.get("quote", ""), str(src.get("page", ""))
                q = normalized(quote)
                rows.append({"path": path, "page": page, "quote": quote,
                             "page_text_available": bool(texts.get(page, "").strip()),
                             "verified": bool(q) and q in normalized(texts.get(page, "")),
                             "quote_words": len(str(quote).split())})
            for key, item in value.items():
                if key != "src":
                    walk(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")
    walk(record)
    return rows
