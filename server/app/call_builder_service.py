"""Call Builder: the temporary call list. Publish copies it onto call_rotations."""

from __future__ import annotations

import calendar as calendar_lib
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func, text
from sqlalchemy.orm import Session, joinedload

from .admin_call_schedule_action_service import assign_rotation
from .admin_call_schedule_page_service import month_schedule_days
from .models import (
    AdminUser,
    CallDraftAssignment,
    CallGroup,
    CallRotation,
    DayOff,
    Holiday,
    Surgeon,
)
from .practice_time import practice_today


@lru_cache(maxsize=2)
def _history_statement(dialect: str):
    sql = Path(__file__).with_name("sql").joinpath("call_builder_history.sql").read_text()
    if dialect == "postgresql":
        tokens = {
            "FROM_DATE": "CAST(:from_date AS DATE)",
            "TO_DATE": "CAST(:to_date AS DATE)",
            "DRAFT_FROM": "CAST(:draft_from AS DATE)",
            "DRAFT_TO": "CAST(:draft_to AS DATE)",
            "WEEKDAY_YEAR": "EXTRACT(DOW FROM y.call_date)",
            "WEEKDAY_MONTH": "EXTRACT(DOW FROM m.call_date)",
            "WEEKDAY_DRAFT": "EXTRACT(DOW FROM d.call_date)",
            "HOLIDAY_LIST": "string_agg(h.name || '/' || CAST(y.call_group_id AS TEXT), ',' ORDER BY h.date)",
        }
    elif dialect == "sqlite":
        tokens = {
            "FROM_DATE": ":from_date",
            "TO_DATE": ":to_date",
            "DRAFT_FROM": ":draft_from",
            "DRAFT_TO": ":draft_to",
            "WEEKDAY_YEAR": "CAST(strftime('%w', y.call_date) AS INTEGER)",
            "WEEKDAY_MONTH": "CAST(strftime('%w', m.call_date) AS INTEGER)",
            "WEEKDAY_DRAFT": "CAST(strftime('%w', d.call_date) AS INTEGER)",
            "HOLIDAY_LIST": "group_concat(h.name || '/' || y.call_group_id)",
        }
    else:
        raise ValueError(f"Unsupported database: {dialect}")
    for token, expression in tokens.items():
        sql = sql.replace(token, expression)
    return text(sql)


def _is_portal_admin_role(admin: AdminUser | None) -> bool:
    return bool(admin and (admin.role or "").strip().lower() in ("admin", "superadmin"))


def _is_chris_or_amy_admin(admin: AdminUser | None) -> bool:
    if not admin:
        return False
    un = (admin.username or "").strip().lower()
    if un in ("cjohnson", "amydiehl13"):
        return True
    fn = (admin.first_name or "").strip().lower()
    ln = (admin.last_name or "").strip().lower()
    if ln == "johnson" and fn in ("chris", "christopher"):
        return True
    if ln == "diehl" and fn == "amy":
        return True
    return False


def admin_can_call_builder(admin: AdminUser | None) -> bool:
    """Portal Call Builder: flagged accounts, Chris/Amy, or any admin/superadmin."""
    if not admin:
        return False
    if getattr(admin, "can_call_builder", False):
        return True
    return _is_portal_admin_role(admin) or _is_chris_or_amy_admin(admin)


def admin_can_manage_phone_access(admin: AdminUser | None) -> bool:
    """Phone-access checkboxes on Call Builder roster: Chris, Amy, or any admin."""
    return _is_portal_admin_role(admin) or _is_chris_or_amy_admin(admin)


def surgeon_can_call_builder(surgeon: Surgeon | None) -> bool:
    return bool(surgeon and getattr(surgeon, "can_call_builder", False))


def require_admin_call_builder(admin: AdminUser) -> None:
    if not admin_can_call_builder(admin):
        raise HTTPException(403, "Call Builder is not enabled for this account")


def require_admin_phone_access_manager(admin: AdminUser) -> None:
    if not admin_can_manage_phone_access(admin):
        raise HTTPException(403, "Only Chris, Amy, or an admin can change phone Call Builder access")


def require_surgeon_call_builder(surgeon: Surgeon) -> None:
    if not surgeon_can_call_builder(surgeon):
        raise HTTPException(403, "Call Builder is not enabled for this account")


