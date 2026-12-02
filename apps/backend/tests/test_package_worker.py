"""The package worker (new engine) for groups in mode ``new``: gating, isolation, idempotency."""

import asyncio
import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_analysis_shadow import context_payload, proposal
from test_processing import source

from studgroup.ai import ProviderFailure
from studgroup.analysis.contracts import ANALYSIS_ENGINE_VERSION, ANALYSIS_SCHEMA_VERSION
from studgroup.analysis.dispatch import dispatch_next
from studgroup.analysis.package_worker import enqueue_next_package, process_package_next
from studgroup.analysis.pilot import transition_mode
from studgroup.analysis.provider import ProviderResponse, ProviderUsage
from studgroup.main import Settings
from studgroup.models import (
    AcademicDeadline,
    BotOutbox,
    CanonicalAcademicItem,
    Group,
    GroupAnalysisSettings,
    Homework,
    MessageAttachment,
    Notification,
    RawMessage,
    SchedulePattern,
    ShadowEvaluationRun,
)

pytest_plugins = ["test_schedule_api"]

BASE = datetime.now(UTC) - timedelta(hours=3)


class PackageProvider:
    """Answers both passes of a package; the second pass proposes one card citing two sources."""

    def __init__(
        self,
        *,
        failure=None,
        failure_releasable=False,
        cited=(31, 33),
        propose=True,
        update_existing=False,
        subject=None,
        garbage_first=0,
        outside_context=False,
    ):
        self.outside_context = outside_context
        self.garbage_first = garbage_first  # this many context answers are not valid JSON
        self.subject = subject
        self.requests = []
        self.failure = failure
        self.failure_releasable = failure_releasable
        self.cited = cited
        self.propose = propose
        self.update_existing = update_existing
        self.targets = []
        self.offered = []

    async def complete(self, request):
        self.requests.append(request)
        if self.failure:
            raise ProviderFailure(
                self.failure, True, reservation_releasable=self.failure_releasable
            )
        revision = request.user_payload["source_revision"]
        if request.prompt_version == "cplus-context-1" and self.garbage_first > 0:
            self.garbage_first -= 1
            return ProviderResponse(
                content="это не JSON",
                usage=ProviderUsage(prompt_tokens=10, completion_tokens=5),
                model="fake",
                finish_reason="stop",
                payload_sha256=str(len(self.requests)).zfill(64),
            )
        if request.prompt_version == "cplus-context-1":
            self.targets = list(request.user_payload["target_message_ids"])
            payload = context_payload(
                source_revision=revision,
                relevant_source_ids=[*self.targets, 9999] if self.outside_context else self.targets,
                discussion_facts=[],
            )
            if self.outside_context:
                # a reply parent that precedes the window: the model cites a message not in it
                payload["discussion_facts"] = [
                    {
                        "fact": "Ответ на сообщение вне окна",
                        "evidence": [
                            {"telegram_message_id": 9999, "revision": 1, "fact_paths": ["subject"]}
                        ],
                    }
                ]
        else:
            items = []
            self.offered = request.user_payload.get("existing_items", [])
            if self.propose:
                item = proposal(source_id=self.cited[0]).model_dump(mode="json")
                if self.subject is not None:
                    # "" means: the model named no subject at all
                    item["subject"] = self.subject or None
                if self.update_existing and self.offered:
                    # What the real model is told to do: copy the trusted id and revision.
                    item["action"] = "update"
                    item["existing_item_id"] = self.offered[0]["id"]
                    item["expected_item_revision"] = self.offered[0]["revision"]
                    item["description"] = "Решить задачи 1–4."
                item["evidence"] = [
                    {"telegram_message_id": mid, "revision": 1, "fact_paths": ["description"]}
                    for mid in self.cited
                ]
                items.append(item)
            payload = {
                "schema_version": ANALYSIS_SCHEMA_VERSION,
                "engine_version": ANALYSIS_ENGINE_VERSION,
                "source_revision": revision,
                "proposals": items,
                "explicit_empty": not items,
            }
        return ProviderResponse(
            content=json.dumps(payload),
            usage=ProviderUsage(prompt_tokens=10, completion_tokens=5),
            model="fake",
            finish_reason="stop",
            payload_sha256=str(len(self.requests)).zfill(64),
        )


def seed(client, offsets=(0, 1, 2)):
    texts = {
        0: "По математике решить задачи 1–3",
        1: "кто-нибудь сделал?",
        2: "напоминаю: задачи 1–3 по математике",
    }
    for index, offset in enumerate(offsets):
        source(
            client,
            mid=31 + index,
            text=texts.get(index, f"болтовня {index}"),
            when=BASE + timedelta(minutes=offset),
        )


def make_new(client, budget="0.50"):
    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            now = datetime.now(UTC)
            await transition_mode(
                db,
                group_id=group.id,
                target_mode="shadow",
                actor="test",
                reason="rehearsal",
                now=now,
                shadow_daily_budget_usd=Decimal(budget),
            )
            await transition_mode(
                db,
                group_id=group.id,
                target_mode="new",
                actor="test",
                reason="rehearsal",
                now=now,
                gate_approved=True,
                shadow_daily_budget_usd=Decimal(budget),
            )
            await db.commit()

    asyncio.run(run())


def settings(**patch):
    return Settings(_env_file=None, new_engine_enabled=True, **patch)


def step(client, provider, cfg=None, now=None):
    return asyncio.run(
        process_package_next(client.app.state.engine, cfg or settings(), provider=provider, now=now)
    )


def count(client, model, *where):
    async def read():
        async with AsyncSession(client.app.state.engine) as db:
            return await db.scalar(select(func.count()).select_from(model).where(*where))

    return asyncio.run(read())


def states(client):
    async def read():
        async with AsyncSession(client.app.state.engine) as db:
            rows = (
                await db.execute(
                    select(RawMessage.telegram_message_id, RawMessage.processing_state).order_by(
                        RawMessage.telegram_message_id
                    )
                )
            ).all()
            return {mid: state for mid, state in rows}

    return asyncio.run(read())


def test_new_engine_is_off_by_default_and_without_it_nothing_runs(client):
    seed(client)
    make_new(client)
    provider = PackageProvider()
    off = Settings(_env_file=None)
    assert off.new_engine_enabled is False
    assert step(client, provider, off) == "disabled"
    assert provider.requests == []
    assert set(states(client).values()) == {"pending"}
    assert count(client, ShadowEvaluationRun) == 0


def test_new_engine_gate_honours_the_absolute_cutoff(client):
    seed(client)
    make_new(client)
    provider = PackageProvider()
    expired = settings(new_engine_enabled_until=datetime.now(UTC) - timedelta(minutes=1))
    assert step(client, provider, expired) == "disabled"
    assert provider.requests == []


def test_one_package_two_provider_calls_one_card_for_two_mentions(client):
    seed(client)
    make_new(client)
    provider = PackageProvider()
    assert step(client, provider) == "completed"
    # Two passes for the WHOLE package (three targets), not two per message.
    assert len(provider.requests) == 2
    assert count(client, Homework) == 1
    assert count(client, CanonicalAcademicItem) == 1
    assert set(states(client).values()) == {"completed"}
    # No student notification unless explicitly enabled for the new engine.
    assert count(client, Notification) == 0
    assert count(client, BotOutbox) == 0

    async def run_row():
        async with AsyncSession(client.app.state.engine) as db:
            row = await db.scalar(select(ShadowEvaluationRun))
            return row.state, row.raw_message_id, json.loads(row.metrics_json)

    state, raw_id, metrics = asyncio.run(run_row())
    assert (state, raw_id) == ("completed", None)
    assert metrics["package"]["targets"] == [31, 32, 33]
    assert "promotion" in metrics
    # every proposal's outcome is explained by a reason code
    assert metrics["promotion"]["reasons"] == {"created:projection_created": 1}


def test_a_second_pass_does_nothing_and_never_publishes_twice(client):
    seed(client)
    make_new(client)
    provider = PackageProvider()
    assert step(client, provider) == "completed"
    assert step(client, provider) == "idle"
    assert step(client, provider) == "idle"
    assert len(provider.requests) == 2
    assert count(client, Homework) == 1
    assert count(client, ShadowEvaluationRun) == 1


