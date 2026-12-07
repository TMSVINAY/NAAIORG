"""UI reference image extraction, preservation and inventory.

Requirement documents frequently embed screenshots, UI mockups, wireframes and
design-reference images. This module makes sure those images are **never**
ignored:

* embedded images are extracted from DOCX/PDF requirement documents,
* directly uploaded images are preserved,
* every image is recorded in a machine-readable manifest, and
* agent-facing inventory + image-to-page mapping documents are maintained.

Original files are never overwritten; duplicates get a numeric suffix.
"""

from __future__ import annotations

import io
import json
import re
import time
import zipfile
from pathlib import Path
from typing import Iterable

from .extract import IMAGE_EXTS

REFERENCES_DIR = "requirements/images"
MANIFEST_NAME = "references.json"
INVENTORY_PATH = "requirements/ui-reference-inventory.md"
MAPPING_PATH = "requirements/ui-reference-map.md"

INVENTORY_HEADER = """# UI Reference Inventory

> **Mandatory.** Every image listed below must be analysed before any UI or
> frontend implementation. Reference images are **not decorative attachments**.
> Do not replace detailed references with generic dashboard templates. Keep the
> original images unchanged.
>
> This file is generated automatically when requirement documents are uploaded.
> Complete the image-to-page mapping in `ui-reference-map.md` before frontend
> work begins, then produce the page structure, component inventory, design
> system, interaction and responsive specifications under `design/`.
"""

MAPPING_TEMPLATE = """# UI Reference — Image-to-Page Mapping

Complete this mapping before frontend implementation starts. Use one row per
reference image. When an image and a written requirement conflict, record the
conflict and resolve it with the documented requirement or an explicit,
recorded assumption.

| Reference | Source | Application page / route | Components covered | Notes / conflicts |
| --- | --- | --- | --- | --- |
{rows}
"""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _now_ms() -> int:
    return int(time.time() * 1000)


def _safe_name(name: str) -> str:
    base = Path(name or "image").name
    base = re.sub(r"[^a-zA-Z0-9._ -]+", "_", base).strip() or "image"
    return base[:200]


