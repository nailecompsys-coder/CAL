"""One account per person (Don, Nov 30).

A person (surgeons table: surgeons, PAs and office staff) is the account.
Portal access is a setting on that person: none, scheduler, admin or superadmin.
It is stored in the linked admin_users row (admin_users.surgeon_id), which keeps
the access level, the alert switches and the portal password. Nobody gets a
second account for a second job.
"""

from __future__ import annotations

import secrets

from sqlalchemy import func
from sqlalchemy.orm import Session

from .admin_identity import PORTAL_ROLES
from .admin_settings_user_service import _unique_username, _username_base_from_identity
from .admin_surgeon_service import format_us_phone
from .auth import hash_password
from .models import AdminUser, Surgeon

ACCESS_NONE = "none"
ACCESS_LEVELS = ("none", "scheduler", "admin", "superadmin")
MANAGING_ROLES = frozenset({"admin", "superadmin"})


def normalize_access(value: str | None) -> str:
    access = (value or "").strip().lower()
    return access if access in ACCESS_LEVELS else ACCESS_NONE


def linked_admin(db: Session, person_id: int | None) -> AdminUser | None:
    if not person_id:
        return None
    return db.query(AdminUser).filter(AdminUser.surgeon_id == person_id).first()


def access_for(admin: AdminUser | None) -> str:
    if not admin or not admin.is_active:
        return ACCESS_NONE
    return normalize_access(admin.role) if admin.role in PORTAL_ROLES else ACCESS_NONE


def access_by_person(db: Session) -> dict[int, AdminUser]:
    rows = db.query(AdminUser).filter(AdminUser.surgeon_id.isnot(None)).all()
    return {row.surgeon_id: row for row in rows}


def _is_last_manager(db: Session, admin: AdminUser) -> bool:
    if not admin.is_active or admin.role not in MANAGING_ROLES:
        return False
    others = db.query(AdminUser).filter(
        AdminUser.is_active == True,  # noqa: E712
        AdminUser.role.in_(MANAGING_ROLES),
        AdminUser.id != admin.id,
    ).count()
    return others == 0


def save_person_access(
    db: Session,
    person: Surgeon,
    access: str,
    *,
    notify_day_off_requests: bool = True,
    notify_schedule_changes: bool = True,
    sms_fallback_enabled: bool = False,
) -> str:
    """Set a person's portal access. Returns "" on success or a People page msg code.

    Does not commit; the caller commits with the person's own changes.
    """
    access = normalize_access(access)
    admin = linked_admin(db, person.id)

    if access == ACCESS_NONE or not person.is_active:
        if admin and admin.is_active:
            if _is_last_manager(db, admin):
                return "last_admin"
            admin.is_active = False
        return ""

    email = (person.email or "").strip().lower()
    if not email:
        # Portal accounts are keyed by email (admin_users.email is required).
        return "user_invalid"
    clash = db.query(AdminUser).filter(func.lower(AdminUser.email) == email)
    if admin:
        clash = clash.filter(AdminUser.id != admin.id)
    clash = clash.first()
    if clash:
        if admin or clash.surgeon_id not in (None, person.id):
            return "email_taken"
        # An old stand-alone portal account with this person's email: adopt it.
        admin = clash
        admin.surgeon_id = person.id
    if admin and _is_last_manager(db, admin) and access not in MANAGING_ROLES:
        return "last_admin"

    if admin is None:
        admin = AdminUser(
            username=_unique_username(
                db,
                _username_base_from_identity(email, person.first_name, person.last_name, person.phone or ""),
            ),
            email=email,
            # Sign-in is by code; the portal password starts random until set.
            password_hash=hash_password(secrets.token_urlsafe(24)),
            surgeon_id=person.id,
        )
        db.add(admin)

    admin.email = email
    admin.phone = format_us_phone(person.phone or "")
    admin.first_name = person.first_name
    admin.last_name = person.last_name
    admin.role = access
    admin.notify_day_off_requests = bool(notify_day_off_requests)
    admin.notify_schedule_changes = bool(notify_schedule_changes)
    admin.sms_fallback_enabled = bool(sms_fallback_enabled)
    admin.is_active = True
    return ""


def sync_person_contact(db: Session, person: Surgeon) -> str:
    """Keep a linked portal account's name, email and phone in step with the person."""
    admin = linked_admin(db, person.id)
    if not admin:
        return ""
    email = (person.email or "").strip().lower()
    if admin.is_active and not email:
        return "user_invalid"
    if email and email != (admin.email or "").lower():
        clash = db.query(AdminUser).filter(
            func.lower(AdminUser.email) == email, AdminUser.id != admin.id
        ).first()
        if clash:
            return "email_taken"
        admin.email = email
    admin.phone = format_us_phone(person.phone or "")
    admin.first_name = person.first_name
    admin.last_name = person.last_name
    return ""


def link_login_identities(
    db: Session, surgeon: Surgeon | None, admin: AdminUser | None
) -> tuple[Surgeon | None, AdminUser | None]:
    """One sign-in reaches the whole account: the person and their portal access."""
    if surgeon and not admin:
        candidate = linked_admin(db, surgeon.id)
        if candidate and candidate.is_active and candidate.role in PORTAL_ROLES:
            admin = candidate
    if admin and not surgeon and admin.surgeon_id:
        candidate = db.get(Surgeon, admin.surgeon_id)
        if candidate and candidate.is_active:
            surgeon = candidate
    return surgeon, admin


def unlink_before_delete(db: Session, person_id: int) -> str:
    """A person being deleted takes their portal access with them."""
    admin = linked_admin(db, person_id)
    if not admin:
        return ""
    if _is_last_manager(db, admin):
        return "last_admin"
    admin.is_active = False
    admin.surgeon_id = None
    return ""
