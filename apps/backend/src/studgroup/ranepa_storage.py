"""Isolated RANEPA source setup and validated snapshots, never live schedule writes."""

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, select, text, update

from studgroup.models import (
    Group,
    GroupOfficialSubject,
    GroupScheduleSnapshot,
    GroupScheduleSource,
    Membership,
    RanepaCrawlJob,
    RanepaPersonalSnapshot,
    UrgentSDORun,
)
from studgroup.process_control import process_override
from studgroup.ranepa_schedule import WeekSnapshot, group_code, normalized
from studgroup.subject_identity import subject_uuid

PUBLIC_SCAN_LEASE = timedelta(minutes=3)
PUBLIC_MIN_INTERVAL = timedelta(minutes=2)
PUBLIC_ERROR_INTERVAL = timedelta(minutes=5)
PUBLIC_CHALLENGE_INTERVAL = timedelta(hours=1)


async def configure_source(db, group_id, code: str, upstream_uuid: UUID | None = None):
    """Store one canonical university code on Group; never enable sync implicitly."""
    group = await db.scalar(select(Group).where(Group.id == group_id).with_for_update())
    if group is None:
        raise ValueError("unknown_group")
    official_code = group_code(code)
    if len(official_code) > 80:
        raise ValueError("invalid_group_code")
    source = await db.scalar(
        select(GroupScheduleSource)
        .where(GroupScheduleSource.group_id == group_id)
        .with_for_update()
    )
    changed = group.academic_group_code is not None and normalized(
        group.academic_group_code
    ) != normalized(official_code)
    if source is None:
        source = GroupScheduleSource(
            group_id=group_id,
            upstream_group_uuid=upstream_uuid,
            collection_mode="public",
            sync_enabled=False,
            updated_at=datetime.now(UTC),
        )
        db.add(source)
    elif changed:
        source.upstream_group_uuid = upstream_uuid
        source.sync_enabled = False
        source.last_success_at = None
        source.last_checked_at = None
        source.last_error = None
        source.scan_claimed_at = None
        source.scan_token = None
    elif upstream_uuid is not None and source.upstream_group_uuid != upstream_uuid:
        # A new upstream identity requires revalidation, even with the same code.
        source.upstream_group_uuid = upstream_uuid
        source.sync_enabled = False
        source.scan_claimed_at = None
        source.scan_token = None
        await db.execute(
            delete(GroupScheduleSnapshot).where(GroupScheduleSnapshot.group_id == group_id)
        )
    if changed:
        # Old source metadata and snapshots must never migrate to a new cohort.
        await db.execute(
            delete(GroupScheduleSnapshot).where(GroupScheduleSnapshot.group_id == group_id)
        )
        await db.execute(
            delete(GroupOfficialSubject).where(GroupOfficialSubject.group_id == group_id)
        )
        await db.execute(
            delete(RanepaPersonalSnapshot).where(RanepaPersonalSnapshot.group_id == group_id)
        )
        await db.execute(delete(RanepaCrawlJob).where(RanepaCrawlJob.group_id == group_id))
        await db.execute(
            update(Membership)
            .where(Membership.group_id == group_id)
            .values(ranepa_choice_memory=None)
        )
    group.academic_group_code = official_code
    source.updated_at = datetime.now(UTC)
    await db.flush()
    return source


def encode_rows(snapshot: WeekSnapshot) -> str:
    rows = []
    for item in snapshot.indexed().values():
        rows.append(
            {
                "day": item.day.isoformat(),
                "starts": item.starts.isoformat(),
                "ends": item.ends.isoformat(),
                "subject": item.subject,
                "teacher": item.teacher,
                "room": item.room,
                "lesson_type": item.lesson_type,
                "subgroup_hint": item.subgroup_hint,
                "upstream_id": item.upstream_id,
                "cancelled": item.cancelled,
                **({"choice_generic": True} if item.choice_generic else {}),
                **({"has_alternatives": True} if item.has_alternatives else {}),
                **({"personal_only": True} if item.personal_only else {}),
            }
        )
    rows.sort(
        key=lambda item: (
            item["day"],
            item["starts"],
            item["subject"],
            item["teacher"] or "",
            item["room"] or "",
        )
    )
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


