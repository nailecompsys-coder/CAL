"""One account per person (Don, Nov 30): portal access is a setting on the person."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jinja2 import Environment, FileSystemLoader
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models import AdminUser, Base, Surgeon, SurgeonDevice
from app.person_accounts import (
    access_for,
    link_login_identities,
    linked_admin,
    save_person_access,
    sync_person_contact,
    unlink_before_delete,
)
from app.routers.native_otp_api import (
    NativeOtpRequestBody,
    NativeOtpVerifyBody,
    native_otp_request,
    native_otp_verify,
)
from app.surgeon_visibility import surgeon_is_hidden, surgeon_is_visible

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "templates"


def _request():
    from starlette.requests import Request

    return Request({
        "type": "http",
        "method": "POST",
        "path": "/api/native/otp/verify",
        "headers": [(b"user-agent", b"CAL Native Test")],
        "client": ("127.0.0.1", 12345),
    })


class PersonAccountsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self._env = patch.dict(os.environ, {"CAL_LOCAL_DEV_SURGEON_OTP": "", "CAL_LOCAL_DEV_SCHEDULER_OTP": ""})
        self._env.start()
        # Someone else keeps the practice managed, so access can be removed in tests.
        boss = Surgeon(first_name="Shannon", last_name="Zeh", staff_type="office", email="boss@example.com", is_active=True)
        self.db.add(boss)
        self.db.flush()
        self.db.add(AdminUser(username="boss", email="boss@example.com", password_hash="x", role="superadmin", is_active=True, surgeon_id=boss.id))
        self.db.commit()

    def tearDown(self):
        self._env.stop()
        self.db.close()
        self.engine.dispose()

    def _pa(self, **kw):
        person = Surgeon(
            first_name="Amy",
            last_name="Diehl",
            staff_type="staff",
            email=kw.get("email", "amy@example.com"),
            phone=kw.get("phone", "4075550100"),
            is_active=True,
        )
        self.db.add(person)
        self.db.commit()
        return person

    def test_access_is_created_on_the_person_and_follows_their_contact(self):
        amy = self._pa()
        self.assertEqual(save_person_access(self.db, amy, "admin"), "")
        self.db.commit()
        admin = linked_admin(self.db, amy.id)
        self.assertEqual(access_for(admin), "admin")
        self.assertEqual((admin.email, admin.first_name, admin.last_name), ("amy@example.com", "Amy", "Diehl"))

        amy.email = "amy.diehl@example.com"
        self.assertEqual(sync_person_contact(self.db, amy), "")
        self.db.commit()
        self.assertEqual(linked_admin(self.db, amy.id).email, "amy.diehl@example.com")
        self.assertEqual(self.db.query(AdminUser).count(), 2)  # still one login for Amy

    def test_access_none_switches_access_off_but_keeps_the_record(self):
        amy = self._pa()
        save_person_access(self.db, amy, "scheduler")
        self.db.commit()
        self.assertEqual(save_person_access(self.db, amy, "none"), "")
        self.db.commit()
        admin = linked_admin(self.db, amy.id)
        self.assertIsNotNone(admin)
        self.assertEqual(access_for(admin), "none")

    def test_access_needs_an_email(self):
        amy = self._pa(email=None)
        self.assertEqual(save_person_access(self.db, amy, "admin"), "user_invalid")

    def test_old_stand_alone_login_with_same_email_is_adopted_not_duplicated(self):
        amy = self._pa()
        self.db.add(AdminUser(username="amydiehl13", email="amy@example.com", password_hash="x", role="admin", is_active=True))
        self.db.commit()
        self.assertEqual(save_person_access(self.db, amy, "admin"), "")
        self.db.commit()
        self.assertEqual(linked_admin(self.db, amy.id).username, "amydiehl13")
        self.assertEqual(self.db.query(AdminUser).filter(AdminUser.email == "amy@example.com").count(), 1)

    def test_last_manager_keeps_access(self):
        boss_admin = self.db.query(AdminUser).filter_by(username="boss").one()
        boss = self.db.get(Surgeon, boss_admin.surgeon_id)
        self.assertEqual(save_person_access(self.db, boss, "none"), "last_admin")
        self.assertEqual(save_person_access(self.db, boss, "scheduler"), "last_admin")
        self.assertEqual(unlink_before_delete(self.db, boss.id), "last_admin")

    def test_sign_in_reaches_both_halves_of_the_account(self):
        amy = self._pa()
        save_person_access(self.db, amy, "admin")
        self.db.commit()
        admin = linked_admin(self.db, amy.id)
        self.assertEqual(link_login_identities(self.db, amy, None), (amy, admin))
        self.assertEqual(link_login_identities(self.db, None, admin), (amy, admin))

    def test_native_sign_in_by_phone_gives_person_and_portal_tokens(self):
        # Portal logins are matched by email; the person's phone must still reach them.
        amy = self._pa()
        save_person_access(self.db, amy, "admin")
        admin = linked_admin(self.db, amy.id)
        admin.phone = None
        self.db.commit()
        with patch("app.routers.native_otp_api.generate_sms_otp", return_value=(True, "123456", None)), patch(
            "app.routers.native_otp_api.send_email", return_value=True
        ):
            requested = native_otp_request(NativeOtpRequestBody(email="4075550100"), db=self.db)
        self.assertEqual(set(requested["roles"]), {"surgeon", "scheduler"})
        verified = native_otp_verify(NativeOtpVerifyBody(email="4075550100", code="123456"), request=_request(), db=self.db)
        self.assertEqual(set(verified["roles"]), {"surgeon", "scheduler"})
        self.assertTrue(verified["tokens"]["surgeon"])
        self.assertTrue(verified["tokens"]["scheduler"])
        self.assertEqual(self.db.query(SurgeonDevice).filter_by(surgeon_id=amy.id).count(), 1)

    def test_office_staff_are_hidden_and_land_on_scheduler(self):
        angie = Surgeon(first_name="Angelina", last_name="Sanders", staff_type="office", email="angie@example.com", is_active=True)
        self.db.add(angie)
        self.db.commit()
        self.assertTrue(surgeon_is_hidden(angie))
        self.assertFalse(surgeon_is_visible(angie))
        save_person_access(self.db, angie, "scheduler")
        self.db.commit()
        with patch("app.routers.native_otp_api._generate_otp", return_value="222222"), patch(
            "app.routers.native_otp_api.send_email", return_value=True
        ):
            native_otp_request(NativeOtpRequestBody(email="angie@example.com"), db=self.db)
        verified = native_otp_verify(NativeOtpVerifyBody(email="angie@example.com", code="222222"), request=_request(), db=self.db)
        self.assertEqual(verified["role"], "scheduler")
        self.assertEqual(set(verified["roles"]), {"surgeon", "scheduler"})

    def test_app_people_list_leaves_out_office_staff_with_clashing_initials(self):
        # Dec 1: office record "AS" (Angelina) clashed with Dr. "AS" and crashed the iPhone Time Off screen.
        from app.native_home_items import surgeons as native_people

        self.db.add(Surgeon(first_name="Alexander", last_name="Schroeder", staff_type="physician", email="as@example.com", is_active=True))
        self.db.add(Surgeon(first_name="Angelina", last_name="Sanders", staff_type="office", email="angie@example.com", is_active=True))
        self.db.commit()
        initials = [p["initials"] for p in native_people(self.db)]
        self.assertEqual(initials.count("AS"), 1)
        self.assertEqual(len(initials), len(set(initials)))

    def test_web_login_ignores_capitals_and_spaces(self):
        from app.auth import pwd_context
        from app.routers.auth import admin_login

        don = Surgeon(first_name="Don", last_name="Naile", staff_type="physician", email="don@example.com", is_active=True)
        self.db.add(don)
        self.db.flush()
        self.db.add(AdminUser(username="dnaile", email="Don@Example.com", password_hash=pwd_context.hash("pw-test"),
                              role="superadmin", is_active=True, surgeon_id=don.id))
        self.db.commit()
        for typed in ("Dnaile", " dnaile ", "don@example.com"):
            resp = admin_login(_request(), None, username=typed, password="pw-test", db=self.db)
            self.assertEqual(resp.status_code, 303, typed)


class PeoplePageTemplateTest(unittest.TestCase):
    def _render(self, filter_="all"):
        env = Environment(loader=FileSystemLoader(str(TEMPLATES)))
        env.filters["phone"] = lambda v: v or ""
        src = (TEMPLATES / "admin" / "settings_people.html").read_text()
        # Render only the page body; the base layout needs the full app context.
        body = src.split("{% block content %}", 1)[1].split("{% endblock %}", 1)[0]
        body = body.replace('{% include "admin/_settings_nav.html" %}', "")
        amy = SimpleNamespace(id=23, first_name="Amy", last_name="Diehl", full_name="Amy Diehl", initials="AD",
                              suffix="PA-C", staff_type="staff", email="amy@example.com", phone="", sort_order=0,
                              can_call_builder=False, is_active=True)
        cj = SimpleNamespace(id=12, first_name="Christopher", last_name="Johnson", full_name="Christopher Johnson",
                             initials="CJ", suffix="MD", staff_type="physician", email="cj@example.com", phone="",
                             sort_order=10, can_call_builder=True, is_active=True)
        angie = SimpleNamespace(id=40, first_name="Angelina", last_name="Sanders", full_name="Angelina Sanders",
                                initials="AS", suffix=None, staff_type="office", email="angie@example.com", phone="",
                                sort_order=0, can_call_builder=False, is_active=True)
        amy_login = SimpleNamespace(id=9, username="amydiehl13", role="admin", is_active=True, surgeon_id=23,
                                    notify_day_off_requests=False, notify_schedule_changes=False,
                                    sms_fallback_enabled=False, can_call_builder=True)
        angie_login = SimpleNamespace(id=6, username="angie", role="scheduler", is_active=True, surgeon_id=40,
                                      notify_day_off_requests=True, notify_schedule_changes=True,
                                      sms_fallback_enabled=False, can_call_builder=False)
        request = SimpleNamespace(query_params={"filter": filter_})
        return env.from_string(body).render(
            request=request,
            surgeons=[cj, amy, angie],
            access_rows={23: amy_login, 40: angie_login},
            admin_users=[amy_login, angie_login],
            unlinked_admins=[],
            admin=SimpleNamespace(role="superadmin"),
        )

    def test_each_person_is_listed_once_with_access_on_the_same_row(self):
        html = self._render()
        self.assertEqual(html.count('class="edit-user'), 3)
        self.assertIn('data-id="23"', html)
        self.assertIn('data-access-level="admin"', html)
        self.assertIn('data-access-level="none"', html)
        self.assertIn('data-position="office"', html)
        self.assertNotIn("@amydiehl13", html)  # no separate portal row for Amy

    def test_filters(self):
        self.assertEqual(self._render("staff").count('class="edit-user'), 1)       # Admins: Amy
        self.assertEqual(self._render("schedulers").count('class="edit-user'), 1)  # Angelina
        self.assertEqual(self._render("office").count('class="edit-user'), 1)
        self.assertEqual(self._render("pas").count('class="edit-user'), 1)
        self.assertEqual(self._render("surgeons").count('class="edit-user'), 1)

    def test_forms_offer_access_and_office_position(self):
        src = (TEMPLATES / "admin" / "settings_people.html").read_text()
        self.assertIn('id="edit-access-level" name="access_level"', src)
        self.assertIn('<option value="office">', src)
        self.assertNotIn("user_kind", src)
        self.assertNotIn("deactivates the current account and creates a new one", src)


if __name__ == "__main__":
    unittest.main()