def set_surgeon_phone_access(
    db: Session,
    *,
    surgeon_id: int,
    enabled: bool,
    admin: AdminUser,
) -> Surgeon:
    """Toggle iPhone Call Builder visibility for one physician (portal roster checkbox)."""
    require_admin_phone_access_manager(admin)
    surgeon = db.get(Surgeon, surgeon_id)
    if not surgeon or not surgeon.is_active:
        raise HTTPException(404, "Surgeon not found")
    if (getattr(surgeon, "staff_type", None) or "physician") != "physician":
        raise HTTPException(400, "Phone Call Builder is for physicians only")
    surgeon.can_call_builder = bool(enabled)
    db.commit()
    db.refresh(surgeon)
    return surgeon


# Compact labels for the roster card third segment (count/abbr).
_HOLIDAY_ABBREV = {
    "New Year's": "NY",
    "New Year's Day": "NY",
    "New Year's Eve": "NYE",
    "Presidents Day": "Pres",
    "Easter": "East",
    "Mother's Day": "Mom",
    "Memorial Day": "Mem",
    "Father's Day": "Dad",
    "July 4th": "Jul4",
    "Labor Day": "Lab",
    "Thanksgiving": "Thx",
    "Christmas Eve": "XE",
    "Christmas": "Xmas",
}

# Display-only calendar markers (emoji on phone/portal). Not work-holiday credit.
DISPLAY_ONLY_HOLIDAYS = frozenset({"Halloween"})

# Flyover rows: (database holiday name, display label). Credit = on call that date only.
# Chronological; Halloween is intentionally omitted (not a work holiday).
HOLIDAY_FLYOVER_ROWS = (
    ("New Year's", "New Year's Day"),
    ("Presidents Day", "Presidents Day"),
    ("Easter", "Easter"),
    ("Mother's Day", "Mother's Day"),
    ("Memorial Day", "Memorial Day"),
    ("Father's Day", "Father's Day"),
    ("July 4th", "July 4th"),
    ("Labor Day", "Labor Day"),
    ("Thanksgiving", "Thanksgiving"),
    ("Christmas Eve", "Christmas Eve"),
    ("Christmas", "Christmas"),
    ("New Year's Eve", "New Year's Eve"),
)
HOLIDAY_FLYOVER_YEARS = (2025, 2026, 2027)


def holiday_abbrev(name: str | None) -> str:
    if not name:
        return "—"
    return _HOLIDAY_ABBREV.get(name, name[:3])


def _holiday_names(raw: str) -> list[str]:
    """Parse 'Memorial Day/1,July 4th/2' into unique names in list order."""
    names: list[str] = []
    seen: set[str] = set()
    for part in (raw or "").split(","):
        label = part.split("/", 1)[0].strip()
        if label and label not in seen:
            seen.add(label)
            names.append(label)
    return names


def call_history(
    db: Session,
    *,
    from_date: date,
    to_date: date,
    draft_from: date | None = None,
    draft_to: date | None = None,
) -> list[dict]:
    """Serialize SQL history rows. Python only places fields; no load math."""
    draft_from = draft_from or from_date
    draft_to = draft_to or from_date
    rows = db.execute(
        _history_statement(db.bind.dialect.name),
        {
            "from_date": from_date.isoformat(),
            "to_date": to_date.isoformat(),
            "draft_from": draft_from.isoformat(),
            "draft_to": draft_to.isoformat(),
        },
    ).mappings()
    out = []
    for row in rows:
        call_count = int(row["call_count"] or 0)
        weekend_count = int(row["weekend_count"] or 0)
        month_call_count = int(row["month_call_count"] or 0)
        month_weekend_count = int(row["month_weekend_count"] or 0)
        holiday_count = int(row["holiday_count"] or 0)
        last_holiday = row["last_holiday"] or ""
        last_abbr = holiday_abbrev(last_holiday) if holiday_count else "—"
        # Card: YTD calls/wknd · month calls/wknd · holiday count/last abbr
        load_line = (
            f"{call_count}/{weekend_count} · "
            f"{month_call_count}/{month_weekend_count} · "
            f"{holiday_count}/{last_abbr}"
        )
        out.append({
            "surgeonId": row["surgeon_id"],
            "initials": row["initials"],
            "lastName": row["last_name"],
            "firstName": row["first_name"],
            "staffType": row["staff_type"],
            "callCount": call_count,
            "weekendCount": weekend_count,
            "monthCallCount": month_call_count,
            "monthWeekendCount": month_weekend_count,
            "draftCount": int(row["draft_count"] or 0),
            "draftWeekendCount": int(row["draft_weekend_count"] or 0),
            "holidayCount": holiday_count,
            "lastHoliday": last_holiday,
            "lastHolidayAbbrev": last_abbr,
            "holidayNames": _holiday_names(row["holidays"] or ""),
            "holidays": row["holidays"] or "",
            "loadLine": load_line,
            "leaveLabels": [],
            "leaveLine": "",
        })
    return out


