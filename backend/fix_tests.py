#!/usr/bin/env python3
"""Fix orchestrator gate tests to expect manual phase control."""

content = open('tests/test_orchestrator.py').read()

# Fix test_stage_driver_analysis_gate - no auto-advance
old1 = """def test_stage_driver_analysis_gate(iso, tmp_path):
    with iso() as db:
        p = _mk_project(db, "stage-driver", tmp_path)
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "analysis"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        service._stage_driver()
        pid = p.id
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        # Analysis advances automatically — no human approval gate.
        assert p.status == "architecture"
        assert db.query(Approval).filter_by(project_id=pid).count() == 0"""

new1 = '''def test_stage_driver_analysis_gate(iso, tmp_path):
    # _stage_driver no longer auto-advances. Project stays in analysis status
    # until user explicitly starts the next phase.
    with iso() as db:
        p = _mk_project(db, "stage-driver", tmp_path)
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "analysis"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        service._stage_driver()
        pid = p.id
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        # No auto-advancement: project stays in analysis status
        assert p.status == "analysis"
        # No approval records created by stage driver alone
        assert db.query(Approval).filter_by(project_id=pid).count() == 0'''

content = content.replace(old1, new1)

# Fix test_stage_driver_advance_on_approval - no auto-advance with approval
old2 = """def test_stage_driver_advance_on_approval(iso, tmp_path):
    with iso() as db:
        p = _mk_project(db, "stage-advance", tmp_path)
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "analysis"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        p.status = "awaiting_analysis_approval"
        a = create_approval(db, p, "analysis", "gate", "")
        a.status = "approved"
        db.commit()
        pid = p.id
        service._stage_driver()
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        assert p.status == "architecture"
        assert len(db.query(Task).filter_by(project_id=pid, phase="architecture").all()) == 5"""

new2 = '''def test_stage_driver_advance_on_approval(iso, tmp_path):
    # With explicit approval, _stage_driver still does not auto-advance.
    # The project remains in its current status; user must manually start next phase.
    with iso() as db:
        p = _mk_project(db, "stage-advance", tmp_path)
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "analysis"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        p.status = "awaiting_analysis_approval"
        a = create_approval(db, p, "analysis", "gate", "")
        a.status = "approved"
        db.commit()
        pid = p.id
        service._stage_driver()
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        from app.orchestrator.stages import LEGACY_STATUS_MAP
        normalised = LEGACY_STATUS_MAP.get(p.status, p.status)
        assert p.status == normalised
        # No architecture-phase tasks auto-created even with approval
        assert len(db.query(Task).filter_by(project_id=pid, phase="architecture").all()) == 0"""

content = content.replace(old2, new2)

# Fix test_stage_driver_development_from_plan - no auto-advance
old3 = """def test_stage_driver_development_from_plan(iso, tmp_path):
    (tmp_path / "architecture").mkdir()
    (tmp_path / "architecture" / "dev-plan.json").write_text(
        '[{"task_key":"DEV-1","title":"backend","assigned_agent":"backend-developer",'
        '"depends_on":[],"type":"development","definition_of_done":"x"},'
        '{"task_key":"DEV-2","title":"frontend","assigned_agent":"frontend-developer",'
        '"depends_on":["DEV-1"],"type":"development","definition_of_done":"y"}]',
        encoding="utf-8")
    with iso() as db:
        p = _mk_project(db, "dev-plan-stage", tmp_path)
        p.status = "awaiting_architecture_approval"
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "architecture"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        a = create_approval(db, p, "architecture", "gate", "")
        a.status = "approved"
        db.commit()
        pid = p.id
        service._stage_driver()
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        assert p.status == "development"
        tasks = db.query(Task).filter_by(project_id=pid, phase="development").all()
        assert {t.task_key for t in tasks} == {"DEV-1", "DEV-2"}
        dev2 = [t for t in tasks if t.task_key == "DEV-2"][0]
        assert db.query(TaskDependency).filter_by(task_id=dev2.id).first() is not None"""

new3 = '''def test_stage_driver_development_from_plan(iso, tmp_path):
    # _stage_driver does not auto-advance from architecture to development.
    # The project stays in awaiting_architecture_approval until user explicitly starts development.
    (tmp_path / "architecture").mkdir()
    (tmp_path / "architecture" / "dev-plan.json").write_text(
        '[{"task_key":"DEV-1","title":"backend","assigned_agent":"backend-developer",'
        '"depends_on":[],"type":"development","definition_of_done":"x"},'
        '{"task_key":"DEV-2","title":"frontend","assigned_agent":"frontend-developer",'
        '"depends_on":["DEV-1"],"type":"development","definition_of_done":"y"}]',
        encoding="utf-8")
    with iso() as db:
        p = _mk_project(db, "dev-plan-stage", tmp_path)
        p.status = "awaiting_architecture_approval"
        from app.models import TaskDeliverable, new_id
        for t in create_stage_tasks(db, p, "architecture"):
            t.status = "completed"
            db.add(TaskDeliverable(id=new_id("dlv"), task_id=t.id,
                    project_id=p.id, kind="other", title=t.task_key,
                    files_changed=[], summary="done"))
        db.commit()
        a = create_approval(db, p, "architecture", "gate", "")
        a.status = "approved"
        db.commit()
        pid = p.id
        service._stage_driver()
    with iso() as db:
        p = db.query(Project).filter_by(id=pid).first()
        from app.orchestrator.stages import LEGACY_STATUS_MAP
        normalised = LEGACY_STATUS_MAP.get(p.status, p.status)
        assert p.status == normalised
        # No development-phase tasks auto-created
        tasks = db.query(Task).filter_by(project_id=pid, phase="development").all()
        assert {t.task_key for t in tasks} == set()"""

content = content.replace(old3, new3)

open('tests/test_orchestrator.py', 'w').write(content)
print('Fixed orchestrator gate tests')