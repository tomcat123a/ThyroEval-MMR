"""数据整理流水线公共基础模块。

职责（保持短小，只放通用工具，不放业务逻辑）：
- 目录定位：脚本目录（file -> os.getcwd()）、项目根、数据整理工作目录、exported/cache/prompt。
- 配置加载：优先 CWD/config.json，其次 项目根/config.json。
- 原子写入与目录发布：先写临时文件/临时目录，再整体替换，避免中断或文件占用导致结果被清空。
- 轻量 IO：JSON / CSV 读写（CSV 统一 utf-8-sig，便于 Excel 打开）。

本模块不依赖 __file__ 做路径计算，统一走 get_script_dir()。
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# 工作目录/子目录名
WORK_DIR_NAME = "data_curation"
SRC_DIR_NAME = "src"
EXPORTED_DIR_NAME = "exported"
CACHE_DIR_NAME = "cache"
PROMPT_DIR_NAME = "prompt"
BUILD_SUFFIX = "building"

# 项目根标志（三者同时存在才认定为项目根）
PROJECT_MARKERS: Tuple[str, ...] = ("config.example.json", "backend/src_v3", "data_curation/src")

PDF_SUFFIX = ".pdf"


# --------------------------------------------------------------------------- #
# 目录与配置
# --------------------------------------------------------------------------- #
def get_script_dir() -> Path:
    """统一获取“脚本所在目录”：优先 __file__，其次 os.getcwd()。"""
    candidate = globals().get("__file__")
    if isinstance(candidate, str) and candidate:
        return Path(candidate).resolve().parent
    return Path(os.getcwd()).resolve()


def _search_starts() -> List[Path]:
    starts: List[Path] = []
    for start in (get_script_dir(), Path(os.getcwd()).resolve()):
        if start not in starts:
            starts.append(start)
    return starts


def find_project_root(markers: Sequence[str] = PROJECT_MARKERS) -> Path:
    """向上查找包含全部标志的项目根目录。"""
    for start in _search_starts():
        for candidate in (start, *start.parents):
            if all((candidate / marker).exists() for marker in markers):
                return candidate
    raise FileNotFoundError(
        "Cannot locate repository markers: "
        f"{markers}"
    )


def load_config(root: Optional[Path] = None) -> Dict[str, Any]:
    """加载配置：优先 CWD/config.json，其次 项目根/config.json。"""
    root = root or find_project_root()
    for path in (Path(os.getcwd()) / "config.json", Path(root) / "config.json"):
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return data
    return {}


def resolve_path(root: Path, value: str) -> Path:
    """把配置里的相对路径解析为基于项目根的绝对路径。"""
    path = Path(str(value).replace("\\", "/"))
    return path if path.is_absolute() else Path(root) / path


def work_dir(root: Path) -> Path:
    return Path(root) / WORK_DIR_NAME


def exported_dir(root: Path) -> Path:
    return work_dir(root) / EXPORTED_DIR_NAME


def cache_dir(root: Path) -> Path:
    return work_dir(root) / CACHE_DIR_NAME


def prompt_dir(root: Path) -> Path:
    return work_dir(root) / PROMPT_DIR_NAME


# --------------------------------------------------------------------------- #
# 基础 IO
# --------------------------------------------------------------------------- #
def ensure_dir(path: Path) -> Path:
    Path(path).mkdir(parents=True, exist_ok=True)
    return Path(path)


def say(message: str) -> None:
    print(message, flush=True)


def normalize_name(name: str) -> str:
    """归一化名称：去掉所有空白并转小写，用于宽松匹配（避免尾部空格差异）。"""
    return re.sub(r"\s+", "", str(name)).lower()


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def temp_sibling(path: Path) -> Path:
    """生成与目标“同目录、短名”的临时文件路径。

    不能在临时名中拼接原文件名：原始 PDF/JSON 名可能接近单组件 255 字符上限，
    叠加前缀/后缀后整个组件会超限，导致写入失败（Windows WinError 123 / Linux ENAMETOOLONG）。
    """
    return Path(path).with_name(f".tmp_{uuid.uuid4().hex}")


# Windows 文件名非法字符 -> 全角等价字符（视觉一致、且各平台合法）
_WIN_FORBIDDEN_CHARS = {
    "<": "＜", ">": "＞", ":": "：", '"': "“",
    "/": "／", "\\": "＼", "|": "｜", "?": "？", "*": "＊",
}


def safe_component(name: str) -> str:
    """单段文件名安全化：Windows 下把非法字符替换为全角等价字符，其他平台原样返回。

    部署环境为 Linux（`>`、`=` 等均合法），因此 Linux 下文件名与规格完全一致；
    仅 Windows（os.name == "nt"）做替换，保证本地开发也能跑通。
    """
    if os.name != "nt":
        return name
    for bad, good in _WIN_FORBIDDEN_CHARS.items():
        name = name.replace(bad, good)
    return name


def safe_output_path(path: Path) -> Path:
    """对最终输出路径的文件名段做跨平台安全化（只改最后一段，目录不变）。"""
    path = Path(path)
    safe = safe_component(path.name)
    return path.with_name(safe) if safe != path.name else path


def write_text_atomic(path: Path, text: str) -> None:
    path = safe_output_path(path)
    ensure_dir(path.parent)
    temporary = temp_sibling(path)
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_json_atomic(path: Path, data: Any) -> None:
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))


def write_csv_atomic(
    path: Path, fieldnames: Sequence[str], rows: Iterable[Dict[str, Any]]
) -> None:
    """写 CSV（utf-8-sig BOM），先写临时文件再原子替换。"""
    path = safe_output_path(path)
    ensure_dir(path.parent)
    temporary = temp_sibling(path)
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({key: _csv_value(row.get(key, "")) for key in fieldnames})
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (list, dict, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return value


def parse_json_object(text: str) -> Optional[Dict[str, Any]]:
    """从模型输出里提取第一个 JSON 对象（容忍 ```json 包裹与前后多余文本）。"""
    if not isinstance(text, str):
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except ValueError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(cleaned[start : end + 1])
            return data if isinstance(data, dict) else None
        except ValueError:
            return None
    return None


def read_csv(path: Path) -> Tuple[List[str], List[Dict[str, str]]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    return fieldnames, rows


# --------------------------------------------------------------------------- #
# 文件/目录复制与发布
# --------------------------------------------------------------------------- #
def link_or_copy(src: Path, dst: Path) -> None:
    """优先硬链接（快速、不占额外空间），失败则复制。"""
    src, dst = Path(src), safe_output_path(dst)
    ensure_dir(dst.parent)
    temporary = temp_sibling(dst)
    try:
        try:
            os.link(src, temporary)
        except OSError:
            shutil.copy2(src, temporary)
        os.replace(temporary, dst)
    finally:
        temporary.unlink(missing_ok=True)


def copy_file_atomic(src: Path, dst: Path) -> None:
    src, dst = Path(src), safe_output_path(dst)
    ensure_dir(dst.parent)
    temporary = temp_sibling(dst)
    try:
        shutil.copy2(src, temporary)
        os.replace(temporary, dst)
    finally:
        temporary.unlink(missing_ok=True)


def copy_tree(src: Path, dst: Path) -> int:
    """复制目录树（不含隐藏的 .tmp），返回复制文件数。"""
    src, dst = Path(src), Path(dst)
    ensure_dir(dst)
    count = 0
    for item in src.rglob("*"):
        if not item.is_file():
            continue
        relative = item.relative_to(src)
        copy_file_atomic(item, dst / relative)
        count += 1
    return count


def make_build_dir(final_dir: Path) -> Path:
    """在目标目录同级创建临时构建目录，便于整体原子发布。"""
    final_dir = Path(final_dir)
    ensure_dir(final_dir.parent)
    build = final_dir.parent / f".{final_dir.name}.{BUILD_SUFFIX}_{uuid.uuid4().hex}"
    ensure_dir(build)
    return build


def publish_dir(build_dir: Path, final_dir: Path) -> None:
    """把构建目录整体发布到最终目录，先备份再替换，失败可回滚。"""
    build_dir, final_dir = Path(build_dir), Path(final_dir)
    backup: Optional[Path] = None
    if final_dir.exists():
        backup = final_dir.with_name(f".{final_dir.name}.old_{uuid.uuid4().hex}")
        os.replace(final_dir, backup)
    try:
        os.replace(build_dir, final_dir)
    except Exception:
        if backup is not None and not final_dir.exists():
            os.replace(backup, final_dir)
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)


def run_log_dir(root: Path, topic: str, run_id: str = "") -> Path:
    """在 cache/<topic>/runs/<run_id> 下创建本轮运行日志目录。"""
    run_id = run_id or uuid.uuid4().hex
    path = cache_dir(root) / topic / "runs" / run_id
    ensure_dir(path)
    return path


# --------------------------------------------------------------------------- #
# 首页图片定位（licence / 文献元数据提取共用）
# --------------------------------------------------------------------------- #
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
_PAGE_RE = re.compile(r"(?:page[_-]?)?(\d+)", re.IGNORECASE)


def pages_root(root: Path) -> Path:
    """PDF 页图根目录：backend/result/pdf_pages（可由 config.paths.backend_result_dir 覆盖）。"""
    config = load_config(root)
    paths = config.get("paths", {}) or {}
    return resolve_path(root, paths.get("backend_result_dir", "backend/result")) / "pdf_pages"


def first_page_image(root: Path, pdf_name: str) -> Path:
    """定位某 pdf 的首页图片（优先最小页号）。找不到时抛 FileNotFoundError。"""
    base = pages_root(root)
    stem = Path(str(pdf_name).replace("\\", "/").rsplit("/", 1)[-1]).stem.rstrip()
    folder = base / stem
    if not folder.is_dir():
        target = re.sub(r"\s+", "", stem).lower()
        for candidate in base.iterdir():
            if candidate.is_dir() and re.sub(r"\s+", "", candidate.name).lower() == target:
                folder = candidate
                break
    if not folder.is_dir():
        raise FileNotFoundError(f"缺少页图目录：{folder}")

    numbered: List[Tuple[int, Path]] = []
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        match = _PAGE_RE.fullmatch(path.stem)
        if match:
            numbered.append((int(match.group(1)), path))
    if not numbered:
        raise FileNotFoundError(f"页图目录内没有编号图片：{folder}")
    numbered.sort(key=lambda item: item[0])
    return numbered[0][1]
