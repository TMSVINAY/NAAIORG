"""Worker process for the restart-recovery checkpoint test.

Not a test module. It runs in its own interpreter so the recovery really
happens in a new process against the database file the previous process wrote.

Usage:
    python m1_restart_worker.py prepare <db_path> <checkpoint_dir>
    python m1_restart_worker.py recover <db_path> <checkpoint_dir>
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def _configure(db_path: str, checkpoint_dir: str) -> None:
    os.environ["ORCH_DB_PATH"] = db_path
    os.environ["ORCH_CHECKPOINT_DIR"] = checkpoint_dir
    os.environ["ORCH_SECRET_KEY_PATH"] = str(Path(db_path).with_suffix(".key"))
    os.environ["ORCH_DISPATCH_ENABLED"] = "0"
    os.environ["ORCH_LOG_LEVEL"] = "ERROR"


def prepare(db_path: str, checkpoint_dir: str) -> int:
    from app.db import db_session, init_db
    from app.models import Agent, Project, Task, TaskExecution
    from app.orchestrator import checkpoints

    init_db()
    ws = Path(checkpoint_dir).parent / "ws"
    (ws / "backend").mkdir(parents=True, exist_ok=True)
    (ws / "backend" / "app.py").write_text("x = 1\n", encoding="utf-8")

    with db_session() as db:
        project = Project(id="prj_restart", name="Restart", slug="restart",
                          status="development", workspace_path=str(ws.resolve()))
        agent = Agent(id="agt_restart", agent_key="backend-developer", name="BD")
        db.add_all([project, agent])
        db.commit()
        task = Task(id="tsk_restart", project_id=project.id, task_key="DEV-RESTART",
                    title="restart", type="development", phase="development",
                    status="in_progress", assigned_agent_id=agent.id)
        db.add(task)
        db.commit()
        exe = TaskExecution(id="exe_restart", task_id=task.id, agent_id=agent.id,
                            status="running", state="running",
                            instance_id="inst_dead", ownership_epoch=4)
        db.add(exe)
        db.commit()
        row = checkpoints.save_checkpoint(
            db, execution=exe, task=task, project=project, agent=agent,
            owner_instance_id="inst_dead", owner_epoch=4,
            workspace=str(ws), kind="pre_session", grants=["backend/**"],
        )
        print(f"CKP={row.id}")
    return 0


def recover(db_path: str, checkpoint_dir: str) -> int:
    from app.db import db_session
    from app.orchestrator import service

    with db_session() as db:
        service.recover_on_boot(db)
        from app.models import TaskExecution, TaskStateTransition

        exe = db.query(TaskExecution).filter_by(id="exe_restart").one()
        last = (db.query(TaskStateTransition)
                .filter_by(execution_id="exe_restart")
                .order_by(TaskStateTransition.created_at.desc())
                .first())
        print(f"STATE={exe.state}")
        print(f"CHECKPOINT_STATE={exe.checkpoint_state}")
        print(f"REASON={last.reason_code}")
        print(f"DECISION={last.detail.get('resume_decision')}")
        print(f"CHECKPOINT_ID={last.detail.get('checkpoint_id')}")
    return 0


def main() -> int:
    mode, db_path, checkpoint_dir = sys.argv[1], sys.argv[2], sys.argv[3]
    _configure(db_path, checkpoint_dir)
    if mode == "prepare":
        return prepare(db_path, checkpoint_dir)
    if mode == "recover":
        return recover(db_path, checkpoint_dir)
    raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    raise SystemExit(main())
