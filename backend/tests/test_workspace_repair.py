"""Regression test: legacy '.' / invalid workspace paths are repaired at startup."""

from __future__ import annotations

import uuid
from pathlib import Path

from app.db import db_session, init_db, repair_workspace_paths
from app.models import Project, now_ms


def _project(workspace_path: str, slug: str | None = None) -> str:
    init_db()
    slug = slug or f"repair-{uuid.uuid4().hex[:8]}"
    with db_session() as db:
        p = Project(
            name=f"Repair {slug}",
            slug=slug,
            status="draft",
            workspace_path=workspace_path,
        )
        db.add(p)
        db.commit()
        db.refresh(p)
        return p.id, slug


def test_dot_workspace_repaired_on_init(tmp_root):
    import os

    base = Path(os.environ["WORKSPACE_ROOT"])
    pid, slug = _project(".")
    init_db()
    with db_session() as db:
        p = db.query(Project).filter_by(id=pid).first()
        assert p.workspace_path != "."
        assert Path(p.workspace_path).is_absolute()
        assert Path(p.workspace_path).is_dir()
        assert Path(p.workspace_path).parent == base.resolve()
        assert Path(p.workspace_path).name == slug


def test_invalid_and_missing_paths_repaired(tmp_root):
    import os

    base = Path(os.environ["WORKSPACE_ROOT"])
    pid_rel, _ = _project("relative/path")
    init_db()
    # None path: create directly
    with db_session() as db:
        p = Project(name="NoneWS", slug=f"none-{uuid.uuid4().hex[:6]}", status="draft",
                    workspace_path=None)
        db.add(p)
        db.commit()
        db.refresh(p)
        pid_none = p.id
        slug_none = p.slug

    init_db()
    with db_session() as db:
        for pid in (pid_rel, pid_none):
            p = db.query(Project).filter_by(id=pid).first()
            assert p.workspace_path
            assert Path(p.workspace_path).is_absolute()
            assert Path(p.workspace_path).is_dir()
            assert Path(p.workspace_path).parent == base.resolve()


def test_valid_path_untouched(tmp_root, tmp_path):
    init_db()
    ws = tmp_path / "valid-ws"
    ws.mkdir()
    pid, slug = _project(str(ws))
    before = None
    with db_session() as db:
        before = db.query(Project).filter_by(id=pid).first().workspace_path
    init_db()
    with db_session() as db:
        after = db.query(Project).filter_by(id=pid).first().workspace_path
    assert after == before == str(ws)


def test_repair_function_returns_count(tmp_root):
    init_db()
    # Insert two invalid projects without triggering the startup migration.
    with db_session() as db:
        for i in range(2):
            db.add(Project(name=f"Dot{i}", slug=f"dotcnt-{uuid.uuid4().hex[:6]}",
                           status="draft", workspace_path="."))
        db.commit()
    n = repair_workspace_paths()
    assert n >= 2
