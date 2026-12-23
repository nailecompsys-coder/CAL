import os
import unittest
from datetime import date, time

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "test-secret")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import (
    AprimaCachedAppointment,
    Base,
    Location,
    ScheduleCard,
    ScheduleCardActivity,
    Surgeon,
    SurgeonLocationSchedule,
)
from app.schedule_activity_normalization import normalize_aprima_payload, resolve_schedule_card
from app.schedule_card_projection_service import card_grid_page_data
from app.schedule_card_service import materialize_master_schedule_cards


DAY_CJ = date(2026, 12, 23)  # Wednesday
DAY_AS = date(2026, 12, 28)  # Monday
DAY_JF = date(2027, 1, 6)  # Wednesday
DAY_AS_JAN = date(2027, 1, 11)  # Monday
WEEK_START = date(2026, 12, 21)
WEEK_END = date(2027, 1, 15)


class AprimaCardMatchingTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        self.cj = Surgeon(
            first_name="Christopher", last_name="Johnson", email="cj@example.com",
            is_active=True, staff_type="physician",
        )
        self.asch = Surgeon(
            first_name="Alexander", last_name="Schroeder", email="as@example.com",
            is_active=True, staff_type="physician",
        )
        self.jf = Surgeon(
            first_name="Jorge", last_name="Florin", email="jf@example.com",
            is_active=True, staff_type="physician",
        )
        self.hp = Location(name="HP Clermont Clinic", abbreviation="CL-OV", location_type="clinic", is_active=True)
        self.minneola = Location(name="Minneola OR", abbreviation="MN-OR", location_type="hospital", is_active=True)
        self.cbo = Location(name="CBO Clinic", abbreviation="CBO-OV", location_type="clinic", is_active=True)
        self.db.add_all([self.cj, self.asch, self.jf, self.hp, self.minneola, self.cbo])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def _assign(self, surgeon, day, session, location):
        self.db.add(SurgeonLocationSchedule(
            surgeon_id=surgeon.id,
            day_of_week=day.weekday(),
            session=session,
            location_id=location.id,
            assignment_type="assigned",
        ))

    def _materialize(self):
        self.db.commit()
        materialize_master_schedule_cards(self.db, start=WEEK_START, end=WEEK_END)

    def _cards(self, surgeon, day):
        am = self.db.query(ScheduleCard).filter_by(surgeon_id=surgeon.id, date=day, session="am").one()
        pm = self.db.query(ScheduleCard).filter_by(surgeon_id=surgeon.id, date=day, session="pm").one()
        return am, pm

    def _cache_cbo(self, surgeon, day, start, appt_id="cbo-1"):
        payload = {
            "id": appt_id,
            "date": day.isoformat(),
            "start": start,
            "patientName": "Visit, Test",
            "surgeonInitials": surgeon.initials,
            "serviceSite": "Clermont Business Office",
            "appointmentType": "Follow Up",
        }
        cached = AprimaCachedAppointment(
            appointment_id=appt_id, kind="patient", date=day,
            content_hash=appt_id, payload_json="{}",
        )
        self.db.add(cached)
        normalize_aprima_payload(self.db, cached, payload)
        self.db.commit()
        return cached

    def _activity(self, appt_id):
        return self.db.query(ScheduleCardActivity).filter_by(
            source_system="aprima", source_record_key=appt_id,
        ).one()

    def test_am_assigned_pm_na_places_1130_cbo_on_pm_na(self):
        self._assign(self.cj, DAY_CJ, "am", self.hp)
        self._materialize()
        am, pm = self._cards(self.cj, DAY_CJ)
        self.assertEqual(am.effective_location_id, self.hp.id)
        self.assertEqual(pm.effective_state, "na")

        cached = self._cache_cbo(self.cj, DAY_CJ, "11:30", "cj-1130")
        line = self._activity("cj-1130")

        self.assertEqual(cached.location_id, self.cbo.id)
        self.assertEqual(cached.schedule_card_id, pm.id)
        self.assertEqual(cached.session, "pm")
        self.assertEqual(line.schedule_card_id, pm.id)
        self.assertEqual(line.session, "pm")
        self.assertEqual(line.location_id, self.cbo.id)

        grid = card_grid_page_data(self.db, DAY_CJ, DAY_CJ)["grid"][self.cj.id][DAY_CJ]
        self.assertEqual(grid["am"]["label"], "CL-OV")
        self.assertEqual(grid["am"]["count"], 0)
        self.assertEqual(grid["pm"]["label"], "CBO-OV")
        self.assertEqual(grid["pm"]["count_label"], "1 visit")

    def test_am_na_pm_assigned_places_noon_cbo_on_am_na(self):
        self._assign(self.asch, DAY_AS, "pm", self.hp)
        self._materialize()
        am, pm = self._cards(self.asch, DAY_AS)
        self.assertEqual(am.effective_state, "na")
        self.assertEqual(pm.effective_location_id, self.hp.id)

        cached = self._cache_cbo(self.asch, DAY_AS, "12:00", "as-1200")
        line = self._activity("as-1200")

        self.assertEqual(cached.schedule_card_id, am.id)
        self.assertEqual(cached.session, "am")
        self.assertEqual(line.schedule_card_id, am.id)
        self.assertEqual(line.session, "am")

        grid = card_grid_page_data(self.db, DAY_AS, DAY_AS)["grid"][self.asch.id][DAY_AS]
        self.assertEqual(grid["am"]["label"], "CBO-OV")
        self.assertEqual(grid["pm"]["label"], "CL-OV")
        self.assertEqual(grid["pm"]["count"], 0)

    def test_am_or_pm_na_places_1100_cbo_on_pm_na(self):
        self._assign(self.jf, DAY_JF, "am", self.minneola)
        self._materialize()
        am, pm = self._cards(self.jf, DAY_JF)
        cached = self._cache_cbo(self.jf, DAY_JF, "11:00", "jf-1100")
        line = self._activity("jf-1100")

        self.assertEqual(cached.schedule_card_id, pm.id)
        self.assertEqual(line.schedule_card_id, pm.id)
        self.assertEqual(line.session, "pm")
        grid = card_grid_page_data(self.db, DAY_JF, DAY_JF)["grid"][self.jf.id][DAY_JF]
        self.assertEqual(grid["am"]["label"], "MN-OR")
        self.assertEqual(grid["am"]["count"], 0)
        self.assertEqual(grid["pm"]["label"], "CBO-OV")

    def test_jan_am_na_pm_assigned_places_noon_cbo_on_am_na(self):
        self._assign(self.asch, DAY_AS_JAN, "pm", self.hp)
        self._materialize()
        am, pm = self._cards(self.asch, DAY_AS_JAN)
        cached = self._cache_cbo(self.asch, DAY_AS_JAN, "12:00", "as-jan-1200")
        self.assertEqual(cached.schedule_card_id, am.id)
        self.assertEqual(self._activity("as-jan-1200").session, "am")
        self.assertNotEqual(cached.schedule_card_id, pm.id)

    def test_matching_cbo_card_still_wins_over_na(self):
        self._assign(self.cj, DAY_CJ, "am", self.cbo)
        self._materialize()
        am, pm = self._cards(self.cj, DAY_CJ)
        self.assertEqual(pm.effective_state, "na")

        cached = self._cache_cbo(self.cj, DAY_CJ, "11:30", "cbo-match")
        self.assertEqual(cached.schedule_card_id, am.id)
        self.assertEqual(cached.session, "am")
        self.assertEqual(self._activity("cbo-match").schedule_card_id, am.id)

    def test_matching_cbo_card_on_other_half_day_wins_over_assigned_clinic(self):
        self._assign(self.cj, DAY_CJ, "am", self.hp)
        self._assign(self.cj, DAY_CJ, "pm", self.cbo)
        self._materialize()
        am, pm = self._cards(self.cj, DAY_CJ)

        cached = self._cache_cbo(self.cj, DAY_CJ, "11:30", "cbo-other-half")
        self.assertEqual(cached.schedule_card_id, pm.id)
        self.assertEqual(cached.session, "pm")
        self.assertNotEqual(cached.schedule_card_id, am.id)

    def test_no_na_and_no_cbo_card_keeps_visit_on_existing_session_card(self):
        self._assign(self.cj, DAY_CJ, "am", self.hp)
        self._assign(self.cj, DAY_CJ, "pm", self.minneola)
        self._materialize()
        am, pm = self._cards(self.cj, DAY_CJ)
        before = self.db.query(ScheduleCard).count()

        cached = self._cache_cbo(self.cj, DAY_CJ, "11:30", "no-na")
        line = self._activity("no-na")

        self.assertEqual(self.db.query(ScheduleCard).count(), before)
        self.assertEqual(cached.schedule_card_id, am.id)
        self.assertEqual(line.schedule_card_id, am.id)
        self.assertEqual(line.session, "am")
        self.assertEqual(line.location_id, self.cbo.id)
        self.assertEqual(am.effective_location_id, self.hp.id)
        self.assertEqual(pm.effective_location_id, self.minneola.id)

    def test_missing_cards_does_not_create_a_card(self):
        cached = self._cache_cbo(self.cj, DAY_CJ, "11:30", "no-cards")
        self.assertIsNone(cached.schedule_card_id)
        self.assertEqual(self.db.query(ScheduleCard).count(), 0)
        self.assertEqual(
            self.db.query(ScheduleCardActivity).filter_by(source_record_key="no-cards").count(),
            0,
        )

    def test_resolve_schedule_card_location_match_same_session(self):
        self._assign(self.jf, DAY_JF, "am", self.minneola)
        self._materialize()
        am, pm = self._cards(self.jf, DAY_JF)
        card = resolve_schedule_card(
            self.db,
            surgeon_id=self.jf.id,
            day=DAY_JF,
            location_id=self.minneola.id,
            start_time=time(7, 30),
            preferred_session="am",
        )
        self.assertEqual(card.id, am.id)
        self.assertNotEqual(card.id, pm.id)

    def test_resolve_schedule_card_prefers_na_over_other_location(self):
        self._assign(self.jf, DAY_JF, "am", self.minneola)
        self._materialize()
        am, pm = self._cards(self.jf, DAY_JF)
        card = resolve_schedule_card(
            self.db,
            surgeon_id=self.jf.id,
            day=DAY_JF,
            location_id=self.cbo.id,
            start_time=time(11, 0),
        )
        self.assertEqual(card.id, pm.id)
        self.assertEqual(card.effective_state, "na")
        self.assertNotEqual(card.id, am.id)


if __name__ == "__main__":
    unittest.main()