def test_new_messages_form_the_next_package_and_update_the_same_card(client):
    seed(client)
    make_new(client)
    provider = PackageProvider()
    assert step(client, provider) == "completed"
    source(client, mid=34, text="по математике добавили задачу 4", when=BASE + timedelta(minutes=5))
    follow_up = PackageProvider(cited=(34,), update_existing=True)
    assert step(client, follow_up) == "completed"
    assert set(states(client).values()) == {"completed"}
    assert count(client, ShadowEvaluationRun) == 2
    # The model is shown the earlier card's trusted identity, and its update lands on that card
    # instead of cloning it.
    assert len(follow_up.offered) == 1
    assert count(client, Homework) == 1
    assert count(client, CanonicalAcademicItem) == 1


def test_empty_package_marks_targets_completed_and_writes_nothing(client):
    seed(client)
    make_new(client)
    provider = PackageProvider(propose=False)
    assert step(client, provider) == "completed"
    assert set(states(client).values()) == {"completed"}
    assert count(client, Homework) == 0
    assert count(client, AcademicDeadline) == 0


def test_provider_failure_retries_then_parks_targets_as_failed(client):
    seed(client)
    make_new(client)
    provider = PackageProvider(failure="provider_unreachable", failure_releasable=True)
    now = datetime.now(UTC)
    outcomes = [step(client, provider, now=now + timedelta(hours=hour)) for hour in range(1, 5)]
    assert outcomes[:2] == ["retry", "retry"]
    assert "failed" in outcomes
    assert set(states(client).values()) == {"failed"}
    assert count(client, Homework) == 0
    # The failed package is not re-planned in a loop.
    assert step(client, provider, now=now + timedelta(hours=9)) in {"idle", "settled"}


def test_daily_budget_defers_the_package_without_calling_the_provider(client):
    seed(client)
    make_new(client, budget="0.01")
    provider = PackageProvider()
    assert step(client, provider) == "budget_deferred"
    assert provider.requests == []
    assert set(states(client).values()) == {"pending"}
    assert count(client, Homework) == 0


def test_hourly_schedule_only_takes_messages_received_before_the_slot(client):
    # Fixed 12:20-12:22 Moscow on a Monday, so the messages can never straddle a slot boundary.
    arrival = datetime(2026, 10, 19, 9, 22, tzinfo=UTC)
    for index in range(3):
        source(
            client,
            mid=31 + index,
            text="по математике задачи 1–3",
            when=arrival - timedelta(minutes=2 - index),
        )
    make_new(client)
    provider = PackageProvider()
    cfg = settings(ai_schedule_enabled=True)
    # Inside the slot in which the messages arrived, nothing is taken yet.
    assert step(client, provider, cfg, now=arrival + timedelta(minutes=1)) in {"idle", "settled"}
    assert provider.requests == []
    next_slot = arrival.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1, minutes=1)
    assert step(client, provider, cfg, now=next_slot) == "completed"
    assert set(states(client).values()) == {"completed"}


def test_notifications_are_only_requested_when_enabled(client):
    seed(client)
    make_new(client)
    assert step(client, PackageProvider(), settings(new_engine_notifications=True)) == "completed"
    assert count(client, Notification) >= 1


def test_legacy_group_is_never_touched_by_the_new_engine(client):
    seed(client)
    provider = PackageProvider()
    # The group stays in legacy mode: the package worker must ignore it completely.
    assert step(client, provider) == "idle"
    assert provider.requests == []
    assert set(states(client).values()) == {"pending"}


def test_new_group_is_never_touched_by_the_legacy_engine_even_when_it_is_unlocked(client):
    seed(client)
    make_new(client)
    cfg = Settings(_env_file=None, ai_enabled=True, legacy_engine_enabled=True)

    class Forbidden:
        calls = 0

        async def extract_batch(self, *args, **kwargs):
            Forbidden.calls += 1
            raise AssertionError("legacy provider must not run for a new-mode group")

        async def screen_batch(self, *args, **kwargs):
            Forbidden.calls += 1
            raise AssertionError("legacy provider must not run for a new-mode group")

    status = asyncio.run(
        dispatch_next(client.app.state.engine, cfg, provider=Forbidden(), now=datetime.now(UTC))
    )
    assert status in {"idle", "disabled"}
    assert Forbidden.calls == 0
    assert set(states(client).values()) == {"pending"}


def test_dispatch_routes_new_groups_to_the_package_worker(client):
    seed(client)
    make_new(client)
    provider = PackageProvider()
    status = asyncio.run(
        dispatch_next(client.app.state.engine, settings(), provider=provider, now=datetime.now(UTC))
    )
    assert status == "package_completed"
    assert count(client, Homework) == 1


def test_route_budget_row_is_the_group_cap(client):
    make_new(client, budget="0.33")

    async def read():
        async with AsyncSession(client.app.state.engine) as db:
            return (await db.scalar(select(GroupAnalysisSettings))).shadow_daily_budget_usd

    assert Decimal(asyncio.run(read())) == Decimal("0.33")


# A fixed Monday (12:00 Moscow) so the timetable arithmetic below never depends on today's date.
MONDAY = datetime(2026, 10, 19, 9, 0, tzinfo=UTC)


def seed_fixed(client, texts):
    for index, text in enumerate(texts):
        source(client, mid=31 + index, text=text, when=MONDAY + timedelta(minutes=index))


def seed_timetable(client, subject="Математика"):
    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            await db.execute(
                SchedulePattern.__table__.delete().where(SchedulePattern.group_id == group.id)
            )
            for weekday in range(7):
                db.add(
                    SchedulePattern(
                        group_id=group.id,
                        subject=subject,
                        weekday=weekday,
                        starts=time(10, 40),
                        ends=time(12, 10),
                        valid_from=date(2026, 10, 5),
                        valid_until=date(2026, 12, 27),
                        week="all",
                    )
                )
            await db.commit()

    asyncio.run(run())


def clear_timetable(client):
    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            await db.execute(SchedulePattern.__table__.delete())
            await db.commit()

    asyncio.run(run())


def first_item(client):
    async def read():
        async with AsyncSession(client.app.state.engine) as db:
            item = await db.scalar(select(CanonicalAcademicItem))
            homework = await db.scalar(select(Homework))
            return item, homework

    return asyncio.run(read())


def test_homework_without_a_date_gets_the_next_lesson_of_its_subject_marked_as_inferred(client):
    seed_fixed(client, ["По математике решить задачи 1–3", "ок", "тоже по математике, задачи 1–3"])
    seed_timetable(client)
    make_new(client)
    assert step(client, PackageProvider(), now=MONDAY + timedelta(hours=1)) == "completed"
    item, homework = first_item(client)
    assert item.deadline_basis == "schedule_inferred"
    assert item.deadline_at is not None
    assert item.deadline_at.replace(tzinfo=UTC).astimezone().date() >= date(2026, 10, 20)
    assert homework.deadline_at is not None


def test_without_a_timetable_the_deadline_stays_unknown_and_is_never_invented(client):
    seed_fixed(client, ["По математике решить задачи 1–3", "ок", "тоже по математике, задачи 1–3"])
    clear_timetable(client)
    make_new(client)
    assert step(client, PackageProvider(), now=MONDAY + timedelta(hours=1)) == "completed"
    item, homework = first_item(client)
    assert item.deadline_basis == "unknown"
    assert item.deadline_at is None
    assert homework.deadline_at is None


def test_the_timetable_confirms_the_subject_even_when_the_message_does_not_name_it(client):
    seed_fixed(client, ["решить задачи 1–3", "ок", "напоминаю про задачи 1–3"])
    seed_timetable(client)
    make_new(client)
    assert step(client, PackageProvider(), now=MONDAY + timedelta(hours=1)) == "completed"
    item, homework = first_item(client)
    assert item.subject == "Математика"
    assert homework.subject_name == "Математика"


