from datetime import date, datetime, time
from sqlalchemy import (
    Boolean, Column, Date, DateTime, ForeignKey, Index, Integer,
    CheckConstraint, ForeignKeyConstraint, String, Text, Time, UniqueConstraint, func, text,
)
from sqlalchemy.orm import relationship
from .database import Base


class AdminUser(Base):
    __tablename__ = "admin_users"
    id = Column(Integer, primary_key=True)
    username = Column(String(64), unique=True, nullable=False)
    first_name = Column(String(64))
    last_name = Column(String(64))
    email = Column(String(255), unique=True, nullable=False)
    phone = Column(String(32))
    password_hash = Column(String(255), nullable=False)
    role = Column(String(32), default="admin")  # admin | scheduler | superadmin
    notify_day_off_requests = Column(Boolean, default=True, server_default="true")
    notify_schedule_changes = Column(Boolean, default=True, server_default="true")
    sms_fallback_enabled = Column(Boolean, default=False, server_default="false")
    can_call_builder = Column(Boolean, default=False, server_default="false", nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, server_default=func.now())
    # Don (Nov 30): one account per person. Portal access belongs to a person
    # record; this row only holds the access level, alerts and portal password.
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), unique=True, nullable=True)

    person = relationship("Surgeon", foreign_keys=[surgeon_id])

    @property
    def full_name(self) -> str:
        name = f"{self.first_name or ''} {self.last_name or ''}".strip()
        return name or self.username


class AdminOtpChallenge(Base):
    __tablename__ = "admin_otp_challenges"
    id = Column(Integer, primary_key=True)
    admin_user_id = Column(Integer, ForeignKey("admin_users.id"), nullable=False)
    token_hash = Column(String(255), nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())

    admin_user = relationship("AdminUser")