def attach_leave_to_history(history: list[dict], leave: dict[str, str]) -> list[dict]:
    """Add month leave labels onto each surgeon history card (Vacation / No Call / Off)."""
    summaries = leave_summary_by_surgeon(leave)
    for row in history:
        labels = summaries.get(int(row["surgeonId"]), [])
        row["leaveLabels"] = labels
        row["leaveLine"] = " · ".join(labels)
    return history


def _days_text(value: float) -> str:
    return str(int(value)) if value == int(value) else f"{value:g}"


def attach_days_off_totals(db: Session, history: list[dict], *, year_start: date, month_start: date, month_end: date) -> list[dict]:
    """Running days-off totals per doctor (Don, Dec 1): YTD through this month, and this month.

    Approved time off only; No Call is not time off. Weekdays only; a half-day counts 0.5.
    """
    rows = (
        db.query(DayOff)
        .filter(DayOff.status == "approved", DayOff.start_date <= month_end, DayOff.end_date >= year_start)
        .all()
    )
    days: dict[int, dict[date, float]] = defaultdict(dict)
    for row in rows:
        if _is_no_call(row.reason):
            continue
        weight = 1.0 if row.is_full_day is not False else 0.5
        current, last = max(row.start_date, year_start), min(row.end_date, month_end)
        while current <= last:
            if current.weekday() < 5:
                seen = days[row.surgeon_id]
                seen[current] = max(seen.get(current, 0.0), weight)
            current += timedelta(days=1)
    for row in history:
        mine = days.get(int(row["surgeonId"]), {})
        ytd = sum(mine.values())
        month = sum(v for d, v in mine.items() if d >= month_start)
        row["daysOffYtd"], row["daysOffMonth"] = ytd, month
        row["daysOffLine"] = f"{_days_text(ytd)}/{_days_text(month)}"
    return history


def holiday_flyover_years(*, anchor_year: int | None = None) -> list[int]:
    """Flyover columns: fixed planning years, plus the on-screen year when further out."""
    years = set(HOLIDAY_FLYOVER_YEARS)
    if anchor_year:
        years.add(int(anchor_year))
    return sorted(years)


def _holiday_credited(
    db: Session, *, years: list[int] | None = None
) -> tuple[dict[date, str], dict[int, str], dict[tuple[date, int], tuple[int, str]]]:
    """Holiday dates, group shorts, and credited (date, group) → (surgeon_id, group_short).

    Draft overlays live on the same date|group so Call Builder forward months count before Publish.
    """
    year_list = years or list(HOLIDAY_FLYOVER_YEARS)
    start = date(year_list[0], 1, 1)
    end = date(year_list[-1], 12, 31)
    holidays = {
        h.date: h.name
        for h in db.query(Holiday)
        .filter(Holiday.date >= start, Holiday.date <= end)
        .all()
    }
    groups = {g.id: short_group_label(g) for g in db.query(CallGroup).all()}
    if not holidays:
        return holidays, groups, {}
    holiday_dates = list(holidays.keys())
    credited: dict[tuple[date, int], tuple[int, str]] = {}
    rotations = (
        db.query(CallRotation)
        .options(joinedload(CallRotation.coverages))
        .filter(CallRotation.date.in_(holiday_dates))
        .all()
    )
    for rotation in rotations:
        covering = None
        for coverage in rotation.coverages or []:
            if coverage.status == "active":
                covering = coverage.covering_surgeon_id
                break
        surgeon_id = covering if covering is not None else rotation.surgeon_id
        if surgeon_id is None or rotation.call_group_id is None:
            continue
        credited[(rotation.date, rotation.call_group_id)] = (
            surgeon_id,
            groups.get(rotation.call_group_id, "✓"),
        )
    drafts = (
        db.query(CallDraftAssignment)
        .filter(
            CallDraftAssignment.date.in_(holiday_dates),
            CallDraftAssignment.surgeon_id.isnot(None),
        )
        .all()
    )
    for draft in drafts:
        if draft.call_group_id is None or draft.surgeon_id is None:
            continue
        credited[(draft.date, draft.call_group_id)] = (
            int(draft.surgeon_id),
            groups.get(draft.call_group_id, "✓"),
        )
    return holidays, groups, credited


