"""One account per person (Don, Nov 30).

Portal access hangs off the person record: admin_users.surgeon_id points at
surgeons.id. Additive only. Existing accounts are linked by the one-time
script server/scripts/merge_person_accounts.py, not here.
"""

from sqlalchemy import text

from .database import engine


def run_migration() -> None:
    with engine.begin() as conn:
        conn.execute(text(
            "ALTER TABLE admin_users ADD COLUMN IF NOT EXISTS surgeon_id INTEGER REFERENCES surgeons(id)"
        ))
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_admin_users_surgeon_id "
            "ON admin_users (surgeon_id) WHERE surgeon_id IS NOT NULL"
        ))