def test_a_worker_that_dies_mid_package_holds_the_unknown_charge_without_repurchase(client):
    seed(client)
    make_new(client)

    class Crash(PackageProvider):
        async def complete(self, request):
            raise asyncio.CancelledError  # the worker process dies mid-package

    now = datetime.now(UTC)
    try:
        step(client, Crash(), now=now)
    except asyncio.CancelledError:
        pass
    assert set(states(client).values()) == {"pending"}
    assert count(client, Homework) == 0
    provider = PackageProvider()
    later = now + timedelta(minutes=10)  # the 3-minute lease has expired
    assert step(client, provider, now=later) == "ambiguous_paid_attempt"
    assert step(client, provider, now=later) == "idle"  # no queued work remains
    assert provider.requests == []
    assert count(client, Homework) == 0
    assert count(client, ShadowEvaluationRun) == 1

    async def inspect():
        async with AsyncSession(client.app.state.engine) as db:
            run = await db.scalar(select(ShadowEvaluationRun))
            route = await db.scalar(select(GroupAnalysisSettings))
            assert run.state == "failed" and run.charged_usd == Decimal(".04")
            assert run.reserved_usd == 0 and route.paid_outcome_hold == "ambiguous_paid_attempt"

    asyncio.run(inspect())


def reopen(client, *, apply):
    from studgroup.analysis.backfill import reopen_window

    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            result = await reopen_window(
                db,
                group_id=group.id,
                since=BASE - timedelta(days=1),
                now=datetime.now(UTC),
                apply=apply,
            )
            await db.commit()
            return result

    return asyncio.run(run())


def test_reopen_window_is_dry_run_first_and_only_touches_processing_state(client):
    seed(client)
    make_new(client)
    assert step(client, PackageProvider()) == "completed"
    cards = count(client, Homework)
    dry = reopen(client, apply=False)
    assert dry["would_reopen"] == {"completed": 3} and dry["reopened"] == 0
    assert set(states(client).values()) == {"completed"}
    done = reopen(client, apply=True)
    assert done["reopened"] == 3
    assert set(states(client).values()) == {"pending"}
    assert count(client, Homework) == cards  # nothing deleted or edited
    # A fresh package is planned for the same messages; the repeat run is a new analysis.
    assert step(client, PackageProvider(update_existing=True)) == "completed"
    assert count(client, Homework) == cards


def test_reopen_refuses_a_group_that_is_not_in_new_mode(client):
    seed(client)
    try:
        reopen(client, apply=True)
    except ValueError as error:
        assert str(error) == "reopen_requires_new_mode"
    else:
        raise AssertionError("reopen must require mode new")


def test_a_card_the_model_gave_no_subject_gets_the_lesson_running_when_it_was_sent(client):
    # 12:00 Moscow on a Monday: the Mathematics lesson (10:40-12:10) is running.
    seed_fixed(client, ["решить задачи 1–3", "ок", "напоминаю про задачи 1–3"])
    seed_timetable(client)
    make_new(client)
    provider = PackageProvider(subject="")
    assert step(client, provider, now=MONDAY + timedelta(hours=1)) == "completed"
    item, homework = first_item(client)
    assert item.subject == "Математика"
    assert homework.subject_name == "Математика"


def test_a_subject_the_model_named_but_the_sources_do_not_support_is_not_replaced_by_a_guess(
    client,
):
    # The model said "Физика" (not in the timetable); the Mathematics lesson merely happened to be
    # running. That says nothing about the card, so the subject stays empty instead of a wrong one.
    seed_fixed(client, ["решить задачи 1–3", "ок", "напоминаю про задачи 1–3"])
    seed_timetable(client)
    make_new(client)
    provider = PackageProvider(subject="Физика")
    assert step(client, provider, now=MONDAY + timedelta(hours=1)) == "completed"
    item, homework = first_item(client)
    assert item.subject is None
    assert homework.subject_name != "Математика"


def test_a_message_outside_any_lesson_never_gets_a_guessed_subject(client):
    evening = MONDAY + timedelta(hours=9)  # 21:00 Moscow, no lesson
    for index, text in enumerate(["решить задачи 1–3", "ок", "напоминаю про задачи 1–3"]):
        source(client, mid=31 + index, text=text, when=evening + timedelta(minutes=index))
    seed_timetable(client)
    make_new(client)
    provider = PackageProvider(subject="Физика")
    assert step(client, provider, now=evening + timedelta(hours=2)) == "completed"
    item, _homework = first_item(client)
    assert item.subject is None


def test_an_unambiguous_hashtag_beats_the_lesson_that_happened_to_be_running(client):
    seed_fixed(client, ["#матан решить задачи 1–3", "ок", "напоминаю про задачи 1–3"])
    seed_timetable(client, subject="Математический анализ")
    make_new(client)
    provider = PackageProvider(subject="Физика")
    assert step(client, provider, now=MONDAY + timedelta(hours=1)) == "completed"
    item, _homework = first_item(client)
    assert item.subject == "Математический анализ"


def source_raw(client, mid, text, when, *, thread=None, sender=None):
    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            if group.bot_added_at is None:
                group.bot_added_at = when
            db.add(
                RawMessage(
                    group_id=group.id,
                    telegram_message_id=mid,
                    sender_id=sender,
                    message_thread_id=thread,
                    text=text,
                    message_date=when,
                    version_date=when,
                    revision=1,
                    delete_at=when + timedelta(days=30),
                    live_received_at=when,
                )
            )
            await db.commit()

    asyncio.run(run())


def test_a_card_citing_an_unlinked_message_is_published_with_a_flag_not_held(client):
    # The model cites two messages with no reply, topic or author link between them.
    source_raw(client, 31, "По математике решить задачи 1–3", BASE, sender=1)
    source_raw(
        client,
        32,
        "Математика, те же задачи 1–3",
        BASE + timedelta(minutes=300),
        thread=7,
        sender=2,
    )
    source_raw(client, 33, "ок", BASE + timedelta(minutes=301), sender=1)
    make_new(client)
    provider = PackageProvider(cited=(31, 32))
    assert step(client, provider, now=BASE + timedelta(hours=8)) == "completed"
    item, homework = first_item(client)
    assert homework is not None and item is not None
    assert "foreign_source_attached" in json.loads(item.attention_reasons)
    assert item.state == "active"
    assert count(client, Homework) == 1


def test_a_malformed_model_answer_is_retried_instead_of_parking_the_whole_package(client):
    seed(client)
    make_new(client)
    provider = PackageProvider(garbage_first=1)
    now = datetime.now(UTC)
    assert step(client, provider, now=now) == "retry"
    assert set(states(client).values()) == {"pending"}
    assert step(client, provider, now=now + timedelta(hours=1)) == "completed"
    assert set(states(client).values()) == {"completed"}
    assert count(client, Homework) == 1


def test_a_model_that_keeps_answering_garbage_ends_in_failed_after_the_attempt_limit(client):
    seed(client)
    make_new(client)
    provider = PackageProvider(garbage_first=99)
    now = datetime.now(UTC)
    outcomes = [step(client, provider, now=now + timedelta(hours=hour)) for hour in range(1, 5)]
    assert outcomes[:2] == ["retry", "retry"]
    assert "failed" in outcomes
    assert set(states(client).values()) == {"failed"}


def test_a_context_reference_outside_the_package_does_not_lose_the_package(client):
    seed(client)
    make_new(client)
    provider = PackageProvider(outside_context=True)
    assert step(client, provider) == "completed"
    assert set(states(client).values()) == {"completed"}
    assert count(client, Homework) == 1
    assert len(provider.requests) == 2  # no retry was needed


def test_each_package_logs_one_line_with_counts_and_no_text(client, capsys):
    seed(client)
    make_new(client)
    assert step(client, PackageProvider()) == "completed"
    lines = [
        line for line in capsys.readouterr().out.splitlines() if line.startswith("PACKAGE_RESULT ")
    ]
    assert len(lines) == 1
    data = json.loads(lines[0].removeprefix("PACKAGE_RESULT "))
    assert data["outcome"] == "completed" and data["targets"] == 3 and data["created"] == 1
    assert "математике" not in lines[0]  # counts and codes only, never chat text


def test_cut_off_timetable_names_are_expanded_to_the_full_name():
    from studgroup.analysis.package_worker import _full_names

    mapping = _full_names(
        {
            "Русский язык как…",
            "Русский язык как иностранный",
            "Линейная алгебра и…",
            "Линейная алгебра и аналитическая геометрия",
            "Элективные дисциплины…",  # no full name anywhere: kept as it is
            "Математика",
        }
    )
    assert mapping["Русский язык как…"] == "Русский язык как иностранный"
    assert mapping["Линейная алгебра и…"] == "Линейная алгебра и аналитическая геометрия"
    assert mapping["Элективные дисциплины…"] == "Элективные дисциплины…"
    assert mapping["Математика"] == "Математика"
    ambiguous = _full_names({"Русский…", "Русский язык", "Русская литература"})
    assert ambiguous["Русский…"] == "Русский язык"
    clash = _full_names({"Рус…", "Русский язык", "Русская литература"})
    assert clash["Рус…"] == "Рус…"  # two possible full names: never guess