async def remember_snapshot(
    db,
    group_id,
    snapshot: WeekSnapshot,
    *,
    checked_at=None,
    source_complete=False,
    expected_uuid=None,
):
    """Store a source snapshot; previews cannot become authoritative implicitly.

    This function intentionally cannot mutate SchedulePattern or send notifications.
    Complete coverage requires a separate verified browser read.
    """
    checked_at = checked_at or datetime.now(UTC)
    source = await db.scalar(
        select(GroupScheduleSource)
        .where(GroupScheduleSource.group_id == group_id)
        .with_for_update()
    )
    if source is None or source.upstream_group_uuid is None:
        raise ValueError("unverified_group_mapping")
    if expected_uuid is not None and source.upstream_group_uuid != expected_uuid:
        raise ValueError("source_mapping_changed")
    if source_complete and expected_uuid is None:
        raise ValueError("source_mapping_proof_required")
    group = await db.get(Group, group_id)
    if group is None or not group.academic_group_code:
        raise ValueError("missing_group_code")
    if normalized(group_code(snapshot.group_code)) != normalized(group.academic_group_code):
        raise ValueError("mismatched_group_code")
    if snapshot.week_start.weekday() != 0 or (snapshot.week_end - snapshot.week_start).days != 6:
        raise ValueError("invalid_week_coverage")
    # Zero rows can mean a broken source, not an empty university week.
    if not snapshot.indexed() and not source_complete:
        raise ValueError("empty_source_requires_review")
    names = {}
    for row in snapshot.indexed().values():
        if row.personal_only:
            raise ValueError("personal_lesson_in_public_snapshot")
        name = " ".join(row.subject.split())
        if not name or len(name) > 255:
            raise ValueError("invalid_official_subject")
        names.setdefault(name.casefold(), name)
    existing = await db.get(GroupScheduleSnapshot, (group_id, snapshot.week_start))
    if existing is not None:
        previous = existing.checked_at
        if previous.tzinfo is None:
            previous = previous.replace(tzinfo=UTC)
        current = checked_at if checked_at.tzinfo else checked_at.replace(tzinfo=UTC)
        if previous > current or (existing.source_complete and not source_complete):
            return "ignored"
    fingerprint = snapshot.digest()
    if existing is None:
        existing = GroupScheduleSnapshot(
            group_id=group_id,
            week_start=snapshot.week_start,
            week_end=snapshot.week_end,
            data_digest=fingerprint,
            rows_json=encode_rows(snapshot),
            checked_at=checked_at,
            source_complete=source_complete,
        )
        db.add(existing)
        status = "new"
    else:
        status = "unchanged" if existing.data_digest == fingerprint else "changed"
        existing.week_end = snapshot.week_end
        existing.data_digest = fingerprint
        existing.rows_json = encode_rows(snapshot)
        existing.checked_at = checked_at
        existing.source_complete = source_complete
    source.last_checked_at = checked_at
    source.last_success_at = checked_at
    source.last_error = None
    # Only a nonempty identity-verified snapshot reaches this point. A later
    # partial week does not erase subjects observed in another verified week.
    for key, name in names.items():
        subject = await db.get(GroupOfficialSubject, (group_id, key))
        if subject is None:
            db.add(
                GroupOfficialSubject(
                    group_id=group_id,
                    name_key=key,
                    subject_id=subject_uuid(group_id, name),
                    name=name,
                    checked_at=checked_at,
                )
            )
        else:
            subject.checked_at = checked_at
    await db.flush()
    return status


async def verified_public_period(db, group_id, start, end):
    """Return date coverage only from enabled and independently verified snapshots."""
    rows, covered, _ = await verified_public_period_state(db, group_id, start, end)
    return rows, covered


async def verified_public_period_state(db, group_id, start, end):
    """Read the public rows, dates and successful check time from one query."""
    if await process_override(db, "ranepa_public") is False:
        return [], [], None
    source = await db.get(GroupScheduleSource, group_id)
    if source is None or not source.sync_enabled or not source.upstream_group_uuid:
        return [], [], None
    snapshots = (
        await db.scalars(
            select(GroupScheduleSnapshot).where(
                GroupScheduleSnapshot.group_id == group_id,
                GroupScheduleSnapshot.source_complete.is_(True),
                GroupScheduleSnapshot.week_start <= end,
                GroupScheduleSnapshot.week_end >= start,
            )
        )
    ).all()
    rows = []
    covered = set()
    for snapshot in snapshots:
        cursor = max(start, snapshot.week_start)
        while cursor <= min(end, snapshot.week_end):
            covered.add(cursor.isoformat())
            cursor += timedelta(days=1)
        rows.extend(
            row
            for row in json.loads(snapshot.rows_json)
            if snapshot.week_start.isoformat() <= row["day"] <= snapshot.week_end.isoformat()
            and start.isoformat() <= row["day"] <= end.isoformat()
        )
    checked_at = max((snapshot.checked_at for snapshot in snapshots), default=None)
    return rows, sorted(covered), checked_at


