"""One-time merge: one account per person (Don, Nov 30).

Every portal login (admin_users row) is tied to exactly one person record
(surgeons table) through admin_users.surgeon_id:

  * a login whose email (or unique phone) matches a person is linked to that person;
  * a login with no person gets a new person record marked "office" (no clinical
    schedule, never on rosters);
  * --fold FROM:TO moves everything a duplicate login did (approvals, meetings,
    audit rows) onto the person's main login, then switches the duplicate off;
  * a linked person who is switched off while their login is active is switched
    back on (hidden non-physicians become "office");
  * --rename ID:First:Last renames a person record.

Nothing is deleted. Names and counts only; no patient details.

Dry run by default. Run inside the cal_api container:
    python scripts/merge_person_accounts.py --fold 1:2 --rename 14:Don:Naile
    python scripts/merge_person_accounts.py --fold 1:2 --rename 14:Don:Naile --apply
"""

from __future__ import annotations

import argparse
import re
import sys

from sqlalchemy import text

from app.database import SessionLocal
from app.migrate_person_accounts import run_migration
from app.models import AdminUser, Surgeon
from app.surgeon_visibility import OFFICE_STAFF_TYPE, surgeon_is_hidden

FK_COLUMNS = """
SELECT kcu.table_name, kcu.column_name
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema
JOIN information_schema.constraint_column_usage ccu
  ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
WHERE tc.constraint_type = 'FOREIGN KEY'
  AND ccu.table_name = 'admin_users' AND ccu.column_name = 'id'
ORDER BY 1, 2
"""


def _digits(value: str | None) -> str:
    digits = re.sub(r"\D+", "", value or "")
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def _label(admin: AdminUser) -> str:
    return f"login {admin.id} @{admin.username} ({admin.role}{'' if admin.is_active else ', off'})"


def _person_label(person: Surgeon) -> str:
    return f"person {person.id} {person.first_name} {person.last_name} ({person.staff_type or 'physician'}{'' if person.is_active else ', off'})"


def _pair(value: str, parts: int) -> list[str]:
    bits = value.split(":")
    if len(bits) != parts:
        raise SystemExit(f"bad value: {value}")
    return bits


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--fold", action="append", default=[], help="FROM_LOGIN_ID:TO_LOGIN_ID")
    parser.add_argument("--rename", action="append", default=[], help="PERSON_ID:First:Last")
    args = parser.parse_args()

    run_migration()  # admin_users.surgeon_id exists before anything reads it
    db = SessionLocal()
    plan: list[str] = []
    try:
        folds = {int(a): int(b) for a, b in (_pair(v, 2) for v in args.fold)}
        fk_columns = [(r.table_name, r.column_name) for r in db.execute(text(FK_COLUMNS))]

        # 1. Fold duplicate logins into the person's main login.
        for src_id, dst_id in folds.items():
            src, dst = db.get(AdminUser, src_id), db.get(AdminUser, dst_id)
            if not src or not dst or src_id == dst_id:
                raise SystemExit(f"fold {src_id}:{dst_id}: login not found")
            plan.append(f"FOLD {_label(src)} -> {_label(dst)}")
            for table, column in fk_columns:
                count = db.execute(
                    text(f'SELECT count(*) FROM "{table}" WHERE "{column}" = :src'), {"src": src_id}
                ).scalar()
                if count:
                    plan.append(f"  move {count} {table}.{column}")
                    db.execute(
                        text(f'UPDATE "{table}" SET "{column}" = :dst WHERE "{column}" = :src'),
                        {"dst": dst_id, "src": src_id},
                    )
            if src.is_active:
                plan.append(f"  switch off {_label(src)}")
                src.is_active = False

        people = db.query(Surgeon).all()
        taken = {row.surgeon_id for row in db.query(AdminUser).filter(AdminUser.surgeon_id.isnot(None))}

        # 2. Link every other login to its person, or give it one.
        for admin in db.query(AdminUser).order_by(AdminUser.id).all():
            if admin.surgeon_id or admin.id in folds:
                continue
            email = (admin.email or "").strip().lower()
            match = [p for p in people if email and (p.email or "").strip().lower() == email]
            if not match and len(_digits(admin.phone)) == 10:
                match = [p for p in people if _digits(p.phone) == _digits(admin.phone)]
            match = [p for p in match if p.id not in taken]
            if len(match) > 1:
                plan.append(f"SKIP {_label(admin)}: {len(match)} people match; link by hand")
                continue
            if match:
                person = match[0]
                plan.append(f"LINK {_label(admin)} -> {_person_label(person)}")
            else:
                person = Surgeon(
                    first_name=(admin.first_name or admin.username or "User").strip(),
                    last_name=(admin.last_name or "").strip() or "-",
                    staff_type=OFFICE_STAFF_TYPE,
                    email=email or None,
                    phone=admin.phone,
                    sort_order=0,
                    is_active=bool(admin.is_active),
                )
                db.add(person)
                db.flush()
                people.append(person)
                plan.append(f"NEW  {_person_label(person)} for {_label(admin)}")
            admin.surgeon_id = person.id
            taken.add(person.id)

        # 3. Renames.
        for value in args.rename:
            pid, first, last = _pair(value, 3)
            person = db.get(Surgeon, int(pid))
            if not person:
                raise SystemExit(f"rename {pid}: person not found")
            plan.append(f"NAME {_person_label(person)} -> {first} {last}")
            person.first_name, person.last_name = first, last

        # 4. A person with an active login is an active person; names follow the person.
        for admin in db.query(AdminUser).filter(AdminUser.surgeon_id.isnot(None)).all():
            person = db.get(Surgeon, admin.surgeon_id)
            if admin.is_active and not person.is_active:
                plan.append(f"ON   {_person_label(person)} (has active {_label(admin)})")
                person.is_active = True
                if surgeon_is_hidden(person) and (person.staff_type or "physician") != "physician":
                    person.staff_type = OFFICE_STAFF_TYPE
                    plan.append(f"     -> office staff")
            admin.first_name, admin.last_name = person.first_name, person.last_name

        db.flush()
        print("\n".join(plan) or "nothing to do")
        if args.apply:
            db.commit()
            print("APPLIED")
        else:
            db.rollback()
            print("DRY RUN (nothing written). Add --apply to write.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
