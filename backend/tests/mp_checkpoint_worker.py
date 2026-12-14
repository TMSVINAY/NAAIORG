"""Worker process for the real multi-process checkpoint concurrency test.

Not a test module. Two of these run at once against one SQLite file and one
checkpoint root, both writing a checkpoint for the same execution. The unique
folder allocation must keep their folders separate.

Usage:
    python mp_checkpoint_worker.py prepare <db_path> <checkpoint_dir>
    python mp_checkpoint_worker.py write   <db_path> <checkpoint_dir> <start_epoch>
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

EXECUTION_ID = "exe_cp"
TASK_ID = "tsk_cp"
AGENT_ID = "agt_cp"
PROJECT_ID = "prj_cp"


def _configure(db_path: str, checkpoint_dir: str) -> None:
    os.environ["ORCH_DB_PATH"] = db_path
    os.environ["ORCH_CHECKPOINT_DIR"] = checkpoint_dir
    os.environ["ORCH_SECRET_KEY_PATH"] = str(Path(db_path).with_suffix(".key"))
    os.environ["ORCH_DISPATCH_ENABLED"] = "0"
    os.environ["ORCH_LOG_LEVEL"] = "ERROR"


def prepare(db_path: str, checkpoint_dir: str) -> int:
    _configure(db_path, checkpoint_dir)
    from app.db import db_session, init_db
    from app.models import Agent, Project, Task, TaskExecution

    init_db()
    ws = Path(checkpoint_dir).parent / "ws"
    (ws / "backend").mkdir(parents=True, exist_ok=True)
    (ws / "backend" / "app.py").write_text("x = 1\n", encoding="utf-8")

    with db_session() as db:
        project = Project(id=PROJECT_ID, name="CP", slug="cp",
                          status="development", workspace_path=str(ws.resolve()))
        agent = Agent(id=AGENT_ID, agent_key="backend-developer", name="BD")
        db.add_all([project, agent])
        db.commit()
        task = Task(id=TASK_ID, project_id=project.id, task_key="DEV-CP",
                    title="cp", type="development", phase="development",
                    status="in_progress", assigned_agent_id=agent.id)
        db.add(task)
        db.commit()
        exe = TaskExecution(id=EXECUTION_ID, task_id=task.id, agent_id=agent.id,
                            status="running", state="running",
                            instance_id="shared", ownership_epoch=1)
        db.add(exe)
        db.commit()
    print("PREPARED")
    return 0


def write(db_path: str, checkpoint_dir: str) -> int:
    start_at = float(sys.argv[4])
    delay = start_at - time.time()
    if delay > 0:
        time.sleep(delay)

    _configure(db_path, checkpoint_dir)
    from app.db import db_session
    from app.models import Agent, Project, Task, TaskExecution
    from app.orchestrator import checkpoints
    from app.orchestrator.checkpoints import CheckpointWriteRejected, save_checkpoint

    with db_session() as db:
        project = db.query(Project).filter_by(id=PROJECT_ID).one()
        agent = db.query(Agent).filter_by(id=AGENT_ID).one()
        task = db.query(Task).filter_by(id=TASK_ID).one()
        exe = db.query(TaskExecution).filter_by(id=EXECUTION_ID).one()
        try:
            row = save_checkpoint(
                db, execution=exe, task=task, project=project, agent=agent,
                owner_instance_id="shared", owner_epoch=1,
                workspace=str(Path(project.workspace_path)),
                kind="pre_session", grants=["backend/**"],
            )
            print(f"WROTE:seq={row.seq}:id={row.id}:folder={Path(row.manifest_path).parent.name}")
        except CheckpointWriteRejected as exc:
            print(f"REJECTED:{exc}")
        except Exception as exc:  # noqa: BLE001 - report and exit non-zero
            print(f"ERROR:{type(exc).__name__}:{exc}")
            raise
    return 0


def main() -> int:
    mode = sys.argv[1]
    db_path = sys.argv[2]
    checkpoint_dir = sys.argv[3]
    if mode == "prepare":
        return prepare(db_path, checkpoint_dir)
    if mode == "write":
        return write(db_path, checkpoint_dir)
    raise SystemExit(f"unknown mode {mode}")


if __name__ == "__main__":
    raise SystemExit(main())