def test_a_cut_off_old_name_never_becomes_the_subject_of_a_card(client):
    seed_fixed(client, ["решить задачи 1–3", "ок", "напоминаю про задачи 1–3"])

    async def timetable():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            await db.execute(
                SchedulePattern.__table__.delete().where(SchedulePattern.group_id == group.id)
            )
            for name, valid_from, valid_until in (
                ("Русский язык как…", date(2026, 10, 5), date(2026, 10, 18)),
                ("Русский язык как иностранный", date(2026, 10, 19), date(2026, 12, 27)),
            ):
                for weekday in range(7):
                    db.add(
                        SchedulePattern(
                            group_id=group.id,
                            subject=name,
                            weekday=weekday,
                            starts=time(10, 40),
                            ends=time(12, 10),
                            valid_from=valid_from,
                            valid_until=valid_until,
                            week="all",
                        )
                    )
            await db.commit()

    asyncio.run(timetable())
    make_new(client)
    assert step(client, PackageProvider(subject=""), now=MONDAY + timedelta(hours=1)) == "completed"
    item, homework = first_item(client)
    assert item.subject == "Русский язык как иностранный"
    assert homework.subject_name == "Русский язык как иностранный"


def spend_in_the_last_hour(client, usd):
    """A package run that already charged ``usd`` within the last hour."""
    from decimal import Decimal

    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            now = datetime.now(UTC)
            db.add(
                ShadowEvaluationRun(
                    group_id=group.id,
                    raw_message_id=None,
                    source_revision=1,
                    source_snapshot_sha256="spent" * 12 + "0000",
                    engine_version="cplus-shadow-1",
                    state="completed",
                    charged_usd=Decimal(str(usd)),
                    reserved_usd=Decimal(0),
                    created_at=now,
                    completed_at=now,
                    delete_at=now + timedelta(days=30),
                )
            )
            await db.commit()

    asyncio.run(run())


def last_error_of_the_open_run(client):
    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            rows = (
                await db.scalars(
                    select(ShadowEvaluationRun).where(ShadowEvaluationRun.state != "completed")
                )
            ).all()
            return [(row.state, row.last_error) for row in rows]

    return asyncio.run(run())


def test_the_hourly_cap_holds_a_package_back_without_calling_the_provider(client):
    seed(client)
    make_new(client, budget="5.00")  # a roomy daily cap: only the hourly cap decides here
    spend_in_the_last_hour(client, "0.49")
    provider = PackageProvider()
    assert step(client, provider) == "budget_deferred"
    assert provider.requests == []
    assert set(states(client).values()) == {"pending"}
    assert last_error_of_the_open_run(client) == [
        ("budget_deferred", "shadow_hourly_budget_exhausted")
    ]


def test_the_package_runs_again_once_the_hour_has_passed(client):
    seed(client)
    make_new(client, budget="5.00")
    spend_in_the_last_hour(client, "0.49")
    provider = PackageProvider()
    now = datetime.now(UTC)
    assert step(client, provider, now=now) == "budget_deferred"
    assert step(client, provider, now=now + timedelta(hours=1, minutes=5)) == "completed"
    assert set(states(client).values()) == {"completed"}
    assert len(provider.requests) == 2


def test_the_hourly_cap_is_configurable_and_defaults_to_fifty_cents():
    from studgroup.main import Settings

    assert Settings(_env_file=None).new_engine_hourly_budget_usd == 0.50
    assert (
        Settings(_env_file=None, new_engine_hourly_budget_usd=0.2).new_engine_hourly_budget_usd
        == 0.2
    )


def test_a_package_under_the_hourly_cap_is_not_held_back(client):
    seed(client)
    make_new(client, budget="5.00")
    spend_in_the_last_hour(client, "0.10")
    assert step(client, PackageProvider()) == "completed"


def owner_messages(client):
    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            return [
                json.loads(row.payload)
                for row in (
                    await db.scalars(
                        select(BotOutbox).where(BotOutbox.dedup_key.like("owner-test:%:package:%"))
                    )
                ).all()
            ]

    return asyncio.run(run())


def owner_settings(**patch):
    return settings(owner_telegram_user_id=4242, owner_update_notifications_enabled=True, **patch)


def test_the_owner_gets_one_short_message_after_a_package_that_changed_something(client):
    seed(client)
    make_new(client)
    assert step(client, PackageProvider(), owner_settings()) == "completed"
    messages = owner_messages(client)
    assert len(messages) == 1
    assert messages[0]["chat_id"] == 4242
    text = messages[0]["text"]
    assert "создано карточек: 1" in text and "из 3 сообщений" in text and "$" in text
    assert "математике" not in text  # counts and cost only, never chat text


def test_empty_package_still_reports_a_private_product_outcome_to_owner(client):
    seed(client)
    make_new(client)
    assert step(client, PackageProvider(propose=False), owner_settings()) == "completed"
    messages = owner_messages(client)
    assert len(messages) == 1
    summary = messages[0]["text"]
    assert "нет новых подтверждённых карточек" in summary
    assert "Учебных результатов: 0; пустых: 3" in summary
    assert "математике" not in summary  # No private academic message text.


def test_context_only_paraphrase_cannot_rewrite_an_existing_card(client):
    """A new empty target must not make an old context message rewrite its card."""
    source(client, mid=31, text="По математике решить задачи 1–3", when=BASE)
    make_new(client)
    assert step(client, PackageProvider(cited=(31,))) == "completed"
    source(client, mid=32, text="Спасибо!", when=BASE + timedelta(minutes=20))

    class ContextParaphrase(PackageProvider):
        async def complete(self, request):
            result = await super().complete(request)
            if request.prompt_version.startswith("cplus-extraction"):
                payload = json.loads(result.content)
                payload["proposals"][0]["description"] = "Выполнить задачи 1–3."
                result.content = json.dumps(payload)
            return result

    provider = ContextParaphrase(cited=(31,), update_existing=True)
    assert step(client, provider) == "completed"
    assert provider.requests[-1].user_payload["target_message_ids"] == [32]

    async def inspect():
        async with AsyncSession(client.app.state.engine) as db:
            item = await db.scalar(select(CanonicalAcademicItem))
            runs = (
                await db.scalars(
                    select(ShadowEvaluationRun).order_by(ShadowEvaluationRun.created_at)
                )
            ).all()
            validation = json.loads(runs[-1].validation_result_json)
            return item.revision, validation

    revision, validation = asyncio.run(inspect())
    assert revision == 1
    assert validation["accepted"] == []
    assert validation["rejected"][0]["reason_code"] == "mutation_not_supported_by_target"


def test_empty_target_cannot_formally_cover_an_old_context_update(client):
    source(client, mid=31, text="По математике решить задачи 1–3", when=BASE)
    make_new(client)
    assert step(client, PackageProvider(cited=(31,))) == "completed"
    source(client, mid=32, text="Спасибо!", when=BASE + timedelta(minutes=20))

    # The provider cites both the useful old source and the current empty target. Merely naming
    # a target is not enough: the proposed delta still has no support in that target.
    provider = PackageProvider(cited=(31, 32), update_existing=True)
    assert step(client, provider) == "completed"

    async def revision():
        async with AsyncSession(client.app.state.engine) as db:
            return (await db.scalar(select(CanonicalAcademicItem))).revision

    assert asyncio.run(revision()) == 1


def test_old_context_cannot_create_a_card_for_an_empty_target(client):
    source(client, mid=31, text="По математике решить задачи 1–3", when=BASE)
    make_new(client)
    assert step(client, PackageProvider(propose=False)) == "completed"
    source(client, mid=32, text="Спасибо!", when=BASE + timedelta(minutes=20))
    assert step(client, PackageProvider(cited=(31,))) == "completed"
    assert count(client, CanonicalAcademicItem) == 0


