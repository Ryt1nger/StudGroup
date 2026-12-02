"""Group-scoped homework reads and revision-protected personal completion."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from studgroup import subgroups
from studgroup.academic_deadlines import items as deadline_items
from studgroup.api import (
    ApiError,
    active_group,
    cached_request_context,
    database,
    edit_permissions,
    schedule_data,
)
from studgroup.lesson_archive import lesson_cutoff, today_lesson_cutoffs
from studgroup.materials import links
from studgroup.models import (
    AcademicDeadline,
    CanonicalItemEvidence,
    CanonicalProjectionLink,
    Group,
    Homework,
    Membership,
    MessageAttachment,
    PersonalCompletion,
    RawMessage,
    ScheduleException,
    SchedulePattern,
    Subgroup,
    WebSession,
)
from studgroup.pagination import decode_cursor, encode_cursor
from studgroup.process_control import schedule_view_enabled
from studgroup.schedule import next_lesson
from studgroup.security import token_hash
from studgroup.student_cards import enrich_homework, enrich_homework_batch

router = APIRouter(prefix="/v1")
Database = Annotated[AsyncSession, Depends(database)]
CurrentGroup = Annotated[Group, Depends(active_group)]


# Changed cards stay on Today for five hours; cards created inside the window count as new.
CHANGED_WINDOW = timedelta(hours=5)


def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


async def user_id(db, authorization):
    if context := cached_request_context(db, authorization):
        return context["credential"].user_id
    session = await db.get(WebSession, token_hash(authorization[7:]))
    return session.user_id


async def representation(db, row, user, now, context=None):
    if context is None:
        completed = await db.scalar(
            select(PersonalCompletion).where(
                PersonalCompletion.homework_id == row.id, PersonalCompletion.user_id == user
            )
        )
        group = await db.get(Group, row.group_id)
        enrichment = await enrich_homework(db, group, row, now)
        membership = await subgroups.membership(db, row.group_id, user)
        subgroup = await subgroups.label(db, row.subgroup_id)
        permissions = await edit_permissions(db, row.group_id, user)
    else:
        completed = context["completions"].get(row.id)
        enrichment = context["enrichments"][row.id]
        membership = context["membership"]
        subgroup = context["subgroups"].get(row.subgroup_id)
        permissions = context["permissions"]
    from studgroup.support_session import context as support_context
    from studgroup.support_session import editing

    support = support_context(db)
    if support:
        permissions = ["homework.edit"] if editing(db, row.group_id) else []
    source_detail = enrichment["sources"][0]
    verification_state = row.verification_state
    if verification_state in {"needs_clarification", "inferred"} and (
        membership is None or membership.role not in {"headman", "deputy"}
    ):
        verification_state = "from_group_message"
    source = {key: source_detail[key] for key in ("kind", "imported", "availability")}
    return {
        "id": row.id,
        "materials": enrichment["materials"],
        "type": "homework",
        "card_kind": enrichment["card_kind"],
        "title": row.title,
        "subject": {"id": row.subject_id, "name": row.subject_name},
        "subgroup": subgroup,
        "confirmed_subject": enrichment["confirmed_subject"],
        "summary": row.description,
        "description": row.description,
        "deadline": {
            "state": "known" if row.deadline_at else "unknown",
            "at": utc(row.deadline_at) if row.deadline_at else None,
            "date_only": row.deadline_date_only,
            "certainty": enrichment["deadline_certainty"],
            "origin": enrichment["deadline_origin"],
            "label": enrichment["deadline_label"],
        },
        "status": row.status,
        "urgency": row.urgency,
        "visibility": "group",
        "verification_state": verification_state,
        "revision": row.revision,
        "source": source,
        "source_detail": source_detail,
        "sources": enrichment["sources"],
        "updates": enrichment["updates"],
        "processing": {"state": "none", "retry_after_seconds": None},
        "cancelled_at": utc(row.cancelled_at) if row.cancelled_at else None,
        "significant_update": row.significant_updated_at is not None,
        "significant_updated_at": utc(row.significant_updated_at)
        if row.significant_updated_at
        else None,
        "my_state": {
            "completion": "completed" if completed and completed.completed_at else "pending",
            "completed_at": utc(completed.completed_at)
            if completed and completed.completed_at
            else None,
            "completed_revision": completed.completed_revision if completed else None,
        },
        "created_at": utc(row.created_at),
        "updated_at": utc(row.updated_at),
        "generated_at": now,
        "permissions": [
            "homework.read",
            *([] if support and support["mode"] == "view" else ["homework.completion.write"]),
            *permissions,
        ],
    }


async def representation_context(db, group, rows, user, member, now):
    """Load list-card dependencies in fixed set-based queries."""
    row_ids = [row.id for row in rows]
    completions = (
        await db.scalars(
            select(PersonalCompletion).where(
                PersonalCompletion.user_id == user,
                PersonalCompletion.homework_id.in_(row_ids),
            )
        )
    ).all()
    subgroup_ids = {row.subgroup_id for row in rows if row.subgroup_id is not None}
    subgroup_rows = (
        (await db.scalars(select(Subgroup).where(Subgroup.id.in_(subgroup_ids)))).all()
        if subgroup_ids
        else []
    )
    return {
        "completions": {row.homework_id: row for row in completions},
        "enrichments": await enrich_homework_batch(db, group, rows, now),
        "membership": member,
        "subgroups": {row.id: {"id": row.id, "name": row.name} for row in subgroup_rows},
        "permissions": (
            ["homework.edit", "homework.material.write"]
            if member is not None and member.role in {"headman", "deputy"}
            else []
        ),
    }


async def find_card(db, group, homework_id, *, lock=False):
    query = select(Homework).where(Homework.id == homework_id, Homework.group_id == group.id)
    if lock:
        query = query.with_for_update()
    row = await db.scalar(query)
    if row is None:
        raise ApiError("not_found", "Задание не найдено", 404)
    if utc(row.delete_at) <= datetime.now(UTC):
        raise ApiError("gone", "Эти данные больше не хранятся", 410)
    if row.status not in {"published", "needs_clarification", "completed", "cancelled"}:
        raise ApiError("not_found", "Задание не найдено", 404)
    return row


async def completed_lesson_bindings(db, group, now):
    """Matching subject/subgroup pairs whose last scheduled lesson has finished today."""
    cutoffs = await today_lesson_cutoffs(db, group, now)
    if not cutoffs:
        return []
    identities = (
        await db.execute(
            select(Homework.subject_name, Homework.subgroup_id)
            .where(Homework.group_id == group.id)
            .distinct()
        )
    ).all()
    return [
        (subject, subgroup_id)
        for subject, subgroup_id in identities
        if (end := lesson_cutoff(subject, subgroup_id, cutoffs)) is not None and end <= now
    ]


def archived_condition(now, timezone, completed_lessons=()):
    day = now.astimezone(ZoneInfo(timezone)).date()
    start = datetime.combine(day, time.min, ZoneInfo(timezone)).astimezone(UTC)
    next_day = datetime.combine(day + timedelta(days=1), time.min, ZoneInfo(timezone)).astimezone(
        UTC
    )
    completed_today = [
        and_(
            Homework.deadline_date_only.is_(True),
            Homework.deadline_at >= start,
            Homework.deadline_at < next_day,
            Homework.subject_name == subject,
            Homework.subgroup_id == subgroup_id,
        )
        for subject, subgroup_id in completed_lessons
    ]
    return or_(
        Homework.status == "cancelled",
        *completed_today,
        and_(
            Homework.deadline_at.is_not(None),
            Homework.deadline_date_only.is_(True),
            Homework.deadline_at < start,
        ),
        and_(
            Homework.deadline_at.is_not(None),
            Homework.deadline_date_only.is_(False),
            Homework.deadline_at <= now,
        ),
        and_(
            Homework.deadline_at.is_(None),
            func.coalesce(
                Homework.source_message_at,
                select(RawMessage.message_date)
                .where(RawMessage.id == Homework.raw_message_id)
                .scalar_subquery(),
                Homework.created_at,
            )
            < now - timedelta(days=7),
        ),
    )


@router.get("/homework")
async def homework_list(
    group: CurrentGroup,
    db: Database,
    authorization: str = Header(),
    filter: Literal["all", "today", "week", "mine", "archive", "review"] = "all",
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=2048),
):
    generated = datetime.now(UTC)
    selected_at = generated
    after = None
    if cursor is not None:
        selected_at, created, last_id = decode_cursor(
            cursor, group.id, filter, generated, authorization
        )
        after = or_(
            Homework.created_at > created,
            and_(Homework.created_at == created, Homework.id > last_id),
        )
    user = await user_id(db, authorization)
    member = await subgroups.membership(db, group.id, user)
    # The review queue (cards the editors must look at) exists only for headman and deputy.
    editor = bool(member and member.role in {"headman", "deputy"})
    if filter == "review" and not editor:
        raise ApiError("permission_denied", "Очередь проверки доступна старосте и помощнику", 403)
    query = (
        select(Homework)
        .outerjoin(
            PersonalCompletion,
            and_(
                PersonalCompletion.homework_id == Homework.id,
                PersonalCompletion.user_id == user,
            ),
        )
        .where(
            Homework.group_id == group.id,
            Homework.status.in_(["published", "needs_clarification", "completed", "cancelled"]),
            Homework.delete_at > generated,
            Homework.created_at <= selected_at,
            subgroups.visible(Homework.subgroup_id, await subgroups.hidden_for_member(db, member)),
        )
    )
    archived = archived_condition(
        generated, group.timezone, await completed_lesson_bindings(db, group, generated)
    )
    # SQL comparisons to NULL must not make an unknown deadline disappear.
    active = and_(
        Homework.status != "cancelled",
        ~archived,
    )
    # Needs a look from an editor: the AI could not settle the card (status or verification).
    needs_review = or_(
        Homework.status == "needs_clarification",
        Homework.verification_state == "needs_clarification",
    )
    query = query.where(archived if filter == "archive" else active)
    if filter == "review":
        query = query.where(needs_review)
    if filter == "mine":
        query = query.where(
            PersonalCompletion.completed_at.is_not(None), Homework.status != "cancelled"
        )
    elif filter in {"today", "week"}:
        day = selected_at.astimezone(ZoneInfo(group.timezone)).date()
        start_day = day if filter == "today" else day - timedelta(days=day.weekday())
        start = datetime.combine(start_day, time.min, ZoneInfo(group.timezone)).astimezone(UTC)
        end = datetime.combine(
            start_day + timedelta(days=1 if filter == "today" else 7),
            time.min,
            ZoneInfo(group.timezone),
        ).astimezone(UTC)
        deadlines = and_(Homework.deadline_at >= start, Homework.deadline_at < end)
        query = query.where(
            PersonalCompletion.completed_at.is_(None), Homework.status != "cancelled", deadlines
        )
    if after is not None:
        query = query.where(after)
    rows = (
        await db.scalars(query.order_by(Homework.created_at, Homework.id).limit(limit + 1))
    ).all()
    selected_rows = rows[:limit]
    context = await representation_context(db, group, selected_rows, user, member, generated)
    items = []
    for row in selected_rows:
        card = await representation(db, row, user, generated, context)
        for detail_field in (
            "description",
            "source_detail",
            "sources",
            "updates",
            "generated_at",
            "permissions",
        ):
            card.pop(detail_field)
        items.append(card)
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(
            group.id, filter, selected_at, utc(last.created_at), last.id, authorization
        )
    pending = await db.scalar(
        select(RawMessage.id)
        .where(RawMessage.group_id == group.id, RawMessage.processing_state == "pending")
        .limit(1)
    )
    response = {
        "server_time": selected_at,
        "generated_at": generated,
        "group_timezone": group.timezone,
        "freshness": {"last_successful_sync_at": generated, "stale": False},
        "processing": {
            "state": "updating" if pending else "idle",
            "retry_after_seconds": 10 if pending else None,
        },
        "items": items,
        "next_cursor": next_cursor,
    }
    if editor:
        # Lets the client show the review tab only while there is something to review.
        response["review_count"] = await db.scalar(
            select(func.count())
            .select_from(Homework)
            .where(
                Homework.group_id == group.id,
                Homework.status.in_(["published", "needs_clarification"]),
                Homework.delete_at > generated,
                active,
                needs_review,
            )
        )
    return response


@router.get("/homework/{homework_id}")
async def detail(
    homework_id: UUID, group: CurrentGroup, db: Database, authorization: str = Header()
):
    row = await find_card(db, group, homework_id)
    user = await user_id(db, authorization)
    if row.subgroup_id in await subgroups.hidden(db, group.id, user):
        raise ApiError("not_found", "Задание не найдено", 404)  # another subgroup's card
    return await representation(db, row, user, datetime.now(UTC))


async def ensure_visible(db, group, row, user):
    if row.subgroup_id in await subgroups.hidden(db, group.id, user):
        raise ApiError("not_found", "Задание не найдено", 404)


@router.get("/attachments/{attachment_id}/image")
async def attachment_image(
    attachment_id: UUID,
    group: CurrentGroup,
    db: Database,
    request: Request,
    authorization: str = Header(),
):
    """The photo of a card, fetched from Telegram on demand; only for members of its own group."""
    from studgroup.analysis.photo_reading import download_telegram_file, sniff_mime

    row = await db.scalar(
        select(MessageAttachment).where(
            MessageAttachment.id == attachment_id,
            MessageAttachment.group_id == group.id,
            MessageAttachment.kind == "photo",
            MessageAttachment.active.is_(True),
            MessageAttachment.delete_at > datetime.now(UTC),
        )
    )
    if row is None:
        raise ApiError("not_found", "Фото не найдено", 404)
    hidden = await subgroups.hidden(db, group.id, await user_id(db, authorization))
    if hidden:
        audiences = set(
            (
                await db.scalars(
                    select(Homework.subgroup_id).where(
                        Homework.raw_message_id == row.raw_message_id
                    )
                )
            ).all()
        )
        audiences.update(
            (
                await db.scalars(
                    select(AcademicDeadline.subgroup_id).where(
                        AcademicDeadline.raw_message_id == row.raw_message_id
                    )
                )
            ).all()
        )
        links = (
            await db.execute(
                select(CanonicalProjectionLink.entity_type, CanonicalProjectionLink.entity_id)
                .join(
                    CanonicalItemEvidence,
                    CanonicalItemEvidence.item_id == CanonicalProjectionLink.item_id,
                )
                .where(CanonicalItemEvidence.raw_message_id == row.raw_message_id)
            )
        ).all()
        homework_ids = [entity_id for kind, entity_id in links if kind == "homework"]
        deadline_ids = [entity_id for kind, entity_id in links if kind == "deadline"]
        if homework_ids:
            audiences.update(
                (
                    await db.scalars(
                        select(Homework.subgroup_id).where(Homework.id.in_(homework_ids))
                    )
                ).all()
            )
        if deadline_ids:
            audiences.update(
                (
                    await db.scalars(
                        select(AcademicDeadline.subgroup_id).where(
                            AcademicDeadline.id.in_(deadline_ids)
                        )
                    )
                ).all()
            )
        if audiences and all(audience in hidden for audience in audiences):
            raise ApiError("not_found", "Фото не найдено", 404)
    image = await download_telegram_file(
        request.app.state.settings.telegram_bot_token, row.telegram_file_id
    )
    mime = sniff_mime(image) if image else None
    if mime is None:
        raise ApiError("photo_unavailable", "Фото сейчас недоступно", 503)
    return Response(
        content=image,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


class CompletionBody(BaseModel):
    completed: bool
    expected_revision: int = Field(ge=1)


@router.put("/homework/{homework_id}/completion")
async def completion(
    homework_id: UUID,
    body: CompletionBody,
    group: CurrentGroup,
    db: Database,
    authorization: str = Header(),
):
    row = await find_card(db, group, homework_id, lock=True)
    if row.revision != body.expected_revision:
        raise ApiError("revision_conflict", "Данные задания изменились. Обновите карточку", 409)
    user = await user_id(db, authorization)
    await ensure_visible(db, group, row, user)
    mark = await db.scalar(
        select(PersonalCompletion).where(
            PersonalCompletion.homework_id == row.id, PersonalCompletion.user_id == user
        )
    )
    if mark is None:
        mark = PersonalCompletion(homework_id=row.id, user_id=user)
        db.add(mark)
    if body.completed:
        if mark.completed_at is None or mark.completed_revision != row.revision:
            mark.completed_at = datetime.now(UTC)
        mark.completed_revision = row.revision
    else:
        mark.completed_at = None
        mark.completed_revision = None
    await db.flush()
    result = await representation(db, row, user, datetime.now(UTC))
    await db.commit()
    return result


@router.get("/lessons/{lesson_id}/subject")
async def lesson_subject(
    lesson_id: str,
    group: CurrentGroup,
    db: Database,
    request: Request,
    authorization: str = Header(),
):
    user = await user_id(db, authorization)
    member = await subgroups.membership(db, group.id, user)
    hidden = await subgroups.hidden_for_member(db, member)
    view_enabled = bool(
        group.academic_group_code and await schedule_view_enabled(db, request.app.state.settings)
    )
    if lesson_id.startswith("ranepa:") and view_enabled:
        from studgroup.ranepa_personal import (
            personal_with_group_fallback,
            schedule_with_group_fallback,
        )

        try:
            lesson_day = date.fromisoformat(lesson_id.split(":", 2)[1])
        except (ValueError, IndexError):
            raise ApiError("not_found", "Пара не найдена", 404) from None
        personal = await personal_with_group_fallback(
            db, group.id, user, lesson_day, lesson_day
        )
        published = await schedule_data(lesson_day, lesson_day, group, db)
        published["lessons"] = subgroups.visible_lessons(published["lessons"], hidden)
        calendar = schedule_with_group_fallback(personal, published, group)
        lesson = next((item for item in calendar["lessons"] if item["id"] == lesson_id), None)
        if lesson is None:
            raise ApiError("not_found", "Пара не найдена", 404)
    else:
        try:
            pattern_id, day_text = lesson_id.split(":", 1)
            pattern_id = UUID(pattern_id)
            lesson_day = date.fromisoformat(day_text)
        except (ValueError, TypeError):
            raise ApiError("not_found", "Пара не найдена", 404) from None
        pattern = await db.get(SchedulePattern, pattern_id)
        if pattern is None or pattern.group_id != group.id:
            raise ApiError("not_found", "Пара не найдена", 404)
        exception = await db.scalar(
            select(ScheduleException).where(
                ScheduleException.group_id == group.id,
                ScheduleException.pattern_id == pattern.id,
                ScheduleException.occurrence_date == lesson_day,
            )
        )
        if exception:
            lesson_day = utc(exception.starts_at).astimezone(ZoneInfo(group.timezone)).date()
        calendar = await schedule_data(lesson_day, lesson_day, group, db)
        if view_enabled:
            from studgroup.ranepa_personal import (
                personal_with_group_fallback,
                schedule_with_group_fallback,
            )

            calendar["lessons"] = subgroups.visible_lessons(calendar["lessons"], hidden)
            personal = await personal_with_group_fallback(
                db, group.id, user, lesson_day, lesson_day
            )
            calendar = schedule_with_group_fallback(personal, calendar, group)
        lesson = next((item for item in calendar["lessons"] if item["id"] == lesson_id), None)
        if lesson is None:
            raise ApiError("not_found", "Пара не найдена", 404)
    now = datetime.now(UTC)
    starts = datetime.fromisoformat(lesson["starts_at"])
    if lesson.get("subgroup_id") in {str(value) for value in hidden}:
        raise ApiError("not_found", "Пара не найдена", 404)
    rows = (
        await db.scalars(
            select(Homework).where(
                Homework.group_id == group.id,
                Homework.status.in_(["published", "needs_clarification"]),
                Homework.delete_at > now,
                subgroups.visible(Homework.subgroup_id, hidden),
                ~archived_condition(
                    now, group.timezone, await completed_lesson_bindings(db, group, now)
                ),
            )
        )
    ).all()

    def normalize(name):
        return " ".join(name.casefold().replace("ё", "е").split())

    candidates = [
        row
        for row in rows
        if normalize(row.subject_name) == normalize(lesson["subject"])
        and row.subgroup_id not in hidden
    ]
    raw_ids = {row.raw_message_id for row in candidates if row.raw_message_id}
    raw_rows = (
        (
            await db.scalars(
                select(RawMessage).where(
                    RawMessage.id.in_(raw_ids), RawMessage.group_id == group.id
                )
            )
        ).all()
        if raw_ids
        else []
    )
    raw_by_id = {raw.id: raw for raw in raw_rows}
    matching = []
    for row in candidates:
        raw = raw_by_id.get(row.raw_message_id)
        if utc(raw.message_date if raw else row.created_at) > starts:
            continue
        if (
            row.deadline_at
            and utc(row.deadline_at).astimezone(ZoneInfo(group.timezone)).date() > lesson_day
        ):
            continue
        matching.append(row)
    matching.sort(
        key=lambda row: (
            utc(row.deadline_at) if row.deadline_at else datetime.max.replace(tzinfo=UTC),
            str(row.id),
        )
    )
    selected = matching[:100]
    context = await representation_context(db, group, selected, user, member, now)
    events = await deadline_items(db, group, now, subject=lesson["subject"], hidden=hidden)
    return {
        "generated_at": now,
        "group_timezone": group.timezone,
        "lesson": lesson,
        "homework": [await representation(db, row, user, now, context) for row in selected],
        "homework_total": len(matching),
        "events_state": "ready",
        "events": events,
        "materials_state": "ready",
        "materials": await links(
            db, group.id, [f"h:{r.id}" for r in matching] + [f"e:{r['id']}" for r in events]
        ),
    }


@router.get("/today")
async def today(
    group: CurrentGroup,
    db: Database,
    request: Request,
    authorization: str = Header(),
    day: Literal["today", "tomorrow"] = "today",
):
    now = datetime.now(UTC)
    current_date = now.astimezone(ZoneInfo(group.timezone)).date()
    selected_date = current_date + timedelta(days=day == "tomorrow")
    user = await user_id(db, authorization)
    member = await subgroups.membership(db, group.id, user)
    hidden = await subgroups.hidden_for_member(db, member)
    rows = (
        await db.scalars(
            select(Homework).where(
                Homework.group_id == group.id,
                Homework.status.in_(["published", "needs_clarification"]),
                Homework.delete_at > now,
                ~archived_condition(
                    now, group.timezone, await completed_lesson_bindings(db, group, now)
                ),
                subgroups.visible(Homework.subgroup_id, hidden),
            )
        )
    ).all()
    # Choose which rows will actually be displayed *before* enriching them.
    # Enrichment performs several sequential SQL queries per card, so expanding
    # every eligible row makes a remote Supabase database unnecessarily slow.
    bucket_rows = {"due_today": [], "upcoming": [], "new_or_changed": []}
    upcoming = []
    for row in rows:
        deadline = utc(row.deadline_at) if row.deadline_at else None
        due = deadline.astimezone(ZoneInfo(group.timezone)).date() if deadline else None
        if day == "tomorrow" and due != selected_date:
            continue
        if due == selected_date:
            bucket_rows["due_today"].append(row)
        elif (
            row.revision > 1
            and row.significant_updated_at
            and utc(row.significant_updated_at) > utc(row.created_at)
            and utc(row.created_at) < now - CHANGED_WINDOW
            and utc(row.significant_updated_at) >= now - CHANGED_WINDOW
        ):
            bucket_rows["new_or_changed"].append(row)
        elif deadline and deadline <= now + timedelta(days=7):
            upcoming.append(row)
    # Only three upcoming cards can appear. Preserve the original stable
    # ordering for equal deadlines, including the original database row order.
    bucket_rows["upcoming"] = sorted(upcoming, key=lambda row: utc(row.deadline_at))[:3]

    selected = list(
        dict.fromkeys(row.id for selected_rows in bucket_rows.values() for row in selected_rows)
    )
    selected_by_id = {
        row.id: row for selected_rows in bucket_rows.values() for row in selected_rows
    }
    context = await representation_context(
        db, group, [selected_by_id[ident] for ident in selected], user, member, now
    )
    buckets = {"due_today": [], "upcoming": [], "new_or_changed": []}
    for kind, selected_rows in bucket_rows.items():
        for row in selected_rows:
            card = await representation(db, row, user, now, context)
            # Undated completed edits must not reappear in the update feed.
            if card["my_state"]["completion"] == "completed" and row.deadline_at is None:
                continue
            buckets[kind].append(card)
        buckets[kind].sort(
            key=lambda card: (
                card["deadline"]["at"] or datetime.max.replace(tzinfo=UTC),
                str(card["id"]),
            )
        )
    sections = [{"kind": kind, "items": cards} for kind, cards in buckets.items() if cards]
    pending = await db.scalar(
        select(RawMessage.id)
        .where(RawMessage.group_id == group.id, RawMessage.processing_state == "pending")
        .limit(1)
    )
    personal_enabled = bool(
        group.academic_group_code and await schedule_view_enabled(db, request.app.state.settings)
    )
    end_date = selected_date if day == "tomorrow" else current_date + timedelta(days=31)
    published = await schedule_data(selected_date, end_date, group, db)
    # Preserve the legacy editor calendar's subgroup visibility until the
    # verified public snapshot is connected as the group-wide input.
    published["lessons"] = subgroups.visible_lessons(published["lessons"], hidden)
    coverage = await db.scalar(
        select(SchedulePattern.id)
        .where(
            SchedulePattern.group_id == group.id,
            SchedulePattern.valid_from <= selected_date,
            SchedulePattern.valid_until >= selected_date,
            subgroups.visible(SchedulePattern.subgroup_id, hidden),
        )
        .limit(1)
    )
    published_covered = coverage is not None
    if personal_enabled:
        from studgroup.ranepa_personal import (
            personal_with_group_fallback,
            schedule_with_group_fallback,
        )

        personal = await personal_with_group_fallback(db, group.id, user, selected_date, end_date)
        selected_personal = await personal_with_group_fallback(
            db, group.id, user, selected_date, selected_date
        )
        calendar = schedule_with_group_fallback(personal, published, group)
        covered = (
            selected_personal["complete"] or published_covered or bool(selected_personal["lessons"])
        )
        last_success = personal["last_success_at"] or (now if published_covered else None)
    else:
        calendar = published
        covered = published_covered
        last_success = now
    selected_lessons = [
        lesson
        for lesson in calendar["lessons"]
        if datetime.fromisoformat(lesson["starts_at"]).astimezone(ZoneInfo(group.timezone)).date()
        == selected_date
        and lesson["status"] == "scheduled"
    ]
    if not covered or calendar["week_state"] != "ready":
        day_lessons_state = "unknown"
    elif not selected_lessons:
        day_lessons_state = "empty"
    elif all(datetime.fromisoformat(lesson["ends_at"]) <= now for lesson in selected_lessons):
        day_lessons_state = "finished"
    else:
        day_lessons_state = "scheduled"
    return {
        "day_lessons_state": day_lessons_state,
        "next_lesson": next_lesson(calendar["lessons"], now),
        "generated_at": now,
        "server_time": now,
        "group_timezone": group.timezone,
        "freshness": {
            "last_successful_sync_at": now,
            "schedule_source_checked_at": utc(last_success)
            if personal_enabled and last_success
            else None,
            "stale": personal_enabled
            and not published_covered
            and (last_success is None or now - utc(last_success) > timedelta(days=7)),
        },
        "processing": {
            "state": "updating" if pending else "idle",
            "retry_after_seconds": 10 if pending else None,
        },
        "empty": not sections,
        "sections": sections,
    }
