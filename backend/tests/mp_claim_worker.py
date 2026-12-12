"""Worker process for the real multi-process M1 tests.

Not a test module (the name does not start with ``test_``). It runs in its own
interpreter against a shared SQLite file, so the contention is real: two
operating-system processes, two engines, one database.

Usage:
    python mp_claim_worker.py prepare <db_path>
    python mp_claim_worker.py claim   <db_path> <start_epoch>
    python mp_claim_worker.py lease   <db_path> <start_epoch>
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

TASK_ID = "tsk_mp"
AGENT_ID = "agt_mp"


def _configure(db_path: str) -> None:
    os.environ["ORCH_DB_PATH"] = db_path
    os.environ["ORCH_SECRET_KEY_PATH"] = str(Path(db_path).with_suffix(".key"))
    os.environ["ORCH_DISPATCH_ENABLED"] = "0"
    os.environ["ORCH_LOG_LEVEL"] = "ERROR"


def main() -> int:
    mode = sys.argv[1]
    db_path = sys.argv[2]
    _configure(db_path)

    from app.db import db_session, init_db

    if mode == "prepare":
        init_db()
        from app.models import Agent, Project, Task

        with db_session() as db:
            db.add(Project(id="prj_mp", name="MP", slug="mp"))
            db.add(Agent(id=AGENT_ID, agent_key="backend-developer", name="BD"))
            db.commit()
            db.add(Task(id=TASK_ID, project_id="prj_mp", task_key="MP-1", title="mp",
                        status="backlog", assigned_agent_id=AGENT_ID))
            db.commit()
        print("PREPARED")
        return 0

    start_at = float(sys.argv[3])
    delay = start_at - time.time()
    if delay > 0:
        time.sleep(delay)

    if mode == "lease":
        from app.orchestrator import lease

        with db_session() as db:
            won = lease.acquire(db, instance_id=f"mp_{os.getpid()}", ttl_s=60)
        print("WON" if won else "LOST")
        return 0

    from app.models import Task
    from app.tasks.engine import claim_execution

    with db_session() as db:
        task = db.query(Task).filter_by(id=TASK_ID).first()
        try:
            exe = claim_execution(db, task, AGENT_ID, None,
                                  instance_id=f"mp_{os.getpid()}")
        except Exception as exc:  # noqa: BLE001 - the loser reports why
            print(f"LOST:{type(exc).__name__}")
            return 0
        print(f"WON:{exe.id}")
        # Keep the row while the other process tries, so the outcome is not
        # decided by timing alone.
        time.sleep(0.7)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