def test_real_target_addition_still_updates_instead_of_creating_a_duplicate(client):
    source(client, mid=31, text="По математике решить задачи 1–3", when=BASE)
    make_new(client)
    assert step(client, PackageProvider(cited=(31,))) == "completed"
    source(client, mid=32, text="Добавили задачу 4", when=BASE + timedelta(minutes=20))
    assert step(client, PackageProvider(cited=(31, 32), update_existing=True)) == "completed"

    async def item_state():
        async with AsyncSession(client.app.state.engine) as db:
            item = await db.scalar(select(CanonicalAcademicItem))
            return item.revision, item.description

    assert count(client, CanonicalAcademicItem) == 1
    assert asyncio.run(item_state()) == (2, "Решить задачи 1–4.")


def test_existing_item_description_is_not_silently_cut_before_an_update(client):
    requirement = "Подготовить отчёт. " + " ".join(
        f"Требование {index}: пояснить результаты." for index in range(30)
    )
    source(client, mid=31, text=requirement, when=BASE)
    make_new(client)

    class LongDescription(PackageProvider):
        async def complete(self, request):
            result = await super().complete(request)
            if request.prompt_version.startswith("cplus-extraction"):
                payload = json.loads(result.content)
                payload["proposals"][0]["description"] = requirement
                result.content = json.dumps(payload)
            return result

    assert step(client, LongDescription(cited=(31,))) == "completed"
    source(client, mid=32, text="Добавить выводы в конце", when=BASE + timedelta(minutes=20))
    inspect = PackageProvider(cited=(32,), propose=False)
    assert step(client, inspect) == "completed"
    assert len(requirement) > 600
    assert inspect.offered[0]["description"] == requirement


def test_without_the_owner_feed_no_message_is_queued(client):
    seed(client)
    make_new(client)
    assert step(client, PackageProvider()) == "completed"  # default settings: no owner configured
    assert owner_messages(client) == []
    assert step(client, PackageProvider(), settings(owner_telegram_user_id=4242)) == "idle"
    assert owner_messages(client) == []


def test_an_update_that_only_touched_technical_fields_is_not_reported(client):
    seed(client)
    make_new(client)
    assert step(client, PackageProvider(), owner_settings()) == "completed"
    source(client, mid=34, text="по математике добавили задачу 4", when=BASE + timedelta(minutes=5))
    follow_up = PackageProvider(cited=(34,), update_existing=True)
    assert (
        step(client, follow_up, owner_settings(), now=datetime.now(UTC) + timedelta(hours=1))
        == "completed"
    )
    texts = [message["text"] for message in owner_messages(client)]
    # A technical-only revision still has an owner digest, but no useful outcome.
    assert len(texts) == 2
    assert "создано карточек: 1" in texts[0]
    assert "• «Решить задачи 1–3» — новая" in texts[0]
    assert "нет новых подтверждённых карточек" in texts[1]
    assert "Учебных результатов: 0" in texts[1]


def test_a_visible_update_is_reported_with_the_card_title_and_the_changed_fields(client):
    from types import SimpleNamespace

    from studgroup.analysis.package_worker import _visible_changes
    from studgroup.models import CanonicalItemRevision

    seed(client)
    make_new(client)
    assert step(client, PackageProvider(), owner_settings()) == "completed"

    async def run():
        async with AsyncSession(client.app.state.engine) as db:
            item_id = (await db.scalar(select(CanonicalAcademicItem))).id
            first = await db.scalar(
                select(CanonicalItemRevision).where(CanonicalItemRevision.item_id == item_id)
            )
            snapshot = json.loads(first.snapshot_json)
            technical = {**snapshot, "revision": 2, "attention_reasons": ["x"]}
            visible = {
                **technical,
                "revision": 3,
                "description": "Решить задачи 1–4.",
                "deadline_at": "2026-10-30T09:00:00+00:00",
            }
            for number, data in ((2, technical), (3, visible)):
                db.add(
                    CanonicalItemRevision(
                        item_id=item_id,
                        item_revision=number,
                        action="update",
                        actor="ai_shadow",
                        snapshot_json=json.dumps(data, ensure_ascii=False),
                        created_at=datetime.now(UTC),
                    )
                )
            await db.commit()
            changes = [[str(item_id), 2, "updated"], [str(item_id), 3, "updated"]]
            row = SimpleNamespace(
                metrics_json=json.dumps({"promotion": {"changes": changes}}),
            )
            return await _visible_changes(db, row)

    found = asyncio.run(run())
    # revision 2 changed only technical fields and is dropped; revision 3 changed two visible ones
    assert found == [("updated", "Решить задачи 1–3", ["описание", "срок"])]


@pytest.mark.parametrize(
    ("text", "reply", "expected"),
    [("Отмена!", 31, "cancelled"), ("Спасибо!", 31, "active"), ("Отмена!", None, "active")],
)
def test_terse_cancellation_requires_explicit_intent_and_item_reply(client, text, reply, expected):
    source(client, mid=31, text="По математике решить задачи 1–3", when=BASE)
    make_new(client)
    assert step(client, PackageProvider(cited=(31,))) == "completed"
    source(client, mid=32, reply=reply, text=text, when=BASE + timedelta(minutes=20))

    class CancelProvider(PackageProvider):
        async def complete(self, request):
            result = await super().complete(request)
            if request.prompt_version.startswith("cplus-extraction"):
                payload = json.loads(result.content)
                payload["proposals"][0]["action"] = "cancel"
                payload["proposals"][0]["description"] = "Решить задачи 1–3."
                result.content = json.dumps(payload)
            return result

    assert step(client, CancelProvider(cited=(31, 32), update_existing=True)) == "completed"

    async def inspect():
        async with AsyncSession(client.app.state.engine) as db:
            return (await db.scalar(select(CanonicalAcademicItem))).state

    assert asyncio.run(inspect()) == expected


def test_expired_release_preserves_pending_and_queued_packages_until_authorized(client):
    seed(client)
    make_new(client)

    async def run():
        now = datetime.now(UTC)
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal("0.20")
            route.release_budget_since = now - timedelta(hours=1)
            route.release_budget_until = now + timedelta(hours=1)
            route.release_budget_receipt = "a" * 64
            group_id = group.id
            await db.commit()
            return group_id

    group_id = asyncio.run(run())
    cfg = settings(ai_release_budget_required_groups=[str(group_id)])
    # Queue a package in the valid window without invoking the provider.
    assert asyncio.run(enqueue_next_package(client.app.state.engine, cfg)) == "queued"
    assert count(client, ShadowEvaluationRun) == 1
    assert set(states(client).values()) == {"pending"}

    async def expire():
        async with AsyncSession(client.app.state.engine) as db:
            route = await db.get(GroupAnalysisSettings, group_id)
            route.release_budget_until = datetime.now(UTC) - timedelta(seconds=1)
            await db.commit()

    asyncio.run(expire())
    provider = PackageProvider()
    assert step(client, provider, cfg) == "release_budget_window_closed"
    assert provider.requests == []
    assert set(states(client).values()) == {"pending"}
    assert count(client, ShadowEvaluationRun, ShadowEvaluationRun.state == "queued") == 1

    # No new package can be created while the release is closed.
    assert asyncio.run(enqueue_next_package(client.app.state.engine, cfg)) == "idle"
    assert count(client, ShadowEvaluationRun) == 1

    async def restore():
        async with AsyncSession(client.app.state.engine) as db:
            route = await db.get(GroupAnalysisSettings, group_id)
            route.release_budget_until = datetime.now(UTC) + timedelta(minutes=30)
            await db.commit()

    asyncio.run(restore())
    assert step(client, provider, cfg) == "completed"
    assert len(provider.requests) == 2
    assert set(states(client).values()) == {"completed"}


def test_unread_photo_in_funded_group_does_not_starve_later_text(client):
    seed(client)
    make_new(client)

    async def prepare():
        now = datetime.now(UTC)
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal("0.20")
            route.release_budget_since = now - timedelta(hours=1)
            route.release_budget_until = now + timedelta(hours=1)
            route.release_budget_receipt = "a" * 64
            raw = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            # Deliberately image-dependent: unlike a complete task caption,
            # this text has no actionable facts without reading the photo.
            raw.text = "Задание на фото, решить это к завтра"
            db.add(
                MessageAttachment(
                    raw_message_id=raw.id,
                    group_id=group.id,
                    source_revision=1,
                    kind="photo",
                    stable_file_id="unread-photo-31",
                    telegram_file_id="file31",
                    mime_type="image/jpeg",
                    processing_state="metadata_only",
                    active=True,
                    created_at=BASE,
                    delete_at=BASE + timedelta(days=30),
                )
            )
            group_id = group.id
            await db.commit()
            return group_id

    group_id = asyncio.run(prepare())
    config = settings(
        photo_reading_enabled=True,
        ai_release_budget_required_groups=[str(group_id)],
    )
    provider = PackageProvider(propose=False)
    assert step(client, provider, config) == "completed"
    assert len(provider.requests) == 2
    assert states(client) == {31: "pending", 32: "completed", 33: "completed"}
    # The unread image source was not passed off as analysed.
    assert step(client, provider, config) == "idle"
    assert len(provider.requests) == 2


