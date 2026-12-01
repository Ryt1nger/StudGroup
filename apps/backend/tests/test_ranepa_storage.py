"""Isolated source and snapshot DB contract: group scoping and no live schedule writes."""

import asyncio
import json
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from studgroup.analysis.subject_catalog import load_subject_catalog
from studgroup.models import (
    Base,
    Group,
    GroupOfficialSubject,
    GroupScheduleSnapshot,
    GroupScheduleSource,
    Membership,
    SchedulePattern,
    User,
)
from studgroup.ranepa_schedule import ExternalLesson, WeekSnapshot
from studgroup.ranepa_storage import (
    claim_public_group,
    configure_source,
    finish_public_group,
    remember_snapshot,
    verified_public_period,
)

CODE = "Э-ОБ-385-04-26-02"
INTERNAL_ID = UUID("00000000-0000-4000-8000-000000000001")


def make_week(room="305", code=CODE):
    item = ExternalLesson(
        day=date(2026, 11, 2),
        starts=time(9),
        ends=time(10, 20),
        subject="Иностранный язык",
        teacher="Иванова",
        room=room,
    )
    return WeekSnapshot(code, date(2026, 11, 2), date(2026, 11, 8), (item,))


def test_group_scoped_idempotent_read_only_storage(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/source.db")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine) as db:
                group = Group(
                    id=uuid4(),
                    telegram_chat_id=-96001,
                    name="БИ 1.2",
                    timezone="Europe/Moscow",
                )
                other = Group(
                    id=uuid4(),
                    telegram_chat_id=-96002,
                    name="Другая группа",
                    timezone="Europe/Moscow",
                )
                db.add_all([group, other])
                await db.flush()
                source = await configure_source(db, group.id, CODE, INTERNAL_ID)
                assert source.sync_enabled is False
                assert await remember_snapshot(db, group.id, make_week()) == "new"
                assert await remember_snapshot(db, group.id, make_week()) == "unchanged"
                assert await remember_snapshot(db, group.id, make_week(room="407")) == "changed"
                official = (
                    await db.scalars(
                        select(GroupOfficialSubject).where(
                            GroupOfficialSubject.group_id == group.id
                        )
                    )
                ).all()
                assert len(official) == 1
                assert official[0].name == "Иностранный язык"
                assert official[0].subject_id != group.id
                catalog = await load_subject_catalog(db, group.id)
                assert [row.name for row in catalog.subjects] == ["Иностранный язык"]
                assert await load_subject_catalog(db, other.id) is None
                assert (
                    await db.scalar(
                        select(GroupScheduleSnapshot).where(
                            GroupScheduleSnapshot.group_id == other.id
                        )
                    )
                    is None
                )
                saved = await db.get(GroupScheduleSnapshot, (group.id, date(2026, 11, 2)))
                assert json.loads(saved.rows_json)[0]["room"] == "407"
                assert source.last_success_at is not None
                assert (await db.scalars(select(SchedulePattern))).all() == []
                updated = await configure_source(db, group.id, CODE)
                assert updated.upstream_group_uuid == INTERNAL_ID
                await configure_source(db, group.id, "Другая группа")
                assert (
                    await db.scalars(
                        select(GroupOfficialSubject).where(
                            GroupOfficialSubject.group_id == group.id
                        )
                    )
                ).all() == []
                await db.commit()
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_unverified_or_wrong_group_is_rejected(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/blocked.db")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine) as db:
                group = Group(
                    id=uuid4(),
                    telegram_chat_id=-96003,
                    name="БИ 1.2",
                    timezone="Europe/Moscow",
                )
                db.add(group)
                await db.flush()
                await configure_source(db, group.id, CODE)
                try:
                    await remember_snapshot(db, group.id, make_week())
                    assert False, "unverified mapping was accepted"
                except ValueError as error:
                    assert str(error) == "unverified_group_mapping"
                await configure_source(db, group.id, CODE, INTERNAL_ID)
                try:
                    await remember_snapshot(db, group.id, make_week(code="Чужая"))
                    assert False, "foreign schedule was accepted"
                except ValueError as error:
                    assert str(error) == "mismatched_group_code"
                assert (await db.scalars(select(GroupScheduleSource))).one() is not None
                assert (await db.scalars(select(SchedulePattern))).all() == []
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_official_subjects_collapse_obvious_repeats_across_lessons(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/dedupe.db")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine) as db:
                group = Group(
                    id=uuid4(), telegram_chat_id=-96003, name="БИ 1.2", timezone="Europe/Moscow"
                )
                db.add(group)
                await db.flush()
                await configure_source(db, group.id, CODE, INTERNAL_ID)
                lessons = tuple(
                    ExternalLesson(
                        day=date(2026, 11, day),
                        starts=time(9),
                        ends=time(10, 20),
                        subject=name,
                        teacher=None,
                        room=None,
                    )
                    for day, name in [
                        (2, "Линейная алгебра"),
                        (3, " ЛИНЕЙНАЯ   АЛГЕБРА "),
                        (4, "Математический анализ"),
                    ]
                )
                week = WeekSnapshot(CODE, date(2026, 11, 2), date(2026, 11, 8), lessons)
                await remember_snapshot(db, group.id, week)
                await remember_snapshot(db, group.id, week)
                rows = (
                    await db.scalars(
                        select(GroupOfficialSubject).where(
                            GroupOfficialSubject.group_id == group.id
                        )
                    )
                ).all()
                assert sorted(row.name for row in rows) == [
                    "Линейная алгебра",
                    "Математический анализ",
                ]
                assert len({row.subject_id for row in rows}) == 2
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_public_projection_requires_opt_in_and_verified_coverage(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/coverage.db")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine) as db:
                group = Group(
                    id=uuid4(), telegram_chat_id=-96010, name="Test", timezone="Europe/Moscow"
                )
                db.add(group)
                await db.flush()
                source = await configure_source(db, group.id, CODE, INTERNAL_ID)
                week = make_week()
                await remember_snapshot(db, group.id, week)
                source.sync_enabled = True
                await db.flush()
                assert await verified_public_period(
                    db, group.id, week.week_start, week.week_end
                ) == ([], [])
                await remember_snapshot(
                    db, group.id, week, source_complete=True, expected_uuid=INTERNAL_ID
                )
                rows, covered = await verified_public_period(
                    db, group.id, week.week_start, week.week_end
                )
                assert len(rows) == 1 and len(covered) == 7
                source.sync_enabled = False
                await db.flush()
                assert await verified_public_period(
                    db, group.id, week.week_start, week.week_end
                ) == ([], [])
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_public_queue_claim_is_exclusive_and_failure_keeps_snapshot(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/queue.db")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine) as db:
                group = Group(
                    id=uuid4(), telegram_chat_id=-96011, name="Test", timezone="Europe/Moscow"
                )
                user = User(id=uuid4(), telegram_user_id=96011, display_name="Test")
                db.add_all([group, user])
                await db.flush()
                db.add(
                    Membership(group_id=group.id, user_id=user.id, role="student", status="active")
                )
                await configure_source(db, group.id, CODE, INTERNAL_ID)
                week = make_week()
                await remember_snapshot(
                    db, group.id, week, source_complete=True, expected_uuid=INTERNAL_ID
                )
                source = await db.get(GroupScheduleSource, group.id)
                source.sync_enabled = True
                source.last_checked_at = None
                await db.flush()
                target = await claim_public_group(db)
                assert target is not None
                assert await claim_public_group(db) is None
                group_id, code, _, token = target
                assert not await finish_public_group(
                    db, group_id, code, uuid4(), error="source_unavailable"
                )
                assert await finish_public_group(
                    db, group_id, code, token, error="source_unavailable"
                )
                rows, covered = await verified_public_period(
                    db, group_id, week.week_start, week.week_end
                )
                assert len(rows) == 1 and len(covered) == 7
                assert await claim_public_group(db) is None
                # A source challenge pauses the whole public queue, not LK.
                now = datetime.now(UTC)
                source.last_error = "captcha_required"
                source.last_checked_at = now
                await db.flush()
                assert await claim_public_group(db, now=now + timedelta(minutes=30)) is None
                assert await claim_public_group(db, now=now + timedelta(hours=1, seconds=1))
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_one_verified_public_scan_publishes_to_all_active_same_code_aliases(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/aliases.db")
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine) as db:
                groups = [
                    Group(
                        id=UUID(int=100 + i),
                        telegram_chat_id=-97000 - i,
                        name=f"Group {i}",
                        academic_group_code=CODE if i != 2 else "OTHER-CODE",
                        timezone="Europe/Moscow",
                    )
                    for i in range(3)
                ]
                user = User(id=uuid4(), telegram_user_id=97001, display_name="Test")
                db.add_all([*groups, user])
                await db.flush()
                db.add_all(
                    [
                        Membership(
                            group_id=group.id,
                            user_id=user.id,
                            role="student",
                            status="active",
                        )
                        for group in groups
                    ]
                )
                await db.flush()
                first = await claim_public_group(db)
                assert first is not None
                group_id, code, _, token = first
                assert code == CODE
                week = make_week()
                next_week = WeekSnapshot(
                    CODE,
                    week.week_end + timedelta(days=1),
                    week.week_end + timedelta(days=7),
                    (),
                )
                assert await finish_public_group(
                    db, group_id, code, token, group_uuid=INTERNAL_ID, weeks=(week, next_week)
                )
                for alias in groups[:2]:
                    rows, covered = await verified_public_period(
                        db, alias.id, week.week_start, next_week.week_end
                    )
                    assert len(rows) == 1 and len(covered) == 14
                    source = await db.get(GroupScheduleSource, alias.id)
                    assert source.upstream_group_uuid == INTERNAL_ID
                assert await verified_public_period(
                    db, groups[2].id, week.week_start, next_week.week_end
                ) == ([], [])
                following = await claim_public_group(db)
                assert following is not None and following[0] == groups[2].id
        finally:
            await engine.dispose()

    asyncio.run(scenario())
