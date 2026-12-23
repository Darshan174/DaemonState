from __future__ import annotations

import sqlite3
from pathlib import Path


def test_d1_waitlist_migration_preserves_email_only_rows():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "frontend"
        / "migrations"
        / "0001_waitlist_tracking.sql"
    )
    database = sqlite3.connect(":memory:")
    try:
        database.executescript("""
            CREATE TABLE waitlist_signups (
              id TEXT PRIMARY KEY,
              email TEXT NOT NULL UNIQUE COLLATE NOCASE,
              source TEXT NOT NULL DEFAULT 'landing',
              created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX ix_waitlist_signups_created_at
              ON waitlist_signups (created_at);
            INSERT INTO waitlist_signups (id, email, source, created_at)
              VALUES ('signup-1', 'Builder@Example.com', 'landing', '2026-08-01 10:00:00');
        """)

        database.executescript(migration_path.read_text(encoding="utf-8"))

        columns = {
            row[1]
            for row in database.execute("PRAGMA table_info(waitlist_signups)")
        }
        assert {
            "email",
            "referrer",
            "utm_source",
            "status",
            "consent_at",
            "email_sync_status",
            "updated_at",
        } <= columns
    finally:
        database.close()


async def test_waitlist_endpoint_is_detached_from_api_router(client):
    from app.main import app

    assert not any(
        getattr(route, "path", "") == "/api/waitlist" for route in app.routes
    )
    response = await client.post(
        "/api/waitlist",
        json={"email": "builder@example.com"},
    )
    assert response.status_code in {404, 405}
