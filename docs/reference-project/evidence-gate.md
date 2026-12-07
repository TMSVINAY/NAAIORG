# Reference Delivery — Evidence Gate

**Project:** Beacon Reference App  
**Defined:** before intake  
**Rule:** the reference delivery is **PASS** only when every gate below has reproducible evidence. A missing artifact, a skipped test, or a prose-only claim is a **FAIL**.

## Gate G1 — Intake is real and traceable

Pass when all of the following are true:

- The project exists with status `analysis` after submission.
- At least one requirement document is stored and extracts successfully.
- At least one project phase is visible through `/api/projects/{id}/phases`.
- The project workspace contains the uploaded requirement and extracted text.
- The workspace is `workspace/beacon-reference-app`.

Evidence:

```text
project id, status, workspace_path
GET /api/projects/{id}
GET /api/projects/{id}/documents
GET /api/projects/{id}/phases
```

## Gate G2 — Source exists and is inspectable

Pass only if these non-empty files exist:

```text
backend/app/main.py
backend/app/db.py
backend/app/models.py
backend/app/auth.py
backend/app/seed.py
frontend/index.html
frontend/login.html
frontend/app.js
frontend/styles.css
tests/test_api.py
testing/e2e.py
Dockerfile
docker-compose.yml
.env.example
README.md
reports/evidence.md
```

Fail on placeholder-only files, TODO-only handlers, empty modules, or a report that describes files that do not exist.

## Gate G3 — Automated tests pass

Run from the project root:

```bash
python -m pytest -q
```

Pass when:

- the command exits `0`;
- at least 8 tests run;
- the suite covers health, unauthenticated access, wrong-password rejection, login, create/read/update/delete, logout invalidation, and cross-user note isolation;
- the captured output is stored in `reports/evidence.md`.

## Gate G4 — Authenticated live HTTP E2E passes

Start the application and run the real E2E script against it:

```bash
python testing/e2e.py --base-url http://127.0.0.1:8080
```

Pass when the script exits `0` and verifies all of this over real HTTP:

1. `GET /health` returns `200`.
2. `GET /api/notes` without a session returns `401`.
3. Wrong credentials return `401`.
4. Valid login returns `200` and sets an HttpOnly session cookie.
5. Authenticated create, list, update and delete all succeed.
6. A second user cannot read the first user's note.
7. Logout succeeds and the old cookie no longer works (`401`).

The raw script output must be linked from `reports/evidence.md`.

## Gate G5 — Docker starts and survives a restart

Run:

```bash
docker compose config
docker compose up --build -d
docker compose ps
curl -fsS http://127.0.0.1:8080/health
```

Pass when:

- `docker compose config` exits `0`;
- the stack builds and starts;
- the service is healthy;
- `GET /health` returns `200` from the host;
- login and note creation work through the published port;
- after `docker compose restart`, the service is healthy and the note still exists;
- `docker compose down` does **not** delete the named volume;
- logs show no unhandled startup exception.

Record the real command output and container status in `reports/evidence.md`. An image build alone is not acceptance.

## Gate G6 — Evidence matrix is complete

`reports/evidence.md` must contain one row per acceptance criterion:

| Requirement | Artifact | Test / command | Result |
| --- | --- | --- | --- |

Every `PASS` must link to a file, a command, or captured output. Prose claims without evidence are ignored. `reports/delivery-report.md` must state the final verdict and list any residual limitation.

## Automatic NO-GO

Return **NO-GO** if any of these occur:

- source files are missing or empty;
- `pytest` fails or is skipped;
- the live E2E script cannot authenticate;
- Docker does not start, is unhealthy, or loses data after restart;
- the evidence matrix has an unverified claim;
- `.env`, real credentials, or tokens are committed to the repository.
