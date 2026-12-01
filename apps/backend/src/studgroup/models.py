"""Typed persistence for groups and their recurring schedule."""

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Group(Base):
    __tablename__ = "groups"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str] = mapped_column(String(255))
    # Official university group code, e.g. «Э-ОБ-385-04-26-02», independent of Telegram title.
    academic_group_code: Mapped[str | None] = mapped_column(String(80))
    # True for groups connected under the new RANEPA onboarding; legacy groups stay unblocked.
    academic_group_code_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    timezone: Mapped[str] = mapped_column(String(64))
    first_week_anchor: Mapped[date | None] = mapped_column(Date)
    # Bumped by every group timetable change; schedule_changes rows record the value they produced.
    schedule_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(32), default="active")
    pilot_authorized: Mapped[bool] = mapped_column(Boolean, default=False)
    bot_added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GroupScheduleSource(Base):
    """Per-group university source configuration; writes are opt-in and disabled by default."""

    __tablename__ = "group_schedule_sources"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    upstream_group_uuid: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    collection_mode: Mapped[str] = mapped_column(String(24), default="public")
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(80))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scan_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scan_token: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class GroupScheduleSnapshot(Base):
    """A public group snapshot; only proven complete coverage may be projected."""

    __tablename__ = "group_schedule_snapshots"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    week_start: Mapped[date] = mapped_column(Date, primary_key=True)
    week_end: Mapped[date] = mapped_column(Date)
    data_digest: Mapped[str] = mapped_column(String(64))
    rows_json: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_complete: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class GroupOfficialSubject(Base):
    """Observed university subject for one group; never creates a live lesson."""

    __tablename__ = "group_official_subjects"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    name_key: Mapped[str] = mapped_column(String(255), primary_key=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(String(255))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RanepaCrawlJob(Base):
    """One account attempt in a weekly fair crawl; contains identifiers only."""

    __tablename__ = "ranepa_crawl_jobs"
    __table_args__ = (UniqueConstraint("group_id", "user_id", "week_start"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    week_start: Mapped[date] = mapped_column(Date)
    priority: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(48))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retry_reason: Mapped[str | None] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RanepaCrawlGuard(Base):
    """Singleton circuit breaker for unresolved CAPTCHA failures across queue shifts."""

    __tablename__ = "ranepa_crawl_guard"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    consecutive_captcha: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    recovery_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    last_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    paid_day: Mapped[date | None] = mapped_column(Date)
    paid_tasks_reserved: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RanepaCrawlObservation(Base):
    """One bounded private-free source-activity trace for an account attempt."""

    __tablename__ = "ranepa_crawl_observations"
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ranepa_crawl_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    attempt: Mapped[int] = mapped_column(Integer, primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result_code: Mapped[str] = mapped_column(String(48))
    captcha_seen: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    captcha_location: Mapped[str | None] = mapped_column(String(16))
    preceding_step: Mapped[str | None] = mapped_column(String(48))
    session_available: Mapped[bool] = mapped_column(Boolean, default=False)
    elapsed_ms: Mapped[int] = mapped_column(Integer)
    events_json: Mapped[str] = mapped_column(Text)
    failure_detail: Mapped[str | None] = mapped_column(String(48))
    diagnostic_code: Mapped[str | None] = mapped_column(String(48))
    last_step: Mapped[str | None] = mapped_column(String(48))
    saved_weeks: Mapped[int | None] = mapped_column(Integer)
    saved_lessons: Mapped[int | None] = mapped_column(Integer)
    saved_sdo_links: Mapped[int | None] = mapped_column(Integer)
    discovered_sdo_candidates: Mapped[int | None] = mapped_column(Integer)
    saved_sdo_courses: Mapped[int | None] = mapped_column(Integer)
    notification_state: Mapped[str | None] = mapped_column(String(16), index=True)


class RanepaManualCaptcha(Base):
    """One expiring owner-only human challenge for a live browser worker."""

    __tablename__ = "ranepa_manual_captcha"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ranepa_crawl_jobs.id", ondelete="CASCADE"), nullable=False
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    owner_telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    screenshot_base64: Mapped[str | None] = mapped_column(Text)
    left_image_base64: Mapped[str | None] = mapped_column(Text)
    right_image_base64: Mapped[str | None] = mapped_column(Text)
    angle_left: Mapped[int | None] = mapped_column(Integer)
    angle_right: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RanepaPersonalSnapshot(Base):
    """Last complete personal week, owned by one active group member."""

    __tablename__ = "ranepa_personal_snapshots"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    week_start: Mapped[date] = mapped_column(Date, primary_key=True)
    week_end: Mapped[date] = mapped_column(Date)
    data_digest: Mapped[str] = mapped_column(String(64))
    rows_json: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    identity_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # False for legacy/partial snapshots; only full verified source reads may replace peer rows.
    source_complete: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    source_digest: Mapped[str | None] = mapped_column(String(64))


class RanepaMaterializationReceipt(Base):
    """Proof that a specific verified source version was applied to one recipient/week.

    Written in the SAME transaction as the recipient's materialized rows. Never
    infer successful delivery merely from an available peer source snapshot.
    """

    __tablename__ = "ranepa_materialization_receipts"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    week_start: Mapped[date] = mapped_column(Date, primary_key=True)
    source_user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    source_digest: Mapped[str] = mapped_column(String(64))
    source_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # {"common": true, "subgroups": [[split_id, subgroup_id], ...]}
    coverage_json: Mapped[str] = mapped_column(Text)


class SchedulePattern(Base):
    __tablename__ = "schedule_patterns"
    __table_args__ = (
        CheckConstraint("weekday >= 0 AND weekday <= 6", name="schedule_weekday"),
        CheckConstraint("ends > starts", name="schedule_time"),
        CheckConstraint("valid_until >= valid_from", name="schedule_validity"),
        CheckConstraint("week IN ('all', 'first', 'second')", name="schedule_week"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    subject: Mapped[str] = mapped_column(String(255))
    weekday: Mapped[int]
    starts: Mapped[time] = mapped_column(Time)
    ends: Mapped[time] = mapped_column(Time)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)
    week: Mapped[str] = mapped_column(String(8))
    subgroup_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subgroups.id", ondelete="SET NULL")
    )
    teacher: Mapped[str | None] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(512))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    online_url: Mapped[str | None] = mapped_column(String(2048))
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    display_name: Mapped[str] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(64))


class UserProfile(Base):
    """What a person tells the app about themselves: name, contact, study platform and preferences.

    The study-platform password is stored only encrypted (``sdu_password_encrypted``) and never read
    back by any endpoint; ``settings`` holds the notification preferences.
    """

    __tablename__ = "user_profiles"
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    first_name: Mapped[str | None] = mapped_column(String(60))
    last_name: Mapped[str | None] = mapped_column(String(60))
    email: Mapped[str | None] = mapped_column(String(120))
    sdu_platform: Mapped[str | None] = mapped_column(String(60))
    sdu_url: Mapped[str | None] = mapped_column(String(200))
    sdu_login: Mapped[str | None] = mapped_column(String(80))
    sdu_calendar_url: Mapped[str | None] = mapped_column(String(300))
    sdu_password_encrypted: Mapped[str | None] = mapped_column(Text)
    # Opaque pointer only. The login and ciphertext live in YDB after cutover.
    sdu_credential_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # Account lifecycle fence: a late read must not repopulate revoked/replaced data.
    sdu_account_epoch: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    sdu_setup_skipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # One-time, server-side first-visit announcement receipt (shared across devices).
    sdo_launch_prompt_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settings: Mapped[dict | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LegalConsentEvent(Base):
    """Append-only record of explicit, separate user actions for published legal documents."""

    __tablename__ = "legal_consent_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[str] = mapped_column(String(32), index=True)
    action: Mapped[str] = mapped_column(String(16))
    document_version: Mapped[str] = mapped_column(String(32))
    document_sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OnboardingProgress(Base):
    """Per-membership first-run progress; survives closed Mini Apps and new web sessions."""

    __tablename__ = "onboarding_progress"
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE"), primary_key=True
    )
    step: Mapped[str] = mapped_column(String(24), default="welcome")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "group_id"),
        CheckConstraint("status IN ('active', 'suspended', 'left')", name="membership_status"),
        CheckConstraint("role IN ('student', 'headman', 'deputy')", name="membership_role"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    # Account-local, server-managed elective/stream memory; never a manual choice.
    ranepa_choice_memory: Mapped[str | None] = mapped_column(Text)


class SubjectSplit(Base):
    """A subject the headman says is taught in separate subgroups (two English groups and so on).

    ``subject_id`` is the shared ``subject_identity.subject_uuid`` of the subject name, the same id
    the cards and the AI subject catalog use.
    """

    __tablename__ = "subject_splits"
    __table_args__ = (UniqueConstraint("group_id", "subject_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    subject_name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Subgroup(Base):
    """One subgroup of a split subject: the name students pick and the signals that recognise it
    in chat messages (teacher's surname, group number, room: whatever the headman wrote)."""

    __tablename__ = "subgroups"
    __table_args__ = (UniqueConstraint("split_id", "position"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    split_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("subject_splits.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80))
    signals: Mapped[str] = mapped_column(Text, default="[]")  # JSON array of strings


class MemberSubgroup(Base):
    """The subgroup a member chose for one split subject. No row: the member has not answered yet
    and sees the cards of every subgroup of that subject."""

    __tablename__ = "member_subgroups"
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE"), primary_key=True
    )
    split_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("subject_splits.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    subgroup_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("subgroups.id", ondelete="CASCADE"), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WebSession(Base):
    __tablename__ = "web_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RawMessage(Base):
    __tablename__ = "raw_messages"
    __table_args__ = (UniqueConstraint("group_id", "telegram_message_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    telegram_message_id: Mapped[int] = mapped_column(BigInteger)
    sender_id: Mapped[int | None] = mapped_column(BigInteger)
    reply_to_message_id: Mapped[int | None] = mapped_column(BigInteger)
    message_thread_id: Mapped[int | None] = mapped_column(BigInteger)
    text: Mapped[str] = mapped_column(Text)
    message_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    analysis_generation: Mapped[int] = mapped_column(Integer, default=1)
    imported: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    processing_state: Mapped[str] = mapped_column(String(16), default="pending")
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    live_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MessageAttachment(Base):
    __tablename__ = "message_attachments"
    __table_args__ = (
        UniqueConstraint("raw_message_id", "source_revision", "kind", "stable_file_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    raw_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE"), index=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(24))
    stable_file_id: Mapped[str] = mapped_column(String(255))
    telegram_file_id: Mapped[str] = mapped_column(String(512))
    file_name: Mapped[str | None] = mapped_column(String(512))
    mime_type: Mapped[str | None] = mapped_column(String(255))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    media_group_id: Mapped[str | None] = mapped_column(String(255))
    processing_state: Mapped[str] = mapped_column(String(24), default="metadata_only")
    # Photos only: what the vision model read (``processing_state`` ready) or nothing (failed).
    photo_text: Mapped[str | None] = mapped_column(Text)
    photo_summary: Mapped[str | None] = mapped_column(String(500))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ReceivedUpdate(Base):
    __tablename__ = "received_updates"
    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Homework(Base):
    __tablename__ = "homework"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    raw_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="SET NULL"), index=True
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    subject_name: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_date_only: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="published")
    urgency: Mapped[str] = mapped_column(String(16), default="normal")
    verification_state: Mapped[str] = mapped_column(String(32), default="from_group_message")
    source_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    significant_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Set only for a subject taught in subgroups: the card is shown to that subgroup alone.
    subgroup_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subgroups.id", ondelete="SET NULL"), index=True
    )


class AcademicDeadline(Base):
    __tablename__ = "academic_deadlines"
    __table_args__ = (UniqueConstraint("group_id", "import_key"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    raw_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="SET NULL")
    )
    import_key: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    date_only: Mapped[bool] = mapped_column(Boolean, default=False)
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    date_hint: Mapped[str | None] = mapped_column(String(1000))
    needs_clarification: Mapped[bool] = mapped_column(Boolean, default=True)
    source_message_ids: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    subgroup_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subgroups.id", ondelete="SET NULL"), index=True
    )


class PersonalCompletion(Base):
    __tablename__ = "personal_completions"
    __table_args__ = (UniqueConstraint("homework_id", "user_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    homework_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("homework.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_revision: Mapped[int | None] = mapped_column(Integer)


class AIControl(Base):
    __tablename__ = "ai_control"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    spent_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal(0))
    provider_failure_streak: Mapped[int] = mapped_column(Integer, default=0)
    provider_circuit_open_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_circuit_reason: Mapped[str | None] = mapped_column(String(64))


class AIRun(Base):
    __tablename__ = "ai_runs"
    __table_args__ = (UniqueConstraint("group_id", "slot", "analysis_generation"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    slot: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    analysis_generation: Mapped[int] = mapped_column(Integer, default=1)
    targets: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(24))


class AIJob(Base):
    __tablename__ = "ai_jobs"
    __table_args__ = (UniqueConstraint("raw_message_id", "source_revision", "analysis_generation"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    raw_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="SET NULL")
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    analysis_generation: Mapped[int] = mapped_column(Integer, default=1)
    state: Mapped[str] = mapped_column(String(20), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    schedule_slot: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    screen_checkpoint: Mapped[str | None] = mapped_column(Text)


class GroupAIActivity(Base):
    __tablename__ = "group_ai_activity"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    last_signal_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    signal_count: Mapped[int] = mapped_column(Integer, default=1)
    last_batch_slot: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GroupTopic(Base):
    __tablename__ = "group_topics"
    __table_args__ = (UniqueConstraint("group_id", "telegram_thread_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    telegram_thread_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str | None] = mapped_column(String(255))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupAIProfile(Base):
    __tablename__ = "group_ai_profiles"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    generation: Mapped[int] = mapped_column(Integer, default=1)
    state: Mapped[str] = mapped_column(String(24), default="mapping")
    backfill_requested: Mapped[bool] = mapped_column(Boolean, default=True)
    structure_json: Mapped[str | None] = mapped_column(Text)
    source_count: Mapped[int] = mapped_column(Integer, default=0)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    mapped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AICandidate(Base):
    __tablename__ = "ai_candidates"
    __table_args__ = (UniqueConstraint("job_id", "ordinal"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_jobs.id", ondelete="CASCADE"))
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    payload: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1)


class AIAttempt(Base):
    __tablename__ = "ai_attempts"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_jobs.id", ondelete="CASCADE"))
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    charged_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(24))
    metrics: Mapped[str | None] = mapped_column(Text)


class AnalysisApplicationOutcome(Base):
    __tablename__ = "analysis_application_outcomes"
    __table_args__ = (UniqueConstraint("attempt_id", "stage", "proposal_kind", "proposal_ordinal"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_attempts.id", ondelete="CASCADE"), index=True
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="CASCADE"), index=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    analysis_generation: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(24))
    proposal_kind: Mapped[str] = mapped_column(String(24), default="summary")
    proposal_ordinal: Mapped[int] = mapped_column(Integer, default=-1)
    technical_status: Mapped[str] = mapped_column(String(32))
    academic_status: Mapped[str | None] = mapped_column(String(32))
    application_status: Mapped[str | None] = mapped_column(String(32))
    reason_code: Mapped[str] = mapped_column(String(64))
    source_message_ids: Mapped[str | None] = mapped_column(Text)
    diagnostics: Mapped[str | None] = mapped_column(Text)
    provider_payload_sha256: Mapped[str | None] = mapped_column(String(64))
    raw_provider_response: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(64))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    schema_version: Mapped[str] = mapped_column(String(32), default="outcome-1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AnalysisCursor(Base):
    __tablename__ = "analysis_cursors"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    next_sequence: Mapped[int] = mapped_column(Integer, default=1)
    last_completed_sequence: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AnalysisBatch(Base):
    __tablename__ = "analysis_batches"
    __table_args__ = (UniqueConstraint("group_id", "sequence"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(24), default="pending")
    source_versions: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConversationSegment(Base):
    __tablename__ = "conversation_segments"
    __table_args__ = (UniqueConstraint("group_id", "stable_key", "version"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    stable_key: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(24), default="open")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SegmentSourceLink(Base):
    __tablename__ = "segment_source_links"
    __table_args__ = (UniqueConstraint("segment_id", "raw_message_id", "source_revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    segment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_segments.id", ondelete="CASCADE"), index=True
    )
    raw_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    link_reason: Mapped[str] = mapped_column(String(32))
    strength: Mapped[int] = mapped_column(Integer)


class GroupKnowledgeFact(Base):
    __tablename__ = "group_knowledge_facts"
    __table_args__ = (UniqueConstraint("group_id", "fact_type", "normalized_key", "revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    fact_type: Mapped[str] = mapped_column(String(32))
    normalized_key: Mapped[str] = mapped_column(String(255))
    value_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="proposed")
    confidence: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    verification_source: Mapped[str | None] = mapped_column(String(32))
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupKnowledgeEvidence(Base):
    __tablename__ = "group_knowledge_evidence"
    __table_args__ = (UniqueConstraint("fact_id", "raw_message_id", "source_revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    fact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_knowledge_facts.id", ondelete="CASCADE"), index=True
    )
    raw_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    evidence_role: Mapped[str] = mapped_column(String(32))


class GroupKnowledgeHistory(Base):
    __tablename__ = "group_knowledge_history"
    __table_args__ = (UniqueConstraint("fact_id", "fact_revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    fact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_knowledge_facts.id", ondelete="CASCADE"), index=True
    )
    fact_revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    value_json: Mapped[str] = mapped_column(Text)
    reason_code: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CanonicalAcademicItem(Base):
    __tablename__ = "canonical_academic_items"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    destination: Mapped[str] = mapped_column(String(16))
    semantic_kind: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str | None] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_date_only: Mapped[bool] = mapped_column(Boolean, default=False)
    deadline_basis: Mapped[str] = mapped_column(String(32), default="unknown")
    # Explanation and timezone confidence are persisted with the decision, rather than inferred
    # from the current schedule when the card is read later.
    deadline_reason: Mapped[str] = mapped_column(String(64), default="unknown")
    timezone_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    audience_scope: Mapped[str] = mapped_column(String(24), default="group")
    audience_label: Mapped[str | None] = mapped_column(String(255))
    state: Mapped[str] = mapped_column(String(24), default="active")
    attention_reasons: Mapped[str] = mapped_column(Text, default="[]")
    # JSON array of fields locked by a headman/deputy. ``manual_lock`` remains temporarily for
    # backward compatibility with the current resolver and is retired when field locks are wired.
    locked_fields: Mapped[str] = mapped_column(Text, default="[]")
    manual_lock: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CanonicalItemEvidence(Base):
    __tablename__ = "canonical_item_evidence"
    __table_args__ = (
        UniqueConstraint(
            "item_id", "item_revision", "raw_message_id", "source_revision", "fact_path"
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_academic_items.id", ondelete="CASCADE"), index=True
    )
    item_revision: Mapped[int] = mapped_column(Integer)
    raw_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    fact_path: Mapped[str] = mapped_column(String(64))


class CanonicalItemRevision(Base):
    __tablename__ = "canonical_item_revisions"
    __table_args__ = (UniqueConstraint("item_id", "item_revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_academic_items.id", ondelete="CASCADE"), index=True
    )
    item_revision: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(24))
    snapshot_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CanonicalDeadlineHistory(Base):
    """Immutable deadline snapshot for one canonical item revision.

    Telegram IDs are copied rather than foreign-keyed so the audit trail remains explainable after
    retained source content expires. They are scoped by ``item_id``'s group.
    """

    __tablename__ = "canonical_deadline_history"
    __table_args__ = (UniqueConstraint("item_id", "item_revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_academic_items.id", ondelete="CASCADE"), index=True
    )
    item_revision: Mapped[int] = mapped_column(Integer)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_date_only: Mapped[bool] = mapped_column(Boolean, default=False)
    deadline_basis: Mapped[str] = mapped_column(String(32))
    deadline_reason: Mapped[str] = mapped_column(String(64))
    timezone_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    source_telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    source_reply_to_message_id: Mapped[int | None] = mapped_column(BigInteger)
    source_revision: Mapped[int | None] = mapped_column(Integer)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CanonicalProjectionLink(Base):
    __tablename__ = "canonical_projection_links"
    __table_args__ = (UniqueConstraint("entity_type", "entity_id"),)
    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canonical_academic_items.id", ondelete="CASCADE"), primary_key=True
    )
    entity_type: Mapped[str] = mapped_column(String(16))
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    projected_revision: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupAnalysisSettings(Base):
    __tablename__ = "group_analysis_settings"
    __table_args__ = (
        CheckConstraint(
            "analysis_mode IN ('legacy', 'shadow', 'new')",
            name="group_analysis_mode",
        ),
        CheckConstraint(
            "shadow_sample_percent >= 0 AND shadow_sample_percent <= 100",
            name="shadow_sample_percent_range",
        ),
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    analysis_mode: Mapped[str] = mapped_column(String(16), default="legacy")
    engine_version: Mapped[str] = mapped_column(String(64), default="cplus-shadow-1")
    shadow_daily_budget_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    shadow_sample_percent: Mapped[int] = mapped_column(Integer, default=100)
    release_budget_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 8))
    release_budget_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_budget_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_budget_receipt: Mapped[str | None] = mapped_column(String(64))
    paid_outcome_hold: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AnalysisBudgetCall(Base):
    """Per-HTTP-attempt financial metadata, independent of source/job deletion."""

    __tablename__ = "analysis_budget_calls"
    __table_args__ = (
        CheckConstraint(
            "reserved_usd >= 0 AND charged_usd >= 0", name="analysis_budget_nonnegative"
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_analysis_settings.group_id", ondelete="CASCADE"), index=True
    )
    attempt_key: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    charged_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ShadowEvaluationRun(Base):
    __tablename__ = "shadow_evaluation_runs"
    __table_args__ = (
        UniqueConstraint("job_id"),
        UniqueConstraint("raw_message_id", "source_revision", "analysis_generation"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("analysis_batches.id", ondelete="SET NULL"), index=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="SET NULL"), index=True
    )
    raw_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="SET NULL"), index=True
    )
    source_revision: Mapped[int | None] = mapped_column(Integer)
    analysis_generation: Mapped[int | None] = mapped_column(Integer)
    source_snapshot_sha256: Mapped[str] = mapped_column(String(64))
    engine_version: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(24))
    input_json: Mapped[str | None] = mapped_column(Text)
    memory_json: Mapped[str | None] = mapped_column(Text)
    context_result_json: Mapped[str | None] = mapped_column(Text)
    validation_result_json: Mapped[str | None] = mapped_column(Text)
    provider_payload_hashes: Mapped[str | None] = mapped_column(Text)
    metrics_json: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    prompt_cache_hit_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal(0))
    charged_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal(0))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class GroupAnalysisModeHistory(Base):
    __tablename__ = "group_analysis_mode_history"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    previous_mode: Mapped[str] = mapped_column(String(16))
    new_mode: Mapped[str] = mapped_column(String(16))
    actor: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OwnerIncident(Base):
    __tablename__ = "owner_incidents"
    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notification_pending: Mapped[bool] = mapped_column(Boolean, default=True)
    current_episode_id: Mapped[int | None] = mapped_column(Integer)


class OwnerIncidentEpisode(Base):
    __tablename__ = "owner_incident_episodes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(
        ForeignKey("owner_incidents.code", ondelete="CASCADE"), index=True
    )
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    first_detail: Mapped[str | None] = mapped_column(String(64))
    last_detail: Mapped[str | None] = mapped_column(String(64))
    opening_pending: Mapped[bool] = mapped_column(Boolean, default=True)
    recovery_pending: Mapped[bool] = mapped_column(Boolean, default=False)
    opening_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovery_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    legacy: Mapped[bool] = mapped_column(Boolean, default=False)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    event_key: Mapped[str] = mapped_column(String(160), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(String(1000))
    entity_type: Mapped[str] = mapped_column(String(20))
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class NotificationRead(Base):
    __tablename__ = "notification_reads"
    __table_args__ = (UniqueConstraint("notification_id", "user_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    notification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BotAdminSession(Base):
    __tablename__ = "bot_admin_sessions"
    owner_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nonce: Mapped[str] = mapped_column(String(24))
    step: Mapped[str] = mapped_column(String(24))
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id", ondelete="SET NULL"))
    candidate_id: Mapped[int | None] = mapped_column(BigInteger)
    request_id: Mapped[int | None] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    candidate_role: Mapped[str] = mapped_column(String(16), default="student")


class StartSession(Base):
    """Where a person is in the private /start walkthrough; buttons carry this row's nonce."""

    __tablename__ = "start_sessions"
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    nonce: Mapped[str] = mapped_column(String(24))
    step: Mapped[str] = mapped_column(String(24))
    payload: Mapped[str] = mapped_column(Text, default="{}")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BotOutbox(Base):
    __tablename__ = "bot_outbox"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    method: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dedup_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    panel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("bot_panels.id", ondelete="CASCADE")
    )
    panel_generation: Mapped[int | None] = mapped_column(Integer)
    panel_revision: Mapped[int | None] = mapped_column(Integer)


class BotPanel(Base):
    __tablename__ = "bot_panels"
    __table_args__ = (UniqueConstraint("chat_id", "mode"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    mode: Mapped[str] = mapped_column(String(10))
    generation: Mapped[int] = mapped_column(Integer, default=1)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    message_id: Mapped[int | None] = mapped_column(BigInteger)


class BotPanelMessage(Base):
    __tablename__ = "bot_panel_messages"
    __table_args__ = (UniqueConstraint("panel_id", "message_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    panel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bot_panels.id", ondelete="CASCADE"))
    generation: Mapped[int] = mapped_column(Integer)
    message_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))


class BotDialogRoute(Base):
    __tablename__ = "bot_dialog_routes"
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    mode: Mapped[str] = mapped_column(String(10))


class HeadmanSession(Base):
    __tablename__ = "headman_sessions"
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    nonce: Mapped[str] = mapped_column(String(24))
    step: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text, default="{}")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class HeadmanDecision(Base):
    __tablename__ = "headman_decisions"
    entity_key: Mapped[str] = mapped_column(String(100), primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    actor_role: Mapped[str] = mapped_column(String(16))
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    deferred_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=0)


class HeadmanAudit(Base):
    __tablename__ = "headman_audit"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    entity_key: Mapped[str] = mapped_column(String(100))
    operation: Mapped[str] = mapped_column(String(32))
    before: Mapped[str] = mapped_column(Text)
    after: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    undone: Mapped[bool] = mapped_column(Boolean, default=False)


class HeadmanSettings(Base):
    __tablename__ = "headman_settings"
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE"), primary_key=True
    )
    questions_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    digest_times: Mapped[str] = mapped_column(String(32), default="09:00")


class GroupInvitation(Base):
    __tablename__ = "group_invitations"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    issuer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memberships.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    reusable: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Only new shared links store recoverable tokens; the code is encrypted, never plaintext.
    token_ciphertext: Mapped[str | None] = mapped_column(Text)
    used_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ScheduleException(Base):
    __tablename__ = "schedule_exceptions"
    __table_args__ = (UniqueConstraint("pattern_id", "occurrence_date"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    pattern_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("schedule_patterns.id", ondelete="CASCADE")
    )
    occurrence_date: Mapped[date] = mapped_column(Date)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    subject: Mapped[str | None] = mapped_column(String(255))
    teacher: Mapped[str | None] = mapped_column(String(255))
    subgroup_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subgroups.id", ondelete="SET NULL")
    )
    teacher_overridden: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    subgroup_overridden: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    location: Mapped[str | None] = mapped_column(String(512))
    online_url: Mapped[str | None] = mapped_column(String(2048))
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)


class GroupNoLessonDay(Base):
    __tablename__ = "group_no_lesson_days"
    __table_args__ = (UniqueConstraint("group_id", "day"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    day: Mapped[date] = mapped_column(Date)
    reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ScheduleChange(Base):
    """Audit metadata for a schedule edit; timetable data stays in patterns/exceptions only."""

    __tablename__ = "schedule_changes"
    __table_args__ = (
        CheckConstraint("scope IN ('group', 'personal')", name="schedule_change_scope"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_role: Mapped[str | None] = mapped_column(String(16))
    input_method: Mapped[str] = mapped_column(String(32))
    scope: Mapped[str] = mapped_column(String(16))
    schedule_version: Mapped[int] = mapped_column(Integer)
    operation: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LessonOnlineLink(Base):
    __tablename__ = "lesson_online_links"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    context_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="SET NULL")
    )
    context_revision: Mapped[int | None] = mapped_column(Integer)
    pattern_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("schedule_patterns.id", ondelete="CASCADE"), index=True
    )
    occurrence_date: Mapped[date | None] = mapped_column(Date)
    url: Mapped[str] = mapped_column(String(2048))
    state: Mapped[str] = mapped_column(String(24))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MaterialLink(Base):
    __tablename__ = "material_links"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    entity_key: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(2048))


class BotAdminAudit(Base):
    __tablename__ = "bot_admin_audit"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    target_id: Mapped[int] = mapped_column(BigInteger)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class HeadmanQuestionDelivery(Base):
    __tablename__ = "headman_question_deliveries"
    __table_args__ = (UniqueConstraint("entity_key", "revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    entity_key: Mapped[str] = mapped_column(String(100))
    revision: Mapped[int] = mapped_column(Integer)
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE")
    )
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    escalated: Mapped[bool] = mapped_column(Boolean, default=False)


class ImageAnalysisJob(Base):
    """One pass of one attachment in one immutable source/context snapshot."""

    __tablename__ = "image_analysis_jobs"
    __table_args__ = (
        UniqueConstraint("attachment_id", "source_revision", "context_sha256", "pass_number"),
        CheckConstraint("pass_number IN (1, 2)"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    attachment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("message_attachments.id", ondelete="CASCADE"), index=True
    )
    raw_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE"), index=True
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    context_sha256: Mapped[str] = mapped_column(String(64))
    context_json: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(64))
    pass_number: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    error: Mapped[str | None] = mapped_column(String(100))
    result_json: Mapped[str | None] = mapped_column(Text)
    pixel_sha256: Mapped[str | None] = mapped_column(String(64))
    visual_hash: Mapped[str | None] = mapped_column(String(256))
    visual_coverage_json: Mapped[str | None] = mapped_column(Text)
    model_key: Mapped[str] = mapped_column(String(64), default="", server_default="")
    reused_from_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("image_analysis_jobs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ImageAnalysisCall(Base):
    """Per-attempt ledger. Ambiguous failures keep the conservative reserved charge."""

    __tablename__ = "image_analysis_calls"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("image_analysis_jobs.id", ondelete="CASCADE"), index=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    claim_token: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True)
    state: Mapped[str] = mapped_column(String(24))
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=0)
    charged_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ImageScheduleSuggestion(Base):
    __tablename__ = "image_schedule_suggestions"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    image_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("image_analysis_jobs.id", ondelete="CASCADE"), unique=True
    )
    schedule_version: Mapped[int] = mapped_column(Integer)
    rows_json: Mapped[str] = mapped_column(Text)
    confirmation_json: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(24), default="pending")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class CabinetScheduleUpload(Base):
    """Short-lived private screenshot + reviewable rows from an authorized staff upload."""

    __tablename__ = "cabinet_schedule_uploads"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    schedule_version: Mapped[int] = mapped_column(Integer)
    week_start: Mapped[date] = mapped_column(Date)
    duration: Mapped[str] = mapped_column(String(16))
    rows_json: Mapped[str] = mapped_column(Text)
    image_bytes: Mapped[bytes] = mapped_column(LargeBinary)
    image_mime: Mapped[str] = mapped_column(String(32))
    image_sha256: Mapped[str] = mapped_column(String(64))
    confirmation_json: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(24), default="pending")
    progress_percent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    progress_stage: Mapped[str] = mapped_column(
        String(32), default="legacy", server_default="legacy"
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_pass_json: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class GroupEvent(Base):
    """Social/organisational event, distinct from graded AcademicDeadline."""

    __tablename__ = "group_events"
    __table_args__ = (UniqueConstraint("group_id", "fingerprint"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    fingerprint: Mapped[str] = mapped_column(String(64))
    title_key: Mapped[str] = mapped_column(String(255), index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_payload_sha256: Mapped[str | None] = mapped_column(String(64))
    event_end_date: Mapped[date | None] = mapped_column(Date)
    payload_json: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(24), default="draft")
    manual_lock: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class GroupEventSource(Base):
    __tablename__ = "group_event_sources"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_events.id", ondelete="CASCADE"), index=True
    )
    image_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("image_analysis_jobs.id", ondelete="CASCADE")
    )
    raw_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("raw_messages.id", ondelete="CASCADE")
    )
    source_revision: Mapped[int] = mapped_column(Integer)
    incoming_json: Mapped[str] = mapped_column(Text)
    apply_state: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupEventRevision(Base):
    __tablename__ = "group_event_revisions"
    __table_args__ = (UniqueConstraint("event_id", "revision"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("group_events.id", ondelete="CASCADE"), index=True
    )
    revision: Mapped[int] = mapped_column(Integer)
    snapshot_json: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    origin: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupSubscription(Base):
    """One group-level entitlement. Students never own individual subscriptions."""

    __tablename__ = "group_subscriptions"
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True
    )
    trial_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    trial_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_warning_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_expired_notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    renewal_warning_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupPaymentOrder(Base):
    """Frozen order terms; only verified Telegram settlement can mark it paid."""

    __tablename__ = "group_payment_orders"
    __table_args__ = (
        CheckConstraint("months BETWEEN 1 AND 4", name="months_1_4"),
        CheckConstraint("amount_rub > 0 AND stars_amount > 0", name="positive_amounts"),
        UniqueConstraint("telegram_charge_id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="RESTRICT"), index=True
    )
    payer_telegram_id: Mapped[int] = mapped_column(BigInteger)
    months: Mapped[int] = mapped_column(Integer)
    amount_rub: Mapped[int] = mapped_column(Integer)
    stars_amount: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="XTR")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    invoice_url: Mapped[str | None] = mapped_column(Text)
    telegram_charge_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GroupBankOrder(Base):
    """A RUB bank-link payment request awaiting explicit owner verification.

    No student callback, bank redirect or client message can grant paid access.
    """

    __tablename__ = "group_bank_orders"
    __table_args__ = (
        CheckConstraint("months BETWEEN 1 AND 4", name="months_1_4"),
        CheckConstraint("amount_rub > 0", name="positive_amount"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="RESTRICT"), index=True
    )
    payer_telegram_id: Mapped[int] = mapped_column(BigInteger)
    months: Mapped[int] = mapped_column(Integer)
    amount_rub: Mapped[int] = mapped_column(Integer)
    payment_url: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger)
    cleanup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cleanup_done: Mapped[bool] = mapped_column(Boolean, default=False)