class NativeSupportPreviewGrant(Base):
    """One-use, admin-issued code for a short read-only native simulator preview."""
    __tablename__ = "native_support_preview_grants"
    id = Column(Integer, primary_key=True)
    admin_user_id = Column(Integer, ForeignKey("admin_users.id"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    code_hash = Column(String(64), unique=True, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    redeemed_at = Column(DateTime(timezone=True))
    redeemed_ip = Column(String(64))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    admin_user = relationship("AdminUser")
    surgeon = relationship("Surgeon")


class SiteSettings(Base):
    __tablename__ = "site_settings"
    id = Column(Integer, primary_key=True)           # always row 1
    practice_name = Column(String(128), default="Mid Florida Surgical")
    practice_address = Column(String(255))
    practice_city = Column(String(64))
    practice_state = Column(String(32))
    practice_zip = Column(String(16))
    practice_phone = Column(String(32))
    practice_email = Column(String(255))
    logo_filename = Column(String(255))              # e.g. "logo.png" stored in static/uploads/
    show_or_patient_procedure_form = Column(Boolean, default=False, server_default="false")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class SchedulingRuleConfig(Base):
    """Per-rule config for the scheduling rules engine. One row per rule_id."""
    __tablename__ = "scheduling_rule_config"
    id = Column(Integer, primary_key=True)
    rule_id = Column(String(64), unique=True, nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    config = Column(Text)  # JSON object: e.g. {"minutes": 30}
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class GrokBotRule(Base):
    """Plain-language rules Grok-BOT follows on the live board."""
    __tablename__ = "grok_bot_rules"
    id = Column(Integer, primary_key=True)
    rule_id = Column(String(64), unique=True, nullable=False)
    title = Column(String(128), nullable=False)
    instruction = Column(Text, nullable=False)
    handler = Column(String(64), default="", server_default="")
    enabled = Column(Boolean, default=True, nullable=False, server_default="true")
    is_builtin = Column(Boolean, default=False, nullable=False, server_default="false")
    sort_order = Column(Integer, default=100, nullable=False, server_default="100")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class Location(Base):
    __tablename__ = "locations"
    id = Column(Integer, primary_key=True)
    name = Column(String(128), nullable=False)
    abbreviation = Column(String(12), nullable=False, default="LOC", server_default="LOC")
    address = Column(String(255))
    city = Column(String(64))
    phone = Column(String(32))
    location_type = Column(String(16), default="clinic", server_default="clinic")  # clinic | hospital
    color = Column(String(16), default="#0ea5e9")  # color for calendar
    is_active = Column(Boolean, default=True)
    # Geographic block group for "who's where"; never used for call assignment.
    block_group_id = Column(Integer, ForeignKey("call_groups.id", ondelete="SET NULL"))


class Surgeon(Base):
    __tablename__ = "surgeons"
    id = Column(Integer, primary_key=True)
    first_name = Column(String(64), nullable=False)
    last_name = Column(String(64), nullable=False)
    specialty = Column(String(128))
    suffix = Column(String(32))   # MD, DO, MD FACS, PA-C, NP, etc.
    staff_type = Column(String(16), default="physician", server_default="physician")  # physician (surgeon) | staff (PA)
    email = Column(String(255), unique=True)
    phone = Column(String(32))
    color = Column(String(16), default="#ffffff", server_default="#ffffff")  # reserved; calendar uses facility colors only
    sort_order = Column(Integer, default=0, server_default="0")
    can_call_builder = Column(Boolean, default=False, server_default="false", nullable=False)
    # Native APNs/Expo custom sound filename in the iOS app bundle (e.g. bagpipes.wav). Null = default.
    push_sound = Column(String(64), nullable=True)
    # Chris (Nov 20): exempt surgeons are outside the time-off group yellow/red rules.
    # Their requests get no color and they never count toward anyone else's.
    time_off_exempt = Column(Boolean, default=False, server_default="false", nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, server_default=func.now())

    devices = relationship("SurgeonDevice", back_populates="surgeon", cascade="all, delete-orphan")
    magic_links = relationship("MagicLink", back_populates="surgeon", cascade="all, delete-orphan")
    call_rotations = relationship("CallRotation", back_populates="surgeon", cascade="all, delete-orphan")
    days_off = relationship("DayOff", back_populates="surgeon", cascade="all, delete-orphan")
    meeting_attendees = relationship("MeetingAttendee", back_populates="surgeon", cascade="all, delete-orphan")
    availability = relationship("Availability", back_populates="surgeon", cascade="all, delete-orphan")
    push_subscriptions = relationship("PushSubscription", back_populates="surgeon", cascade="all, delete-orphan")
    native_push_tokens = relationship("NativePushToken", back_populates="surgeon", cascade="all, delete-orphan")
    native_schedule_alerts = relationship("NativeScheduleAlert", back_populates="surgeon", cascade="all, delete-orphan")
    location_schedules = relationship("SurgeonLocationSchedule", back_populates="surgeon", cascade="all, delete-orphan")
    location_overrides = relationship("LocationOverride", back_populates="surgeon", cascade="all, delete-orphan")
    day_items = relationship("SurgeonDayItem", back_populates="surgeon", cascade="all, delete-orphan")
    clinic_group_memberships = relationship("ClinicGroupMember", back_populates="surgeon", cascade="all, delete-orphan")
    surgical_blocks = relationship("SurgicalBlock", back_populates="surgeon", cascade="all, delete-orphan")
    or_block_instances = relationship("ORBlockInstance", foreign_keys="ORBlockInstance.assigned_surgeon_id", back_populates="assigned_surgeon")

    def _strip_dr(self, name: str) -> str:
        """Remove leading 'Dr.' or 'Dr ' for display; do not store prefix in DB."""
        if not name:
            return name
        s = name.strip()
        if s.upper().startswith("DR."):
            return s[3:].strip()
        if s.upper().startswith("DR "):
            return s[2:].strip()
        return s

    @property
    def full_name(self) -> str:
        first = self._strip_dr(self.first_name or "")
        last = self._strip_dr(self.last_name or "")
        return f"{first} {last}".strip() or f"{self.first_name or ''} {self.last_name or ''}".strip()

    @property
    def initials(self):
        f = (self.first_name or "").strip()
        l = (self.last_name or "").strip()
        return f"{f[0] if f else '?'}{l[0] if l else '?'}".upper()


class SurgeonOcrAlias(Base):
    """OCR last-name token → existing roster surgeon (admin rematch; never a new doctor)."""
    __tablename__ = "surgeon_ocr_aliases"
    id = Column(Integer, primary_key=True)
    token = Column(String(64), unique=True, nullable=False)  # normalized OCR last token
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    surgeon = relationship("Surgeon")


class MagicLink(Base):
    __tablename__ = "magic_links"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    token_hash = Column(String(255), unique=True, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())

    surgeon = relationship("Surgeon", back_populates="magic_links")


class SurgeonOtpAuditLog(Base):
    __tablename__ = "surgeon_otp_audit_logs"
    id = Column(Integer, primary_key=True)
    action = Column(String(16), nullable=False)  # request | verify
    submitted_email = Column(String(255), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    matched = Column(Boolean, default=False, nullable=False)
    delivery_channel = Column(String(16))  # sms | email | none
    delivery_success = Column(Boolean)
    result = Column(String(32), nullable=False)  # requested | verified | invalid_email | invalid_code | delivery_failed
    failure_reason = Column(Text)
    client_ip = Column(String(64))
    user_agent = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    surgeon = relationship("Surgeon")


class SurgeonDevice(Base):
    __tablename__ = "surgeon_devices"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    device_name = Column(String(128))  # e.g. "iPhone 15 Pro"
    user_agent = Column(Text)
    token_hash = Column(String(255), unique=True, nullable=False)  # session token
    registered_at = Column(DateTime, server_default=func.now())
    last_seen = Column(DateTime)
    is_active = Column(Boolean, default=True)

    surgeon = relationship("Surgeon", back_populates="devices")
    push_subscriptions = relationship("PushSubscription", back_populates="device")


class SurgeonLocationSchedule(Base):
    """Default weekly schedule template: what a surgeon does each AM/PM session Mon-Fri."""
    __tablename__ = "surgeon_location_schedules"
    __table_args__ = (UniqueConstraint("surgeon_id", "day_of_week", "session"),)
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)  # null when float/off
    day_of_week = Column(Integer, nullable=False)  # 0=Mon ... 4=Fri
    session = Column(String(4), nullable=False, default="am")  # am | pm
    # assigned = has location; float = available wherever needed; off = not working that session
    assignment_type = Column(String(16), nullable=False, default="assigned", server_default="assigned")
    # all, 1, 2, 3, 4, 5, 1,3,5, 2,4. Week means nth weekday in the month.
    week_pattern = Column(String(16), nullable=False, default="all", server_default="all")

    surgeon = relationship("Surgeon", back_populates="location_schedules")
    location = relationship("Location")


class CallRotationTemplate(Base):
    """Ordered surgeon rotation for a call group — used to auto-fill call schedule."""
    __tablename__ = "call_rotation_templates"
    __table_args__ = (
        UniqueConstraint("call_group_id", "surgeon_id"),
        UniqueConstraint("call_group_id", "position"),
    )
    id = Column(Integer, primary_key=True)
    call_group_id = Column(Integer, ForeignKey("call_groups.id"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    position = Column(Integer, nullable=False)  # 1 = first in rotation

    call_group = relationship("CallGroup")
    surgeon = relationship("Surgeon")


class LocationOverride(Base):
    """Manual per-day location override for a surgeon."""
    __tablename__ = "location_overrides"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    location_id = Column(Integer, ForeignKey("locations.id"))  # null = no clinic that day
    date = Column(Date, nullable=False)
    notes = Column(Text)

    surgeon = relationship("Surgeon", back_populates="location_overrides")
    location = relationship("Location")


class CallGroup(Base):
    __tablename__ = "call_groups"
    id = Column(Integer, primary_key=True)
    name = Column(String(128), nullable=False)
    sort_order = Column(Integer, default=0, server_default="0")

    locations = relationship(
        "CallGroupLocation",
        back_populates="call_group",
        cascade="all, delete-orphan",
    )
    rotations = relationship("CallRotation", back_populates="call_group")


class CallGroupLocation(Base):
    """Many-to-many: a call group can cover multiple locations (hospitals/clinics)."""
    __tablename__ = "call_group_locations"
    __table_args__ = (UniqueConstraint("call_group_id", "location_id"),)
    id = Column(Integer, primary_key=True)
    call_group_id = Column(Integer, ForeignKey("call_groups.id"), nullable=False)
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False)

    call_group = relationship("CallGroup", back_populates="locations")
    location = relationship("Location")


class CallRotation(Base):
    __tablename__ = "call_rotations"
    __table_args__ = (UniqueConstraint("date", "call_group_id"),)
    id = Column(Integer, primary_key=True)
    call_group_id = Column(Integer, ForeignKey("call_groups.id"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)  # null = NO call
    date = Column(Date, nullable=False)
    rotation_type = Column(String(16), default="primary")  # always primary; kept for legacy compat
    notes = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    surgeon = relationship("Surgeon", back_populates="call_rotations")
    call_group = relationship("CallGroup", back_populates="rotations")
    coverages = relationship("CallCoverage", back_populates="rotation", cascade="all, delete-orphan")
    backup = relationship("CallBackup", back_populates="rotation", uselist=False, cascade="all, delete-orphan")

    @property
    def active_coverage(self):
        for coverage in self.coverages or []:
            if coverage.status == "active":
                return coverage
        return None


class CallCoverage(Base):
    """One-day on-call coverage overlay: original assignee stays visible, covering surgeon handles that day."""
    __tablename__ = "call_coverages"
    id = Column(Integer, primary_key=True)
    call_rotation_id = Column(Integer, ForeignKey("call_rotations.id"), nullable=False)
    original_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    covering_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    requested_by_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    status = Column(String(16), default="active", server_default="active")  # active | canceled
    notes = Column(Text)
    created_at = Column(DateTime, server_default=func.now())
    canceled_at = Column(DateTime)

    rotation = relationship("CallRotation", back_populates="coverages")
    original_surgeon = relationship("Surgeon", foreign_keys=[original_surgeon_id])
    covering_surgeon = relationship("Surgeon", foreign_keys=[covering_surgeon_id])
    requested_by_surgeon = relationship("Surgeon", foreign_keys=[requested_by_surgeon_id])


class CallBackup(Base):
    """Optional backup for one call assignment; does not change who holds call."""
    __tablename__ = "call_backups"
    id = Column(Integer, primary_key=True)
    call_rotation_id = Column(Integer, ForeignKey("call_rotations.id", ondelete="CASCADE"), nullable=False, unique=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    note = Column(Text)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    rotation = relationship("CallRotation", back_populates="backup")
    surgeon = relationship("Surgeon")


class CallDailyAssignment(Base):
    """Old per-hospital copy. Screens read call_rotations and join the group's hospitals."""
    __tablename__ = "call_daily_assignments"
    __table_args__ = (UniqueConstraint("date", "location_id"),)

    id = Column(Integer, primary_key=True)
    date = Column(Date, nullable=False, index=True)
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False, index=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False, index=True)
    call_group_id = Column(Integer, ForeignKey("call_groups.id"), nullable=False, index=True)
    call_rotation_id = Column(Integer, ForeignKey("call_rotations.id", ondelete="CASCADE"), nullable=False, index=True)
    call_coverage_id = Column(Integer, ForeignKey("call_coverages.id", ondelete="SET NULL"), nullable=True, index=True)
    original_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    location = relationship("Location")
    surgeon = relationship("Surgeon", foreign_keys=[surgeon_id])
    original_surgeon = relationship("Surgeon", foreign_keys=[original_surgeon_id])
    call_group = relationship("CallGroup")
    call_rotation = relationship("CallRotation")
    call_coverage = relationship("CallCoverage")


class Holiday(Base):
    """National holidays used for call-load history (Call Builder)."""
    __tablename__ = "holidays"
    __table_args__ = (UniqueConstraint("date"),)
    id = Column(Integer, primary_key=True)
    date = Column(Date, nullable=False)
    name = Column(String(64), nullable=False)


class CallDraftAssignment(Base):
    """Temporary Call Builder list. Publish copies each row onto call_rotations."""
    __tablename__ = "call_draft_assignments"
    __table_args__ = (UniqueConstraint("date", "call_group_id"),)
    id = Column(Integer, primary_key=True)
    date = Column(Date, nullable=False, index=True)
    call_group_id = Column(Integer, ForeignKey("call_groups.id"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)  # null = drafted NO call
    updated_by_admin_id = Column(Integer, ForeignKey("admin_users.id"), nullable=True)
    updated_by_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    call_group = relationship("CallGroup")
    surgeon = relationship("Surgeon", foreign_keys=[surgeon_id])
    updated_by_admin = relationship("AdminUser", foreign_keys=[updated_by_admin_id])
    updated_by_surgeon = relationship("Surgeon", foreign_keys=[updated_by_surgeon_id])


class CallScheduleAuditLog(Base):
    """Who changed on-call assignments/swaps — portal audit for Shannon."""
    __tablename__ = "call_schedule_audit_logs"
    id = Column(Integer, primary_key=True)
    action = Column(String(32), nullable=False)  # assign | clear | cover | cover_clear
    source = Column(String(16), nullable=False, default="portal", server_default="portal")  # portal | native
    event_date = Column(Date, nullable=False)
    call_group_id = Column(Integer, ForeignKey("call_groups.id"), nullable=True)
    call_group_name = Column(String(128))
    rotation_id = Column(Integer)
    coverage_id = Column(Integer)
    from_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    to_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    actor_admin_id = Column(Integer, ForeignKey("admin_users.id"), nullable=True)
    actor_surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    actor_label = Column(String(255), nullable=False, default="unknown")
    notes = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    call_group = relationship("CallGroup")
    from_surgeon = relationship("Surgeon", foreign_keys=[from_surgeon_id])
    to_surgeon = relationship("Surgeon", foreign_keys=[to_surgeon_id])
    actor_admin = relationship("AdminUser", foreign_keys=[actor_admin_id])
    actor_surgeon = relationship("Surgeon", foreign_keys=[actor_surgeon_id])


class Availability(Base):
    __tablename__ = "availability"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    date = Column(Date, nullable=False)
    is_available = Column(Boolean, default=True)
    start_time = Column(Time)
    end_time = Column(Time)
    notes = Column(Text)

    surgeon = relationship("Surgeon", back_populates="availability")


class DayOff(Base):
    __tablename__ = "days_off"
    __table_args__ = (
        UniqueConstraint("id", "surgeon_id", name="uq_days_off_id_surgeon"),
        CheckConstraint("start_date <= end_date", name="ck_days_off_start_before_end"),
        Index(
            "uq_days_off_live_leave",
            "surgeon_id",
            "start_date",
            "end_date",
            unique=True,
            sqlite_where=text(
                "status IN ('pending', 'approved') AND lower(trim(coalesce(reason, ''))) <> 'no call'"
            ),
            postgresql_where=text(
                "status IN ('pending', 'approved') AND lower(trim(coalesce(reason, ''))) <> 'no call'"
            ),
        ),
        Index(
            "uq_days_off_live_no_call",
            "surgeon_id",
            "start_date",
            "end_date",
            unique=True,
            sqlite_where=text(
                "status IN ('pending', 'approved') AND lower(trim(coalesce(reason, ''))) = 'no call'"
            ),
            postgresql_where=text(
                "status IN ('pending', 'approved') AND lower(trim(coalesce(reason, ''))) = 'no call'"
            ),
        ),
    )

    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    reason = Column(String(255))
    start_time = Column(Time)
    end_time = Column(Time)
    is_full_day = Column(Boolean, default=True, server_default="true")
    segments = Column(Text)
    status = Column(String(16), default="pending")  # pending | approved | denied
    notes = Column(Text)  # surgeon's note
    admin_note = Column(Text)  # admin's response
    review_findings = Column(Text)  # JSON list of system findings for scheduler approval review
    approved_by = Column(Integer, ForeignKey("admin_users.id"))
    # When the request was entered (created_at) and approved (approved_at), both UTC.
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())
    approved_at = Column(DateTime, nullable=True)

    surgeon = relationship("Surgeon", back_populates="days_off")


class SurgeonDayItem(Base):
    """Surgeon-entered reminders / personal blocks for a calendar day (PWA schedule)."""
    __tablename__ = "surgeon_day_items"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    date = Column(Date, nullable=False)
    start_time = Column(Time)
    end_time = Column(Time)
    title = Column(String(255), nullable=False)
    notes = Column(Text)
    sort_order = Column(Integer, default=0, server_default="0")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())

    surgeon = relationship("Surgeon", back_populates="day_items")


class Meeting(Base):
    __tablename__ = "meetings"
    id = Column(Integer, primary_key=True)
    title = Column(String(255), nullable=False)
    date = Column(Date, nullable=False)
    start_time = Column(Time)
    end_time = Column(Time)
    location_id = Column(Integer, ForeignKey("locations.id"))
    location_text = Column(String(255))  # free-text if not an Advent Health location
    recurrence_rule = Column(String(64))  # none | weekly | biweekly | monthly
    notes = Column(Text)
    created_by = Column(Integer, ForeignKey("admin_users.id"))
    created_at = Column(DateTime, server_default=func.now())

    attendees = relationship("MeetingAttendee", back_populates="meeting", cascade="all, delete-orphan")
    location = relationship("Location")


class MeetingAttendee(Base):
    __tablename__ = "meeting_attendees"
    id = Column(Integer, primary_key=True)
    meeting_id = Column(Integer, ForeignKey("meetings.id"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    status = Column(String(16), default="invited")  # invited | confirmed | declined

    meeting = relationship("Meeting", back_populates="attendees")
    surgeon = relationship("Surgeon", back_populates="meeting_attendees")


class ScheduleCardWeek(Base):
    """One materialized Monday-Friday card set for one surgeon."""
    __tablename__ = "schedule_card_weeks"
    __table_args__ = (UniqueConstraint("surgeon_id", "week_start"),)

    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    week_start = Column(Date, nullable=False)  # Monday
    master_revision = Column(String(64), nullable=False, default="master-v1")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    surgeon = relationship("Surgeon")
    cards = relationship("ScheduleCard", back_populates="week", cascade="all, delete-orphan")


class ScheduleCard(Base):
    """Permanent AM or PM surgeon card. Activity is attached; the card is never replaced."""
    __tablename__ = "schedule_cards"
    __table_args__ = (
        UniqueConstraint("surgeon_id", "date", "session"),
        UniqueConstraint("id", "surgeon_id", name="uq_schedule_cards_id_surgeon"),
        UniqueConstraint("id", "surgeon_id", "date", "session", name="uq_schedule_cards_identity"),
        CheckConstraint("session IN ('am', 'pm')", name="ck_schedule_cards_session"),
        CheckConstraint(
            "baseline_state IN ('assigned', 'na', 'off')",
            name="ck_schedule_cards_baseline_state",
        ),
        CheckConstraint(
            "effective_state IN ('assigned', 'na', 'off')",
            name="ck_schedule_cards_effective_state",
        ),
        CheckConstraint(
            "baseline_state <> 'assigned' OR baseline_location_id IS NOT NULL",
            name="ck_schedule_cards_baseline_location",
        ),
        CheckConstraint(
            "effective_state <> 'assigned' OR effective_location_id IS NOT NULL",
            name="ck_schedule_cards_effective_location",
        ),
    )

    id = Column(Integer, primary_key=True)
    week_id = Column(Integer, ForeignKey("schedule_card_weeks.id", ondelete="CASCADE"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    date = Column(Date, nullable=False)
    session = Column(String(2), nullable=False)  # am | pm
    baseline_state = Column(String(16), nullable=False)
    effective_state = Column(String(16), nullable=False)
    baseline_location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    effective_location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    master_template_id = Column(Integer, ForeignKey("surgeon_location_schedules.id"), nullable=True)
    master_week_pattern = Column(String(16), nullable=False, default="all")
    source = Column(String(32), nullable=False, default="master")
    version = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    week = relationship("ScheduleCardWeek", back_populates="cards")
    surgeon = relationship("Surgeon")
    activities = relationship(
        "ScheduleCardActivity",
        back_populates="schedule_card",
        cascade="all, delete-orphan",
        primaryjoin="ScheduleCard.id == ScheduleCardActivity.schedule_card_id",
        foreign_keys="ScheduleCardActivity.schedule_card_id",
    )
    baseline_location = relationship("Location", foreign_keys=[baseline_location_id])
    effective_location = relationship("Location", foreign_keys=[effective_location_id])
    master_template = relationship("SurgeonLocationSchedule")


class DayOffScheduleCard(Base):
    """One request points at that same surgeon's morning or afternoon card."""
    __tablename__ = "day_off_schedule_cards"
    __table_args__ = (
        UniqueConstraint("day_off_id", "schedule_card_id"),
        ForeignKeyConstraint(
            ["day_off_id", "surgeon_id"],
            ["days_off.id", "days_off.surgeon_id"],
            name="fk_day_off_schedule_cards_day_off_surgeon",
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["schedule_card_id", "surgeon_id"],
            ["schedule_cards.id", "schedule_cards.surgeon_id"],
            name="fk_day_off_schedule_cards_card_surgeon",
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
    )

    id = Column(Integer, primary_key=True)
    day_off_id = Column(Integer, nullable=False, index=True)
    schedule_card_id = Column(Integer, nullable=False, index=True)
    surgeon_id = Column(Integer, nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    day_off = relationship(
        "DayOff",
        primaryjoin="and_(DayOff.id == DayOffScheduleCard.day_off_id, DayOff.surgeon_id == DayOffScheduleCard.surgeon_id)",
        foreign_keys="[DayOffScheduleCard.day_off_id, DayOffScheduleCard.surgeon_id]",
        viewonly=True,
    )
    schedule_card = relationship(
        "ScheduleCard",
        primaryjoin="and_(ScheduleCard.id == DayOffScheduleCard.schedule_card_id, ScheduleCard.surgeon_id == DayOffScheduleCard.surgeon_id)",
        foreign_keys="[DayOffScheduleCard.schedule_card_id, DayOffScheduleCard.surgeon_id]",
        viewonly=True,
    )


class ScheduleCardActivity(Base):
    """Canonical detail row attached to exactly one permanent schedule card."""
    __tablename__ = "schedule_card_activities"
    __table_args__ = (
        UniqueConstraint("source_system", "source_record_key"),
        CheckConstraint("session IN ('am', 'pm')", name="ck_schedule_card_activities_session"),
        CheckConstraint(
            "activity_type IN ('surgical', 'clinic')",
            name="ck_schedule_card_activities_type",
        ),
        ForeignKeyConstraint(
            ["schedule_card_id", "surgeon_id", "activity_date", "session"],
            ["schedule_cards.id", "schedule_cards.surgeon_id", "schedule_cards.date", "schedule_cards.session"],
            name="fk_schedule_card_activities_card_identity",
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
    )

    id = Column(Integer, primary_key=True)
    schedule_card_id = Column(Integer, ForeignKey("schedule_cards.id", ondelete="CASCADE"), nullable=False, index=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False, index=True)
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=True, index=True)
    activity_date = Column(Date, nullable=False, index=True)
    session = Column(String(2), nullable=False)
    activity_type = Column(String(16), nullable=False)
    start_time = Column(Time)
    end_time = Column(Time)
    patient_name = Column(String(255), nullable=False)
    # Text, not integer: fax MRNs keep leading zeros. Null until a fax supplies digits.
    mrn = Column(Text, nullable=True, index=True)
    procedure = Column(Text, nullable=False, default="")
    room_text = Column(String(128))
    source_system = Column(String(32), nullable=False)
    source_record_key = Column(String(640), nullable=False)
    # Pointers back to a source row. The card is the only parent that deletes the line.
    # source_fax_id is the fax that wrote this line. It stays after the scratch reading is deleted.
    source_fax_id = Column(Integer, nullable=True, index=True)
    fax_ingest_row_id = Column(Integer, ForeignKey("fax_ingest_rows.id", ondelete="SET NULL"), nullable=True, index=True)
    aprima_appointment_id = Column(String(36), ForeignKey("aprima_cached_appointments.appointment_id", ondelete="SET NULL"), nullable=True, index=True)
    or_block_instance_id = Column(Integer, ForeignKey("or_block_instances.id", ondelete="SET NULL"), nullable=True, index=True)
    identity_key = Column(String(512), nullable=False, index=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default="true", index=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    schedule_card = relationship(
        "ScheduleCard",
        back_populates="activities",
        primaryjoin="ScheduleCard.id == ScheduleCardActivity.schedule_card_id",
        foreign_keys=[schedule_card_id],
    )
    surgeon = relationship("Surgeon")
    location = relationship("Location")
    or_block_instance = relationship("ORBlockInstance")


class FaxLineAbsence(Base):
    """One safe, covering fax that omitted an otherwise active fax line."""
    __tablename__ = "fax_line_absences"
    __table_args__ = (UniqueConstraint("schedule_card_activity_id", "run_id"),)

    id = Column(Integer, primary_key=True)
    schedule_card_activity_id = Column(
        Integer,
        ForeignKey("schedule_card_activities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    run_id = Column(Integer, ForeignKey("fax_ingest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, server_default=func.now())


class FaxDocument(Base):
    """Immutable source record for one received Advent/Kno2 fax."""
    __tablename__ = "fax_documents"

    id = Column(Integer, primary_key=True)
    external_fax_id = Column(Integer, nullable=False, unique=True)
    source_label = Column(String(255), nullable=False, default="Desk structured fax extraction")
    source_sha256 = Column(String(64))
    original_filename = Column(String(255))
    source_path = Column(Text)
    page_count = Column(Integer)
    source_received_at = Column(DateTime(timezone=True), index=True)
    status = Column(String(32), nullable=False, default="staged")
    created_at = Column(DateTime, server_default=func.now())

    pages = relationship("FaxPage", back_populates="document", cascade="all, delete-orphan")


class FaxPage(Base):
    """One verified PNG and OCR result derived from an immutable fax PDF."""
    __tablename__ = "fax_pages"
    __table_args__ = (UniqueConstraint("fax_document_id", "page_number"),)

    id = Column(Integer, primary_key=True)
    fax_document_id = Column(Integer, ForeignKey("fax_documents.id", ondelete="CASCADE"), nullable=False)
    page_number = Column(Integer, nullable=False)
    image_path = Column(Text, nullable=False)
    image_sha256 = Column(String(64), nullable=False)
    ocr_text_path = Column(Text, nullable=False)
    ocr_text_sha256 = Column(String(64), nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    document = relationship("FaxDocument", back_populates="pages")


class FaxIngestRun(Base):
    """A non-mutating parse/review run for an immutable fax document."""
    __tablename__ = "fax_ingest_runs"

    id = Column(Integer, primary_key=True)
    fax_document_id = Column(Integer, ForeignKey("fax_documents.id"), nullable=False)
    engine_version = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False, default="staged")
    surgeon_scope_json = Column(Text, nullable=False, default="[]", server_default="[]")
    extractor_name = Column(String(64), nullable=False, default="structured_extract", server_default="structured_extract")
    extractor_version = Column(String(64))
    extractor_request_id = Column(String(255))
    created_at = Column(DateTime, server_default=func.now())

    document = relationship("FaxDocument")
    rows = relationship("FaxIngestRow", back_populates="run", cascade="all, delete-orphan")


class FaxIngestCandidate(Base):
    """Immutable structured row handed back by Desk's configured extractor."""
    __tablename__ = "fax_ingest_candidates"
    __table_args__ = (
        UniqueConstraint("run_id", "page_number", "source_row_number"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("fax_ingest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = Column(Integer, nullable=False)
    source_row_number = Column(Integer, nullable=False)
    surgeon_initials_raw = Column(String(32), nullable=False, default="")
    surgeon_name_raw = Column(String(255))
    case_date_raw = Column(String(32), nullable=False)
    start_time_raw = Column(String(32))
    row_type_raw = Column(String(32), nullable=False)
    room_raw = Column(String(255), nullable=False, default="")
    patient_name_raw = Column(String(255), nullable=False, default="")
    # Normalized digit text from the extractor. Not used for placement.
    mrn = Column(Text, nullable=True, index=True)
    procedure_raw = Column(Text, nullable=False, default="")
    extraction_flags = Column(Text)
    evidence_ref = Column(Text)
    created_at = Column(DateTime, server_default=func.now())


class FaxIngestCoverage(Base):
    """Surgeon/day scope that one fax snapshot is authoritative for."""
    __tablename__ = "fax_ingest_coverage"
    __table_args__ = (
        UniqueConstraint("run_id", "surgeon_id", "case_date"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("fax_ingest_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False, index=True)
    case_date = Column(Date, nullable=False, index=True)
    created_at = Column(DateTime, server_default=func.now())


class FaxRoomCode(Base):
    """Epic fax room/site code. kind='room' + confirmed maps to exactly one location;
    kind='placeholder' (or an unconfirmed room) falls back to the surgeon's card."""
    __tablename__ = "fax_room_codes"
    __table_args__ = (
        CheckConstraint("kind IN ('room', 'placeholder')", name="ck_fax_room_codes_kind"),
    )

    code = Column(String(64), primary_key=True)
    location_id = Column(Integer, ForeignKey("locations.id"))
    kind = Column(String(16), nullable=False, default="placeholder")
    confirmed = Column(Boolean, nullable=False, default=False)
    note = Column(Text)


class FaxIngestRow(Base):
    """Scratch reading of one fax line. Send to Calendar copies it onto the card, then deletes it."""
    __tablename__ = "fax_ingest_rows"
    __table_args__ = (
        UniqueConstraint("run_id", "page_number", "source_row_number"),
        CheckConstraint("row_type IN ('surgical', 'clinic')", name="ck_fax_ingest_rows_type"),
        CheckConstraint("session IN ('am', 'pm')", name="ck_fax_ingest_rows_session"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("fax_ingest_runs.id", ondelete="CASCADE"), nullable=False)
    candidate_id = Column(Integer, ForeignKey("fax_ingest_candidates.id", ondelete="CASCADE"), nullable=True, unique=True)
    page_number = Column(Integer, nullable=False)
    source_row_number = Column(Integer, nullable=False, default=0, server_default="0")
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=True)
    surgeon_initials = Column(String(8), nullable=False)
    case_date = Column(Date, nullable=False)
    start_time = Column(Time, nullable=True)
    session = Column(String(2), nullable=False)
    row_type = Column(String(16), nullable=False)
    room_text = Column(String(64), nullable=False, default="")
    patient_name = Column(String(255), nullable=False)
    procedure = Column(Text, nullable=False, default="")
    # Copied from the candidate. Null when the fax had no usable MRN.
    mrn = Column(Text, nullable=True, index=True)
    source_location_id = Column(Integer, ForeignKey("locations.id"), nullable=True)
    normalized_key = Column(String(512), nullable=False)
    extraction_flags = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    run = relationship("FaxIngestRun", back_populates="rows")
    surgeon = relationship("Surgeon")
    source_location = relationship("Location")


class FaxRowDecision(Base):
    """Deterministic placement result for a fax row; reviewable before any write."""
    __tablename__ = "fax_row_decisions"
    __table_args__ = (UniqueConstraint("fax_row_id"),)

    id = Column(Integer, primary_key=True)
    fax_row_id = Column(Integer, ForeignKey("fax_ingest_rows.id", ondelete="CASCADE"), nullable=False)
    schedule_card_id = Column(Integer, ForeignKey("schedule_cards.id"), nullable=True)
    status = Column(String(32), nullable=False)
    reason_code = Column(String(64), nullable=False)
    detail = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, server_default=func.now())

    fax_row = relationship("FaxIngestRow")
    schedule_card = relationship("ScheduleCard")


class FaxRestoreSet(Base):
    """Photo of card lines taken before Send to Calendar writes one fax."""
    __tablename__ = "fax_restore_sets"

    id = Column(Integer, primary_key=True)
    source_fax_id = Column(
        Integer,
        ForeignKey("fax_documents.external_fax_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    run_id = Column(Integer, ForeignKey("fax_ingest_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, server_default=func.now())
    restored_at = Column(DateTime)

    lines = relationship("FaxRestoreLine", back_populates="restore_set", cascade="all, delete-orphan")


class FaxRestoreLine(Base):
    """One saved card line. The fax plus that line can be stored only once."""
    __tablename__ = "fax_restore_lines"
    __table_args__ = (
        UniqueConstraint("restore_set_id", "schedule_card_activity_id"),
        CheckConstraint("session IN ('am', 'pm')", name="ck_fax_restore_lines_session"),
        CheckConstraint(
            "activity_type IN ('surgical', 'clinic')",
            name="ck_fax_restore_lines_type",
        ),
    )

    id = Column(Integer, primary_key=True)
    restore_set_id = Column(Integer, ForeignKey("fax_restore_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    schedule_card_activity_id = Column(
        Integer,
        ForeignKey("schedule_card_activities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    schedule_card_id = Column(Integer, nullable=False)
    surgeon_id = Column(Integer, nullable=False)
    location_id = Column(Integer)
    activity_date = Column(Date, nullable=False)
    session = Column(String(2), nullable=False)
    activity_type = Column(String(16), nullable=False)
    start_time = Column(Time)
    end_time = Column(Time)
    patient_name = Column(String(255), nullable=False)
    mrn = Column(Text, nullable=True)
    procedure = Column(Text, nullable=False, default="")
    room_text = Column(String(128))
    source_system = Column(String(32), nullable=False)
    source_record_key = Column(String(640), nullable=False)
    identity_key = Column(String(512), nullable=False)
    fax_ingest_row_id = Column(Integer)
    source_fax_id = Column(Integer)
    aprima_appointment_id = Column(String(36))
    is_active = Column(Boolean, nullable=False)

    restore_set = relationship("FaxRestoreSet", back_populates="lines")
    activity = relationship("ScheduleCardActivity")


class CoSurgeonPair(Base):
    """Saved co-surgeon preference.

    Fax apply does not read this table. Epic already printed each surgeon's line,
    and SQL places that line on that surgeon's existing card.
    """
    __tablename__ = "co_surgeon_pairs"
    __table_args__ = (UniqueConstraint("primary_surgeon_id", "assisting_surgeon_id"),)
    id = Column(Integer, primary_key=True)
    primary_surgeon_id = Column(Integer, ForeignKey("surgeons.id", ondelete="CASCADE"), nullable=False)
    assisting_surgeon_id = Column(Integer, ForeignKey("surgeons.id", ondelete="CASCADE"), nullable=False)
    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    note = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    primary_surgeon = relationship("Surgeon", foreign_keys=[primary_surgeon_id])
    assisting_surgeon = relationship("Surgeon", foreign_keys=[assisting_surgeon_id])


class ClinicGroup(Base):
    """Flexible groups for day-off capacity, sorting, and scheduling rules.

    group_type:
      - people: assign physicians and/or staff
      - locations: assign OR/clinic locations
    """
    __tablename__ = "clinic_groups"
    id = Column(Integer, primary_key=True)
    name = Column(String(128), nullable=False, unique=True)
    abbreviation = Column(String(12), nullable=False)
    group_type = Column(String(16), default="people", server_default="people", nullable=False)  # people | locations
    enforce_day_off_limit = Column(Boolean, default=False, server_default="false", nullable=False)
    max_approved_off_per_day = Column(Integer, default=1, server_default="1", nullable=False)
    # Time-off groups (Chris's rule): count everyone off in a half-day, including
    # the new request. Yellow warns; red stops the surgeon's request. NULL = no limit.
    yellow_at_off = Column(Integer, nullable=True)
    red_at_off = Column(Integer, nullable=True)
    # True for "Whole practice": every active physician counts, no member list.
    applies_to_all = Column(Boolean, default=False, server_default="false", nullable=False)
    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    members = relationship("ClinicGroupMember", back_populates="clinic_group", cascade="all, delete-orphan")
    locations = relationship("ClinicGroupLocation", back_populates="clinic_group", cascade="all, delete-orphan")


class ClinicGroupMember(Base):
    __tablename__ = "clinic_group_members"
    __table_args__ = (UniqueConstraint("clinic_group_id", "surgeon_id"),)
    id = Column(Integer, primary_key=True)
    clinic_group_id = Column(Integer, ForeignKey("clinic_groups.id", ondelete="CASCADE"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id", ondelete="CASCADE"), nullable=False)

    clinic_group = relationship("ClinicGroup", back_populates="members")
    surgeon = relationship("Surgeon", back_populates="clinic_group_memberships")


class ClinicGroupLocation(Base):
    """Many-to-many: a clinic group can include OR/clinic locations for rules/sorting."""
    __tablename__ = "clinic_group_locations"
    __table_args__ = (UniqueConstraint("clinic_group_id", "location_id"),)
    id = Column(Integer, primary_key=True)
    clinic_group_id = Column(Integer, ForeignKey("clinic_groups.id", ondelete="CASCADE"), nullable=False)
    location_id = Column(Integer, ForeignKey("locations.id", ondelete="CASCADE"), nullable=False)

    clinic_group = relationship("ClinicGroup", back_populates="locations")
    location = relationship("Location")


class SurgicalBlock(Base):
    __tablename__ = "surgical_blocks"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    location_id = Column(Integer, ForeignKey("locations.id"))
    day_of_week = Column(Integer)  # 0=Mon ... 6=Sun for weekly blocks
    block_date = Column(Date)  # optional one-day block override
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    recurrence = Column(String(16), default="weekly", server_default="weekly")  # weekly | once
    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    notes = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    surgeon = relationship("Surgeon", back_populates="surgical_blocks")
    location = relationship("Location")


class ORBlockSeries(Base):
    """Recurring or one-time OR capacity definition; concrete inventory lives on ORBlockInstance."""
    __tablename__ = "or_block_series"
    id = Column(Integer, primary_key=True)
    name = Column(String(128), nullable=False)
    recurrence = Column(String(16), default="weekly", server_default="weekly")  # weekly | once
    weekday = Column(Integer)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    session = Column(String(16), default="am", server_default="am")  # am | pm | both | custom
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    owner_type = Column(String(16), default="practice", server_default="practice")  # practice | surgeon
    owner_surgeon_id = Column(Integer, ForeignKey("surgeons.id"))
    release_policy_days = Column(Integer, default=3, server_default="3")
    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    notes = Column(Text)
    created_by_admin_id = Column(Integer, ForeignKey("admin_users.id"))
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())

    owner_surgeon = relationship("Surgeon", foreign_keys=[owner_surgeon_id])
    instances = relationship("ORBlockInstance", back_populates="series", cascade="all, delete-orphan")


class ORBlockInstance(Base):
    """Dated OR capacity for one location/time block."""
    __tablename__ = "or_block_instances"
    id = Column(Integer, primary_key=True)
    series_id = Column(Integer, ForeignKey("or_block_series.id"))
    location_id = Column(Integer, ForeignKey("locations.id"), nullable=False)
    date = Column(Date, nullable=False)
    session = Column(String(16), default="am", server_default="am")
    start_time = Column(Time, nullable=False)
    end_time = Column(Time, nullable=False)
    # OR room within the hospital (e.g. S03 / S08). Blank allowed but flagged immediately.
    # Same day+location+overlapping time+same room (or both blank) = duplicate; different rooms = dual capacity OK.
    room_text = Column(String(64))
    status = Column(String(24), default="open", server_default="open")  # open | assigned
    assigned_surgeon_id = Column(Integer, ForeignKey("surgeons.id"))
    assigned_by_admin_id = Column(Integer, ForeignKey("admin_users.id"))
    assigned_at = Column(DateTime)
    assigned_start_time = Column(Time)
    assigned_case_count = Column(Integer)
    assignment_note = Column(Text)
    release_deadline = Column(DateTime)
    released_at = Column(DateTime)
    released_by_admin_id = Column(Integer, ForeignKey("admin_users.id"))
    release_reason = Column(Text)
    advent_report_status = Column(String(24), default="not_sent", server_default="not_sent")  # not_sent | sent | changed_after_sent
    notes = Column(Text)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())

    series = relationship("ORBlockSeries", back_populates="instances")
    location = relationship("Location")
    assigned_surgeon = relationship("Surgeon", foreign_keys=[assigned_surgeon_id], back_populates="or_block_instances")
    assignments = relationship("ORBlockAssignment", back_populates="block_instance", cascade="all, delete-orphan")
    audit_events = relationship("ORBlockAuditEvent", back_populates="block_instance", cascade="all, delete-orphan")


class ORBlockAssignment(Base):
    """Surgeon placement inside a dated OR block capacity row."""
    __tablename__ = "or_block_assignments"
    id = Column(Integer, primary_key=True)
    block_instance_id = Column(Integer, ForeignKey("or_block_instances.id"), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    assigned_by_admin_id = Column(Integer, ForeignKey("admin_users.id"))
    start_time = Column(Time, nullable=False)
    case_count = Column(Integer, default=1, server_default="1")
    note = Column(Text)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())

    block_instance = relationship("ORBlockInstance", back_populates="assignments")
    surgeon = relationship("Surgeon")
    assigned_by_admin = relationship("AdminUser")


class ORBlockAuditEvent(Base):
    __tablename__ = "or_block_audit_events"
    id = Column(Integer, primary_key=True)
    block_instance_id = Column(Integer, ForeignKey("or_block_instances.id"), nullable=False)
    admin_user_id = Column(Integer, ForeignKey("admin_users.id"))
    event_type = Column(String(32), nullable=False)
    detail = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    block_instance = relationship("ORBlockInstance", back_populates="audit_events")
    admin_user = relationship("AdminUser")


class ScheduleBuildBackup(Base):
    """Point-in-time schedule snapshot created before Build Cards changes a date range."""
    __tablename__ = "schedule_build_backups"
    id = Column(Integer, primary_key=True)
    start_date = Column(Date, nullable=False)
    end_date = Column(Date, nullable=False)
    payload_json = Column(Text, nullable=False)
    created_by_admin_id = Column(Integer, ForeignKey("admin_users.id"))
    created_at = Column(DateTime, server_default=func.now())
    reverted_by_admin_id = Column(Integer, ForeignKey("admin_users.id"))
    reverted_at = Column(DateTime)
    note = Column(Text)

    created_by_admin = relationship("AdminUser", foreign_keys=[created_by_admin_id])
    reverted_by_admin = relationship("AdminUser", foreign_keys=[reverted_by_admin_id])


class ScheduleChangeEvent(Base):
    """Non-PHI audit stream used for scheduler availability digests."""
    __tablename__ = "schedule_change_events"
    id = Column(Integer, primary_key=True)
    event_type = Column(String(64), nullable=False)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"))
    admin_user_id = Column(Integer, ForeignKey("admin_users.id"))
    date = Column(Date)
    title = Column(String(255), nullable=False)
    body = Column(Text)
    payload = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    surgeon = relationship("Surgeon")
    admin_user = relationship("AdminUser")


class ScheduleWarning(Base):
    """A sticky note on the card that has the problem. The card stays when the note is removed."""
    __tablename__ = "schedule_warnings"
    __table_args__ = (
        UniqueConstraint("source_fax_id", "schedule_card_id", "warning_code"),
    )

    id = Column(Integer, primary_key=True)
    warning_code = Column(String(64), nullable=False)
    schedule_card_id = Column(Integer, ForeignKey("schedule_cards.id", ondelete="CASCADE"), nullable=False, index=True)
    source_fax_id = Column(
        Integer,
        ForeignKey("fax_documents.external_fax_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    detail = Column(Text)
    created_at = Column(DateTime, server_default=func.now())

    schedule_card = relationship("ScheduleCard")


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    device_id = Column(Integer, ForeignKey("surgeon_devices.id"))
    endpoint = Column(Text, nullable=False)
    p256dh = Column(Text, nullable=False)
    auth_key = Column(Text, nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    surgeon = relationship("Surgeon", back_populates="push_subscriptions")
    device = relationship("SurgeonDevice", back_populates="push_subscriptions")


class NativePushToken(Base):
    __tablename__ = "native_push_tokens"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    device_id = Column(Integer, ForeignKey("surgeon_devices.id"))
    token = Column(Text, nullable=False, unique=True)
    platform = Column(String(32), default="ios")
    provider = Column(String(32), default="expo", server_default="expo")
    device_name = Column(String(128))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, onupdate=func.now())

    surgeon = relationship("Surgeon", back_populates="native_push_tokens")
    device = relationship("SurgeonDevice")


class NativeScheduleAlert(Base):
    __tablename__ = "native_schedule_alerts"
    id = Column(Integer, primary_key=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), nullable=False)
    title = Column(String(255), nullable=False)
    body = Column(Text, nullable=False)
    kind = Column(String(64), default="schedule")
    payload = Column(Text)
    read_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())

    surgeon = relationship("Surgeon", back_populates="native_schedule_alerts")


class AdminNotification(Base):
    __tablename__ = "admin_notifications"
    id = Column(Integer, primary_key=True)
    admin_user_id = Column(Integer, ForeignKey("admin_users.id"), nullable=False)
    title = Column(String(255), nullable=False)
    body = Column(Text, nullable=False)
    kind = Column(String(64), default="schedule")
    payload = Column(Text)
    read_at = Column(DateTime)
    created_at = Column(DateTime, server_default=func.now())

    admin_user = relationship("AdminUser")


class AprimaCachedAppointment(Base):
    """Snapshot of an Aprima appointment row (patient or meeting). Read-only from Aprima."""
    __tablename__ = "aprima_cached_appointments"
    appointment_id = Column(String(36), primary_key=True)
    kind = Column(String(16), nullable=False, index=True)  # patient | meeting
    date = Column(Date, nullable=False, index=True)
    surgeon_initials = Column(String(16), index=True)
    surgeon_id = Column(Integer, ForeignKey("surgeons.id"), index=True)
    location_id = Column(Integer, ForeignKey("locations.id"), index=True)
    schedule_card_id = Column(Integer, ForeignKey("schedule_cards.id"), index=True)
    session = Column(String(2))
    start_time = Column(Time)
    end_time = Column(Time)
    patient_name = Column(String(255))
    activity_type = Column(String(16))  # clinic | surgical | meeting
    room_text = Column(String(128))
    service_site = Column(String(255))
    appointment_type = Column(String(255))
    reason_text = Column(Text)
    content_hash = Column(String(64), nullable=False)
    payload_json = Column(Text, nullable=False)
    synced_at = Column(DateTime, nullable=False, server_default=func.now())

    surgeon = relationship("Surgeon")
    location = relationship("Location")
    schedule_card = relationship("ScheduleCard")


class AprimaSyncState(Base):
    """Singleton-ish sync fingerprint for portal soft-refresh + ops."""
    __tablename__ = "aprima_sync_state"
    id = Column(Integer, primary_key=True)
    last_started_at = Column(DateTime)
    last_finished_at = Column(DateTime)
    last_status = Column(String(32), default="never")  # ok | error | never
    last_error = Column(Text)
    patient_count = Column(Integer, default=0)
    meeting_count = Column(Integer, default=0)
    window_start = Column(Date)
    window_end = Column(Date)
    content_fingerprint = Column(String(64), default="")
