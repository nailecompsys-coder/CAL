"""Tell Don when a schedule fax could not be read or sent (Don, Dec 8).

Faxes 504 and 509 sat unread for a day because a failure only reached Desk's
own log. Desk now posts here; CAL sends a phone alert and a text right away.
The reason is a short fixed sentence chosen by Desk, never fax content.
"""

from __future__ import annotations

import os

from sqlalchemy.orm import Session

from .models import AdminUser
from .push import create_admin_notification
from .sms_service import send_sms

DEFAULT_RECIPIENTS = "dnaile"  # Don only for now (Dec 8); add ",szeh" for Shannon


def alert_recipients(db: Session) -> list[AdminUser]:
    names = {
        name.strip().lower()
        for name in (os.environ.get("FAX_ALERT_ADMINS") or DEFAULT_RECIPIENTS).split(",")
        if name.strip()
    }
    admins = db.query(AdminUser).filter(AdminUser.is_active == True).all()  # noqa: E712
    return [admin for admin in admins if (admin.username or "").lower() in names]


def send_fax_failure_alert(db: Session, *, source_fax_id: int, reason: str) -> int:
    reason = " ".join(str(reason or "the read failed").split())[:160]
    title = "Schedule fax not read"
    body = f"Fax {source_fax_id}: {reason}. CAL keeps the last good schedule until it is fixed."
    sent = 0
    for admin in alert_recipients(db):
        create_admin_notification(
            admin.id, title, body, db, kind="fax_failure",
            payload={"sourceFaxId": source_fax_id},
        )
        if admin.phone:
            send_sms(admin.phone, f"{title}: {body}")
        sent += 1
    return sent