async def claim_public_group(db, now=None):
    """Claim the least recently attempted academic group under the LK claim fence."""
    now = now or datetime.now(UTC)
    if db.get_bind().dialect.name == "postgresql" and not await db.scalar(
        text("SELECT pg_try_advisory_xact_lock(832610069)")
    ):
        return None
    # The public endpoint's access challenge is a source-wide signal.
    # Do not keep trying it for each group or interfere with the LK queue.
    if await db.scalar(
        select(GroupScheduleSource.group_id)
        .where(
            GroupScheduleSource.last_error == "captcha_required",
            GroupScheduleSource.last_checked_at > now - PUBLIC_CHALLENGE_INTERVAL,
        )
        .limit(1)
    ):
        return None
    if await db.scalar(
        select(GroupScheduleSource.group_id)
        .where(GroupScheduleSource.scan_claimed_at >= now - PUBLIC_SCAN_LEASE)
        .limit(1)
    ):
        return None
    if await db.scalar(
        select(RanepaCrawlJob.id)
        .where(
            RanepaCrawlJob.state == "running",
            RanepaCrawlJob.claimed_at >= now - timedelta(hours=1),
        )
        .limit(1)
    ):
        return None
    if await db.scalar(
        select(UrgentSDORun.id)
        .where(UrgentSDORun.state.in_(("requested", "initializing", "running")))
        .limit(1)
    ):
        return None
    row = (
        await db.execute(
            select(Group, GroupScheduleSource)
            .outerjoin(GroupScheduleSource, GroupScheduleSource.group_id == Group.id)
            .where(
                Group.status == "active",
                Group.academic_group_code.is_not(None),
                select(Membership.id)
                .where(Membership.group_id == Group.id, Membership.status == "active")
                .exists(),
                (
                    GroupScheduleSource.last_checked_at.is_(None)
                    | (
                        GroupScheduleSource.last_error.is_(None)
                        & (GroupScheduleSource.last_checked_at <= now - PUBLIC_MIN_INTERVAL)
                    )
                    | (
                        GroupScheduleSource.last_error.is_not(None)
                        & (GroupScheduleSource.last_checked_at <= now - PUBLIC_ERROR_INTERVAL)
                    )
                ),
            )
            .order_by(GroupScheduleSource.last_checked_at.asc().nulls_first(), Group.id)
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    group, source = row
    if source is None:
        source = await configure_source(db, group.id, group.academic_group_code)
    token = uuid4()
    source.scan_token = token
    source.scan_claimed_at = now
    await db.flush()
    return group.id, group.academic_group_code, source.upstream_group_uuid, token


async def finish_public_group(db, group_id, code, token, *, group_uuid=None, weeks=(), error=None):
    """Publish all verified weeks atomically, or preserve the previous complete version."""
    group = await db.get(Group, group_id, with_for_update=True)
    source = await db.get(GroupScheduleSource, group_id, with_for_update=True)
    if source is None or group is None or source.scan_token != token:
        return False
    if group.status != "active" or normalized(group.academic_group_code) != normalized(code):
        return False
    now = datetime.now(UTC)
    if error is None:
        if (
            group_uuid is None
            or len(weeks) != 2
            or weeks[1].week_start != weeks[0].week_end + timedelta(days=1)
        ):
            raise ValueError("unverified_public_coverage")
        if source.upstream_group_uuid and source.upstream_group_uuid != group_uuid:
            raise ValueError("source_mapping_changed")
        source.upstream_group_uuid = group_uuid
        for week in weeks:
            await remember_snapshot(
                db,
                group_id,
                week,
                checked_at=now,
                source_complete=True,
                expected_uuid=group_uuid,
            )
        source.sync_enabled = True
        # Identical official codes represent one public timetable, not one
        # student identity. Publish the exact same verified weeks to each
        # active alias in this transaction; do not copy any LK data.
        aliases = (
            await db.scalars(
                select(Group)
                .where(
                    Group.id != group_id,
                    Group.status == "active",
                    Group.academic_group_code == group.academic_group_code,
                    select(Membership.id)
                    .where(Membership.group_id == Group.id, Membership.status == "active")
                    .exists(),
                )
                .order_by(Group.id)
                .with_for_update()
            )
        ).all()
        for alias in aliases:
            alias_source = await db.get(GroupScheduleSource, alias.id, with_for_update=True)
            if alias_source and alias_source.upstream_group_uuid not in (None, group_uuid):
                # A conflicting mapping needs independent review. Never
                # erase it or publish another source over its existing data.
                continue
            if alias_source is None:
                alias_source = await configure_source(db, alias.id, code, group_uuid)
            else:
                alias_source.upstream_group_uuid = group_uuid
            for week in weeks:
                await remember_snapshot(
                    db,
                    alias.id,
                    week,
                    checked_at=now,
                    source_complete=True,
                    expected_uuid=group_uuid,
                )
            alias_source.sync_enabled = True
            alias_source.last_checked_at = now
            alias_source.last_error = None
    else:
        source.last_error = error[:80]
    source.last_checked_at = now
    source.scan_claimed_at = None
    source.scan_token = None
    await db.flush()
    return True
