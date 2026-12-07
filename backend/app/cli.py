"""Local operator CLI.

This module is intentionally local-only: it works by opening the configured
SQLite database directly, so it must be run on the machine that holds the
database file. It is the supported recovery path when the CEO cannot sign in.

Usage (from ``backend/``)::

    python -m app.cli reset-password --email ceo@local
    python -m app.cli reset-password --email ceo@local --password 'new-password'
"""

from __future__ import annotations

import argparse
import secrets
import sys
from typing import Optional


def reset_password(email: str, password: Optional[str] = None) -> dict:
    """Reset a user's password and revoke their sessions.

    Returns the new password so the caller can display it once. The password is
    never written to the database in plaintext.
    """
    from .audit.service import audit
    from .auth.service import (
        get_user_by_email,
        normalize_email,
        revoke_all_sessions,
        set_password,
    )
    from .db import db_session, init_db

    normalized = normalize_email(email)
    if not normalized:
        raise ValueError("email is required")

    init_db()
    with db_session() as db:
        user = get_user_by_email(db, normalized)
        if user is None:
            raise LookupError(f"user not found: {normalized}")

        new_password = password or secrets.token_urlsafe(24)
        set_password(db, user, new_password)
        revoked = revoke_all_sessions(db, user.id)
        audit(
            db,
            "auth.password_reset_local",
            actor_type="system",
            actor_id="local-cli",
            entity_type="user",
            entity_id=user.id,
            after={"email": user.email, "sessions_revoked": revoked},
            commit=True,
        )
        return {
            "email": user.email,
            "role": user.role,
            "password": new_password,
            "generated": password is None,
            "sessions_revoked": revoked,
        }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Local operator commands for the orchestrator database.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    reset = sub.add_parser(
        "reset-password",
        help="Reset a user's password and revoke their active sessions.",
    )
    reset.add_argument("--email", required=True, help="Account email to recover.")
    reset.add_argument(
        "--password",
        help="New password. Omit to generate a strong random password.",
    )

    args = parser.parse_args(argv)

    if args.command == "reset-password":
        try:
            result = reset_password(args.email, args.password)
        except LookupError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2

        print(f"Password reset for {result['email']} ({result['role']}).")
        print(f"Sessions revoked: {result['sessions_revoked']}")
        if result["generated"]:
            print("Generated password (shown once):")
        else:
            print("New password:")
        print(result["password"])
        print("Change it after signing in. If login throttling is active, wait 5 minutes or restart the server.")
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
