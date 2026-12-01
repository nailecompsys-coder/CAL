import os
import unittest
from datetime import date
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "test-secret")

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.call_builder_service import (
    _history_statement,
    admin_can_manage_phone_access,
    attach_holiday_grids,
    attach_days_off_totals,
    attach_leave_to_history,
    call_history,
    clear_draft,
    holiday_roster_lookup,
    holiday_work_lookup,
    leave_flag_map,
    leave_groups_by_date,
    leave_label,
    leave_entries_by_date,
    publish_changes,
    publish_draft,
    require_admin_call_builder,
    require_admin_phone_access_manager,
    resolve_surgeon_id_by_initials,
    set_surgeon_phone_access,
    upsert_draft,
)
from app.models import (
    AdminUser,
    Base,
    CallCoverage,
    CallDraftAssignment,
    CallGroup,
    CallRotation,
    DayOff,
    Holiday,
    Surgeon,
)


class CallBuilderTest(unittest.TestCase):
    def setUp(self):
        _history_statement.cache_clear()
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)

    def tearDown(self):
        Base.metadata.drop_all(bind=self.engine)
        self.engine.dispose()

    def _seed(self, db):
        admin = AdminUser(
            username="cjohnson",
            email="chris@example.com",
            password_hash="x",
            first_name="Chris",
            last_name="Johnson",
            role="admin",
            can_call_builder=True,
        )
        blocked = AdminUser(
            username="angel",
            email="angel@example.com",
            password_hash="x",
            first_name="Angelina",
            last_name="Sanders",
            role="scheduler",
            can_call_builder=False,
        )
        chris = Surgeon(
            first_name="Christopher",
            last_name="Johnson",
            email="cj@example.com",
            is_active=True,
            staff_type="physician",
            can_call_builder=True,
            sort_order=10,
        )
        alex = Surgeon(
            first_name="Alex",
            last_name="Schroeder",
            email="as@example.com",
            is_active=True,
            staff_type="physician",
            sort_order=20,
        )
        nelson = Surgeon(
            first_name="Larry",
            last_name="Nelson",
            email="ln@example.com",
            is_active=True,
            staff_type="physician",
            sort_order=30,
        )
        wg = CallGroup(name="Winter Garden / Apopka / Minneola Hospital", sort_order=0)
        alt = CallGroup(name="Altamonte Hospital", sort_order=1)
        db.add_all([admin, blocked, chris, alex, nelson, wg, alt])
        db.add(Holiday(date=date(2026, 5, 25), name="Memorial Day"))
        db.add(Holiday(date=date(2026, 7, 4), name="July 4th"))
        db.commit()
        return admin, blocked, chris, alex, nelson, wg, alt

    def test_access_gate_and_draft_does_not_touch_rotations(self):
        db = self.Session()
        try:
            admin, blocked, chris, alex, _, wg, _ = self._seed(db)
            with self.assertRaises(HTTPException) as ctx:
                require_admin_call_builder(blocked)
            self.assertEqual(ctx.exception.status_code, 403)

            day = date(2026, 12, 5)
            upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=chris.id, admin=admin)
            self.assertEqual(db.query(CallDraftAssignment).count(), 1)
            self.assertEqual(db.query(CallRotation).count(), 0)

            clear_draft(db, day=day, call_group_id=wg.id, admin=admin)
            self.assertEqual(db.query(CallDraftAssignment).count(), 0)
            self.assertEqual(db.query(CallRotation).count(), 0)

            with self.assertRaises(HTTPException):
                upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=alex.id, admin=blocked)
        finally:
            db.close()

    def test_history_sql_counts_coverage_weekends_and_holidays(self):
        db = self.Session()
        try:
            _, _, chris, alex, nelson, wg, alt = self._seed(db)
            # Chris: Sat May 23 + Memorial Day (Mon) WG
            db.add(CallRotation(date=date(2026, 5, 23), call_group_id=wg.id, surgeon_id=chris.id))
            db.add(CallRotation(date=date(2026, 5, 25), call_group_id=wg.id, surgeon_id=chris.id))
            # Alex assigned July 4; Nelson covers — credit Nelson
            july = CallRotation(date=date(2026, 7, 4), call_group_id=alt.id, surgeon_id=alex.id)
            db.add(july)
            db.commit()
            db.refresh(july)
            db.add(CallCoverage(
                call_rotation_id=july.id,
                original_surgeon_id=alex.id,
                covering_surgeon_id=nelson.id,
                status="active",
            ))
            # Draft for Chris in December: Fri Dec 4 + Sat Dec 5 (weekend starts Friday).
            db.add(CallDraftAssignment(date=date(2026, 12, 4), call_group_id=wg.id, surgeon_id=chris.id))
            db.add(CallDraftAssignment(date=date(2026, 12, 5), call_group_id=wg.id, surgeon_id=chris.id))
            db.commit()

            rows = call_history(
                db,
                from_date=date(2026, 1, 1),
                to_date=date(2027, 1, 1),
                draft_from=date(2026, 12, 1),
                draft_to=date(2027, 1, 1),
            )
            by_id = {r["surgeonId"]: r for r in rows}
            # YTD board = published + drafts in range (May live + Dec drafts).
            # Weekend days = Sat May 23 + Fri Dec 4 + Sat Dec 5.
            self.assertEqual(by_id[chris.id]["callCount"], 4)
            self.assertEqual(by_id[chris.id]["weekendCount"], 3)
            self.assertEqual(by_id[chris.id]["holidayCount"], 1)
            self.assertEqual(by_id[chris.id]["lastHoliday"], "Memorial Day")
            self.assertEqual(by_id[chris.id]["lastHolidayAbbrev"], "Mem")
            self.assertEqual(by_id[chris.id]["loadLine"], "4/3 · 2/2 · 1/Mem")
            self.assertIn("Memorial Day/1", by_id[chris.id]["holidays"])
            self.assertEqual(by_id[chris.id]["draftCount"], 2)
            self.assertEqual(by_id[chris.id]["monthCallCount"], 2)
            self.assertEqual(by_id[chris.id]["monthWeekendCount"], 2)
            may = call_history(
                db,
                from_date=date(2026, 1, 1),
                to_date=date(2026, 6, 1),
                draft_from=date(2026, 5, 1),
                draft_to=date(2026, 6, 1),
            )
            may_by = {r["surgeonId"]: r for r in may}
            self.assertEqual(may_by[chris.id]["monthCallCount"], 2)
            self.assertEqual(may_by[chris.id]["monthWeekendCount"], 1)
            self.assertEqual(may_by[chris.id]["loadLine"], "2/1 · 2/1 · 1/Mem")

            self.assertEqual(by_id[nelson.id]["callCount"], 1)
            self.assertEqual(by_id[nelson.id]["holidayCount"], 1)
            self.assertEqual(by_id[nelson.id]["lastHolidayAbbrev"], "Jul4")
            self.assertIn("July 4th/2", by_id[nelson.id]["holidays"])
            # Alex was covered — not credited
            self.assertEqual(by_id[alex.id]["callCount"], 0)
            self.assertEqual(by_id[alex.id]["loadLine"], "0/0 · 0/0 · 0/—")
            # Practice rank order: chris 10, alex 20, nelson 30
            self.assertEqual([r["surgeonId"] for r in rows], [chris.id, alex.id, nelson.id])
        finally:
            db.close()


    def test_phone_access_checkbox_chris_amy_or_admin_only(self):
        db = self.Session()
        try:
            admin, blocked, chris, alex, _, _, _ = self._seed(db)
            self.assertTrue(admin_can_manage_phone_access(admin))
            self.assertFalse(admin_can_manage_phone_access(blocked))
            with self.assertRaises(HTTPException) as ctx:
                require_admin_phone_access_manager(blocked)
            self.assertEqual(ctx.exception.status_code, 403)

            self.assertFalse(alex.can_call_builder)
            set_surgeon_phone_access(db, surgeon_id=alex.id, enabled=True, admin=admin)
            db.refresh(alex)
            self.assertTrue(alex.can_call_builder)
            set_surgeon_phone_access(db, surgeon_id=alex.id, enabled=False, admin=admin)
            db.refresh(alex)
            self.assertFalse(alex.can_call_builder)
            self.assertTrue(chris.can_call_builder)
        finally:
            db.close()

    def test_surgeon_draft_rejected_phone_is_readonly(self):
        db = self.Session()
        try:
            admin, _, chris, _, _, wg, _ = self._seed(db)
            day = date(2026, 12, 8)
            with self.assertRaises(HTTPException) as ctx:
                upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=chris.id, surgeon=chris)
            self.assertEqual(ctx.exception.status_code, 403)
            with self.assertRaises(HTTPException) as ctx2:
                clear_draft(db, day=day, call_group_id=wg.id, surgeon=chris)
            self.assertEqual(ctx2.exception.status_code, 403)

            upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=chris.id, admin=admin)
            from app.call_builder_service import board_for_month
            board = board_for_month(db, 2026, 12)
            self.assertEqual(board["draftCount"], 1)
            cell = next(
                c for c in board["cells"]
                if c["date"] == day.isoformat() and c["callGroupId"] == wg.id
            )
            self.assertEqual(cell["source"], "draft")
            self.assertEqual(cell["surgeonId"], chris.id)
        finally:
            db.close()

    def test_publish_writes_live_and_keeps_the_builder_in_sync(self):
        db = self.Session()
        try:
            admin, _, chris, alex, _, wg, alt = self._seed(db)
            day = date(2026, 12, 12)
            upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=chris.id, admin=admin)
            upsert_draft(db, day=day, call_group_id=alt.id, surgeon_id=alex.id, admin=admin)
            changes = publish_changes(db, date(2026, 12, 1), date(2026, 12, 31))
            self.assertEqual(len(changes), 2)
            with patch("app.admin_call_schedule_action_service.send_push_to_surgeon"):
                warnings = publish_draft(
                    db, start=date(2026, 12, 1), end=date(2026, 12, 31), admin=admin,
                )
            self.assertEqual(warnings, [])
            live = db.query(CallRotation).filter(CallRotation.date == day).all()
            by_group = {r.call_group_id: r.surgeon_id for r in live}
            self.assertEqual(by_group[wg.id], chris.id)
            self.assertEqual(by_group[alt.id], alex.id)
            drafts = db.query(CallDraftAssignment).filter(CallDraftAssignment.date == day).all()
            draft_by_group = {row.call_group_id: row.surgeon_id for row in drafts}
            self.assertEqual(draft_by_group[wg.id], chris.id)
            self.assertEqual(draft_by_group[alt.id], alex.id)
            self.assertEqual(publish_changes(db, date(2026, 12, 1), date(2026, 12, 31)), [])
            from app.call_builder_service import board_for_month
            board = board_for_month(db, 2026, 12)
            cell = next(
                c for c in board["cells"]
                if c["date"] == day.isoformat() and c["callGroupId"] == wg.id
            )
            self.assertEqual(cell["source"], "live")
            self.assertEqual(cell["surgeonId"], chris.id)
        finally:
            db.close()

    def test_publish_alerts_only_when_one_on_call_person_replaces_another(self):
        db = self.Session()
        try:
            admin, _, chris, alex, _, wg, _alt = self._seed(db)
            day = date(2026, 12, 12)
            month = (date(2026, 12, 1), date(2026, 12, 31))
            upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=chris.id, admin=admin)
            with patch("app.admin_call_schedule_action_service.send_push_to_surgeon") as push:
                publish_draft(db, start=month[0], end=month[1], admin=admin)
            push.assert_not_called()

            upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=alex.id, admin=admin)
            with patch("app.admin_call_schedule_action_service.send_push_to_surgeon") as push:
                publish_draft(db, start=month[0], end=month[1], admin=admin)
            self.assertEqual(push.call_count, 2)
            notified = {call.args[0] for call in push.call_args_list}
            self.assertEqual(notified, {chris.id, alex.id})

            upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=None, admin=admin)
            with patch("app.admin_call_schedule_action_service.send_push_to_surgeon") as push:
                publish_draft(db, start=month[0], end=month[1], admin=admin)
            push.assert_not_called()
            live = db.query(CallRotation).filter(CallRotation.date == day, CallRotation.call_group_id == wg.id).one()
            self.assertIsNone(live.surgeon_id)
        finally:
            db.close()

    def test_live_call_change_shows_in_the_builder(self):
        db = self.Session()
        try:
            admin, _, chris, alex, _, wg, _alt = self._seed(db)
            day = date(2026, 12, 12)
            with patch("app.admin_call_schedule_action_service.send_push_to_surgeon"):
                from app.admin_call_schedule_action_service import assign_rotation
                assign_rotation(db, day, chris.id, wg.id, admin=admin)
            draft = db.query(CallDraftAssignment).one()
            self.assertEqual(draft.surgeon_id, chris.id)
            from app.call_builder_service import board_for_month
            board = board_for_month(db, 2026, 12)
            cell = next(
                c for c in board["cells"]
                if c["date"] == day.isoformat() and c["callGroupId"] == wg.id
            )
            self.assertEqual(cell["source"], "live")
            self.assertEqual(cell["initials"], "CJ")

            upsert_draft(db, day=day, call_group_id=wg.id, surgeon_id=alex.id, admin=admin)
            with patch("app.admin_call_schedule_action_service.send_push_to_surgeon"):
                assign_rotation(db, day, chris.id, wg.id, admin=admin)
            draft = db.query(CallDraftAssignment).one()
            self.assertEqual(draft.surgeon_id, alex.id)
            board = board_for_month(db, 2026, 12)
            cell = next(
                c for c in board["cells"]
                if c["date"] == day.isoformat() and c["callGroupId"] == wg.id
            )
            self.assertEqual(cell["source"], "draft")
            self.assertEqual(cell["surgeonId"], alex.id)
        finally:
            db.close()

    def test_holiday_grid_credits_coverage_year(self):
        db = self.Session()
        try:
            _, _, chris, alex, nelson, wg, alt = self._seed(db)
            # _seed already has Memorial Day 2026-05-25 and July 4th 2026-07-04
            db.add(Holiday(date=date(2025, 12, 24), name="Christmas Eve"))
            db.add(CallRotation(date=date(2026, 5, 25), call_group_id=wg.id, surgeon_id=chris.id))
            july = CallRotation(date=date(2026, 7, 4), call_group_id=alt.id, surgeon_id=alex.id)
            db.add(july)
            db.commit()
            db.refresh(july)
            db.add(CallCoverage(
                call_rotation_id=july.id,
                original_surgeon_id=alex.id,
                covering_surgeon_id=nelson.id,
                status="active",
            ))
            db.commit()
            db.add(CallDraftAssignment(date=date(2027, 11, 25), call_group_id=wg.id, surgeon_id=chris.id))
            db.add(Holiday(date=date(2027, 11, 25), name="Thanksgiving"))
            db.commit()
            work = holiday_work_lookup(db, years=[2025, 2026, 2027])
            roster = holiday_roster_lookup(db, years=[2025, 2026, 2027])
            self.assertEqual(work[(chris.id, "Memorial Day", 2026)], "WG")
            self.assertEqual(work[(nelson.id, "July 4th", 2026)], "ALT")
            self.assertNotIn((alex.id, "July 4th", 2026), work)
            self.assertEqual(work[(chris.id, "Thanksgiving", 2027)], "WG")
            self.assertEqual(
                roster[("Memorial Day", 2026)],
                [{"surgeonId": chris.id, "initials": "CJ", "group": "WG"}],
            )
            self.assertEqual(
                roster[("July 4th", 2026)],
                [{"surgeonId": nelson.id, "initials": "LN", "group": "ALT"}],
            )
            # Both groups on same holiday → both initials, WG then ALT.
            db.add(CallRotation(date=date(2026, 5, 25), call_group_id=alt.id, surgeon_id=nelson.id))
            db.commit()
            roster = holiday_roster_lookup(db, years=[2025, 2026, 2027])
            self.assertEqual(
                [p["initials"] for p in roster[("Memorial Day", 2026)]],
                ["CJ", "LN"],
            )
            history = [{"surgeonId": chris.id}, {"surgeonId": alex.id}, {"surgeonId": nelson.id}]
            attach_holiday_grids(history, work, years=[2025, 2026, 2027], roster=roster)
            mem = next(r for r in history[0]["holidayGrid"] if r["name"] == "Memorial Day")
            self.assertEqual([p["initials"] for p in mem["cells"][1]], ["CJ", "LN"])  # 2026
            # Same full roster on every card; personal worked list stays per surgeon.
            mem_alex = next(r for r in history[1]["holidayGrid"] if r["name"] == "Memorial Day")
            self.assertEqual([p["initials"] for p in mem_alex["cells"][1]], ["CJ", "LN"])
            self.assertIn("Memorial Day 2026 (WG)", history[0]["holidaysWorked"])
            self.assertIn("Thanksgiving 2027 (WG)", history[0]["holidaysWorked"])
            self.assertEqual(history[1]["holidaysWorked"], [])
            self.assertIn("July 4th 2026 (ALT)", history[2]["holidaysWorked"])
            # Halloween is display-only — not a work-holiday credit row.
            self.assertFalse(any(r["name"] == "Halloween" for r in history[0]["holidayGrid"]))
            self.assertTrue(any(r["name"] == "Presidents Day" for r in history[0]["holidayGrid"]))
            self.assertTrue(any(r["name"] == "Easter" for r in history[0]["holidayGrid"]))
            self.assertTrue(any(r["name"] == "Mother's Day" for r in history[0]["holidayGrid"]))
            self.assertTrue(any(r["name"] == "Father's Day" for r in history[0]["holidayGrid"]))
        finally:
            db.close()

    def test_resolve_surgeon_id_by_initials(self):
        db = self.Session()
        try:
            _, _, chris, alex, _, _, _ = self._seed(db)
            self.assertEqual(resolve_surgeon_id_by_initials(db, "cj"), chris.id)
            self.assertEqual(resolve_surgeon_id_by_initials(db, " AS "), alex.id)
            with self.assertRaises(HTTPException) as missing:
                resolve_surgeon_id_by_initials(db, "ZZ")
            self.assertEqual(missing.exception.status_code, 400)
            with self.assertRaises(HTTPException) as short:
                resolve_surgeon_id_by_initials(db, "C")
            self.assertEqual(short.exception.status_code, 400)
        finally:
            db.close()

    def test_days_off_running_totals_count_weekdays_and_skip_no_call(self):
        # Don, Dec 1: running days-off totals per doctor on the builder tiles.
        with self.Session() as db:
            doc = Surgeon(first_name="Lucy", last_name="Woodley", email="lw@example.com", is_active=True)
            db.add(doc)
            db.flush()
            db.add_all([
                DayOff(surgeon_id=doc.id, start_date=date(2026, 3, 6), end_date=date(2026, 3, 9),
                       status="approved", reason="Vacation"),          # Fri + Mon (weekend skipped) = 2
                DayOff(surgeon_id=doc.id, start_date=date(2026, 12, 2), end_date=date(2026, 12, 2),
                       status="approved", reason="Day Off", is_full_day=False),  # half day = 0.5
                DayOff(surgeon_id=doc.id, start_date=date(2026, 12, 3), end_date=date(2026, 12, 3),
                       status="approved", reason="No Call"),           # not time off
                DayOff(surgeon_id=doc.id, start_date=date(2026, 12, 4), end_date=date(2026, 12, 4),
                       status="pending", reason="Vacation"),           # not approved yet
                DayOff(surgeon_id=doc.id, start_date=date(2027, 1, 4), end_date=date(2027, 1, 4),
                       status="approved", reason="Vacation"),          # next year
            ])
            db.commit()
            history = [{"surgeonId": doc.id}]
            attach_days_off_totals(db, history, year_start=date(2026, 1, 1),
                                   month_start=date(2026, 12, 1), month_end=date(2026, 12, 31))
            self.assertEqual((history[0]["daysOffYtd"], history[0]["daysOffMonth"]), (2.5, 0.5))
            self.assertEqual(history[0]["daysOffLine"], "2.5/0.5")

    def test_leave_labels_vacation_and_no_call(self):
        self.assertEqual(leave_label("Vacation"), "Vacation")
        self.assertEqual(leave_label("no_call"), "No Call")
        self.assertEqual(leave_label("Day Off"), "Off")
        self.assertEqual(leave_label("day_off"), "Off")
        self.assertEqual(leave_label("Personal"), "Personal")

        db = self.Session()
        try:
            _, _, chris, alex, nelson, _, _ = self._seed(db)
            day = date(2026, 12, 15)
            db.add_all([
                DayOff(
                    surgeon_id=chris.id, start_date=day, end_date=day,
                    reason="Vacation", status="approved",
                ),
                DayOff(
                    surgeon_id=alex.id, start_date=day, end_date=day,
                    reason="Day Off", status="approved",
                ),
                DayOff(
                    surgeon_id=nelson.id, start_date=day, end_date=day,
                    reason="No Call", status="approved",
                ),
                # Pending must not appear
                DayOff(
                    surgeon_id=chris.id,
                    start_date=date(2026, 12, 16),
                    end_date=date(2026, 12, 16),
                    reason="Vacation",
                    status="pending",
                ),
            ])
            db.commit()
            leave = leave_flag_map(db, date(2026, 12, 1), date(2026, 12, 31))
            self.assertEqual(leave[f"2026-12-15|{chris.id}"], "Vacation")
            self.assertEqual(leave[f"2026-12-15|{alex.id}"], "Off")
            self.assertEqual(leave[f"2026-12-15|{nelson.id}"], "No Call")
            self.assertNotIn(f"2026-12-16|{chris.id}", leave)

            surgeons = {chris.id: chris, alex.id: alex, nelson.id: nelson}
            by_date = leave_entries_by_date(
                db, date(2026, 12, 1), date(2026, 12, 31), surgeons=surgeons,
            )
            groups = leave_groups_by_date(by_date)["2026-12-15"]
            by_short = {g["short"]: g["initialsLine"] for g in groups}
            self.assertEqual(by_short["NC"], nelson.initials)
            self.assertEqual(by_short["VAC"], chris.initials)
            self.assertEqual(by_short["OFF"], alex.initials)

            history = [
                {"surgeonId": chris.id, "leaveLabels": [], "leaveLine": ""},
                {"surgeonId": alex.id, "leaveLabels": [], "leaveLine": ""},
            ]
            attach_leave_to_history(history, leave)
            self.assertEqual(history[0]["leaveLine"], "Vacation")
            self.assertEqual(history[1]["leaveLine"], "Off")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