def test_photo_caption_and_reply_chain_wait_together_but_unrelated_homework_progresses(client):
    seed(client)
    make_new(client)

    async def prepare():
        now = datetime.now(UTC)
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal("0.20")
            route.release_budget_since = now - timedelta(hours=1)
            route.release_budget_until = now + timedelta(hours=1)
            route.release_budget_receipt = "a" * 64
            photo = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            photo.text = "Сделать это с фотографии к завтра"
            reply = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 32))
            reply.reply_to_message_id = 31
            db.add(
                MessageAttachment(
                    raw_message_id=photo.id,
                    group_id=group.id,
                    source_revision=photo.revision,
                    kind="photo",
                    stable_file_id="caption-image-31",
                    telegram_file_id="photo31",
                    mime_type="image/jpeg",
                    processing_state="metadata_only",
                    active=True,
                    created_at=BASE,
                    delete_at=BASE + timedelta(days=30),
                )
            )
            ident = group.id
            await db.commit()
            return ident

    group_id = asyncio.run(prepare())
    config = settings(
        photo_reading_enabled=True,
        ai_release_budget_required_groups=[str(group_id)],
    )
    provider = PackageProvider(propose=False)
    assert step(client, provider, config) == "completed"
    assert set(provider.targets) == {33}
    assert states(client) == {31: "pending", 32: "pending", 33: "completed"}
    assert step(client, provider, config) == "idle"

    async def finish_photo():
        async with AsyncSession(client.app.state.engine) as db:
            photo = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            attachment = await db.scalar(
                select(MessageAttachment).where(MessageAttachment.raw_message_id == photo.id)
            )
            attachment.processing_state = "ready"
            attachment.photo_text = "Решить задачи 1–3"
            attachment.photo_summary = "Условие домашнего задания"
            await db.commit()

    asyncio.run(finish_photo())
    assert step(client, provider, config) == "completed"
    assert set(provider.targets) == {31, 32}
    assert set(states(client).values()) == {"completed"}


def test_text_reply_to_old_picture_keeps_its_full_source_chain(client):
    seed(client)
    make_new(client)

    async def prepare():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            rows = (
                await db.scalars(select(RawMessage).order_by(RawMessage.telegram_message_id))
            ).all()
            photo, reply, latest = rows
            photo.processing_state = "completed"
            reply.processing_state = "completed"
            reply.reply_to_message_id = photo.telegram_message_id
            latest.reply_to_message_id = reply.telegram_message_id
            latest.message_date = BASE + timedelta(minutes=50)
            latest.version_date = latest.message_date
            db.add(
                MessageAttachment(
                    raw_message_id=photo.id,
                    group_id=group.id,
                    source_revision=photo.revision,
                    kind="photo",
                    stable_file_id="old-picture-31",
                    telegram_file_id="picture31",
                    mime_type="image/jpeg",
                    processing_state="ready",
                    photo_text="На доске записано условие задач",
                    active=True,
                    created_at=BASE,
                    delete_at=BASE + timedelta(days=30),
                )
            )
            for mid in range(100, 130):
                db.add(
                    RawMessage(
                        group_id=group.id,
                        telegram_message_id=mid,
                        text=f"Промежуточное сообщение {mid}",
                        message_date=BASE + timedelta(minutes=5 + mid - 100),
                        version_date=BASE + timedelta(minutes=5 + mid - 100),
                        processing_state="completed",
                        imported=False,
                        delete_at=BASE + timedelta(days=30),
                    )
                )
            await db.commit()

    asyncio.run(prepare())
    provider = PackageProvider(propose=False)
    assert step(client, provider) == "completed"
    context = provider.requests[0].user_payload["messages"]
    by_id = {entry["telegram_message_id"]: entry for entry in context}
    assert {31, 32, 33} <= set(by_id)
    assert by_id[33]["reply_to_message_id"] == 32
    assert by_id[32]["reply_to_message_id"] == 31
    assert "условие задач" in by_id[31]["text"]
    assert states(client)[33] == "completed"


def test_production_package_runs_after_engine_and_release_windows_close(client):
    seed(client)
    make_new(client, budget="0")
    now = datetime.now(UTC)

    async def prepare():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal(".001")
            route.release_budget_since = now - timedelta(days=2)
            route.release_budget_until = now - timedelta(hours=1)
            route.release_budget_receipt = "a" * 64
            ident = group.id
            await db.commit()
            return ident

    group_id = asyncio.run(prepare())
    config = settings(
        new_engine_enabled_until=now - timedelta(minutes=5),
        new_engine_hourly_budget_usd=0,
        ai_schedule_enabled=True,
        ai_release_budget_required_groups=[str(group_id)],
        ai_production_groups=[str(group_id)],
    )
    provider = PackageProvider(propose=False)
    # 04:00 Moscow time: the old hourly pilot window is closed at this hour.
    overnight = (now + timedelta(days=1)).replace(hour=1, minute=0, second=0, microsecond=0)
    assert step(client, provider, config, now=overnight) == "completed"
    assert len(provider.requests) == 2
    assert set(states(client).values()) == {"completed"}


def test_owner_funded_pilot_runs_at_most_one_new_package_per_group_per_two_hours(client):
    seed(client)
    make_new(client)
    cfg = settings(owner_funded_pilot=True)
    # The sole group's offset is 00; subsequent windows stay aligned even
    # when inference finishes many minutes after the slot started.
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    first = PackageProvider()
    assert step(client, first, cfg, now) == "completed"
    assert len(first.requests) == 2

    async def slow_completion():
        async with AsyncSession(client.app.state.engine) as db:
            row = await db.scalar(select(ShadowEvaluationRun))
            row.completed_at = now + timedelta(minutes=8)
            await db.commit()

    asyncio.run(slow_completion())
    source(client, mid=34, text="по математике добавили задачу 4", when=BASE + timedelta(minutes=5))
    second = PackageProvider(cited=(34,), propose=False)
    # Restarting at minute 59 cannot create another run in the same slot.
    assert (
        step(client, second, settings(owner_funded_pilot=True), now + timedelta(minutes=59))
        == "idle"
    )
    assert second.requests == []
    assert count(client, ShadowEvaluationRun) == 1
    # The old completed_at gate must not skip the next two-hour slot.
    assert (
        step(client, second, settings(owner_funded_pilot=True), now + timedelta(hours=2, minutes=1))
        == "completed"
    )
    assert len(second.requests) == 2
    assert count(client, ShadowEvaluationRun) == 2
    assert set(states(client).values()) == {"completed"}


def test_sized_photo_package_keeps_all_target_image_facts_without_truncation():
    from uuid import uuid4

    from studgroup.analysis.contracts import SourceMessage
    from studgroup.analysis.image_contracts import ImageEvidence, ImageFact, VisualReading
    from studgroup.analysis.package_worker import plan_sized_package

    when = datetime(2026, 11, 12, tzinfo=UTC)
    messages = [
        SourceMessage(
            telegram_message_id=mid,
            revision=1,
            message_date=when + timedelta(minutes=mid),
            text=f"Фото задания {mid}",
        )
        for mid in (1, 2, 3)
    ]
    images = [
        ImageEvidence(
            attachment_id=uuid4(),
            telegram_message_id=mid,
            source_revision=1,
            context_sha256="a" * 64,
            state="ready",
            reading=VisualReading(
                summary="Снимок задания",
                extracted_text=f"Весь текст фото {mid}: " + "x" * 21000,
                complete=True,
                facts=[ImageFact(text=f"Важный факт из фото {mid}", certainty="confirmed")],
            ),
        )
        for mid in (1, 2, 3)
    ]
    package = plan_sized_package(
        messages,
        images,
        group_id=uuid4(),
        timezone="Europe/Moscow",
        target_ids=[1, 2, 3],
        source_revision=1,
        subject_catalog=None,
    )
    assert package.target_ids == (1, 2)
    assert [x.telegram_message_id for x in package.analysis_input.image_evidence] == [1, 2]
    assert all(
        item.reading == source.reading
        for item, source in zip(package.analysis_input.image_evidence, images, strict=False)
    )
    assert len(package.analysis_input.model_dump_json().encode()) <= 48000