def _unique(path: Path) -> Path:
    """Return ``path`` or ``stem-2.suffix``/``stem-3.suffix`` if it exists."""
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    n = 2
    while True:
        candidate = path.with_name(f"{stem}-{n}{suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def _rel(path: Path, ws: Path) -> str:
    try:
        return path.resolve().relative_to(ws.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def references_root(ws: Path) -> Path:
    return ws / REFERENCES_DIR


def manifest_path(ws: Path) -> Path:
    return references_root(ws) / MANIFEST_NAME


def list_reference_images(ws: Path) -> list[Path]:
    """Every image stored under ``requirements/`` (preserved originals)."""
    req = ws / "requirements"
    if not req.is_dir():
        return []
    found: list[Path] = []
    for path in sorted(req.rglob("*")):
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
            found.append(path)
    return found


# ---------------------------------------------------------------------------
# extraction
# ---------------------------------------------------------------------------

def extract_docx_images(stem: str, raw: bytes, ws: Path) -> list[dict]:
    """Extract embedded ``word/media/*`` images from a DOCX payload."""
    out: list[dict] = []
    dest = references_root(ws) / _safe_name(stem)
    if dest.is_dir() and any(p.is_file() for p in dest.iterdir()):
        # Already extracted once; rescan discovers these files from disk. This
        # keeps repeated scans from creating duplicate copies.
        return []
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            for name in zf.namelist():
                if not name.startswith("word/media/"):
                    continue
                if Path(name).suffix.lower() not in IMAGE_EXTS:
                    continue
                dest.mkdir(parents=True, exist_ok=True)
                target = _unique(dest / _safe_name(name))
                target.write_bytes(zf.read(name))
                out.append({"path": _rel(target, ws), "origin": "embedded",
                            "source": f"requirements/{stem}", "bytes": target.stat().st_size})
    except (zipfile.BadZipFile, OSError, KeyError):
        return []
    return out


def extract_pdf_images(stem: str, raw: bytes, ws: Path) -> list[dict]:
    """Best-effort extraction of images embedded in a PDF."""
    out: list[dict] = []
    try:
        from pypdf import PdfReader
    except ImportError:
        return []
    dest = references_root(ws) / _safe_name(stem)
    if dest.is_dir() and any(p.is_file() for p in dest.iterdir()):
        return []
    try:
        reader = PdfReader(io.BytesIO(raw))
        for page_no, page in enumerate(reader.pages, start=1):
            try:
                images = list(getattr(page, "images", []) or [])
            except Exception:  # noqa: BLE001 — image decoding must never break intake
                images = []
            for index, image in enumerate(images, start=1):
                data = getattr(image, "data", None)
                if not data:
                    continue
                name = _safe_name(getattr(image, "name", None) or f"image{index}.png")
                suffix = Path(name).suffix.lower()
                if suffix not in IMAGE_EXTS:
                    suffix = ".png"
                    name = f"{Path(name).stem}{suffix}"
                dest.mkdir(parents=True, exist_ok=True)
                target = _unique(dest / f"page{page_no}-{index}-{name}")
                target.write_bytes(data)
                out.append({"path": _rel(target, ws), "origin": "embedded",
                            "source": f"requirements/{stem}",
                            "bytes": target.stat().st_size})
    except Exception:  # noqa: BLE001
        return out
    return out


def extract_embedded_images(filename: str, raw: bytes, ws: Path) -> list[dict]:
    ext = Path(filename).suffix.lower()
    stem = Path(filename).stem
    if ext in (".docx", ".doc"):
        return extract_docx_images(stem, raw, ws)
    if ext == ".pdf":
        return extract_pdf_images(stem, raw, ws)
    return []


def save_uploaded_image(filename: str, raw: bytes, ws: Path) -> dict:
    """Preserve a directly uploaded image under ``requirements/images/uploads``."""
    dest = references_root(ws) / "uploads"
    dest.mkdir(parents=True, exist_ok=True)
    target = _unique(dest / _safe_name(filename))
    target.write_bytes(raw)
    return {"path": _rel(target, ws), "origin": "uploaded",
            "source": f"upload:{_safe_name(filename)}", "bytes": len(raw)}


def scan_workspace_references(ws: Path) -> list[dict]:
    """Discover image files already on disk, including embedded document images."""
    items: list[dict] = []
    seen: set[str] = set()

    for path in list_reference_images(ws):
        rel = _rel(path, ws)
        if rel in seen:
            continue
        seen.add(rel)
        items.append({"path": rel, "origin": "workspace",
                      "source": _source_for(path, ws), "bytes": path.stat().st_size})

    req = ws / "requirements"
    if req.is_dir():
        for doc in sorted(req.iterdir()):
            if not doc.is_file() or doc.suffix.lower() not in (".docx", ".doc", ".pdf"):
                continue
            try:
                raw = doc.read_bytes()
            except OSError:
                continue
            for item in extract_embedded_images(doc.name, raw, ws):
                if item["path"] not in seen:
                    seen.add(item["path"])
                    items.append(item)
    return items


def _source_for(path: Path, ws: Path) -> str:
    parts = path.relative_to(ws).as_posix().split("/")
    # requirements/images/<doc-stem>/file -> name the source document
    if len(parts) >= 4 and parts[2] not in ("uploads",):
        return f"requirements/{parts[2]}"
    return "requirements"


# ---------------------------------------------------------------------------
# manifest + inventory
# ---------------------------------------------------------------------------

def load_manifest(ws: Path) -> dict:
    path = manifest_path(ws)
    if not path.exists():
        return {"version": 1, "updated_at": None, "references": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "updated_at": None, "references": []}
    if not isinstance(data, dict) or not isinstance(data.get("references"), list):
        return {"version": 1, "updated_at": None, "references": []}
    return data


def _write_manifest(ws: Path, data: dict) -> None:
    path = manifest_path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8", newline="\n")


def sync_references(ws: Path, items: Iterable[dict]) -> dict:
    """Merge discovered references into the manifest and refresh documents."""
    data = load_manifest(ws)
    existing = {r.get("path"): r for r in data.get("references", []) if r.get("path")}
    next_id = max((int(str(r.get("id", "R-0")).lstrip("R-") or 0)
                   for r in existing.values()), default=0) + 1
    changed = False

    for item in items:
        rel = item.get("path")
        if not rel:
            continue
        if rel in existing:
            row = existing[rel]
            for key in ("origin", "source", "bytes"):
                if item.get(key) is not None and row.get(key) != item[key]:
                    row[key] = item[key]
                    changed = True
            continue
        row = {
            "id": f"R-{next_id:02d}",
            "path": rel,
            "origin": item.get("origin") or "workspace",
            "source": item.get("source") or "requirements",
            "bytes": item.get("bytes"),
            "added_at": _now_ms(),
        }
        next_id += 1
        data["references"].append(row)
        existing[rel] = row
        changed = True

    if changed or not data.get("updated_at"):
        data["version"] = 1
        data["updated_at"] = _now_ms()
        _write_manifest(ws, data)

    rows = sorted(data.get("references", []), key=lambda r: str(r.get("id")))
    if rows:
        _write_inventory(ws, rows)
        _ensure_mapping(ws, rows)
    return data


def _write_inventory(ws: Path, rows: list[dict]) -> None:
    lines = [INVENTORY_HEADER, "", f"Total reference images: **{len(rows)}**", "",
             "| Reference | Image | Source | Origin | Added |",
             "| --- | --- | --- | --- | --- |"]
    for row in rows:
        added = row.get("added_at")
        added_txt = time.strftime("%Y-%m-%d %H:%M", time.localtime(added / 1000)) if added else "—"
        lines.append(
            f"| {row.get('id')} | `{row.get('path')}` | `{row.get('source')}` | "
            f"{row.get('origin')} | {added_txt} |"
        )
    lines += [
        "",
        "## Required analysis",
        "",
        "- UI/UX: page layout, component hierarchy, navigation, cards, tables, forms,",
        "  buttons, colours, typography, spacing, alignment, responsive behaviour and",
        "  interactions; produce the page-by-page specification.",
        "- Frontend: use these images as the visual reference; reproduce the layout,",
        "  validate against the originals and fix deviations.",
        "- QA: compare implemented screens with the references, check missing",
        "  components/interactions and responsive behaviour, and report deviations",
        "  with screenshots.",
        "",
    ]
    path = ws / INVENTORY_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def _ensure_mapping(ws: Path, rows: list[dict]) -> None:
    path = ws / MAPPING_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        table = "\n".join(
            f"| {r.get('id')} | `{r.get('path')}` |  |  |  |" for r in rows
        )
        path.write_text(MAPPING_TEMPLATE.format(rows=table), encoding="utf-8", newline="\n")
        return
    # Never overwrite completed mapping work; append only genuinely new rows.
    existing = path.read_text(encoding="utf-8", errors="replace")
    missing = [r for r in rows if str(r.get("path")) not in existing]
    if not missing:
        return
    extra = "\n".join(
        f"| {r.get('id')} | `{r.get('path')}` |  |  |  |" for r in missing
    )
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        if not existing.endswith("\n"):
            fh.write("\n")
        fh.write(extra + "\n")


def reference_payload(ws: Path) -> dict:
    data = load_manifest(ws)
    inventory = ws / INVENTORY_PATH
    mapping = ws / MAPPING_PATH
    return {
        "references": data.get("references", []),
        "updated_at": data.get("updated_at"),
        "inventory": {
            "path": INVENTORY_PATH,
            "exists": inventory.exists(),
            "content": inventory.read_text(encoding="utf-8", errors="replace")
            if inventory.exists() else "",
        },
        "mapping": {
            "path": MAPPING_PATH,
            "exists": mapping.exists(),
            "content": mapping.read_text(encoding="utf-8", errors="replace")
            if mapping.exists() else "",
        },
    }