def holiday_work_lookup(db: Session, *, years: list[int] | None = None) -> dict[tuple[int, str, int], str]:
    """Map (surgeon_id, holiday_name, year) → call-group short label for credited holiday call."""
    holidays, _groups, credited = _holiday_credited(db, years=years)
    out: dict[tuple[int, str, int], str] = {}
    for (day, _group_id), (surgeon_id, mark) in credited.items():
        name = holidays.get(day)
        if not name or name in DISPLAY_ONLY_HOLIDAYS:
            continue
        out[(surgeon_id, name, day.year)] = mark
    return out


def holiday_roster_lookup(
    db: Session, *, years: list[int] | None = None
) -> dict[tuple[str, int], list[dict]]:
    """Map (holiday_name, year) → everyone on call that day (WG then ALT), with initials."""
    holidays, _groups, credited = _holiday_credited(db, years=years)
    if not credited:
        return {}
    surgeon_ids = {sid for (_day, _gid), (sid, _mark) in credited.items()}
    surgeons = {
        s.id: s
        for s in db.query(Surgeon).filter(Surgeon.id.in_(surgeon_ids)).all()
    }
    # Prefer WG before ALT via group short label sort (ALT, WG → WG first with key).
    group_rank = {"WG": 0, "ALT": 1}
    buckets: dict[tuple[str, int], list[tuple[int, int, str, int]]] = defaultdict(list)
    for (day, group_id), (surgeon_id, mark) in credited.items():
        name = holidays.get(day)
        if not name or name in DISPLAY_ONLY_HOLIDAYS:
            continue
        surg = surgeons.get(surgeon_id)
        if not surg:
            continue
        rank = group_rank.get(mark, 9)
        buckets[(name, day.year)].append((rank, group_id, mark, surgeon_id))
    out: dict[tuple[str, int], list[dict]] = {}
    for key, rows in buckets.items():
        rows.sort(key=lambda r: (r[0], r[1], r[3]))
        people: list[dict] = []
        seen: set[int] = set()
        for _rank, _gid, mark, surgeon_id in rows:
            if surgeon_id in seen:
                continue
            seen.add(surgeon_id)
            surg = surgeons[surgeon_id]
            people.append({
                "surgeonId": surgeon_id,
                "initials": surg.initials,
                "group": mark,
            })
        out[key] = people
    return out


def attach_holiday_grids(
    history: list[dict],
    work: dict[tuple[int, str, int], str],
    *,
    years: list[int] | None = None,
    roster: dict[tuple[str, int], list[dict]] | None = None,
) -> list[dict]:
    """Attach holiday grid + worked list for the closable flyover (includes draft credit).

    Each year cell lists every doctor on call that holiday (initials); personal
    holidaysWorked still only counts the card's surgeon.
    """
    year_list = years or list(HOLIDAY_FLYOVER_YEARS)
    roster = roster or {}
    for row in history:
        surgeon_id = int(row["surgeonId"])
        grid = []
        worked = []
        for db_name, label in HOLIDAY_FLYOVER_ROWS:
            cells = []
            for year in year_list:
                people = roster.get((db_name, year), [])
                cells.append(people)
                mark = work.get((surgeon_id, db_name, year), "—")
                if mark != "—":
                    worked.append(f"{label} {year} ({mark})")
            grid.append({"name": label, "cells": cells})
        row["holidayYears"] = year_list
        row["holidayGrid"] = grid
        row["holidaysWorked"] = worked
    return history


def month_bounds(year: int, month: int) -> tuple[date, date, date]:
    """Return (month_start, month_end inclusive, month_end exclusive)."""
    start = date(year, month, 1)
    last = calendar_lib.monthrange(year, month)[1]
    end = date(year, month, last)
    return start, end, end + timedelta(days=1)


def history_for_month(db: Session, year: int, month: int) -> list[dict]:
    """YTD through end of month; month window = that calendar month."""
    start, _, month_end = month_bounds(year, month)
    return call_history(
        db,
        from_date=date(year, 1, 1),
        to_date=month_end,
        draft_from=start,
        draft_to=month_end,
    )


