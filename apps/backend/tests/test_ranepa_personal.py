"""Personal snapshot is immediately readable only by its owner and survives failures."""

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from studgroup.models import (
    Base,
    Group,
    GroupOfficialSubject,
    Membership,
    MemberSubgroup,
    RanepaPersonalSnapshot,
    SchedulePattern,
    Subgroup,
    SubjectSplit,
    User,
)
from studgroup.ranepa_link_states import LINK_STATES
from studgroup.ranepa_personal import (
    _display_link_from_candidates,
    _reuse_verified_candidate,
    _sdo_cache_key,
    _split_for_ranepa_subject,
    enrich_personal_links,
    personal_with_group_fallback,
    remember_personal,
    schedule_projection,
    schedule_with_group_fallback,
)
from studgroup.ranepa_schedule import ExternalLesson, WeekSnapshot
from studgroup.subject_identity import subject_uuid

pytest_plugins = ["test_schedule_api"]
AUTH = {"Authorization": "Bearer valid"}
CODE = "Э-ОБ-385-04-26-02"


@pytest.mark.parametrize(
    ("configured", "ranepa"),
    [
        ("Английский язык", "Иностранный язык"),
        ("Информатика", "Основы информатики"),
    ],
)
def test_ranepa_official_subject_names_match_configured_splits(configured, ranepa):
    split = SimpleNamespace(subject_name=configured)
    assert _split_for_ranepa_subject([split], ranepa) is split


def week(subject="История России"):
    return WeekSnapshot(
        CODE,
        date(2026, 11, 2),
        date(2026, 11, 8),
        (
            ExternalLesson(
                date(2026, 11, 2),
                time(9),
                time(10, 20),
                subject,
                teacher="Иванов",
                room="СДО",
                subgroup_hint="Э-ОБ26-СГЯ-лек(43,44,45)",
            ),
        ),
    )


