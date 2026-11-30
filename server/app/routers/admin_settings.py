"""Admin portal settings hub and system pages."""

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import wasabi_backup
from ..backup_jobs import backup_status, run_backup_job, start_backup_job
from ..admin_settings_service import (
    add_admin_user as add_admin_user_service,
    delete_admin_user as delete_admin_user_service,
    edit_admin_user as edit_admin_user_service,
    recent_admin_notifications,
    recent_otp_audit_logs,
    registered_surgeon_devices,
    remove_practice_logo,
    restore_result_url,
    rules_engine_settings,
    save_rule_config,
    save_practice_settings,
    set_admin_password as set_admin_password_service,
    settings_backups,
    toggle_admin_user as toggle_admin_user_service,
    unread_admin_notification_count,
)
from ..grok_bot_rules import (
    add_grok_bot_rule,
    delete_grok_bot_rule,
    list_grok_bot_rules,
    match_plain_language,
    save_grok_bot_rules,
)
from ..grok_lookahead_service import run_grok_rules
from ..admin_notification_ack import ack_informational_notification
from ..admin_surgeon_service import (
    add_surgeon as add_surgeon_service,
    surgeon_fields,
    update_surgeon as update_surgeon_service,
)
from ..auth import get_current_admin, verify_password
from ..database import get_db
from ..jinja_env import templates
from ..models import AdminUser, Surgeon
from ..person_accounts import (
    ACCESS_NONE,
    access_by_person,
    normalize_access,
    save_person_access,
    sync_person_contact,
)
from ..surgeon_visibility import OFFICE_STAFF_TYPE, visible_surgeons
from . import admin
from .admin import _next_physician_sort_order, _sort_surgeons_physicians_first

router = APIRouter(prefix="/admin")
log = logging.getLogger(__name__)


def _settings_base(request, current_admin, db, **extra):
    return admin._base(request, current_admin, db=db, settings_hub=True, **extra)