def board_for_month(db: Session, year: int, month: int) -> dict:
    """Native/portal-shared month board: groups, cells (draft overlays live), history."""
    start, end, month_end = month_bounds(year, month)
    history = history_for_month(db, year, month)
    groups = db.query(CallGroup).order_by(CallGroup.sort_order, CallGroup.id).all()
    surgeons = {
        s.id: s
        for s in db.query(Surgeon)
        .filter(Surgeon.is_active.is_(True), func.coalesce(Surgeon.staff_type, "physician") == "physician")
        .all()
    }
    leave = leave_flag_map(db, start, end)
    attach_leave_to_history(history, leave)
    attach_days_off_totals(db, history, year_start=date(year, 1, 1), month_start=start, month_end=end)
    fly_years = holiday_flyover_years(anchor_year=year)
    attach_holiday_grids(
        history,
        holiday_work_lookup(db, years=fly_years),
        years=fly_years,
        roster=holiday_roster_lookup(db, years=fly_years),
    )
    leave_by_date = leave_entries_by_date(db, start, end, surgeons=surgeons)
    leave_groups = leave_groups_by_date(leave_by_date)
    live = published_map(db, start, end)
    draft = draft_map(db, start, end)
    holidays = {h.date.isoformat(): h.name for h in holidays_between(db, start, end)}
    cells = []
    day = start
    while day <= end:
        for group in groups:
            key = f"{day.isoformat()}|{group.id}"
            has_draft = key in draft
            has_live = key in live
            draft_id = draft.get(key) if has_draft else None
            live_id = live.get(key) if has_live else None
            source, surgeon_id = displayed_call_cell(
                has_draft=has_draft,
                draft_id=draft_id,
                has_live=has_live,
                live_id=live_id,
            )
            flag = leave.get(f"{day.isoformat()}|{surgeon_id}", "") if surgeon_id else ""
            surg = surgeons.get(surgeon_id) if surgeon_id else None
            cells.append({
                "date": day.isoformat(),
                "callGroupId": group.id,
                "group": short_group_label(group),
                "surgeonId": surgeon_id,
                "initials": surg.initials if surg else ("NC" if source != "empty" and surgeon_id is None else ""),
                "source": source,
                "flag": flag,
                "holiday": holidays.get(day.isoformat(), ""),
            })
        day += timedelta(days=1)
    return {
        "month": f"{year:04d}-{month:02d}",
        "legend": "YTD calls/wknd · month calls/wknd · holidays/last",
        "history": history,
        "groups": [{"id": g.id, "name": g.name, "short": short_group_label(g)} for g in groups],
        "cells": cells,
        "leaveByDate": leave_by_date,
        "leaveGroupsByDate": leave_groups,
        "draftCount": len(draft),
        "changeCount": len(publish_changes(db, start, end)),
    }


def holidays_between(db: Session, start: date, end: date) -> list[Holiday]:
    return (
        db.query(Holiday)
        .filter(Holiday.date >= start, Holiday.date <= end)
        .order_by(Holiday.date)
        .all()
    )


def draft_assignments(db: Session, start: date, end: date) -> list[CallDraftAssignment]:
    return (
        db.query(CallDraftAssignment)
        .filter(CallDraftAssignment.date >= start, CallDraftAssignment.date <= end)
        .order_by(CallDraftAssignment.date, CallDraftAssignment.call_group_id)
        .all()
    )


def resolve_surgeon_id_by_initials(db: Session, initials: str) -> int:
    """Resolve typed initials (JB, CJ) to one active physician. Fail closed if ambiguous."""
    key = "".join(ch for ch in (initials or "").upper() if ch.isalpha())
    if len(key) < 2:
        raise HTTPException(400, "Enter two-letter initials")
    matches = [
        s
        for s in db.query(Surgeon)
        .filter(Surgeon.is_active.is_(True), func.coalesce(Surgeon.staff_type, "physician") == "physician")
        .all()
        if (s.initials or "").upper() == key
    ]
    if len(matches) == 1:
        return matches[0].id
    if not matches:
        raise HTTPException(400, f"No surgeon matches {key}")
    raise HTTPException(400, f"Ambiguous initials {key}")


def mirror_prod_cell_into_draft(
    db: Session,
    *,
    day: date,
    call_group_id: int | None,
    surgeon_id: int | None,
    previous_surgeon_id: int | None,
) -> None:
    """Copy one published cell into the builder unless an unpublished edit is waiting."""
    if call_group_id is None:
        return
    row = (
        db.query(CallDraftAssignment)
        .filter(
            CallDraftAssignment.date == day,
            CallDraftAssignment.call_group_id == call_group_id,
        )
        .first()
    )
    if row is not None and row.surgeon_id not in (previous_surgeon_id, surgeon_id):
        return
    if surgeon_id is None:
        if row is not None:
            db.delete(row)
        return
    if row is None:
        row = CallDraftAssignment(date=day, call_group_id=call_group_id)
        db.add(row)
    row.surgeon_id = surgeon_id


def displayed_call_cell(
    *,
    has_draft: bool,
    draft_id: int | None,
    has_live: bool,
    live_id: int | None,
) -> tuple[str, int | None]:
    """Builder shows an unpublished edit. A matching temp row shows as the live call."""
    pending = has_draft and (not has_live or draft_id != live_id)
    if pending:
        return "draft", draft_id
    if has_live:
        return "live", live_id
    return "empty", None


