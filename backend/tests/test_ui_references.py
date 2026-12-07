"""UI reference image extraction, preservation and analysis-policy tests."""

from __future__ import annotations

import io
import json
import struct
import uuid
import zipfile
import zlib
from pathlib import Path

from app.db import db_session
from app.intake.ui_references import list_reference_images
from app.models import Agent, Project, Task, new_id
from app.orchestrator.prompts import build_task_packet


def _png(colour: tuple[int, int, int] = (0, 0, 255)) -> bytes:
    """Build a valid 1x1 PNG without depending on Pillow."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    raw = b"\x00" + bytes(colour) + b"\xff"
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def _project(client, tmp_root: Path, name: str = "UI Reference") -> tuple[str, Path]:
    unique = uuid.uuid4().hex[:8]
    r = client.post("/api/projects", json={
        "name": f"{name} {unique}",
        "target_directory": str(tmp_root / f"ui-ref-{unique}"),
    })
    assert r.status_code == 201, r.text
    body = r.json()
    return body["id"], Path(body["workspace_path"])


def _upload(client, pid: str, filename: str, raw: bytes, content_type: str):
    return client.post(f"/api/projects/{pid}/documents",
                       files={"files": (filename, raw, content_type)})


def test_uploaded_image_is_preserved_and_inventoried(client, tmp_root):
    pid, ws = _project(client, tmp_root)
    png = _png()

    r = _upload(client, pid, "login-screen.png", png, "image/png")
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["ui_references"], body
    rel = body["ui_references"][0]
    assert rel.startswith("requirements/images/uploads/")
    assert (ws / rel).read_bytes() == png, "original image must be preserved byte-identically"

    # Images are registered as UI references, not requirement documents.
    result = body["results"][0]
    assert result["kind"] == "ui_reference"
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert not any(d["path"] == rel for d in docs), "images must not be listed as requirement docs"

    # Manifest + generated deliverables.
    manifest = json.loads((ws / "requirements/images/references.json").read_text(encoding="utf-8"))
    assert len(manifest["references"]) == 1
    assert manifest["references"][0]["id"] == "R-01"
    assert manifest["references"][0]["origin"] == "uploaded"
    inventory = (ws / "requirements/ui-reference-inventory.md").read_text(encoding="utf-8")
    mapping = (ws / "requirements/ui-reference-map.md").read_text(encoding="utf-8")
    assert "R-01" in inventory and rel in inventory
    assert rel in mapping
    assert "not decorative" in inventory.lower() or "not decorative" in mapping.lower()

    # API payload + file serving.
    ui = client.get(f"/api/projects/{pid}/ui-references").json()
    assert ui["references"][0]["path"] == rel
    assert ui["inventory"]["exists"] is True and "R-01" in ui["inventory"]["content"]
    assert ui["mapping"]["exists"] is True and rel in ui["mapping"]["content"]

    served = client.get(f"/api/projects/{pid}/ui-reference-file", params={"path": rel})
    assert served.status_code == 200
    assert served.content == png

    # Paths outside requirements/ (or non-images) are refused.
    for bad in ("../AGENTS.md", "../../etc/passwd", "requirements/does-not-exist.png"):
        assert client.get(
            f"/api/projects/{pid}/ui-reference-file", params={"path": bad}
        ).status_code in (403, 404)


def test_docx_embedded_images_are_extracted(client, tmp_root):
    from docx import Document

    doc = Document()
    doc.add_paragraph("UI specification with an embedded mockup")
    doc.add_picture(io.BytesIO(_png((10, 200, 30))))
    buf = io.BytesIO()
    doc.save(buf)

    pid, ws = _project(client, tmp_root)
    r = _upload(
        client, pid, "design-spec.docx", buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ui_references"], body
    rel = body["ui_references"][0]
    assert rel.startswith("requirements/images/design-spec/")
    assert (ws / rel).is_file()
    extracted = list((ws / "requirements/images/design-spec").iterdir())
    assert any(p.suffix.lower() == ".png" for p in extracted)

    manifest = json.loads((ws / "requirements/images/references.json").read_text(encoding="utf-8"))
    assert manifest["references"][0]["origin"] == "embedded"
    assert "design-spec" in manifest["references"][0]["source"]


def test_rescan_is_idempotent_and_discovers_new_images(client, tmp_root):
    pid, ws = _project(client, tmp_root)
    assert _upload(client, pid, "dashboard.png", _png(), "image/png").status_code == 200

    first = client.get(f"/api/projects/{pid}/ui-references").json()
    assert len(first["references"]) == 1

    rescan = client.post(f"/api/projects/{pid}/ui-references/rescan")
    assert rescan.status_code == 200
    assert len(rescan.json()["references"]) == 1, "rescan must not duplicate preserved images"

    # An image dropped into the workspace is discovered on the next scan.
    (ws / "requirements/images").mkdir(parents=True, exist_ok=True)
    (ws / "requirements/images/manual-wireframe.png").write_bytes(_png((1, 2, 3)))
    after = client.post(f"/api/projects/{pid}/ui-references/rescan").json()
    assert any(ref["path"].endswith("manual-wireframe.png") for ref in after["references"])
    assert len(after["references"]) == 2


def test_original_images_are_never_overwritten(client, tmp_root):
    pid, ws = _project(client, tmp_root)
    first_png = _png((0, 0, 255))
    second_png = _png((255, 0, 0))
    assert _upload(client, pid, "screen.png", first_png, "image/png").status_code == 200
    assert _upload(client, pid, "screen.png", second_png, "image/png").status_code == 200

    files = sorted(list_reference_images(ws))
    assert len(files) == 2
    payloads = {p.read_bytes() for p in files}
    assert payloads == {first_png, second_png}


def test_task_packet_and_agents_md_enforce_ui_reference_policy(client, tmp_root):
    pid, ws = _project(client, tmp_root)
    assert _upload(client, pid, "checkout-mockup.png", _png(), "image/png").status_code == 200

    with db_session() as db:
        project = db.query(Project).filter_by(id=pid).first()
        agent = db.query(Agent).filter_by(agent_key="frontend-developer").first()
        assert agent is not None
        task = Task(id=new_id("tsk"), project_id=pid, task_key="DEV-1",
                    title="Build the checkout page", status="backlog",
                    type="development", phase="development")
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

    pid, ws = _project(client, tmp_root)
    r = _upload(
        client, pid, "plain.docx", buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert r.status_code == 200, r.text
    assert r.json()["ui_references"] == []
    assert not (ws / "requirements/images/references.json").exists()
    assert zipfile.is_zipfile(io.BytesIO(buf.getvalue()))
