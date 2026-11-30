"""Isolated RANEPA source setup and validated snapshots, never live schedule writes."""

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select, update

from studgroup.models import (
    Group,
    GroupOfficialSubject,
    GroupScheduleSnapshot,
    GroupScheduleSource,
    Membership,
    RanepaCrawlJob,
    RanepaPersonalSnapshot,
)
from studgroup.ranepa_schedule import WeekSnapshot, group_code, normalized
from studgroup.subject_identity import subject_uuid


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
    source = await db.get(GroupScheduleSource, group_id)
    if source is None or not source.sync_enabled or not source.upstream_group_uuid:
        return [], []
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
    return rows, sorted(covered)