def upsert_draft(
    db: Session,
    *,
    day: date,
    call_group_id: int,
    surgeon_id: int | None,
    admin: AdminUser | None = None,
    surgeon: Surgeon | None = None,
) -> CallDraftAssignment:
    """Place or clear one draft cell. Does not write call_rotations."""
    if admin is None and surgeon is None:
        raise HTTPException(400, "Draft update needs an actor")
    if surgeon is not None:
        raise HTTPException(
            403,
            "Call Builder edits are portal-only. View on the phone; publish from the portal.",
        )
    if admin is not None:
        require_admin_call_builder(admin)
    if not db.get(CallGroup, call_group_id):
        raise HTTPException(404, "Call group not found")
    if surgeon_id is not None and not db.get(Surgeon, surgeon_id):
        raise HTTPException(404, "Surgeon not found")

    row = (
        db.query(CallDraftAssignment)
        .filter(
            CallDraftAssignment.date == day,
            CallDraftAssignment.call_group_id == call_group_id,
        )
        .first()
    )
    if row is None:
        row = CallDraftAssignment(date=day, call_group_id=call_group_id)
        db.add(row)
    row.surgeon_id = surgeon_id
    row.updated_by_admin_id = admin.id if admin else None
    row.updated_by_surgeon_id = surgeon.id if surgeon else None
    db.commit()
    db.refresh(row)
    return row


def clear_draft(
    db: Session,
    *,
    day: date,
    call_group_id: int,
    admin: AdminUser | None = None,
    surgeon: Surgeon | None = None,
) -> None:
    if surgeon is not None:
        raise HTTPException(
            403,
            "Call Builder edits are portal-only. View on the phone; publish from the portal.",
        )
    if admin is not None:
        require_admin_call_builder(admin)
    row = (
        db.query(CallDraftAssignment)
        .filter(
            CallDraftAssignment.date == day,
            CallDraftAssignment.call_group_id == call_group_id,
        )
        .first()
    )
    if row:
        db.delete(row)
        db.commit()


def clear_draft_month(
    db: Session,
    *,
    start: date,
    end: date,
    admin: AdminUser | None = None,
    surgeon: Surgeon | None = None,
) -> int:
    if surgeon is not None:
        raise HTTPException(
            403,
            "Call Builder edits are portal-only. View on the phone; publish from the portal.",
        )
    if admin is not None:
        require_admin_call_builder(admin)
    rows = draft_assignments(db, start, end)
    n = len(rows)
    for row in rows:
        db.delete(row)
    db.commit()
    return n


def short_group_label(group: CallGroup) -> str:
    name = (group.name or "").lower()
    if "altamonte" in name or name.startswith("alt"):
        return "ALT"
    return "WG"


def _normalize_leave_reason(reason: str | None) -> str:
    return " ".join((reason or "").strip().lower().replace("_", " ").split())


def _is_no_call(reason: str | None) -> bool:
    return _normalize_leave_reason(reason) == "no call"


def leave_label(reason: str | None) -> str:
    """Display label for an approved day-off reason (Vacation, No Call, Off, …)."""
    norm = _normalize_leave_reason(reason)
    if norm == "no call":
        return "No Call"
    if norm == "vacation":
        return "Vacation"
    if norm in ("", "day off", "off"):
        return "Off"
    return " ".join(part.capitalize() for part in norm.split())


def _leave_priority(label: str) -> int:
    """Higher wins when one surgeon has overlapping approved leave that day."""
    if label == "No Call":
        return 40
    if label == "Vacation":
        return 30
    if label == "Off":
        return 10
    return 20


def leave_flag_map(db: Session, start: date, end: date) -> dict[str, str]:
    """Keys are 'YYYY-MM-DD|surgeon_id' → leave label (approved only)."""
    rows = (
        db.query(DayOff)
        .filter(
            DayOff.status == "approved",
            DayOff.start_date <= end,
            DayOff.end_date >= start,
        )
        .all()
    )
    out: dict[str, str] = {}
    for row in rows:
        kind = leave_label(row.reason)
        current = max(row.start_date, start)
        last = min(row.end_date, end)
        while current <= last:
            key = f"{current.isoformat()}|{row.surgeon_id}"
            prev = out.get(key)
            if prev is None or _leave_priority(kind) > _leave_priority(prev):
                out[key] = kind
            current += timedelta(days=1)
    return out