class BillingPaymentOption(Base):
    """Owner-managed checkout button; the payment URL remains server-side."""

    __tablename__ = "billing_payment_options"
    __table_args__ = (
        CheckConstraint("months BETWEEN 1 AND 4", name="billing_option_months_1_4"),
        UniqueConstraint("months"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    label: Mapped[str] = mapped_column(String(80))
    months: Mapped[int] = mapped_column(Integer)
    payment_url: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class BackgroundProcess(Base):
    """Durable desired state and separately acknowledged worker state."""

    __tablename__ = "background_processes"
    __table_args__ = (
        CheckConstraint(
            "name IN ('ai', 'sdo', 'telegram_outbox', 'scheduler', 'ranepa_public', 'ranepa_lms')",
            name="background_process_name",
        ),
    )
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool | None] = mapped_column(Boolean)
    generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    applied_generation: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="unknown", server_default="unknown")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_stage: Mapped[str | None] = mapped_column(String(32))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UrgentSDORun(Base):
    """Owner-requested account snapshot and aggregate full-run progress."""

    __tablename__ = "urgent_sdo_runs"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    state: Mapped[str] = mapped_column(String(24), default="requested")
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    found_count: Mapped[int] = mapped_column(Integer, default=0)
    queued_count: Mapped[int] = mapped_column(Integer, default=0)


class UrgentSDOTarget(Base):
    """No credentials or browser state; one durable result per distinct account."""

    __tablename__ = "urgent_sdo_targets"
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("urgent_sdo_runs.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ranepa_crawl_jobs.id", ondelete="SET NULL"), index=True
    )
    baseline_attempts: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(24))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
