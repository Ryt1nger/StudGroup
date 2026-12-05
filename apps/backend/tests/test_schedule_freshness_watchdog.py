"""The independent monitor checks actual schedule data, not only process health."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from studgroup.models import (
    BackgroundProcess,
    Base,
    BotOutbox,
    Group,
    GroupScheduleSource,
    Membership,
    RanepaCrawlJob,
    RanepaPersonalSnapshot,
    User,
    UserProfile,
)
from studgroup.process_runtime import schedule_freshness_watchdog


def test_stale_schedule_monitor_is_private_deduplicated_and_respects_pause(tmp_path):
    async def scenario():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/freshness.db")
        now = datetime(2026, 12, 8, 10, tzinfo=UTC)
        old = now - timedelta(days=2)
        week = date(2026, 12, 7)
        settings = SimpleNamespace(
            bot_admin_user_id=915,
            ranepa_crawl_enabled=True,
            ranepa_public_scan_enabled=True,
        )
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            group_id, user_id = uuid4(), uuid4()
            async with AsyncSession(engine) as db:
                db.add_all(
                    [
                        Group(
                            id=group_id,
                            telegram_chat_id=-9000,
                            name="G",
                            academic_group_code="G",
                            timezone="Europe/Moscow",
                        ),
                        User(id=user_id, telegram_user_id=9000, display_name="U"),
                    ]
                )
                await db.flush()
                db.add_all(
                    [
                        Membership(
                            group_id=group_id, user_id=user_id, role="student", status="active"
                        ),
                        UserProfile(user_id=user_id, sdu_credential_id=uuid4(), updated_at=old),
                        GroupScheduleSource(
                            group_id=group_id,
                            collection_mode="public",
                            sync_enabled=True,
                            updated_at=old,
                            last_success_at=old,
                        ),
                        RanepaCrawlJob(
                            group_id=group_id,
                            user_id=user_id,
                            week_start=week,
                            priority=0,
                            created_at=old,
                            state="dead_letter",
                            failure_code="parse_failed",
                        ),
                    ]
                )
                await db.commit()
            await schedule_freshness_watchdog(engine, settings, now)
            await schedule_freshness_watchdog(engine, settings, now + timedelta(minutes=5))
            async with AsyncSession(engine) as db:
                notices = (await db.scalars(select(BotOutbox))).all()
                assert len(notices) == 2
                assert all(json.loads(row.payload)["chat_id"] == 915 for row in notices)
                assert all(row.dedup_key.startswith("process-control:") for row in notices)
                texts = [json.loads(row.payload)["text"] for row in notices]
                assert any("Общее расписание, групп: 1" in text for text in texts)
                assert any("ЛК, аккаунтов: 1" in text for text in texts)
                source = await db.get(GroupScheduleSource, group_id)
                source.last_success_at = now + timedelta(hours=12)
                db.add(
                    RanepaPersonalSnapshot(
                        group_id=group_id,
                        user_id=user_id,
                        week_start=week,
                        week_end=week + timedelta(days=6),
                        data_digest="verified",
                        rows_json="[]",
                        checked_at=now + timedelta(hours=12),
                        identity_verified=True,
                        source_complete=True,
                    )
                )
                await db.commit()
            await schedule_freshness_watchdog(engine, settings, now + timedelta(hours=12))
            async with AsyncSession(engine) as db:
                assert len((await db.scalars(select(BotOutbox))).all()) == 2
                db.add(BackgroundProcess(name="sdo", enabled=False))
                await db.commit()
            await schedule_freshness_watchdog(engine, settings, now + timedelta(days=3))
            async with AsyncSession(engine) as db:
                assert len((await db.scalars(select(BotOutbox))).all()) == 2
        finally:
            await engine.dispose()

    asyncio.run(scenario())