def leave_entries_by_date(
    db: Session,
    start: date,
    end: date,
    *,
    surgeons: dict[int, Surgeon] | None = None,
) -> dict[str, list[dict]]:
    """Approved leave per day for Call Builder day cells (CALL-style Off list).

    Returns ISO date → [{surgeonId, initials, label}, ...] sorted by label priority
    then initials. Vacation, No Call, and other approved reasons are kept distinct.
    """
    leave = leave_flag_map(db, start, end)
    if not leave:
        return {}
    if surgeons is None:
        surgeons = {
            s.id: s
            for s in db.query(Surgeon)
            .filter(Surgeon.is_active.is_(True), func.coalesce(Surgeon.staff_type, "physician") == "physician")
            .all()
        }
    by_day: dict[str, list[dict]] = defaultdict(list)
    for key, label in leave.items():
        day_s, surgeon_s = key.split("|", 1)
        surgeon_id = int(surgeon_s)
        surg = surgeons.get(surgeon_id)
        if not surg:
            continue
        by_day[day_s].append({
            "surgeonId": surgeon_id,
            "initials": surg.initials,
            "label": label,
        })
    for day_s, entries in by_day.items():
        entries.sort(key=lambda row: (-_leave_priority(row["label"]), row["initials"] or "", row["surgeonId"]))
    return dict(by_day)


def leave_summary_by_surgeon(leave: dict[str, str]) -> dict[int, list[str]]:
    """Surgeon id → distinct leave labels in the window, highest priority first."""
    by_surgeon: dict[int, set[str]] = defaultdict(set)
    for key, label in leave.items():
        _, surgeon_s = key.split("|", 1)
        by_surgeon[int(surgeon_s)].add(label)
    return {
        surgeon_id: sorted(labels, key=lambda value: (-_leave_priority(value), value))
        for surgeon_id, labels in by_surgeon.items()
    }


def _leave_short(label: str) -> str:
    if label == "No Call":
        return "NC"
    if label == "Vacation":
        return "VAC"
    if label == "Off":
        return "OFF"
    return (label[:3] or "OFF").upper()