def test_sized_photo_package_keeps_explicit_reply_ancestor_when_neighbours_are_huge():
    from uuid import uuid4

    from studgroup.analysis.contracts import SourceMessage
    from studgroup.analysis.package_worker import plan_sized_package

    when = datetime(2026, 11, 12, tzinfo=UTC)
    messages = [
        SourceMessage(
            telegram_message_id=1,
            revision=1,
            message_date=when,
            text="Исходное сообщение с указанием предмета",
        ),
        *[
            SourceMessage(
                telegram_message_id=mid,
                revision=1,
                message_date=when + timedelta(minutes=mid),
                text="Не относящийся к ответу длинный текст " + "х" * 8500,
            )
            for mid in range(2, 10)
        ],
        SourceMessage(
            telegram_message_id=10,
            revision=1,
            message_date=when + timedelta(minutes=10),
            text="Сделать упражнения к этому сообщению",
            reply_to_message_id=1,
        ),
    ]
    package = plan_sized_package(
        messages,
        [],
        group_id=uuid4(),
        timezone="Europe/Moscow",
        target_ids=[10],
        source_revision=1,
        subject_catalog=None,
    )
    assert package.target_ids == (10,)
    assert [x.telegram_message_id for x in package.analysis_input.messages] == [1, 10]


def test_owner_catchup_filter_is_opt_in_and_excludes_future_telegram_messages():
    from uuid import uuid4

    from sqlalchemy import select

    from studgroup.analysis.package_worker import _eligible

    when = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)
    cutoff = when - timedelta(minutes=10)
    group = Group(id=uuid4(), bot_added_at=when - timedelta(days=2))
    cfg = settings(
        owner_funded_pilot=True,
        ai_schedule_enabled=True,
        pilot_catchup_before=cutoff,
    )
    assert cfg.pilot_catchup_before == cutoff
    # Catch-up uses the explicit stored-source cutoff rather than the current
    # hourly wall-clock window; the bot-join and retention guards remain.
    sql = select(RawMessage).where(*_eligible(group, cfg, when, catchup_cutoff=cutoff))
    rendered = str(sql.compile(compile_kwargs={"literal_binds": True}))
    assert "raw_messages.live_received_at <=" in rendered
    assert "raw_messages.delete_at >" in rendered
    assert "raw_messages.message_date >=" in rendered
    assert str(cutoff.date()) in rendered


def test_oldest_package_first_prevents_low_uuid_group_from_starving_other_pilots():
    from uuid import UUID

    from studgroup.analysis.package_worker import oldest_package_first

    a = Group(id=UUID("00000000-0000-0000-0000-000000000001"))
    b = Group(id=UUID("00000000-0000-0000-0000-000000000002"))
    c = Group(id=UUID("00000000-0000-0000-0000-000000000003"))
    now = datetime(2026, 11, 12, 13, 0, tzinfo=UTC)
    groups = [(a, None), (b, None), (c, None)]
    last_runs = {a.id: now - timedelta(minutes=1), b.id: now - timedelta(hours=3)}
    ordered = oldest_package_first(groups, last_runs)
    assert [group.id for group, _route in ordered] == [c.id, b.id, a.id]
    # After c takes a turn, b is still the next group rather than a again.
    last_runs[c.id] = now
    ordered = oldest_package_first(groups, last_runs)
    assert [group.id for group, _route in ordered] == [b.id, a.id, c.id]


def test_owner_week_start_excludes_old_targets_in_catchup_and_hourly_windows():
    from uuid import uuid4

    from studgroup.analysis.package_worker import _eligible

    start = datetime(2026, 11, 6, 21, tzinfo=UTC)  # Nov 7 at 00:00 Moscow
    now = datetime(2026, 11, 12, 13, tzinfo=UTC)
    cfg = settings(
        owner_funded_pilot=True,
        pilot_catchup_since=start,
        pilot_catchup_before=now,
    )
    group = Group(id=uuid4(), bot_added_at=start - timedelta(days=1))

    for cutoff in (None, now):
        filters = _eligible(group, cfg, now, catchup_cutoff=cutoff)
        statement = select(RawMessage).where(*filters)
        rendered = str(statement.compile(compile_kwargs={"literal_binds": True}))
        assert "raw_messages.message_date >=" in rendered
        assert "2026-11-06 21:00:00" in rendered
        assert "raw_messages.delete_at >" in rendered
        if cutoff is not None:
            assert "raw_messages.live_received_at <=" in rendered


def test_catchup_batch_is_restricted_to_newest_moscow_day_before_package_split():
    from studgroup.analysis.package_worker import newest_day_candidates

    # 21:10 UTC belongs to Nov 12 Moscow, 20:59 UTC to Nov 11.
    rows = [
        RawMessage(message_date=datetime(2026, 11, 12, 9, 43, tzinfo=UTC)),
        RawMessage(message_date=datetime(2026, 11, 11, 21, 10, tzinfo=UTC)),
        RawMessage(message_date=datetime(2026, 11, 11, 20, 59, tzinfo=UTC)),
    ]
    assert newest_day_candidates(rows, "Europe/Moscow") == rows[:2]
    assert newest_day_candidates([], "Europe/Moscow") == []


def test_independent_homework_reply_advances_without_unread_photo_context(client):
    seed(client)
    make_new(client)

    async def prepare():
        now = datetime.now(UTC)
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal("0.20")
            route.release_budget_since = now - timedelta(hours=1)
            route.release_budget_until = now + timedelta(hours=1)
            route.release_budget_receipt = "a" * 64
            photo = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            photo.text = "Сделать это по фотографии"
            reply = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 32))
            reply.reply_to_message_id = photo.telegram_message_id
            reply.text = "По математике решить задачи 1–3 до пятницы, как самостоятельную работу"
            db.add(
                MessageAttachment(
                    raw_message_id=photo.id,
                    group_id=group.id,
                    source_revision=photo.revision,
                    kind="photo",
                    stable_file_id="pending-independent-picture-31",
                    telegram_file_id="pending31",
                    mime_type="image/jpeg",
                    processing_state="metadata_only",
                    active=True,
                    created_at=BASE,
                    delete_at=BASE + timedelta(days=30),
                )
            )
            ident = group.id
            await db.commit()
            return ident

    group_id = asyncio.run(prepare())
    cfg = settings(photo_reading_enabled=True, ai_release_budget_required_groups=[str(group_id)])
    provider = PackageProvider(propose=False)
    assert step(client, provider, cfg) == "completed"
    assert set(provider.targets) == {32, 33}
    context = provider.requests[0].user_payload["messages"]
    assert 31 not in {message["telegram_message_id"] for message in context}
    assert states(client) == {31: "pending", 32: "completed", 33: "completed"}


def test_image_reply_classifier_stays_fail_closed_for_deictic_text():
    from types import SimpleNamespace

    from studgroup.analysis.package_worker import _self_contained_academic_reply

    def case(text):
        return SimpleNamespace(reply_to_message_id=31, text=text)

    assert _self_contained_academic_reply(
        case("По математике решить задачи 1–3 до пятницы, самостоятельная работа")
    )
    assert not _self_contained_academic_reply(
        case("По математике решить эти задачи с фото, чтобы успеть до пятницы")
    )
    assert not _self_contained_academic_reply(case("Сделать это по математике"))