@router.get("/settings", response_class=HTMLResponse)
def settings_root(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    return RedirectResponse("/admin/settings/practice", status_code=303)


@router.get("/settings/practice", response_class=HTMLResponse)
@router.get("/branding", response_class=HTMLResponse)
def practice_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    return templates.TemplateResponse(
        "admin/settings_practice.html",
        _settings_base(
            request,
            current_admin,
            db,
            page_settings=admin._get_settings(db),
        ),
    )


@router.get("/settings/people", response_class=HTMLResponse)
def people_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    # One account per person: every person is listed once, with their portal
    # access shown on the same row. Office staff and hidden logins are included
    # here (they are only kept off clinical rosters).
    people = _sort_surgeons_physicians_first(db.query(Surgeon).order_by(Surgeon.last_name).all())
    access_rows = access_by_person(db)
    admin_users = db.query(AdminUser).order_by(AdminUser.username).all()
    unlinked_admins = [row for row in admin_users if row.surgeon_id is None]
    return templates.TemplateResponse(
        "admin/settings_people.html",
        _settings_base(
            request,
            current_admin,
            db,
            surgeons=people,
            access_rows=access_rows,
            admin_users=admin_users,
            unlinked_admins=unlinked_admins,
        ),
    )


def _users_filter_for_portal(role: str | None) -> str:
    """Map admin_users.role → Users section filter (scheduler→schedulers, else staff/Admins)."""
    return "schedulers" if (role or "").strip().lower() == "scheduler" else "staff"


def _users_portal_redirect(role: str | None, msg: str | None = None) -> RedirectResponse:
    filt = _users_filter_for_portal(role)
    url = f"/admin/settings/people?filter={filt}"
    if msg:
        url = f"{url}&msg={msg}"
    return RedirectResponse(url, status_code=303)


@router.get("/users", response_class=HTMLResponse)
def users_redirect():
    return RedirectResponse("/admin/settings/people?filter=staff", status_code=303)


@router.get("/settings/locations", response_class=HTMLResponse)
def settings_locations_redirect():
    return RedirectResponse("/admin/locations", status_code=303)


@router.get("/settings/clinic-groups", response_class=HTMLResponse)
def settings_clinic_groups_redirect():
    return RedirectResponse("/admin/clinic-groups", status_code=303)


@router.get("/settings/scheduling-rules", response_class=HTMLResponse)
@router.get("/scheduling-rules", response_class=HTMLResponse)
def scheduling_rules_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    rule_config = {}
    all_rules = []
    try:
        rule_config, all_rules = rules_engine_settings(db)
    except Exception:
        log.exception("Failed to load rules-engine settings")
    return templates.TemplateResponse(
        "admin/scheduling_rules.html",
        _settings_base(request, current_admin, db, rule_config=rule_config, all_rules=all_rules),
    )


@router.get("/settings/grok-bot-rules", response_class=HTMLResponse)
def grok_bot_rules_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    return templates.TemplateResponse(
        "admin/grok_bot_rules.html",
        _settings_base(request, current_admin, db, grok_bot_rules=list_grok_bot_rules(db)),
    )


@router.post("/settings/grok-bot-rules")
async def save_grok_bot_rules_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    form = await request.form()
    save_grok_bot_rules(db, form)
    return RedirectResponse("/admin/settings/grok-bot-rules?msg=rules_saved", status_code=303)


@router.post("/settings/grok-bot-rules/add")
async def add_grok_bot_rule_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    form = await request.form()
    text = str(form.get("instruction") or "").strip()
    if not text:
        return RedirectResponse("/admin/settings/grok-bot-rules?msg=rule_blank", status_code=303)
    matched = match_plain_language(text)
    add_grok_bot_rule(db, text)
    msg = "rule_matched" if matched else "rule_added"
    return RedirectResponse(f"/admin/settings/grok-bot-rules?msg={msg}", status_code=303)


@router.post("/settings/grok-bot-rules/check")
def check_grok_bot_rules_page(
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    del current_admin
    run_grok_rules(db)
    return RedirectResponse("/admin/settings/grok-bot-rules?msg=rules_checked", status_code=303)


@router.post("/settings/grok-bot-rules/{rule_pk}/delete")
def delete_grok_bot_rule_page(
    rule_pk: int,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    delete_grok_bot_rule(db, rule_pk)
    return RedirectResponse("/admin/settings/grok-bot-rules?msg=rules_saved", status_code=303)


@router.get("/settings/access", response_class=HTMLResponse)
def access_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    return templates.TemplateResponse(
        "admin/settings_access.html",
        _settings_base(
            request,
            current_admin,
            db,
            registered_devices=registered_surgeon_devices(db),
            otp_audit_logs=recent_otp_audit_logs(db, limit=100),
        ),
    )


@router.get("/mobile-devices", response_class=HTMLResponse)
@router.get("/otp-sign-in", response_class=HTMLResponse)
def access_legacy_redirect():
    return RedirectResponse("/admin/settings/access", status_code=303)


@router.get("/settings/notifications", response_class=HTMLResponse)
@router.get("/notifications", response_class=HTMLResponse)
def notifications_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    return templates.TemplateResponse(
        "admin/notifications.html",
        _settings_base(
            request,
            current_admin,
            db,
            admin_notifications=recent_admin_notifications(db, current_admin.id),
            admin_unread_notifications=unread_admin_notification_count(db, current_admin.id),
        ),
    )


@router.get("/notifications/{notification_id}/ack")
@router.post("/notifications/{notification_id}/ack")
def ack_notification(
    notification_id: int,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    href = ack_informational_notification(db, current_admin.id, notification_id)
    return RedirectResponse(href or "/admin/dashboard", status_code=303)


@router.get("/settings/backup", response_class=HTMLResponse)
@router.get("/backup", response_class=HTMLResponse)
def backup_page(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    return templates.TemplateResponse(
        "admin/backup.html",
        _settings_base(
            request,
            current_admin,
            db,
            backups=settings_backups(request),
            backup_job=backup_status(),
            wasabi_configured=wasabi_backup.is_configured(),
        ),
    )


@router.post("/settings/practice")
@router.post("/branding")
@router.post("/settings")
async def save_practice(
    request: Request,
    practice_name: str = Form(""),
    practice_address: str = Form(""),
    practice_city: str = Form(""),
    practice_state: str = Form(""),
    practice_zip: str = Form(""),
    practice_phone: str = Form(""),
    practice_email: str = Form(""),
    show_or_patient_procedure_form: str = Form(""),
    logo: UploadFile = File(None),
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    page_settings = admin._get_settings(db)
    msg = await save_practice_settings(
        db,
        page_settings,
        practice_name,
        logo,
        admin.UPLOADS_DIR,
        show_or_patient_procedure_form == "1",
        practice_address=practice_address,
        practice_city=practice_city,
        practice_state=practice_state,
        practice_zip=practice_zip,
        practice_phone=practice_phone,
        practice_email=practice_email,
    )
    admin._settings_cache = page_settings
    return RedirectResponse(f"/admin/settings/practice?msg={msg}", status_code=303)


@router.post("/settings/scheduling-rules")
@router.post("/scheduling-rules")
@router.post("/settings/rules")
async def save_rules(
    request: Request,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    form = await request.form()
    save_rule_config(db, form)
    return RedirectResponse("/admin/settings/scheduling-rules?msg=rules_saved", status_code=303)


@router.post("/settings/practice/remove-logo")
@router.post("/branding/remove-logo")
@router.post("/settings/remove-logo")
def remove_logo(
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    page_settings = admin._get_settings(db)
    remove_practice_logo(db, page_settings, admin.UPLOADS_DIR)
    admin._settings_cache = page_settings
    return RedirectResponse("/admin/settings/practice?msg=saved", status_code=303)


_POSITION_STAFF_TYPE = {"surgeon": "physician", "pa": "staff", "office": OFFICE_STAFF_TYPE}


def _people_redirect(staff_type: str, msg: str) -> RedirectResponse:
    filt = {"physician": "surgeons", "staff": "pas", OFFICE_STAFF_TYPE: "office"}.get(staff_type, "all")
    return RedirectResponse(f"/admin/settings/people?filter={filt}&msg={msg}", status_code=303)


@router.post("/settings/people/add")
def add_people_user(
    position: str = Form(...),
    first_name: str = Form(...),
    last_name: str = Form(...),
    email: str = Form(""),
    phone: str = Form(""),
    suffix: str = Form(""),
    sort_order: int = Form(0),
    access_level: str = Form("none"),
    notify_day_off_requests: str = Form(""),
    notify_schedule_changes: str = Form(""),
    sms_fallback_enabled: str = Form(""),
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    """Add one person. Portal access is a setting on the person, not a second account."""
    staff_type = _POSITION_STAFF_TYPE.get((position or "").strip().lower())
    if not staff_type:
        return RedirectResponse("/admin/settings/people?msg=invalid_position", status_code=303)
    email_clean = (email or "").strip().lower()
    phone_clean = (phone or "").strip()
    if not email_clean and not phone_clean:
        return RedirectResponse("/admin/settings/people?msg=otp_contact_required", status_code=303)
    access = normalize_access(access_level)
    if access != ACCESS_NONE and not email_clean:
        return RedirectResponse("/admin/settings/people?msg=user_invalid", status_code=303)
    if email_clean and db.query(Surgeon).filter(func.lower(Surgeon.email) == email_clean).first():
        return RedirectResponse("/admin/settings/people?msg=email_taken", status_code=303)

    fields = surgeon_fields(
        first_name,
        last_name,
        suffix if staff_type != OFFICE_STAFF_TYPE else "",
        staff_type,
        email_clean,
        phone_clean,
        sort_order if staff_type == "physician" else 0,
        lambda: _next_physician_sort_order(db),
        False,  # phone Call Builder toggled on Call Builder roster
    )
    person = Surgeon(**fields)
    db.add(person)
    db.flush()
    msg = save_person_access(
        db,
        person,
        access,
        notify_day_off_requests=notify_day_off_requests == "1",
        notify_schedule_changes=notify_schedule_changes == "1",
        sms_fallback_enabled=sms_fallback_enabled == "1",
    )
    if msg:
        db.rollback()
        return RedirectResponse(f"/admin/settings/people?msg={msg}", status_code=303)
    db.commit()
    return _people_redirect(staff_type, "added")


@router.post("/settings/people/edit")
def edit_people_user(
    user_id: int = Form(...),
    position: str = Form(...),
    first_name: str = Form(...),
    last_name: str = Form(...),
    email: str = Form(""),
    phone: str = Form(""),
    suffix: str = Form(""),
    sort_order: int = Form(0),
    access_level: str = Form("none"),
    notify_day_off_requests: str = Form(""),
    notify_schedule_changes: str = Form(""),
    sms_fallback_enabled: str = Form(""),
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    """Edit one person: position, contact and portal access on the same record."""
    person = db.get(Surgeon, user_id)
    if not person:
        return RedirectResponse("/admin/settings/people?msg=user_not_found", status_code=303)
    staff_type = _POSITION_STAFF_TYPE.get((position or "").strip().lower())
    if not staff_type:
        return RedirectResponse("/admin/settings/people?msg=invalid_position", status_code=303)
    email_clean = (email or "").strip().lower()
    phone_clean = (phone or "").strip()
    if not email_clean and not phone_clean:
        return RedirectResponse("/admin/settings/people?msg=otp_contact_required", status_code=303)
    access = normalize_access(access_level)
    if access != ACCESS_NONE and not email_clean:
        return RedirectResponse("/admin/settings/people?msg=user_invalid", status_code=303)
    if email_clean and db.query(Surgeon).filter(
        func.lower(Surgeon.email) == email_clean, Surgeon.id != person.id
    ).first():
        return RedirectResponse("/admin/settings/people?msg=email_taken", status_code=303)

    fields = surgeon_fields(
        first_name,
        last_name,
        suffix if staff_type != OFFICE_STAFF_TYPE else "",
        staff_type,
        email_clean,
        phone_clean,
        sort_order if staff_type == "physician" else 0,
        lambda: _next_physician_sort_order(db),
        bool(person.can_call_builder),  # preserve; toggled on Call Builder roster
    )
    fields.pop("color", None)
    for key, value in fields.items():
        setattr(person, key, value)
    msg = save_person_access(
        db,
        person,
        access,
        notify_day_off_requests=notify_day_off_requests == "1",
        notify_schedule_changes=notify_schedule_changes == "1",
        sms_fallback_enabled=sms_fallback_enabled == "1",
    ) or sync_person_contact(db, person)
    if msg:
        db.rollback()
        return RedirectResponse(f"/admin/settings/people?msg={msg}", status_code=303)
    db.commit()
    return _people_redirect(staff_type, "updated")


@router.post("/users/add")
@router.post("/settings/users/add")
@router.post("/settings/people/users/add")
def add_admin_user(
    username: str = Form(""),
    first_name: str = Form(""),
    last_name: str = Form(""),
    email: str = Form(""),
    phone: str = Form(""),
    password: str = Form(""),
    role: str = Form("admin"),
    notify_day_off_requests: str = Form(""),
    notify_schedule_changes: str = Form(""),
    sms_fallback_enabled: str = Form(""),
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    msg = add_admin_user_service(
        db,
        username,
        email,
        password,
        role,
        first_name,
        last_name,
        phone,
        notify_day_off_requests == "1",
        notify_schedule_changes == "1",
        sms_fallback_enabled == "1",
    )
    return _users_portal_redirect(role, msg)


@router.post("/users/{user_id}/set-password")
@router.post("/settings/users/{user_id}/set-password")
@router.post("/settings/people/users/{user_id}/set-password")
def set_admin_password(
    user_id: int,
    new_password: str = Form(...),
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    user = db.get(AdminUser, user_id)
    msg = set_admin_password_service(db, user_id, new_password)
    return _users_portal_redirect(user.role if user else "admin", msg)


@router.post("/users/{user_id}/toggle")
@router.post("/settings/users/{user_id}/toggle")
@router.post("/settings/people/users/{user_id}/toggle")
def toggle_admin_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    user = db.get(AdminUser, user_id)
    role = user.role if user else "admin"
    msg = toggle_admin_user_service(db, user_id)
    return _users_portal_redirect(role, msg)


@router.post("/users/{user_id}/edit")
@router.post("/settings/users/{user_id}/edit")
@router.post("/settings/people/users/{user_id}/edit")
def edit_admin_user(
    user_id: int,
    username: str = Form(""),
    first_name: str = Form(""),
    last_name: str = Form(""),
    email: str = Form(...),
    phone: str = Form(""),
    new_password: str = Form(""),
    role: str = Form("admin"),
    notify_day_off_requests: str = Form(""),
    notify_schedule_changes: str = Form(""),
    sms_fallback_enabled: str = Form(""),
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    """Legacy portal-only edit (kept for /admin/users). Prefer /settings/people/edit."""
    msg = edit_admin_user_service(
        db,
        user_id,
        username,
        email,
        new_password,
        role,
        first_name,
        last_name,
        phone,
        notify_day_off_requests == "1",
        notify_schedule_changes == "1",
        sms_fallback_enabled == "1",
    )
    return _users_portal_redirect(role, msg)


@router.post("/users/{user_id}/delete")
@router.post("/settings/users/{user_id}/delete")
@router.post("/settings/people/users/{user_id}/delete")
def delete_admin_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    user = db.get(AdminUser, user_id)
    role = user.role if user else "admin"
    msg = delete_admin_user_service(db, user_id)
    return _users_portal_redirect(role, msg)


@router.post("/settings/backup/run")
@router.post("/backup/run")
def run_backup_now(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    if not start_backup_job(current_admin.username):
        return RedirectResponse("/admin/settings/backup?msg=backup_running", status_code=303)
    background_tasks.add_task(run_backup_job, current_admin.username)
    return RedirectResponse("/admin/settings/backup?msg=backup_started", status_code=303)


@router.post("/settings/backup/restore")
@router.post("/backup/restore")
def restore_backup(
    wasabi_key: str = Form(...),
    password: str = Form(...),
    confirm: str = Form(...),
    db: Session = Depends(get_db),
    current_admin=Depends(get_current_admin),
):
    if not verify_password(password, current_admin.password_hash):
        return RedirectResponse("/admin/settings/backup?msg=restore_bad_password", status_code=303)
    result = wasabi_backup.restore_backup(wasabi_key, password, confirm.strip())
    return RedirectResponse(restore_result_url(result), status_code=303)