def leave_groups_by_date(leave_by_date: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Collapse per-day leave entries into CALL-style label groups for the template."""
    out: dict[str, list[dict]] = {}
    for day_s, entries in leave_by_date.items():
        grouped: dict[str, list[str]] = {}
        order: list[str] = []
        for entry in entries:
            label = entry["label"]
            if label not in grouped:
                grouped[label] = []
                order.append(label)
            initials = entry.get("initials") or ""
            if initials and initials not in grouped[label]:
                grouped[label].append(initials)
        out[day_s] = [
            {
                "label": label,
                "short": _leave_short(label),
                "initials": grouped[label],
                "initialsLine": " ".join(grouped[label]),
            }
            for label in order
        ]
    return out


def published_map(db: Session, start: date, end: date) -> dict[str, int | None]:
    """Keys 'YYYY-MM-DD|group_id' → surgeon_id (None = NO call row)."""
    rows = (
        db.query(CallRotation)
        .filter(CallRotation.date >= start, CallRotation.date <= end)
        .all()
    )
    return {
        f"{row.date.isoformat()}|{row.call_group_id}": row.surgeon_id
        for row in rows
        if row.call_group_id is not None
    }


def draft_map(db: Session, start: date, end: date) -> dict[str, int | None]:
    return {
        f"{row.date.isoformat()}|{row.call_group_id}": row.surgeon_id
        for row in draft_assignments(db, start, end)
    }


def publish_changes(db: Session, start: date, end: date) -> list[dict]:
    """Diff draft vs live Call Schedule for the month. Does not write."""
    groups = {g.id: g for g in db.query(CallGroup).order_by(CallGroup.sort_order, CallGroup.id).all()}
    surgeons = {s.id: s for s in db.query(Surgeon).all()}
    live = published_map(db, start, end)
    draft = draft_map(db, start, end)
    leave = leave_flag_map(db, start, end)
    changes = []
    for key, surgeon_id in sorted(draft.items()):
        day_s, group_s = key.split("|", 1)
        group_id = int(group_s)
        live_id = live.get(key, object())  # missing live cell ≠ None (NO call)
        if live_id is surgeon_id:
            continue
        group = groups.get(group_id)
        to_s = surgeons.get(surgeon_id) if surgeon_id else None
        from_s = surgeons.get(live_id) if isinstance(live_id, int) else None
        changes.append({
            "date": day_s,
            "callGroupId": group_id,
            "group": short_group_label(group) if group else str(group_id),
            "groupName": group.name if group else "",
            "fromSurgeonId": live_id if isinstance(live_id, int) else None,
            "fromInitials": from_s.initials if from_s else ("NC" if key in live and live[key] is None else "—"),
            "toSurgeonId": surgeon_id,
            "toInitials": to_s.initials if to_s else "NC",
            "flag": leave.get(f"{day_s}|{surgeon_id}", "") if surgeon_id else "",
        })
    return changes


def publish_draft(
    db: Session,
    *,
    start: date,
    end: date,
    admin: AdminUser,
) -> list[str]:
    """Copy builder rows onto the live call list. Matching temp rows stay so the builder shows them."""
    require_admin_call_builder(admin)
    warnings: list[str] = []
    changes = publish_changes(db, start, end)
    for change in changes:
        day = date.fromisoformat(change["date"])
        group_id = change["callGroupId"]
        to_id = change["toSurgeonId"]
        warnings.extend(assign_rotation(db, day, to_id, group_id, admin=admin) or [])
    return warnings


def page_data(db: Session, month_offset: int) -> dict:
    month = month_schedule_days(month_offset)
    days: list[date] = month["schedule_days"]
    start, end = days[0], days[-1]
    # History: year through end of this month (published call days); draft = this month
    history_from = date(start.year, 1, 1)
    month_end = end + timedelta(days=1)
    history = call_history(
        db,
        from_date=history_from,
        to_date=month_end,
        draft_from=start,
        draft_to=month_end,
    )
    groups = db.query(CallGroup).order_by(CallGroup.sort_order, CallGroup.id).all()
    surgeons = {
        s.id: s
        for s in db.query(Surgeon)
        .filter(Surgeon.is_active.is_(True), func.coalesce(Surgeon.staff_type, "physician") == "physician")
        .all()
    }
    leave = leave_flag_map(db, start, end)
    attach_leave_to_history(history, leave)
    attach_days_off_totals(db, history, year_start=date(start.year, 1, 1), month_start=start, month_end=end)
    fly_years = holiday_flyover_years(anchor_year=start.year)
    attach_holiday_grids(
        history,
        holiday_work_lookup(db, years=fly_years),
        years=fly_years,
        roster=holiday_roster_lookup(db, years=fly_years),
    )
    for row in history:
        surg = surgeons.get(int(row["surgeonId"]))
        row["canCallBuilder"] = bool(surg and getattr(surg, "can_call_builder", False))
    leave_by_date = leave_entries_by_date(db, start, end, surgeons=surgeons)
    leave_groups = leave_groups_by_date(leave_by_date)
    live = published_map(db, start, end)
    draft = draft_map(db, start, end)
    holidays = {h.date.isoformat(): h.name for h in holidays_between(db, start, end)}
    cells = []
    for day in days:
        for group in groups:
            key = f"{day.isoformat()}|{group.id}"
            has_draft = key in draft
            has_live = key in live
            draft_id = draft.get(key) if has_draft else None
            live_id = live.get(key) if has_live else None
            source, surgeon_id = displayed_call_cell(
                has_draft=has_draft,
                draft_id=draft_id,
                has_live=has_live,
                live_id=live_id,
            )
            flag = leave.get(f"{day.isoformat()}|{surgeon_id}", "") if surgeon_id else ""
            surg = surgeons.get(surgeon_id) if surgeon_id else None
            cells.append({
                "date": day.isoformat(),
                "day": day.day,
                "weekday": day.weekday(),  # Mon=0
                "callGroupId": group.id,
                "group": short_group_label(group),
                "surgeonId": surgeon_id,
                "initials": surg.initials if surg else ("NC" if source != "empty" and surgeon_id is None else ""),
                "source": source,
                "flag": flag,
                "holiday": holidays.get(day.isoformat(), ""),
            })
    cells_by_key = {f"{c['date']}|{c['callGroupId']}": c for c in cells}
    return {
        **month,
        "month_offset": month_offset,
        "groups": [{"id": g.id, "name": g.name, "short": short_group_label(g)} for g in groups],
        "history": history,
        "cells": cells,
        "cells_by_key": cells_by_key,
        "leave": leave,
        "leave_by_date": leave_by_date,
        "leave_groups_by_date": leave_groups,
        "holidays": holidays,
        "draft_count": len(draft),
        "change_count": len(publish_changes(db, start, end)),
        "today": practice_today(),
        "days_in_month": calendar_lib.monthrange(start.year, start.month)[1],
        "year": start.year,
        "month": start.month,
        "month_short": start.strftime("%b"),
    }
