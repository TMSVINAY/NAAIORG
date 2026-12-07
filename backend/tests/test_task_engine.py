import pytest

from app.models import Project
from app.tasks.engine import create_task, ready_tasks, claim_execution, complete_execution, fail_execution


def test_task_dag_and_lock(db):
    p = Project(name="P", slug="p")
    db.add(p)
    db.commit()
    db.refresh(p)
    a = create_task(db, project_id=p.id, task_key="A", title="A")
    b = create_task(db, project_id=p.id, task_key="B", title="B", depends_on_keys=["A"])
    assert [t.task_key for t in ready_tasks(db, p.id)] == ["A"]
    exe = claim_execution(db, a, None, None)
    complete_execution(db, exe, "done")
    assert [t.task_key for t in ready_tasks(db, p.id)] == ["B"]
    exe2 = claim_execution(db, b, None, None)
    with pytest.raises(RuntimeError):
        claim_execution(db, b, None, None)
    fail_execution(db, exe2, "boom", retry=False)
    b2 = db.query(type(b)).filter_by(id=b.id).first()
    assert b2.status == "blocked"