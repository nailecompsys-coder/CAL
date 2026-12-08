import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "test-secret")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import AdminNotification, AdminUser, Base
from app.fax_failure_alert import send_fax_failure_alert


class FaxFailureAlertTest(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine)()
        for name, phone in [("dnaile", "4075550100"), ("szeh", "4075550101"), ("angel", "4075550102")]:
            self.db.add(AdminUser(username=name, email=f"{name}@example.test", password_hash="x", is_active=True, phone=phone))
        self.db.commit()
        os.environ.pop("FAX_ALERT_ADMINS", None)

    def test_only_don_gets_the_alert_and_a_text(self):
        with patch("app.fax_failure_alert.send_sms") as sms:
            sent = send_fax_failure_alert(self.db, source_fax_id=509, reason="the OpenAI key was refused")
        self.assertEqual(sent, 1)
        notes = self.db.query(AdminNotification).all()
        self.assertEqual(len(notes), 1)
        self.assertEqual(self.db.get(AdminUser, notes[0].admin_user_id).username, "dnaile")
        self.assertIn("Fax 509", notes[0].body)
        sms.assert_called_once()
        self.assertEqual(sms.call_args[0][0], "4075550100")

    def test_recipients_can_be_widened_by_setting(self):
        os.environ["FAX_ALERT_ADMINS"] = "dnaile, SZEH"
        try:
            with patch("app.fax_failure_alert.send_sms"):
                sent = send_fax_failure_alert(self.db, source_fax_id=1, reason="x")
        finally:
            os.environ.pop("FAX_ALERT_ADMINS", None)
        self.assertEqual(sent, 2)


if __name__ == "__main__":
    unittest.main()
