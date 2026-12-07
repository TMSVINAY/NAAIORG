# Beacon Reference App — Requirement

## 1. Purpose

Build a deliberately small, production-shaped web application that proves the AI organisation can deliver one complete, verifiable vertical slice. This is a reference delivery, not a feature-rich product.

**Outcome:** an authenticated notes application that runs locally through Docker Compose, has real automated tests, and produces evidence for every acceptance criterion.

## 2. Fixed stack and constraints

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2, SQLite.
- **Frontend:** static HTML, CSS and vanilla JavaScript served by FastAPI. No Node build step and no separate frontend container.
- **Authentication:** server-side session stored in SQLite, delivered in an `HttpOnly`, `SameSite=Lax` cookie. Do **not** use JWT.
- **Passwords:** hashed with a salted password KDF from the Python standard library or a maintained dependency. Never store plaintext.
- **Deployment:** one Docker Compose service, non-root container, named volume for SQLite, health check, published on host port `8080`.
- **Repository:** greenfield, no GitHub repository required.
- **Secrets:** no real credentials in the repository. `.env` is ignored; `.env.example` contains placeholders only.
- **Scope:** no email, notifications, file uploads, roles beyond two seeded users, or external services.

## 3. Functional requirements

### FR-1 Health
`GET /health` returns HTTP `200` and JSON containing `{"status":"ok"}`.

### FR-2 Sign in
- `GET /login` serves a sign-in page.
- `POST /api/auth/login` accepts JSON `{ "email": "...", "password": "..." }`.
- Valid credentials return `200` and set an HttpOnly session cookie.
- Invalid credentials return `401` with a JSON error.
- Two users are seeded from environment variables:
  - `DEMO_EMAIL` / `DEMO_PASSWORD`
  - `OTHER_EMAIL` / `OTHER_PASSWORD`
- The seed is idempotent and runs at startup.

### FR-3 Protected notes API
All `/api/notes` endpoints require a valid session. Without one they return `401` JSON.

- `GET /api/notes` returns only the signed-in user's notes.
- `POST /api/notes` accepts `{ "title": "...", "body": "..." }`, validates non-empty title, and returns the created note.
- `PATCH /api/notes/{id}` updates title/body for the owner.
- `DELETE /api/notes/{id}` deletes the owner's note.
- Another user's note must return `404` (not `403`, to avoid leaking existence).

### FR-4 Sign out
`POST /api/auth/logout` invalidates the server-side session and clears the cookie. The old cookie must subsequently receive `401` from `/api/notes`.

### FR-5 Browser UI
- `/login` signs in and redirects to `/`.
- `/` shows only the signed-in user's notes, with create, edit and delete controls.
- The UI calls the JSON API with `credentials: "include"`.
- Signed-out visits to `/` redirect to `/login`.
- The interface must be usable at desktop and narrow widths.

## 4. Data model

- `users`: id, email (unique), password_hash, created_at.
- `sessions`: id, user_id, token_hash, expires_at, created_at.
- `notes`: id, user_id, title, body, created_at, updated_at.

Use foreign keys and indexes for email, session token hash, and notes by user.

## 5. Required files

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
reports/delivery-report.md
```

`testing/e2e.py` must accept `--base-url` and test the real HTTP surface, not import the application.

## 6. Acceptance criteria

1. Health endpoint returns `200`.
2. Unauthenticated notes access returns `401`.
3. Wrong password returns `401`.
4. Valid login creates a working HttpOnly session cookie.
5. A user can create, list, update and delete a note.
6. A second user cannot read the first user's note.
7. Logout invalidates the old session.
8. The automated test suite passes with at least 8 tests.
9. Docker Compose builds and starts; the service is healthy on port `8080`.
10. A note survives a container restart; the named volume is not deleted.
11. The requirement-to-evidence matrix links every acceptance criterion to real evidence.
12. No secret or real credential is committed.

## 7. Evidence gate

The complete pass/fail gate is defined in `docs/reference-project/evidence-gate.md`. It is authoritative: a missing artifact, failed command, skipped test, or prose-only claim is a failure. The release report must be generated from the evidence matrix, not from agent confidence.

## 8. Definition of done

The reference delivery is done only when all of the following are true:

- the source tree exists and is runnable;
- `python -m pytest -q` passes;
- `python testing/e2e.py --base-url http://127.0.0.1:8080` passes against the running service;
- `docker compose up --build -d` yields a healthy service and `/health` returns `200`;
- a note persists across `docker compose restart`;
- `reports/evidence.md` contains the real command results;
- `reports/delivery-report.md` gives a PASS/NO-GO verdict with residual risks.