def test_personal_snapshot_is_immediately_scoped_and_idempotent(client):
    async def seed():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            own = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            own.academic_group_code = CODE
            member = await db.scalar(select(Membership).where(Membership.group_id == own.id))
            assert await remember_personal(db, own.id, member.user_id, week()) == "new"
            assert await remember_personal(db, own.id, member.user_id, week()) == "unchanged"
            assert (
                await remember_personal(db, own.id, member.user_id, week("Новая история"))
                == "changed"
            )
            key = ("2026-11-02", "09:00:00", "10:20:00", "Новая история", "Иванов", "СДО")
            with pytest.raises(ValueError, match="unsafe_lms_link"):
                await remember_personal(
                    db,
                    own.id,
                    member.user_id,
                    week("Новая история"),
                    links={key: "https://lms.ranepa.ru/mod/url/view.php?id=1&sesskey=private"},
                )
            with pytest.raises(ValueError, match="unsafe_lms_course"):
                await remember_personal(
                    db,
                    own.id,
                    member.user_id,
                    week("Новая история"),
                    courses={key: "https://lms.ranepa.ru/course/view.php?id=1&sesskey=private"},
                )
            with pytest.raises(ValueError, match="contradictory_lms_state"):
                await remember_personal(
                    db,
                    own.id,
                    member.user_id,
                    week("Новая история"),
                    link_states={key: "matched"},
                )
            assert (
                await remember_personal(
                    db,
                    own.id,
                    member.user_id,
                    week("Новая история"),
                    courses={key: "https://lms.ranepa.ru/course/view.php?id=89282"},
                    link_states={key: "no_course_links"},
                )
                == "changed"
            )
            outsider = User(id=uuid4(), telegram_user_id=9991, display_name="Other")
            db.add(outsider)
            await db.flush()
            with pytest.raises(ValueError, match="inactive_or_unconfigured_group_member"):
                await remember_personal(db, own.id, outsider.id, week())
            await db.commit()
            return own.id, member.user_id

    group_id, user_id = asyncio.run(seed())
    response = client.get("/v1/ranepa-schedule?start=2026-11-02&end=2026-11-08", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["complete"] is True and body["last_success_at"] is not None
    assert len(body["lessons"]) == 1
    assert body["lessons"][0]["subject"] == "Новая история"
    assert body["lessons"][0]["stream_label"] == "Э-ОБ26-СГЯ-лек(43,44,45)"
    assert body["lessons"][0]["link_state"] == "no_course_links"
    assert body["lessons"][0]["course_url"] == "https://lms.ranepa.ru/course/view.php?id=89282"
    projected = schedule_projection(
        {
            "start": date(2026, 11, 2),
            "end": date(2026, 11, 8),
            "complete": True,
            "lessons": body["lessons"],
        },
        type("GroupView", (), {"timezone": "Europe/Moscow", "first_week_anchor": None})(),
    )
    assert projected["week_state"] == "ready"
    assert projected["lessons"][0]["subject"] == "Новая история"
    assert projected["lessons"][0]["course_url"] == "https://lms.ranepa.ru/course/view.php?id=89282"
    assert projected["lessons"][0]["starts_at"] == "2026-11-02T09:00:00+03:00"
    client.app.state.settings.ranepa_schedule_view_enabled = True
    live = client.get("/v1/schedule?start=2026-11-02&end=2026-11-08", headers=AUTH)
    assert live.status_code == 200
    assert {row["subject"] for row in live.json()["lessons"]} == {
        "Математика",
        "Новая история",
    }
    missing = client.get("/v1/schedule?start=2026-11-16&end=2026-11-22", headers=AUTH)
    assert missing.status_code == 200
    assert missing.json()["week_state"] == "ready"
    assert [row["subject"] for row in missing.json()["lessons"]] == ["Математика"]
    lesson_id = next(
        row["id"] for row in live.json()["lessons"] if row["subject"] == "Новая история"
    )
    detail = client.get(f"/v1/lessons/{lesson_id}/subject", headers=AUTH)
    assert detail.status_code == 200
    assert detail.json()["lesson"]["subject"] == "Новая история"
    today = client.get("/v1/today", headers=AUTH)
    assert today.status_code == 200
    assert today.json()["group_timezone"] == "Europe/Moscow"
    client.app.state.settings.ranepa_schedule_view_enabled = False
    assert (
        client.get("/v1/ranepa-schedule?start=2026-11-02&end=2026-11-09", headers=AUTH).json()[
            "complete"
        ]
        is False
    )
    assert client.get("/v1/ranepa-schedule?start=2026-11-02&end=2026-11-08").status_code == 401

    async def stored():
        async with AsyncSession(client.app.state.engine) as db:
            return (await db.scalars(select(RanepaPersonalSnapshot))).all()

    rows = asyncio.run(stored())
    assert len(rows) == 1 and rows[0].group_id == group_id and rows[0].user_id == user_id

    async def clear_verified_week():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            empty = WeekSnapshot(CODE, date(2026, 11, 2), date(2026, 11, 8), ())
            assert (
                await remember_personal(db, group_id, user_id, empty, group_identity_verified=True)
                == "changed"
            )
            await db.commit()

    asyncio.run(clear_verified_week())
    cleared = client.get("/v1/ranepa-schedule?start=2026-11-02&end=2026-11-08", headers=AUTH)
    assert cleared.json()["complete"] is True and cleared.json()["lessons"] == []


def test_every_group_retains_editor_published_schedule_without_personal_data(client):
    async def configure():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            await db.commit()

    asyncio.run(configure())
    client.app.state.settings.ranepa_schedule_view_enabled = True
    response = client.get("/v1/schedule?start=2026-11-02&end=2026-11-08", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["week_state"] == "ready"
    assert [row["subject"] for row in response.json()["lessons"]] == ["Математика"]


def test_peer_schedule_fills_group_calendar_without_sharing_private_sdo_url(client):
    async def configure():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            peer = User(id=uuid4(), telegram_user_id=887711, display_name="Peer")
            db.add(peer)
            await db.flush()
            db.add(
                Membership(
                    id=uuid4(),
                    group_id=group.id,
                    user_id=peer.id,
                    status="active",
                    role="student",
                )
            )
            await db.flush()
            snapshot = WeekSnapshot(
                CODE,
                date(2026, 11, 2),
                date(2026, 11, 8),
                (
                    ExternalLesson(
                        date(2026, 11, 2),
                        time(11),
                        time(12),
                        "Физика",
                        teacher="Тест",
                        room="СДО",
                    ),
                ),
            )
            key = ("2026-11-02", "11:00:00", "12:00:00", "Физика", "Тест", "СДО")
            await remember_personal(
                db,
                group.id,
                peer.id,
                snapshot,
                group_identity_verified=True,
                links={key: "https://lms.ranepa.ru/mod/url/view.php?id=9911"},
            )
            await db.commit()

    asyncio.run(configure())
    client.app.state.settings.ranepa_schedule_view_enabled = True
    response = client.get("/v1/schedule?start=2026-11-02&end=2026-11-08", headers=AUTH)
    assert response.status_code == 200
    lessons = response.json()["lessons"]
    assert {row["subject"] for row in lessons} == {"Математика", "Физика"}
    physics = next(row for row in lessons if row["subject"] == "Физика")
    assert physics["online_url"] is None
    assert physics["course_url"] is None


def test_today_retains_group_timetable_when_sdo_is_enabled_without_any_own_scan(client):
    async def configure():
        today = datetime.now(ZoneInfo("Europe/Moscow")).date()
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            row = await db.scalar(
                select(SchedulePattern).where(
                    SchedulePattern.group_id == group.id,
                    SchedulePattern.subject == "Математика",
                )
            )
            row.valid_from = today - timedelta(days=7)
            row.valid_until = today + timedelta(days=70)
            row.weekday = (today + timedelta(days=1)).weekday()
            await db.commit()

    asyncio.run(configure())
    client.app.state.settings.ranepa_schedule_view_enabled = True
    result = client.get("/v1/today", headers=AUTH)
    assert result.status_code == 200
    body = result.json()
    assert body["next_lesson"]["lesson"]["subject"] == "Математика"
    assert body["freshness"]["stale"] is False
    assert body["freshness"]["last_successful_sync_at"] == body["generated_at"]
    assert body["day_lessons_state"] == "empty"


def test_group_fallback_never_gives_another_subgroups_lesson(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/subgroups.db")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine, expire_on_commit=False) as db:
                group = Group(
                    id=uuid4(),
                    telegram_chat_id=-99010,
                    name="Group",
                    academic_group_code=CODE,
                    timezone="Europe/Moscow",
                )
                users = [
                    User(id=uuid4(), telegram_user_id=700 + i, display_name=f"U{i}")
                    for i in range(3)
                ]
                db.add_all([group, *users])
                await db.flush()
                members = [
                    Membership(
                        id=uuid4(),
                        group_id=group.id,
                        user_id=user.id,
                        role="student",
                        status="active",
                    )
                    for user in users
                ]
                split = SubjectSplit(
                    id=uuid4(),
                    group_id=group.id,
                    subject_id=subject_uuid(group.id, "Английский язык"),
                    subject_name="Английский язык",
                    created_at=datetime.now(UTC),
                )
                db.add_all([*members, split])
                await db.flush()
                a = Subgroup(id=uuid4(), split_id=split.id, position=1, name="A", signals="[]")
                b = Subgroup(id=uuid4(), split_id=split.id, position=2, name="B", signals="[]")
                db.add_all([a, b])
                await db.flush()
                for member, subgroup in zip(members, (a, a, b), strict=True):
                    db.add(
                        MemberSubgroup(
                            membership_id=member.id,
                            split_id=split.id,
                            subgroup_id=subgroup.id,
                            updated_at=datetime.now(UTC),
                        )
                    )
                await db.flush()
                for user, teacher, stream in (
                    (users[1], "Teacher A", "Поток A"),
                    (users[2], "Teacher B", "Поток B"),
                ):
                    snapshot = WeekSnapshot(
                        CODE,
                        date(2026, 11, 2),
                        date(2026, 11, 8),
                        (
                            ExternalLesson(
                                date(2026, 11, 2),
                                time(9),
                                time(10, 20),
                                "Иностранный язык",
                                teacher=teacher,
                                subgroup_hint=stream,
                            ),
                            ExternalLesson(
                                date(2026, 11, 2),
                                time(10, 40),
                                time(12),
                                "История России",
                                teacher="Common",
                                subgroup_hint="Общий поток",
                            ),
                        ),
                    )
                    await remember_personal(
                        db, group.id, user.id, snapshot, group_identity_verified=True
                    )
                await db.commit()
                result = await personal_with_group_fallback(
                    db, group.id, users[0].id, date(2026, 11, 2), date(2026, 11, 8)
                )
                assert result["fallback_used"] is True and result["complete"] is False
                assert {(row["subject"], row["teacher"]) for row in result["lessons"]} == {
                    ("Иностранный язык", None),
                    ("История России", "Common"),
                }
                assert all(row["online_url"] is None for row in result["lessons"])
                names = (
                    await db.scalars(
                        select(GroupOfficialSubject.name).where(
                            GroupOfficialSubject.group_id == group.id
                        )
                    )
                ).all()
                assert sorted(names) == ["Иностранный язык", "История России"]
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_one_verified_peer_shares_common_lessons_but_respects_dynamic_subject_subgroups(tmp_path):
    """A single representative is enough for common classes, never another split."""

    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/one-peer.db")
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with AsyncSession(engine, expire_on_commit=False) as db:
                group = Group(
                    id=uuid4(),
                    telegram_chat_id=-99011,
                    name="Group",
                    academic_group_code=CODE,
                    timezone="Europe/Moscow",
                )
                users = [
                    User(id=uuid4(), telegram_user_id=800 + i, display_name=f"U{i}")
                    for i in range(4)
                ]
                db.add_all([group, *users])
                await db.flush()
                members = [
                    Membership(
                        id=uuid4(),
                        group_id=group.id,
                        user_id=user.id,
                        role="student",
                        status="active",
                    )
                    for user in users
                ]
                split_name = "Лабораторный практикум"
                split = SubjectSplit(
                    id=uuid4(),
                    group_id=group.id,
                    subject_id=subject_uuid(group.id, split_name),
                    subject_name=split_name,
                    created_at=datetime.now(UTC),
                )
                db.add_all([*members, split])
                await db.flush()
                options = [
                    Subgroup(
                        id=uuid4(),
                        split_id=split.id,
                        position=i + 1,
                        name=f"Поток {i + 1}",
                        signals="[]",
                    )
                    for i in range(3)
                ]
                db.add_all(options)
                await db.flush()
                for member, subgroup in zip(
                    members, [options[0], options[0], options[1], options[2]], strict=True
                ):
                    db.add(
                        MemberSubgroup(
                            membership_id=member.id,
                            split_id=split.id,
                            subgroup_id=subgroup.id,
                            updated_at=datetime.now(UTC),
                        )
                    )
                snapshot = WeekSnapshot(
                    CODE,
                    date(2026, 11, 2),
                    date(2026, 11, 8),
                    (
                        ExternalLesson(
                            date(2026, 11, 2),
                            time(9),
                            time(10, 20),
                            split_name,
                            teacher="Преподаватель первого потока",
                            subgroup_hint="Поток 1",
                        ),
                        ExternalLesson(
                            date(2026, 11, 2),
                            time(10, 40),
                            time(12),
                            "Общий предмет",
                            teacher="Преподаватель",
                            room="СДО",
                        ),
                    ),
                )
                await remember_personal(
                    db, group.id, users[0].id, snapshot, group_identity_verified=True
                )
                await db.commit()
                expectations = (
                    (users[1], {"Лабораторный практикум", "Общий предмет"}),
                    (users[2], {"Лабораторный практикум", "Общий предмет"}),
                    (users[3], {"Лабораторный практикум", "Общий предмет"}),
                )
                for target, subjects in expectations:
                    result = await personal_with_group_fallback(
                        db, group.id, target.id, date(2026, 11, 2), date(2026, 11, 8)
                    )
                    assert result["fallback_used"] is True
                    assert {item["subject"] for item in result["lessons"]} == subjects
                    assert all(item["online_url"] is None for item in result["lessons"])
                    assert all(item["course_url"] is None for item in result["lessons"])
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_occurrence_merge_keeps_partial_day_and_only_cancels_explicit_match():
    group = SimpleNamespace(timezone="Europe/Moscow", first_week_anchor=None)
    base = "2026-11-02T"
    published = {
        "week_state": "ready",
        "selected_week": None,
        "lessons": [
            {
                "id": f"editor:{name}",
                "subject": name,
                "teacher": "Иванов",
                "starts_at": base + start + "+03:00",
                "ends_at": base + end + "+03:00",
                "location": "Аудитория",
                "online_url": None,
                "status": "scheduled",
            }
            for name, start, end in [
                ("Математика", "09:00:00", "10:20:00"),
                ("Физика", "10:40:00", "12:00:00"),
            ]
        ],
    }
    personal = {
        "start": date(2026, 11, 2),
        "end": date(2026, 11, 8),
        "complete": True,
        "covered_dates": ["2026-11-02"],
        "lessons": [
            {
                "day": "2026-11-02",
                "starts": "09:00:00",
                "ends": "10:20:00",
                "subject": "Математика",
                "teacher": "Иванов",
                "room": "СДО",
                "online_url": None,
                "course_url": None,
                "cancelled": False,
            }
        ],
    }
    first = schedule_with_group_fallback(personal, published, group)
    assert {row["id"] for row in first["lessons"]} == {
        "editor:Математика",
        "editor:Физика",
    }
    assert all(row["status"] == "scheduled" for row in first["lessons"])
    personal["lessons"][0]["cancelled"] = True
    second = schedule_with_group_fallback(personal, published, group)
    assert {row["id"] for row in second["lessons"]} == {
        "editor:Математика",
        "editor:Физика",
    }
    assert {row["subject"] for row in second["lessons"] if row["status"] == "cancelled"} == {
        "Математика"
    }
    assert published["lessons"][0]["status"] == "scheduled"


def test_every_matcher_state_persists_with_real_snapshot_writer(client):
    async def scenario():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            member = await db.scalar(select(Membership).where(Membership.group_id == group.id))
            key = ("2026-11-02", "09:00:00", "10:20:00", "История России", "Иванов", "СДО")
            for state in sorted(LINK_STATES):
                url = (
                    {key: "https://lms.ranepa.ru/mod/url/view.php?id=9911"}
                    if state == "matched"
                    else {}
                )
                await remember_personal(
                    db,
                    group.id,
                    member.user_id,
                    week(),
                    links=url,
                    link_states={key: state},
                    group_identity_verified=True,
                )
                await db.commit()
                rows = await db.get(
                    RanepaPersonalSnapshot,
                    (group.id, member.user_id, date(2026, 11, 2)),
                )
                assert rows.identity_verified is True
                assert __import__("json").loads(rows.rows_json)[0]["link_state"] == state

    asyncio.run(scenario())


def test_link_enrichment_rollback_does_not_erase_committed_week(client):
    async def scenario():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            member = await db.scalar(select(Membership).where(Membership.group_id == group.id))
            await remember_personal(
                db, group.id, member.user_id, week(), group_identity_verified=True
            )
            await db.commit()
            group_id, user_id = group.id, member.user_id
            key = ("2026-11-02", "09:00:00", "10:20:00", "История России", "Иванов", "СДО")
            before = await db.get(
                RanepaPersonalSnapshot,
                (group_id, user_id, date(2026, 11, 2)),
            )
            baseline_checked_at = before.checked_at
            with pytest.raises(ValueError, match="unsafe_lms_link"):
                await enrich_personal_links(
                    db,
                    group_id,
                    user_id,
                    date(2026, 11, 2),
                    links={key: "https://invalid.example/join"},
                    link_states={key: "matched"},
                )
            await db.rollback()
            stored = await db.get(
                RanepaPersonalSnapshot,
                (group_id, user_id, date(2026, 11, 2)),
            )
            assert __import__("json").loads(stored.rows_json)[0]["subject"] == "История России"
            assert stored.checked_at == baseline_checked_at
            await enrich_personal_links(
                db,
                group_id,
                user_id,
                date(2026, 11, 2),
                link_states={key: "identity_missing"},
            )
            await db.commit()
            stored = await db.get(
                RanepaPersonalSnapshot,
                (group_id, user_id, date(2026, 11, 2)),
            )
            assert stored.checked_at == baseline_checked_at
            assert __import__("json").loads(stored.rows_json)[0]["link_state"] == "identity_missing"

    asyncio.run(scenario())


def test_verified_sdo_link_is_reused_for_the_same_account_in_a_later_week(client):
    async def scenario():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            member = await db.scalar(select(Membership).where(Membership.group_id == group.id))
            first = week()
            first_key = (
                "2026-11-02",
                "09:00:00",
                "10:20:00",
                "История России",
                "Иванов",
                "СДО",
            )
            url = "https://lms.ranepa.ru/mod/url/view.php?id=9911"
            course = "https://lms.ranepa.ru/course/view.php?id=8822"
            await remember_personal(
                db,
                group.id,
                member.user_id,
                first,
                links={first_key: url},
                courses={first_key: course},
                group_identity_verified=True,
                source_complete=True,
            )
            later = WeekSnapshot(
                CODE,
                date(2026, 11, 9),
                date(2026, 11, 15),
                (
                    ExternalLesson(
                        date(2026, 11, 9),
                        time(9),
                        time(10, 20),
                        "История России",
                        teacher="Иванов",
                        room="СДО",
                        subgroup_hint="Э-ОБ26-СГЯ-лек(43,44,45)",
                    ),
                ),
            )
            await remember_personal(
                db,
                group.id,
                member.user_id,
                later,
                group_identity_verified=True,
                source_complete=True,
            )
            later_key = (
                "2026-11-09",
                "09:00:00",
                "10:20:00",
                "История России",
                "Иванов",
                "СДО",
            )
            await enrich_personal_links(
                db,
                group.id,
                member.user_id,
                later.week_start,
                link_states={later_key: "not_found"},
            )
            await db.commit()
            stored = await db.get(
                RanepaPersonalSnapshot,
                (group.id, member.user_id, later.week_start),
            )
            return __import__("json").loads(stored.rows_json)[0]

    row = asyncio.run(scenario())
    assert row["online_url"] == "https://lms.ranepa.ru/mod/url/view.php?id=9911"
    assert row["course_url"] == "https://lms.ranepa.ru/course/view.php?id=8822"
    assert row["link_state"] == "matched"
    assert row["link_source"] == "cached"
    assert row["link_cached_at"]


def test_course_candidate_memory_selects_correct_teacher_and_survives_failed_rescan(client):
    """One Moodle course can contain several professors' permanent meetings."""

    async def scenario():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            member = await db.scalar(select(Membership).where(Membership.group_id == group.id))
            first = week()
            course = "https://lms.ranepa.ru/course/view.php?id=85813"
            key = (
                "2026-11-02",
                "09:00:00",
                "10:20:00",
                "История России",
                "Иванов",
                "СДО",
            )
            await remember_personal(
                db,
                group.id,
                member.user_id,
                first,
                group_identity_verified=True,
                source_complete=True,
            )
            from studgroup.ranepa_lms import LinkCandidate

            candidates = (
                LinkCandidate(
                    "https://lms.ranepa.ru/mod/url/view.php?id=101",
                    "Иванов И. И. Э-ОБ26-СГЯ-лек(43,44,45) постоянная ссылка",
                ),
                LinkCandidate(
                    "https://lms.ranepa.ru/mod/url/view.php?id=102",
                    "Петров П. П. Э-ОБ26-СГЯ-лек(43,44,45) постоянная ссылка",
                ),
            )
            await enrich_personal_links(
                db,
                group.id,
                member.user_id,
                first.week_start,
                courses={key: course},
                link_states={key: "not_found"},
                candidates={key: candidates},
            )
            await db.commit()
            old = await db.get(RanepaPersonalSnapshot, (group.id, member.user_id, first.week_start))
            stored = __import__("json").loads(old.rows_json)[0]
            assert len(stored["link_candidates"]) == 2
            assert stored["online_url"].endswith("id=101")

            second = WeekSnapshot(
                CODE,
                date(2026, 11, 9),
                date(2026, 11, 15),
                (
                    ExternalLesson(
                        date(2026, 11, 9),
                        time(9),
                        time(10, 20),
                        "История России",
                        teacher="Петров",
                        room="СДО",
                        subgroup_hint="Э-ОБ26-СГЯ-лек(43,44,45)",
                    ),
                ),
            )
            await remember_personal(
                db,
                group.id,
                member.user_id,
                second,
                group_identity_verified=True,
                source_complete=True,
            )
            await db.commit()
            second_key = (
                "2026-11-09",
                "09:00:00",
                "10:20:00",
                "История России",
                "Петров",
                "СДО",
            )
            await enrich_personal_links(
                db,
                group.id,
                member.user_id,
                second.week_start,
                link_states={second_key: "navigation_error"},
            )
            await db.commit()
            later = await db.get(
                RanepaPersonalSnapshot, (group.id, member.user_id, second.week_start)
            )
            return __import__("json").loads(later.rows_json)[0]

    row = asyncio.run(scenario())
    assert row["course_url"] == "https://lms.ranepa.ru/course/view.php?id=85813"
    assert row["online_url"] == "https://lms.ranepa.ru/mod/url/view.php?id=102"
    assert row["link_state"] == "matched"
    assert row["link_source"] == "cached"
    assert len(row["link_candidates"]) == 2


def test_ambiguous_teacher_meetings_are_stored_but_not_guessed(client):
    async def scenario():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            member = await db.scalar(select(Membership).where(Membership.group_id == group.id))
            snapshot = week()
            key = (
                "2026-11-02",
                "09:00:00",
                "10:20:00",
                "История России",
                "Иванов",
                "СДО",
            )
            from studgroup.ranepa_lms import LinkCandidate

            await remember_personal(
                db, group.id, member.user_id, snapshot, group_identity_verified=True
            )
            await enrich_personal_links(
                db,
                group.id,
                member.user_id,
                snapshot.week_start,
                courses={key: "https://lms.ranepa.ru/course/view.php?id=1011"},
                link_states={key: "ambiguous"},
                candidates={
                    key: (
                        LinkCandidate(
                            "https://lms.ranepa.ru/mod/url/view.php?id=201",
                            "Иванов И.И. Э-ОБ26-СГЯ-лек(43,44,45) постоянная ссылка",
                        ),
                        LinkCandidate(
                            "https://lms.ranepa.ru/mod/url/view.php?id=202",
                            "Иванов И.И. Э-ОБ26-СГЯ-лек(43,44,45) постоянная ссылка 2",
                        ),
                    )
                },
            )
            await db.commit()
            row = await db.get(
                RanepaPersonalSnapshot, (group.id, member.user_id, snapshot.week_start)
            )
            return __import__("json").loads(row.rows_json)[0]

    row = asyncio.run(scenario())
    assert row["online_url"] is None
    assert row["link_state"] == "ambiguous"
    assert len(row["link_candidates"]) == 2


def test_materialization_does_not_expose_private_course_candidate_inventory():
    from studgroup.ranepa_materialization import _shared_row

    original = {
        "day": "2026-11-02",
        "starts": "09:00:00",
        "ends": "10:20:00",
        "subject": "История России",
        "teacher": "Иванов",
        "room": "СДО",
        "online_url": "https://lms.ranepa.ru/mod/url/view.php?id=101",
        "link_state": "matched",
        "course_url": "https://lms.ranepa.ru/course/view.php?id=85813",
        "link_candidates": [
            {
                "url": "https://lms.ranepa.ru/mod/url/view.php?id=102",
                "label": "Петров постоянная",
                "course_url": "https://lms.ranepa.ru/course/view.php?id=85813",
            }
        ],
    }
    shared = _shared_row(
        original,
        scope="common",
        source_user_id="source",
        week_start=date(2026, 11, 2),
        source_snapshot_id="digest",
        source_checked_at="2026-11-19T00:00:00Z",
        materialized_at="2026-11-19T00:00:00Z",
    )
    assert "link_candidates" not in shared
    assert "link_candidates" in original
    assert shared["online_url"].endswith("id=101")


def test_saved_lms_inventory_can_fill_link_on_read_only_for_own_verified_lesson():
    course = "https://lms.ranepa.ru/course/view.php?id=88849"
    candidate = {
        "url": "https://lms.ranepa.ru/mod/url/view.php?id=100",
        "label": ("Алпеев О.Е. занятия (9, 16, 23.11) Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ"),
        "course_url": course,
    }
    row = {
        "room": "СДО",
        "subject": "История России",
        "teacher": "Алпеев Олег Евгеньевич",
        "subgroup_hint": "Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ",
        "day": "2026-11-16",
        "starts": "09:00:00",
        "course_url": course,
        "online_url": None,
        "link_candidates": [candidate],
    }
    assert _display_link_from_candidates(row) == candidate["url"]
    # Never use other students' inventories or a different course.
    assert _display_link_from_candidates({**row, "source_scope": "common"}) is None
    assert (
        _display_link_from_candidates({**row, "course_url": course.replace("88849", "123")}) is None
    )
    extra = {**candidate, "url": "https://lms.ranepa.ru/mod/url/view.php?id=101"}
    assert _display_link_from_candidates({**row, "link_candidates": [candidate, extra]}) is None
    cached = {course: {candidate["url"]: candidate}}
    assert _display_link_from_candidates({**row, "link_candidates": []}, cached) == candidate["url"]
    cached[course][extra["url"]] = extra
    assert _display_link_from_candidates({**row, "link_candidates": []}, cached) is None


def test_confirmed_moodle_meeting_is_reused_when_new_scan_has_multiple_stable_links():
    course = "https://lms.ranepa.ru/course/view.php?id=85813"
    old = "https://lms.ranepa.ru/mod/url/view.php?id=101"
    alternate = "https://lms.ranepa.ru/mod/url/view.php?id=102"
    row = {
        "room": "СДО",
        "subject": "История России",
        "teacher": "Иванов Иван Иванович",
        "subgroup_hint": "Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ",
        "day": "2026-11-23",
        "starts": "09:00:00",
        "course_url": course,
        "online_url": None,
        "link_state": "ambiguous",
    }

    def record(url, label):
        return {"url": url, "label": label, "course_url": course}

    a = record(old, "Иванов И.И. Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ Гиперссылка")
    b = record(alternate, "Иванов И.И. Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ Гиперссылка")
    inventory = {course: {old: a, alternate: b}}
    confirmed = {_sdo_cache_key(row): {"online_url": old, "link_course_url": course}}
    # Neither candidate can be chosen by label alone, but the exact account's
    # previously confirmed meeting can be reused without another browser login.
    assert _reuse_verified_candidate(row, course, inventory, confirmed) == old
    assert _display_link_from_candidates(row, inventory, confirmed) == old
    assert _reuse_verified_candidate(row, course, inventory, {}) is None
    assert (
        _display_link_from_candidates({**row, "source_scope": "common"}, inventory, confirmed)
        is None
    )
    wrong_course = course.replace("85813", "99999")
    assert _reuse_verified_candidate(row, wrong_course, inventory, confirmed) is None
    assert (
        _reuse_verified_candidate(
            {**row, "teacher": "Петров Пётр Петрович"}, course, inventory, confirmed
        )
        is None
    )


def test_explicit_one_off_or_dated_lms_meetings_are_not_reused_other_days():
    course = "https://lms.ranepa.ru/course/view.php?id=85813"
    old = "https://lms.ranepa.ru/mod/url/view.php?id=101"
    row = {
        "room": "СДО",
        "subject": "История России",
        "teacher": "Иванов Иван Иванович",
        "subgroup_hint": "Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ",
        "day": "2026-11-23",
        "starts": "09:00:00",
        "course_url": course,
        "online_url": None,
    }
    confirmed = {_sdo_cache_key(row): {"online_url": old, "link_course_url": course}}
    for label in (
        "Иванов Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ разовая конференция",
        "Иванов Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ занятие 16.11.2026",
        "Иванов Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ занятия 9, 16.11",
        "Иванов Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ 10:30-12:00",
    ):
        inventory = {course: {old: {"url": old, "label": label, "course_url": course}}}
        assert _reuse_verified_candidate(row, course, inventory, confirmed) is None


def test_last_confirmed_moodle_meeting_survives_missing_course_link_listing():
    course = "https://lms.ranepa.ru/course/view.php?id=85813"
    url = "https://lms.ranepa.ru/mod/url/view.php?id=101"
    row = {
        "room": "СДО",
        "subject": "История России",
        "teacher": "Иванов Иван Иванович",
        "subgroup_hint": "Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ",
        "day": "2026-11-23",
        "starts": "09:00:00",
        "course_url": course,
        "online_url": None,
    }
    confirmed = {_sdo_cache_key(row): {"online_url": url, "link_course_url": course}}
    assert _display_link_from_candidates(row, {}, confirmed) == url


@pytest.mark.parametrize(
    "subject, configured",
    [
        ("Элективные дисциплины по физической культуре и спорту", []),
        ("Лабораторный практикум", ["Лабораторный практикум"]),
        ("Дисциплина по выбору", []),
    ],
)
@pytest.mark.parametrize("connected", [True, False])
def test_choice_schedule_one_card_only_from_own_verified_lk(subject, configured, connected):
    group = SimpleNamespace(timezone="Europe/Moscow", first_week_anchor=None)

    def row(teacher, room, verified=False):
        return {
            "day": "2026-12-01",
            "starts": "10:40:00",
            "ends": "12:00:00",
            "subject": subject,
            "teacher": teacher,
            "room": room,
            "stream_label": teacher,
            "online_url": None,
            "course_url": None,
            "personal_verified": verified,
            "source_scope": None if verified else "common",
        }

    personal = {
        "start": date(2026, 11, 30),
        "end": date(2026, 12, 6),
        "complete": True,
        "choice_subjects": configured,
        "lessons": [
            row("Футбол", "Стадион", connected),
            row("Плавание", "Бассейн"),
            row("Волейбол", "Зал"),
        ],
    }
    published = {
        "week_state": "ready",
        "selected_week": None,
        "lessons": [
            {
                "id": "editor:choice",
                "subject": subject,
                "teacher": "Чужой преподаватель",
                "location": "Чужая аудитория",
                "starts_at": "2026-12-01T10:40:00+03:00",
                "ends_at": "2026-12-01T12:00:00+03:00",
                "status": "scheduled",
                "online_url": None,
            }
        ],
    }
    for result in (
        schedule_projection(personal, group),
        schedule_with_group_fallback(personal, published, group),
    ):
        assert len(result["lessons"]) == 1
        lesson = result["lessons"][0]
        assert lesson["teacher"] == ("Футбол" if connected else None)
        assert lesson["location"] == ("Стадион" if connected else None)
        assert lesson["online_url"] is None
        assert lesson["starts_at"].endswith("10:40:00+03:00")


def test_physical_room_does_not_inherit_old_online_link():
    group = SimpleNamespace(timezone="Europe/Moscow", first_week_anchor=None)
    personal = {
        "start": date(2026, 11, 30),
        "end": date(2026, 12, 6),
        "complete": True,
        "lessons": [
            {
                "day": "2026-11-30",
                "starts": "09:00:00",
                "ends": "10:20:00",
                "subject": "Культура личности и общества",
                "teacher": "Иванов",
                "room": "Зеленый зал",
                "online_url": None,
            }
        ],
    }
    published = {
        "week_state": "ready",
        "selected_week": None,
        "lessons": [
            {
                "id": "editor:1",
                "subject": "Культура личности и общества",
                "teacher": "Иванов",
                "location": "Зеленый зал",
                "starts_at": "2026-11-30T09:00:00+03:00",
                "ends_at": "2026-11-30T10:20:00+03:00",
                "status": "scheduled",
                "online_url": "https://example.org/meeting",
            }
        ],
    }
    lesson = schedule_with_group_fallback(personal, published, group)["lessons"][0]
    assert lesson["location"] == "Зеленый зал"
    assert lesson["online_url"] is None


def test_public_coverage_replaces_provisional_but_preserves_far_horizon():
    from studgroup.ranepa_personal import overlay_verified_public

    def row(day, starts, subject, **fields):
        return {
            "day": day,
            "starts": starts,
            "ends": "12:00:00",
            "subject": subject,
            "teacher": "Иванов",
            "room": "305",
            "online_url": None,
            **fields,
        }

    personal = {
        "start": date(2026, 12, 1),
        "end": date(2026, 12, 31),
        "lessons": [
            row("2026-12-01", "09:00:00", "История"),
            row("2026-12-01", "09:00:00", "Старая пара"),
            row(
                "2026-12-01",
                "09:00:00",
                "Личный предмет",
                personal_verified=True,
                personal_only=True,
            ),
            row("2026-12-21", "09:00:00", "История"),
        ],
    }
    public = [row("2026-12-01", "10:40:00", "История", room="407")]
    result = overlay_verified_public(personal, public, ["2026-12-01"])
    assert {(r["day"], r["subject"], r["starts"]) for r in result["lessons"]} == {
        ("2026-12-01", "История", "10:40:00"),
        ("2026-12-01", "Личный предмет", "09:00:00"),
        ("2026-12-21", "История", "09:00:00"),
    }
    assert not result["complete"]
    fallback = overlay_verified_public(personal, [], [])
    assert len(fallback["lessons"]) == len(personal["lessons"])
    assert all(row["schedule_source"] == "lk_preliminary" for row in fallback["lessons"])


def test_public_choice_uses_only_exact_verified_own_variant():
    from studgroup.ranepa_personal import overlay_verified_public

    common = {
        "day": "2026-12-01",
        "starts": "10:40:00",
        "ends": "12:00:00",
        "subject": "Элективные дисциплины",
        "teacher": "Чужой",
        "room": "Бассейн",
    }
    personal = {
        "start": date(2026, 12, 1),
        "end": date(2026, 12, 1),
        "lessons": [
            {**common, "personal_verified": False},
            {**common, "teacher": "Свой", "room": "Зал", "personal_verified": True},
        ],
    }
    result = overlay_verified_public(personal, [common], [common["day"]])
    assert len(result["lessons"]) == 1
    assert result["lessons"][0]["teacher"] == "Свой"
    assert result["lessons"][0]["room"] == "Зал"
    personal["lessons"].pop()
    result = overlay_verified_public(personal, [common], [common["day"]])
    assert result["lessons"][0]["teacher"] is None
    assert result["lessons"][0]["room"] is None


def test_choice_memory_keeps_verified_stream_until_new_confirmed_choice():
    from studgroup.ranepa_personal import update_choice_memory

    def snapshot(stream):
        return WeekSnapshot(
            CODE,
            date(2026, 11, 30),
            date(2026, 12, 6),
            (
                ExternalLesson(
                    date(2026, 12, 1),
                    time(10, 40),
                    time(12),
                    "Элективные дисциплины",
                    teacher="Иванов",
                    room="305",
                    subgroup_hint=stream,
                ),
            ),
        )

    checked = datetime(2026, 11, 30, tzinfo=UTC)
    memory = update_choice_memory({}, snapshot("Футбол"), [], checked)
    assert next(iter(memory.values()))["stream_label"] == "Футбол"
    unchanged = update_choice_memory(memory, snapshot(None), [], checked + timedelta(hours=12))
    assert unchanged == memory
    changed = update_choice_memory(memory, snapshot("Волейбол"), [], checked + timedelta(hours=12))
    assert next(iter(changed.values()))["stream_label"] == "Волейбол"
    assert update_choice_memory(changed, snapshot("Футбол"), [], checked) == changed


def test_public_alternative_slot_never_substitutes_another_subject_on_time_alone():
    from studgroup.ranepa_personal import overlay_verified_public

    base = {
        "day": "2026-12-01",
        "starts": "09:00:00",
        "ends": "10:20:00",
        "subject": "История России",
        "teacher": "Иванов",
        "room": "305",
        "has_alternatives": True,
    }
    own = {
        **base,
        "subject": "Культура личности и общества",
        "teacher": "Дёмина",
        "room": "306",
        "personal_verified": True,
    }
    personal = {
        "start": date(2026, 12, 1),
        "end": date(2026, 12, 1),
        "lessons": [own],
    }
    result = overlay_verified_public(personal, [base], [base["day"]])
    assert len(result["lessons"]) == 1
    assert result["lessons"][0]["subject"] == base["subject"]
    assert result["lessons"][0]["room"] is None
    personal["lessons"] = [{**own, "subject": base["subject"]}]
    result = overlay_verified_public(personal, [base], [base["day"]])
    assert result["lessons"][0]["subject"] == base["subject"]
    assert result["lessons"][0]["room"] == "306"
    personal["lessons"] = [{**own, "personal_verified": False}]
    result = overlay_verified_public(personal, [base], [base["day"]])
    assert result["lessons"][0]["room"] is None


def test_cancelled_public_generic_slot_remains_visible_without_personal_details():
    from studgroup.ranepa_personal import overlay_verified_public, personal_student_rows

    row = {
        "day": "2026-12-01",
        "starts": "10:40:00",
        "ends": "12:00:00",
        "subject": "Элективные дисциплины",
        "teacher": "Чужой",
        "room": "Зал",
        "cancelled": True,
    }
    personal = {"start": date(2026, 12, 1), "end": date(2026, 12, 1), "lessons": []}
    result = personal_student_rows(overlay_verified_public(personal, [row], [row["day"]]))
    assert len(result) == 1
    assert result[0]["cancelled"]
    assert result[0]["teacher"] is None and result[0]["room"] is None


def test_public_only_calendar_updates_freshness_without_lk(client):
    from studgroup.ranepa_storage import configure_source, remember_snapshot

    checked = datetime(2026, 12, 1, 10, tzinfo=UTC)
    monday = date(2026, 11, 30)
    snapshot = WeekSnapshot(
        CODE,
        monday,
        monday + timedelta(days=6),
        (ExternalLesson(monday, time(9), time(10), "Публичная дисциплина"),),
    )

    async def seed():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            upstream_uuid = uuid4()
            source = await configure_source(db, group.id, CODE, upstream_uuid)
            await remember_snapshot(
                db,
                group.id,
                snapshot,
                checked_at=checked,
                source_complete=True,
                expected_uuid=upstream_uuid,
            )
            source.sync_enabled = True
            await db.commit()

    asyncio.run(seed())
    response = client.get("/v1/ranepa-schedule?start=2026-11-30&end=2026-12-06", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["complete"] is True and body["schedule_complete"] is True
    assert datetime.fromisoformat(body["last_success_at"]) == checked
    assert body["account_connected"] is False
    assert len(body["lessons"]) == 1
    assert body["lessons"][0]["schedule_source"] == "public"


def test_owner_public_mode_enables_calendar_and_rolls_back_without_deleting_snapshots(client):
    from studgroup.ranepa_storage import configure_source, remember_snapshot, verified_public_period

    settings = client.app.state.settings
    settings.bot_admin_user_id = 1
    settings.ranepa_schedule_view_enabled = False
    monday = date(2026, 11, 30)
    snapshot = WeekSnapshot(
        CODE,
        monday,
        monday + timedelta(days=6),
        (ExternalLesson(monday, time(9), time(10), "Публичная дисциплина"),),
    )

    async def seed():
        async with AsyncSession(client.app.state.engine, expire_on_commit=False) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.academic_group_code = CODE
            upstream_uuid = uuid4()
            source = await configure_source(db, group.id, CODE, upstream_uuid)
            await remember_snapshot(
                db, group.id, snapshot, source_complete=True, expected_uuid=upstream_uuid
            )
            source.sync_enabled = True
            await db.commit()
            return group.id

    group_id = asyncio.run(seed())
    url = "/v1/schedule?start=2026-11-30&end=2026-12-06"
    assert client.post("/v1/admin/processes/ranepa_public/enable", headers=AUTH).status_code == 202
    response = client.get(url, headers=AUTH)
    assert response.status_code == 200
    lesson = next(
        row for row in response.json()["lessons"] if row["subject"] == "Публичная дисциплина"
    )
    assert client.get(f"/v1/lessons/{lesson['id']}/subject", headers=AUTH).status_code == 200
    assert client.post("/v1/admin/processes/ranepa_public/disable", headers=AUTH).status_code == 202
    assert all(
        row["subject"] != "Публичная дисциплина"
        for row in client.get(url, headers=AUTH).json()["lessons"]
    )
    assert settings.ranepa_schedule_view_enabled is False
    assert client.post("/v1/admin/processes/ranepa_public/enable", headers=AUTH).status_code == 202

    async def retained():
        async with AsyncSession(client.app.state.engine) as db:
            rows, covered = await verified_public_period(db, group_id, monday, snapshot.week_end)
            assert len(rows) == 1 and len(covered) == 7

    asyncio.run(retained())


def test_public_overlay_retains_only_nonconflicting_complete_own_lk_observations():
    from studgroup.ranepa_personal import overlay_verified_public

    base = {
        "day": "2026-12-01",
        "starts": "10:40:00",
        "ends": "12:00:00",
        "subject": "История",
        "teacher": "Иванов",
        "room": "305",
    }
    own = {
        **base,
        "starts": "14:00:00",
        "ends": "15:20:00",
        "subject": "Дополнительная дисциплина",
        "personal_verified": True,
        "personal_complete": True,
    }
    personal = {
        "start": date(2026, 12, 1),
        "end": date(2026, 12, 1),
        "lessons": [
            own,
            {**own, "subject": "История"},
            {**own, "subject": "Чужая", "source_scope": "common"},
            {**own, "subject": "Неполная", "personal_complete": False},
            {**own, "subject": "Отмена", "cancelled": True},
            {
                **own,
                "subject": "Конфликт",
                "starts": "11:00:00",
                "ends": "13:00:00",
            },
        ],
    }
    result = overlay_verified_public(personal, [base], [base["day"]])
    rows = {row["subject"]: row for row in result["lessons"]}
    assert set(rows) == {"История", "Дополнительная дисциплина"}
    assert rows["Дополнительная дисциплина"]["schedule_source"] == "lk_preliminary"
    assert not rows["Дополнительная дисциплина"].get("personal_only")
    assert rows["История"]["schedule_source"] == "public"
    assert not own.get("schedule_source")


def test_future_choice_teacher_without_lesson_type_uses_only_unambiguous_own_memory():
    from studgroup.ranepa_personal import _remembered_choice, personal_student_rows
    from studgroup.subject_identity import match_key

    day = "2026-12-08"
    subject = "Элективные дисциплины"
    row = {
        "day": day,
        "starts": "10:40:00",
        "ends": "12:00:00",
        "subject": subject,
        "choice_generic": True,
    }
    prefix = f"2026-fall|{match_key(subject)}|"
    record = {
        "stream_label": "Футбол",
        "teacher": "Иванов",
        "checked_at": "2026-12-01T10:00:00+00:00",
    }
    personal = {"lessons": [row], "choice_memory": {prefix: record}}
    selected = personal_student_rows(personal)[0]
    assert selected["teacher"] == "Иванов"
    assert selected["room"] is None
    assert selected["personalization_source"] == "memory"
    personal["choice_memory"][prefix + "лекция"] = {**record, "teacher": "Петров"}
    assert _remembered_choice(personal, row)["teacher"] is None


def test_editor_future_choice_uses_only_exact_selected_subgroup():
    group = SimpleNamespace(timezone="Europe/Moscow", first_week_anchor=None)
    subject = "Элективные дисциплины"
    personal = {
        "start": date(2026, 12, 8),
        "end": date(2026, 12, 8),
        "complete": False,
        "choice_subjects": [subject],
        "lessons": [],
    }
    row = {
        "id": "editor:1",
        "subject": subject,
        "teacher": "Иванов",
        "location": "305",
        "starts_at": "2026-12-08T10:40:00+03:00",
        "ends_at": "2026-12-08T12:00:00+03:00",
        "status": "scheduled",
        "subgroup_id": "selected",
    }
    published = {
        "week_state": "ready",
        "selected_week": None,
        "lessons": [
            row,
            {
                **row,
                "id": "editor:2",
                "subgroup_id": "other",
                "teacher": "Петров",
                "location": "405",
            },
        ],
    }
    result = schedule_with_group_fallback(
        personal, published, group, selected_subgroup_ids=["selected"]
    )
    assert len(result["lessons"]) == 1
    assert result["lessons"][0]["teacher"] == "Иванов"
    assert result["lessons"][0]["location"] == "305"
    anonymous = schedule_with_group_fallback(personal, published, group)
    assert anonymous["lessons"][0]["teacher"] is None
    assert anonymous["lessons"][0]["location"] is None


def test_confirmed_choice_facts_require_exact_slot_and_unique_configured_subgroup():
    from studgroup.ranepa_personal import _matching_choice_facts, personal_student_rows

    split = SimpleNamespace(id="split", subject_name="Информатика")
    options = [
        SimpleNamespace(id="a", name="Никишов", position=1, signals='["Никишов"]'),
        SimpleNamespace(id="b", name="Захарченко", position=2, signals='["Захарченко"]'),
    ]
    row = {
        "day": "2026-12-09",
        "starts": "09:00:00",
        "ends": "10:20:00",
        "subject": "Основы информатики",
        "choice_generic": True,
    }
    personal = {"choice_subjects": ["Информатика"], "lessons": [row]}
    a = {**row, "choice_generic": False, "teacher": "Никишов С.И.", "room": "417"}
    b = {**a, "teacher": "Захарченко Ю.Ф.", "room": "416"}
    facts = _matching_choice_facts(personal, row, [a, b], split, options, {"split": "a"})
    assert facts["teacher"] == "Никишов С.И."
    assert facts["room"] == "417"
    assert _matching_choice_facts(personal, row, [a, b], split, options, {}) is None
    assert (
        _matching_choice_facts(
            personal, row, [a, {**a, "room": "500"}], split, options, {"split": "a"}
        )
        is None
    )
    assert (
        _matching_choice_facts(
            personal, row, [{**a, "day": "2026-12-02"}], split, options, {"split": "a"}
        )
        is None
    )
    row.update(facts)
    selected = personal_student_rows(personal)[0]
    assert selected["teacher"] == "Никишов С.И."
    assert selected["room"] == "417"
    assert selected["online_url"] is None
    assert selected["course_url"] is None


def test_public_simultaneous_alternatives_use_only_exact_complete_own_observation():
    from studgroup.ranepa_personal import overlay_verified_public

    history = {
        "day": "2026-12-01",
        "starts": "09:00:00",
        "ends": "10:20:00",
        "subject": "История России",
        "teacher": "Иванов",
        "room": "305",
        "has_alternatives": True,
    }
    culture = {
        **history,
        "subject": "Культура личности и общества",
        "teacher": "Колодкин",
        "room": "Актовый зал",
        "has_alternatives": False,
    }
    own = {**culture, "personal_verified": True, "personal_complete": True}
    personal = {
        "start": date(2026, 12, 1),
        "end": date(2026, 12, 1),
        "lessons": [own],
    }
    rows = [history, culture]
    result = overlay_verified_public(personal, rows, [history["day"]])
    assert [row["subject"] for row in result["lessons"]] == [culture["subject"]]
    assert result["lessons"][0]["schedule_source"] == "public"
    assert result["lessons"][0]["room"] == "Актовый зал"

    # No narrowing when the own observation is partial, peer-derived, absent
    # from the public slot, ambiguous, or the public alternative is not marked.
    for observations in (
        [],
        [{**own, "personal_complete": False}],
        [{**own, "source_scope": "common"}],
        [{**own, "subject": "Другая дисциплина"}],
        [{**own, "starts": "09:05:00"}],
        [own, {**history, "personal_verified": True, "personal_complete": True}],
    ):
        personal["lessons"] = observations
        result = overlay_verified_public(personal, rows, [history["day"]])
        assert {row["subject"] for row in result["lessons"]} == {
            history["subject"],
            culture["subject"],
        }
    personal["lessons"] = [own]
    result = overlay_verified_public(
        personal, [{**history, "has_alternatives": False}, culture], [history["day"]]
    )
    assert len(result["lessons"]) == 2


def test_unresolved_public_alternatives_have_one_honest_student_slot():
    from studgroup.ranepa_personal import overlay_verified_public, personal_student_rows

    day = "2026-12-01"
    history = {
        "day": day,
        "starts": "09:00:00",
        "ends": "10:20:00",
        "subject": "История России",
        "teacher": "Иванов",
        "room": "305",
        "has_alternatives": True,
    }
    culture = {
        **history,
        "subject": "Культура личности и общества",
        "teacher": "Колодкин",
        "room": "Актовый зал",
        "has_alternatives": False,
    }
    personal = {"start": date(2026, 12, 1), "end": date(2026, 12, 1), "lessons": []}
    for rows in ([history, culture], [culture, history]):
        raw = overlay_verified_public(personal, rows, [day])
        assert len(raw["lessons"]) == 2  # Do not destroy source facts.
        result = personal_student_rows(raw)
        assert len(result) == 1
        assert result[0]["subject"] == "Уточняется: История России / Культура личности и общества"
        assert result[0]["teacher"] is None
        assert result[0]["room"] is None
        assert result[0]["online_url"] is None
        assert result[0]["course_url"] is None
        group = SimpleNamespace(timezone="Europe/Moscow", first_week_anchor=None)
        projected = schedule_projection(raw, group)
        assert len(projected["lessons"]) == 1
        assert projected["lessons"][0]["subject"] == result[0]["subject"]
        published = {"lessons": [], "selected_week": None}
        merged = schedule_with_group_fallback(raw, published, group)
        assert len(merged["lessons"]) == 1

    # A complete own LK observation wins over arbitrary public ordering.
    for row in (history, culture):
        personal["lessons"] = [{**row, "personal_verified": True, "personal_complete": True}]
        result = personal_student_rows(overlay_verified_public(personal, [history, culture], [day]))
        assert len(result) == 1
        assert result[0]["subject"] == row["subject"]

    # An unmarked parallel event is not evidence of mutually exclusive choices.
    personal["lessons"] = []
    unmarked = [{**history, "has_alternatives": False}, culture]
    assert len(personal_student_rows(overlay_verified_public(personal, unmarked, [day]))) == 2
