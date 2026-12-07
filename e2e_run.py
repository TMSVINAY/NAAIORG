"""E2E driver: acts as the CEO's automation for the live end-to-end validation run.

Creates a real project, uploads the requirement document, submits it, then monitors the
organisation: answers clarification questions (explicit CEO answers), approves gates, and
reports stage progression until completion or timeout.

Usage:  .venv\\Scripts\\python.exe e2e_run.py [--timeout 3600] [--approve-all]
Exit 0 = project reached `completed`; exit 1 = timed out / failed (details printed).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows console safety

BASE = "http://127.0.0.1:8000"
REPO = Path(__file__).resolve().parent
TARGET_DIR = REPO / "workspace" / "e2e"
REQ_DOC = REPO / "docs" / "e2e" / "tracklite-requirement.md"

# Explicit CEO answers for the known open questions in the sample requirement.
CEO_ANSWERS = [
    ("csv", "Include only the raw expense rows in the CSV export. "
            "No category breakdown columns are required."),
    ("cli", "A browser UI is preferred for v1 over a plain CLI. "
            "Keep it local (single user, localhost) as specified."),
]

last_print = {"ts": 0.0}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--approve-all", action="store_true", default=True)
    ap.add_argument("--poll", type=float, default=5.0)
    args = ap.parse_args()

    c = httpx.Client(base_url=BASE, timeout=30.0)
    t0 = time.time()

    r = c.get("/api/health")
    r.raise_for_status()
    log(f"backend healthy: {r.json()}")

    # 1. create project
    slug = "tracklite-expense-tracker"
    body = {
        "name": "TrackLite Expense Tracker",
        "description": "Local-first personal expense tracker (E2E validation run).",
        "priority": "high",
        "target_directory": str(TARGET_DIR),
    }
    r = c.post("/api/projects", json=body)
    if r.status_code == 409 or (r.status_code == 400 and "slug" in r.text.lower()):
        # already exists from a previous run -> find it
        projects = c.get("/api/projects").json()
        project = next((p for p in projects if p["slug"] == slug), None)
        if project is None:
            log(f"create failed and not found: {r.status_code} {r.text[:300]}")
            return 1
        log(f"reusing existing project {project['id']} (status={project.get('effective_status')})")
    elif r.status_code >= 400:
        log(f"create failed: {r.status_code} {r.text[:500]}")
        return 1
    else:
        project = r.json()
        log(f"created project {project['id']} workspace={project.get('workspace_path')}")

    pid = project["id"]

    # 2. upload requirement document (skip if already submitted)
    docs = c.get(f"/api/projects/{pid}/documents").json()
    if not docs:
        with REQ_DOC.open("rb") as f:
            r = c.post(f"/api/projects/{pid}/documents",
                       files=[("files", (REQ_DOC.name, f, "text/markdown"))])
        if r.status_code >= 400:
            log(f"upload failed: {r.status_code} {r.text[:500]}")
            return 1
        log(f"uploaded requirement doc: {json.dumps(r.json())[:300]}")
    else:
        log(f"{len(docs)} document(s) already uploaded")

    # 3. submit
    proj = c.get(f"/api/projects/{pid}").json()
    if proj.get("status") in ("awaiting_requirements", "draft"):
        r = c.post(f"/api/projects/{pid}/submit")
        if r.status_code >= 400:
            log(f"submit failed: {r.status_code} {r.text[:500]}")
            return 1
        log("submitted -> analysis stage started")
    else:
        log(f"already submitted (status={proj.get('status')})")

    # 4. monitor loop
    last_status = None
    last_counts = None
    answered: set[str] = set()
    approved: set[str] = set()

    while time.time() - t0 < args.timeout:
        time.sleep(args.poll)
        try:
            proj = c.get(f"/api/projects/{pid}").json()
        except Exception as e:  # noqa: BLE001
            log(f"poll error: {e}")
            continue

        status = proj.get("effective_status") or proj.get("status")
        if status != last_status:
            log(f"STATUS: {last_status} -> {status}  (progress={proj.get('progress_pct')}%)")
            last_status = status

        counts = proj.get("stage_counts") or proj.get("stages")
        if counts != last_counts:
            last_counts = counts

        # answer open questions
        for q in c.get("/api/questions", params={"status": "open"}).json():
            key = q["id"]
            if key in answered:
                continue
            text = (q.get("question") or "").lower()
            answer = None
            for needle, a in CEO_ANSWERS:
                if needle in text:
                    answer = a
                    break
            if answer is None:
                answer = ("E2E default: use your professional judgement and record the "
                          "assumption in the SRS under Assumptions.")
            log(f"ANSWERING question: {q.get('question')[:120]!r}")
            rr = c.post(f"/api/questions/{key}/answer",
                        json={"answer": answer, "answered_by": "ceo-e2e"})
            if rr.status_code >= 400:
                log(f"  answer failed: {rr.status_code} {rr.text[:200]}")
            else:
                answered.add(key)

        # approve pending gates
        for a in c.get("/api/approvals", params={"status": "pending"}).json():
            key = a["id"]
            if key in approved:
                continue
            log(f"APPROVING [{a.get('kind')}]: {a.get('title')[:120]!r}")
            rr = c.post(f"/api/approvals/{key}/decide",
                        json={"decision": "approved",
                              "note": "Approved by CEO via E2E driver.",
                              "decided_by": "ceo-e2e"})
            if rr.status_code >= 400:
                log(f"  approve failed: {rr.status_code} {rr.text[:200]}")
            else:
                approved.add(key)

        # surface failures
        tasks = c.get("/api/tasks", params={"project_id": pid}).json()
        failed = [t for t in tasks if t.get("status") == "failed"]
        blocked = [t for t in tasks if t.get("status") == "blocked"]
        done = [t for t in tasks if t.get("status") == "completed"]
        if time.time() - last_print["ts"] > 30:
            last_print["ts"] = time.time()
            log(f"tasks: {len(done)}/{len(tasks)} done, {len(blocked)} blocked, "
                f"{len(failed)} failed | approvals answered={len(answered)} "
                f"approved={len(approved)}")

        if status == "completed":
            log("PROJECT COMPLETED")
            deliv = c.get(f"/api/projects/{pid}/deliverables").json()
            log(f"deliverables: {json.dumps(deliv, indent=1)[:3000]}")
            return 0
        if status == "failed":
            log("PROJECT FAILED")
            return 1

    log(f"TIMEOUT after {args.timeout}s at status={last_status}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
