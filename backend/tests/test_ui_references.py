"""UI reference discovery tests (GitHub repository is the source of truth).

The legacy project-document upload endpoint was removed; these tests verify
that removal and that repository/workspace discovery, rescan idempotency,
DOCX/PDF extraction, and the agent policy still work.
"""

from __future__ import annotations

import io
import json
import struct
import uuid
import zipfile
import zlib
from pathlib import Path

from app.db import db_session
from app.intake.ui_references import (
    extract_embedded_images,
    list_reference_images,
    scan_workspace_references,
    sync_references,
)
from app.models import Agent, Project, Task, new_id
from app.orchestrator.prompts import build_task_packet


def _png(colour: tuple[int, int, int] = (0, 0, 255)) -> bytes:
    """Build a valid 1x1 PNG without depending on Pillow."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    raw = b"\x00" + bytes(colour) + b"\xff"
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _project(client, tmp_root: Path, name: str = "UI Reference") -> tuple[str, Path]:
    unique = uuid.uuid4().hex[:8]
    r = client.post(
        "/api/projects",
        json={
            "name": f"{name} {unique}",
            "target_directory": str(tmp_root / f"ui-ref-{unique}"),
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    return body["id"], Path(body["workspace_path"])


def test_upload_endpoint_is_removed(client, tmp_root):
    """The legacy POST /api/projects/{id}/documents endpoint must be 404."""
    pid, _ws = _project(client, tmp_root)
    r = client.post(
        f"/api/projects/{pid}/documents",
        files={"files": ("login-screen.png", _png(), "image/png")},
    )
    assert r.status_code == 404, r.text
    assert not r.json().get("ui_references")


def test_repository_images_are_discovered_and_served(client, tmp_root):
    """Images placed in the cloned repo/workspace are discovered by rescan,
    inventoried, and served read-only; paths outside the workspace are refused."""
    pid, ws = _project(client, tmp_root)
    png = _png()
    (ws / "repo" / "docs").mkdir(parents=True, exist_ok=True)
    (ws / "repo" / "docs" / "login-screen.png").write_bytes(png)

    rescan = client.post(f"/api/projects/{pid}/ui-references/rescan")
    assert rescan.status_code == 200, rescan.text
    body = rescan.json()
    assert body["references"], body
    rel = body["references"][0]["path"]
    assert (ws / rel).read_bytes() == png

    manifest = json.loads((ws / "requirements/images/references.json").read_text(encoding="utf-8"))
    assert len(manifest["references"]) == 1
    assert manifest["references"][0]["id"] == "R-01"
    assert manifest["references"][0]["origin"] in ("repository", "workspace")
    inventory = (ws / "requirements/ui-reference-inventory.md").read_text(encoding="utf-8")
    mapping = (ws / "requirements/ui-reference-map.md").read_text(encoding="utf-8")
    assert "R-01" in inventory and rel in inventory
    assert rel in mapping
    assert "not decorative" in inventory.lower() or "not decorative" in mapping.lower()

    ui = client.get(f"/api/projects/{pid}/ui-references").json()
    assert ui["references"][0]["path"] == rel
    assert ui["inventory"]["exists"] is True and "R-01" in ui["inventory"]["content"]
    assert ui["mapping"]["exists"] is True and rel in ui["mapping"]["content"]

    served = client.get(f"/api/projects/{pid}/ui-reference-file", params={"path": rel})
    assert served.status_code == 200
    assert served.content == png

    for bad in ("../AGENTS.md", "../../etc/passwd", "requirements/does-not-exist.png"):
        assert client.get(
            f"/api/projects/{pid}/ui-reference-file", params={"path": bad}
        ).status_code in (403, 404)


def test_docx_embedded_images_are_extracted_from_workspace(tmp_path):
    """A DOCX present in the workspace has its embedded images extracted by scan."""
    from docx import Document

    doc = Document()
    doc.add_paragraph("UI specification with an embedded mockup")
    doc.add_picture(io.BytesIO(_png((10, 200, 30))))
    buf = io.BytesIO()
    doc.save(buf)

    ws = tmp_path / "ws"
    (ws / "repo" / "docs").mkdir(parents=True)
    (ws / "repo" / "docs" / "design-spec.docx").write_bytes(buf.getvalue())

    items = scan_workspace_references(ws)
    embedded = [i for i in items if i["origin"] == "embedded"]
    assert embedded, items
    rel = embedded[0]["path"]
    assert rel.startswith("requirements/images/design-spec/")
    assert (ws / rel).is_file()
    extracted = list((ws / "requirements/images/design-spec").iterdir())
    assert any(p.suffix.lower() == ".png" for p in extracted)

    sync_references(ws, items)
    manifest = json.loads((ws / "requirements/images/references.json").read_text(encoding="utf-8"))
    assert any(r["origin"] == "embedded" for r in manifest["references"])
    assert any("design-spec" in r["source"] for r in manifest["references"])


def test_extract_embedded_images_unit(tmp_path):
    """extract_embedded_images handles DOCX with and without images."""
    from docx import Document

    doc = Document()
    doc.add_picture(io.BytesIO(_png((1, 2, 3))))
    buf = io.BytesIO()
    doc.save(buf)
    out = extract_embedded_images("spec.docx", buf.getvalue(), tmp_path)
    assert out and out[0]["origin"] == "embedded"

    plain = Document()
    plain.add_paragraph("no images")
    buf2 = io.BytesIO()
    plain.save(buf2)
    # Already-extracted stem returns [] by design; use a fresh stem/ws.
    ws2 = tmp_path / "ws2"
    ws2.mkdir()
    assert extract_embedded_images("plain.docx", buf2.getvalue(), ws2) == []


def test_rescan_is_idempotent_and_discovers_new_images(client, tmp_root):
    pid, ws = _project(client, tmp_root)
    (ws / "requirements/images").mkdir(parents=True, exist_ok=True)
    (ws / "requirements/images/dashboard.png").write_bytes(_png())

    first = client.post(f"/api/projects/{pid}/ui-references/rescan").json()
    assert len(first["references"]) == 1

    rescan = client.post(f"/api/projects/{pid}/ui-references/rescan")
    assert rescan.status_code == 200
    assert len(rescan.json()["references"]) == 1, "rescan must not duplicate preserved images"

    (ws / "requirements/images/manual-wireframe.png").write_bytes(_png((1, 2, 3)))
    after = client.post(f"/api/projects/{pid}/ui-references/rescan").json()
    assert any(ref["path"].endswith("manual-wireframe.png") for ref in after["references"])
    assert len(after["references"]) == 2


def test_original_images_are_never_overwritten(tmp_path):
    """Two different images with the same name in different repo locations are
    both preserved; extraction never overwrites an existing file."""
    ws = tmp_path / "ws"
    (ws / "requirements/images").mkdir(parents=True)
    first_png = _png((0, 0, 255))
    second_png = _png((255, 0, 0))
    (ws / "requirements/images/screen.png").write_bytes(first_png)
    (ws / "repo/docs").mkdir(parents=True)
    (ws / "repo/docs/screen.png").write_bytes(second_png)

    items = scan_workspace_references(ws)
    sync_references(ws, items)
    files = sorted(list_reference_images(ws))
    # Both originals survive on disk.
    assert (ws / "requirements/images/screen.png").read_bytes() == first_png
    assert (ws / "repo/docs/screen.png").read_bytes() == second_png
    payloads = {p.read_bytes() for p in files}
    assert first_png in payloads


def test_task_packet_and_agents_md_enforce_ui_reference_policy(client, tmp_root):
    pid, ws = _project(client, tmp_root)
    (ws / "requirements/images").mkdir(parents=True, exist_ok=True)
    target_dir = ws / "requirements/images/uploads"
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "checkout-mockup.png").write_bytes(_png())
    assert client.post(f"/api/projects/{pid}/ui-references/rescan").status_code == 200

    with db_session() as db:
        project = db.query(Project).filter_by(id=pid).first()
        agent = db.query(Agent).filter_by(agent_key="frontend-developer").first()
        assert agent is not None
        task = Task(
            id=new_id("tsk"), project_id=pid, task_key="DEV-1",
            title="Build the checkout page", status="backlog",
            type="development", phase="development",
        )
        db.add(task)
        db.commit()
        packet = build_task_packet(db, task, project, agent)

    assert "UI REFERENCE IMAGES" in packet
    assert "requirements/images/uploads/checkout-mockup.png" in packet
    assert "not decorations" in packet
    assert "Image-to-Page Mapping" in packet

    agents_md = (ws / "AGENTS.md").read_text(encoding="utf-8")
    assert "UI reference images (mandatory)" in agents_md
    assert "not decorative attachments" in agents_md
    assert "generic template" in agents_md


def test_docx_without_images_creates_no_references(client, tmp_root):
    from docx import Document

    doc = Document()
    doc.add_paragraph("Plain written requirements only")
    buf = io.BytesIO()
    doc.save(buf)
    assert zipfile.is_zipfile(io.BytesIO(buf.getvalue()))

    pid, ws = _project(client, tmp_root)
    (ws / "repo/docs").mkdir(parents=True, exist_ok=True)
    (ws / "repo/docs/plain.docx").write_bytes(buf.getvalue())
    r = client.post(f"/api/projects/{pid}/ui-references/rescan")
    assert r.status_code == 200, r.text
    assert r.json()["references"] == []
    # references.json is only written when there is at least one reference;
    # an empty rescan must not fabricate one. (The workspace skeleton may
    # create an empty references dir, but no manifest entries.)
    manifest = ws / "requirements/images/references.json"
    if manifest.exists():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        assert data.get("references") in ([], None)