def test_independent_photo_caption_advances_without_unread_image_or_ocr_leak(client):
    seed(client)
    make_new(client)

    async def prepare():
        now = datetime.now(UTC)
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal("0.20")
            route.release_budget_since = now - timedelta(hours=1)
            route.release_budget_until = now + timedelta(hours=1)
            route.release_budget_receipt = "c" * 64
            photo = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            reply = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 32))
            photo.text = "По истории подготовить доклад о Петре I к пятнице"
            reply.reply_to_message_id = photo.telegram_message_id
            reply.text = "Вот эти номера с фотографии нужно сделать к завтра"
            db.add(
                MessageAttachment(
                    raw_message_id=photo.id,
                    group_id=group.id,
                    source_revision=photo.revision,
                    kind="photo",
                    stable_file_id="pending-independent-caption-31",
                    telegram_file_id="pending-caption31",
                    mime_type="image/jpeg",
                    processing_state="metadata_only",
                    photo_summary="UNVERIFIED_IMAGE_SUMMARY",
                    photo_text="UNVERIFIED_IMAGE_OCR",
                    active=True,
                    created_at=BASE,
                    delete_at=BASE + timedelta(days=30),
                )
            )
            ident = group.id
            await db.commit()
            return ident

    group_id = asyncio.run(prepare())
    cfg = settings(photo_reading_enabled=True, ai_release_budget_required_groups=[str(group_id)])
    provider = PackageProvider(propose=False)
    assert step(client, provider, cfg) == "completed"
    assert set(provider.targets) == {31, 33}
    assert states(client) == {31: "completed", 32: "pending", 33: "completed"}
    contexts = [item for request in provider.requests for item in request.user_payload["messages"]]
    assert any(item["telegram_message_id"] == 31 for item in contexts)
    assert all("UNVERIFIED_IMAGE" not in str(item) for item in contexts)


def test_photo_text_independence_accepts_subject_headings_but_not_deictic_captions():
    from types import SimpleNamespace

    from studgroup.analysis.package_worker import _self_contained_academic_reply

    def caption(text):
        return SimpleNamespace(reply_to_message_id=None, text=text)

    assert _self_contained_academic_reply(
        caption("История: подготовить доклад о Петре I к пятнице")
    )
    assert _self_contained_academic_reply(caption("По математике решить задачи 1–3 до пятницы"))
    assert not _self_contained_academic_reply(
        caption("По математике решить эти задачи с фотографии к пятнице")
    )
    assert not _self_contained_academic_reply(caption("Сделать это к завтра"))
    assert not _self_contained_academic_reply(caption("Задание на фото"))


def test_caption_card_is_updated_after_later_image_read_without_duplicate(client):
    seed(client)
    make_new(client)

    async def prepare():
        now = datetime.now(UTC)
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal("0.20")
            route.release_budget_since = now - timedelta(hours=1)
            route.release_budget_until = now + timedelta(hours=1)
            route.release_budget_receipt = "d" * 64
            photo = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            photo.text = "По математике решить задачи 1–3 к пятнице"
            db.add(
                MessageAttachment(
                    raw_message_id=photo.id,
                    group_id=group.id,
                    source_revision=photo.revision,
                    kind="photo",
                    stable_file_id="caption-later-photo-31",
                    telegram_file_id="later31",
                    mime_type="image/jpeg",
                    processing_state="metadata_only",
                    active=True,
                    created_at=BASE,
                    delete_at=BASE + timedelta(days=30),
                )
            )
            ident = group.id
            await db.commit()
            return ident

    group_id = asyncio.run(prepare())
    cfg = settings(photo_reading_enabled=True, ai_release_budget_required_groups=[str(group_id)])
    first = PackageProvider()
    assert step(client, first, cfg) == "completed"
    assert count(client, Homework) == 1

    async def ready_and_reopen():
        async with AsyncSession(client.app.state.engine) as db:
            photo = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            image = await db.scalar(
                select(MessageAttachment).where(MessageAttachment.raw_message_id == photo.id)
            )
            image.processing_state = "ready"
            image.photo_summary = "Упражнения 1–4"
            image.photo_text = "Решить задачи 1–4"
            photo.processing_state = "pending"
            photo.analysis_generation += 1
            await db.commit()

    asyncio.run(ready_and_reopen())
    second = PackageProvider(update_existing=True)
    assert step(client, second, cfg) == "completed"
    assert count(client, Homework) == 1
    assert len(second.requests) == 2
    assert any("Упражнения 1–4" in str(request.user_payload) for request in second.requests)


def test_failed_image_does_not_release_dependent_text_or_unverified_ocr(client):
    seed(client)
    make_new(client)

    async def prepare():
        now = datetime.now(UTC)
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            route = await db.get(GroupAnalysisSettings, group.id)
            route.release_budget_usd = Decimal("0.20")
            route.release_budget_since = now - timedelta(hours=1)
            route.release_budget_until = now + timedelta(hours=1)
            route.release_budget_receipt = "e" * 64
            photo = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 31))
            reply = await db.scalar(select(RawMessage).where(RawMessage.telegram_message_id == 32))
            photo.text = "Сделать это к завтра, все подробности на фото"
            reply.reply_to_message_id = photo.telegram_message_id
            reply.text = "По истории подготовить доклад о Петре I к пятнице"
            db.add(
                MessageAttachment(
                    raw_message_id=photo.id,
                    group_id=group.id,
                    source_revision=photo.revision,
                    kind="photo",
                    stable_file_id="failed-image-dependent-caption",
                    telegram_file_id="failed-caption",
                    mime_type="image/jpeg",
                    processing_state="failed",
                    photo_summary="UNVERIFIED_FAILED_PHOTO_SUMMARY",
                    photo_text="UNVERIFIED_FAILED_PHOTO_OCR",
                    active=True,
                    created_at=BASE,
                    delete_at=BASE + timedelta(days=30),
                )
            )
            ident = group.id
            await db.commit()
            return ident

    group_id = asyncio.run(prepare())
    cfg = settings(photo_reading_enabled=True, ai_release_budget_required_groups=[str(group_id)])
    provider = PackageProvider(propose=False)
    assert step(client, provider, cfg) == "completed"
    assert set(provider.targets) == {32, 33}
    assert states(client) == {31: "pending", 32: "completed", 33: "completed"}
    assert all("UNVERIFIED_FAILED_PHOTO" not in str(req.user_payload) for req in provider.requests)


def test_catchup_small_tail_uses_two_hour_slot_not_minute_loop(client):
    seed(client)
    make_new(client)
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    cfg = settings(
        owner_funded_pilot=True,
        pilot_catchup_before=now,
    )
    provider = PackageProvider(propose=False)
    assert step(client, provider, cfg, now) == "completed"
    assert len(provider.targets) == 3
    source(client, mid=34, text="Еще одно сообщение", when=BASE + timedelta(minutes=5))
    next_provider = PackageProvider(propose=False)
    assert step(client, next_provider, cfg, now + timedelta(minutes=2)) == "idle"
    assert not next_provider.requests
    assert states(client)[34] == "pending"
    assert step(client, next_provider, cfg, now + timedelta(hours=2)) == "completed"
    assert next_provider.targets == [34]


def test_catchup_coalesces_small_days_into_one_large_package(client):
    seed(client, offsets=tuple(range(12)))
    make_new(client)
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

    async def prepare():
        async with AsyncSession(client.app.state.engine) as db:
            group = await db.scalar(select(Group).where(Group.telegram_chat_id == -1001))
            group.bot_added_at = now - timedelta(days=3)
            rows = (await db.scalars(select(RawMessage))).all()
            for row in rows:
                day = 1 if row.telegram_message_id < 37 else 0
                row.message_date = now - timedelta(days=day, hours=4)
                row.live_received_at = row.message_date
            await db.commit()

    asyncio.run(prepare())
    cfg = settings(owner_funded_pilot=True, pilot_catchup_before=now)
    provider = PackageProvider(propose=False)
    assert step(client, provider, cfg, now) == "completed"
    assert len(provider.targets) == 12
    assert count(client, ShadowEvaluationRun) == 1


def test_catchup_checks_actual_size_after_evidence_planning(client, monkeypatch):
    from studgroup.analysis import package_worker

    seed(client)
    make_new(client)
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    cfg = settings(owner_funded_pilot=True, pilot_catchup_before=now)
    assert step(client, PackageProvider(propose=False), cfg, now) == "completed"
    for index in range(12):
        source(
            client,
            mid=100 + index,
            text=f"Сообщение {index}",
            when=BASE + timedelta(minutes=10 + index),
        )

    original = package_worker.plan_sized_package

    def shrink(*args, **kwargs):
        kwargs["target_ids"] = kwargs["target_ids"][:2]
        return original(*args, **kwargs)

    monkeypatch.setattr(package_worker, "plan_sized_package", shrink)
    provider = PackageProvider(propose=False)
    assert step(client, provider, cfg, now + timedelta(minutes=2)) == "idle"
    assert not provider.requests
    assert count(client, ShadowEvaluationRun) == 1
    assert all(states(client)[100 + index] == "pending" for index in range(12))
