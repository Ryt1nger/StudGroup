"""Database-backed session bootstrap and group-scoped schedule read API."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from studgroup.maintenance import is_owner, unavailable
from studgroup.models import Group, Membership, ScheduleException, SchedulePattern, User, WebSession
from studgroup.process_control import schedule_view_enabled
from studgroup.schedule import LessonPattern, expand, week_kind
from studgroup.security import InvalidInitData, issue_token, token_hash, verify_init_data

router = APIRouter(prefix="/v1")


class ApiError(Exception):
    def __init__(self, code, message, status=401):
        self.code, self.message, self.status = code, message, status


EDIT_PERMISSIONS = ["homework.edit", "homework.material.write"]


async def edit_permissions(db, group_id, user_id):
    """Card-editing permissions of the caller in the group (headman/deputy only); a UI hint,
    every edit request re-checks the role on the server."""
    from studgroup.support_session import context, editing

    if context(db):
        return list(EDIT_PERMISSIONS) if editing(db, group_id) else []
    allowed = await db.scalar(
        select(Membership.id).where(
            Membership.user_id == user_id,
            Membership.group_id == group_id,
            Membership.status == "active",
            Membership.role.in_(["headman", "deputy"]),
        )
    )
    return list(EDIT_PERMISSIONS) if allowed is not None else []


async def database(request: Request):
    from studgroup.support_session import SupportDatabase

    support = getattr(request.state, "support", None)
    session_type = SupportDatabase if support else AsyncSession
    async with session_type(request.app.state.engine, expire_on_commit=False) as session:
        if support:
            session.info["support"] = support
        yield session


class BootstrapBody(BaseModel):
    init_data: str


@router.post("/session/bootstrap")
async def bootstrap(
    body: BootstrapBody, request: Request, db: Annotated[AsyncSession, Depends(database)]
):
    settings = request.app.state.settings
    if not settings.telegram_bot_token:
        raise ApiError("service_unavailable", "Вход временно недоступен", 503)
    now = datetime.now(UTC)
    try:
        identity = verify_init_data(
            body.init_data, settings.telegram_bot_token, now=int(now.timestamp())
        )
    except InvalidInitData as error:
        raise ApiError(error.code, "Откройте приложение заново из Telegram") from None
    if settings.maintenance_mode and not is_owner(settings, identity.telegram_user_id):
        return unavailable()
    query = insert(User).values(
        id=uuid4(),
        telegram_user_id=identity.telegram_user_id,
        display_name=identity.display_name,
        username=identity.username,
    )
    query = query.on_conflict_do_update(
        index_elements=[User.telegram_user_id],
        set_={"display_name": identity.display_name, "username": identity.username},
    ).returning(User)
    user = (await db.execute(query)).scalar_one()
    member = await db.scalar(
        select(Membership)
        .where(Membership.user_id == user.id, Membership.status == "active")
        .order_by(Membership.id)
        .limit(1)
    )
    group = await db.get(Group, member.group_id) if member else None
    if group is not None and (not group.pilot_authorized or group.status != "active"):
        member = None
        group = None
    token, digest = issue_token()
    expires = now + timedelta(hours=12)
    db.add(
        WebSession(
            token_hash=digest,
            user_id=user.id,
            membership_id=member.id if member else None,
            expires_at=expires,
        )
    )
    await db.commit()
    permissions = role_permissions(member.role) if member else []
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_at": expires,
        "session": {
            "user": {
                "id": user.id,
                "telegram_user_id": user.telegram_user_id,
                "display_name": user.display_name,
                "username": user.username,
            },
            "access_state": "active" if member else "no_active_group",
            "membership": {
                "id": member.id,
                "role": member.role,
                "status": member.status,
                "can_recheck": False,
            }
            if member
            else None,
            "group": {
                "id": group.id,
                "name": group.name,
                "academic_group_code": group.academic_group_code,
                "timezone": group.timezone,
                "status": group.status,
                "pilot_authorized": group.pilot_authorized,
            }
            if group
            else None,
            "permissions": permissions,
            "features": {
                **group_features(settings, group, member),
                "owner_diagnostics": user.telegram_user_id == settings.bot_admin_user_id,
            },
            "server_time": now,
        },
    }


def group_features(settings, group, member):
    allowed = bool(
        group
        and (
            str(group.id) in settings.image_analysis_groups
            or (settings.owner_funded_pilot and group.status == "active" and group.pilot_authorized)
        )
    )
    editor = bool(member and member.role in {"headman", "deputy"})
    return {
        "events": bool(group),
        "event_review": allowed
        and editor
        and (settings.image_event_review_enabled or settings.owner_funded_pilot),
        "schedule_review": allowed
        and editor
        and (settings.image_schedule_review_enabled or settings.owner_funded_pilot),
    }


STUDENT_PERMISSIONS = ["today.read", "homework.read", "homework.completion.write", "schedule.read"]
# Deputies follow the headman bot rules: timetable and card deadlines yes, group settings no.
STAFF_PERMISSIONS = {
    "deputy": ["schedule.write", "deadline.manage", "homework.create"],
    "headman": ["schedule.write", "deadline.manage", "homework.create", "group.settings.write"],
}


def role_permissions(role):
    return STUDENT_PERMISSIONS + STAFF_PERMISSIONS.get(role, [])


def cached_request_context(db, authorization):
    """Objects already authenticated in this request's single AsyncSession."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    context = db.info.get("studgroup_request_context")
    if context and context["token_hash"] == token_hash(authorization[7:]):
        return context
    return None


async def active_group(
    db: Annotated[AsyncSession, Depends(database)], authorization: str | None = Header(None)
):
    group, _ = await active_membership(db, authorization)
    return group


async def active_membership(db, authorization):
    """The bearer session's active group and membership; every route re-checks it per request."""
    if not authorization or not authorization.startswith("Bearer "):
        raise ApiError("unauthenticated", "Откройте приложение из Telegram")
    digest = token_hash(authorization[7:])
    if context := cached_request_context(db, authorization):
        return context["group"], context["membership"]
    credential = await db.get(WebSession, digest)
    expiry = credential.expires_at if credential else None
    if expiry is not None and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if credential is None or expiry <= datetime.now(UTC):
        raise ApiError("session_expired", "Откройте приложение заново из Telegram")
    member = (
        await db.get(Membership, credential.membership_id) if credential.membership_id else None
    )
    if member is None:
        raise ApiError("no_active_group", "Нет активной группы", 403)
    if member.user_id != credential.user_id or member.status != "active":
        raise ApiError("membership_suspended", "Доступ к группе приостановлен", 403)
    group = await db.get(Group, member.group_id)
    if group is None:
        raise ApiError("no_active_group", "Нет активной группы", 403)
    if not group.pilot_authorized or group.status != "active":
        raise ApiError("permission_denied", "Доступ к группе недоступен", 403)
    db.info["studgroup_request_context"] = {
        "token_hash": digest,
        "credential": credential,
        "membership": member,
        "group": group,
    }
    return group, member


@router.get("/schedule")
async def schedule(
    start: date,
    end: date,
    group: Annotated[Group, Depends(active_group)],
    db: Annotated[AsyncSession, Depends(database)],
    request: Request,
    authorization: str | None = Header(None),
):
    from studgroup import subgroups

    _, member = await active_membership(db, authorization)
    hidden = await subgroups.hidden(db, group.id, member.user_id)
    published = await schedule_data(start, end, group, db)
    # Legacy editor-authored patterns keep their existing membership visibility.
    # The future public snapshot is a separate group-wide input, not an editor pattern.
    published["lessons"] = subgroups.visible_lessons(published["lessons"], hidden)
    if group.academic_group_code and await schedule_view_enabled(db, request.app.state.settings):
        from studgroup.profile import current
        from studgroup.ranepa_personal import (
            personal_with_group_fallback,
            schedule_with_group_fallback,
        )

        user, _ = await current(db, authorization)
        try:
            personal = await personal_with_group_fallback(db, group.id, user.id, start, end)
        except ValueError:
            raise ApiError("invalid_request", "Выберите период до 32 дней", 422) from None
        selected = await subgroups.choices(db, member.id)
        result = schedule_with_group_fallback(
            personal, published, group, selected_subgroup_ids=selected.values()
        )
        # Own personal weeks already belong to the requesting user. Peer
        # lessons are subgroup-matched before projection and never include
        # another student's private SDO link or course URL.
    else:
        result = published
    return result


async def schedule_data(start: date, end: date, group: Group, db: AsyncSession):
    """Shared group calendar projection for schedule and Today; no device clock."""
    if end < start or (end - start).days > 31:
        raise ApiError("invalid_request", "Выберите период до 32 дней", 422)
    patterns = (
        await db.scalars(
            select(SchedulePattern).where(
                SchedulePattern.group_id == group.id,
                SchedulePattern.valid_from <= end,
                SchedulePattern.valid_until >= start,
            )
        )
    ).all()
    lessons = []
    unresolved = False
    for row in patterns:
        if row.week != "all" and group.first_week_anchor is None:
            unresolved = True
            continue
        expanded = expand(
            LessonPattern(
                str(row.id),
                row.subject,
                row.weekday,
                row.starts,
                row.ends,
                row.valid_from,
                row.valid_until,
                row.week,
                row.teacher,
                row.location,
            ),
            start,
            end,
            group.timezone,
            group.first_week_anchor,
        )
        for lesson in expanded:
            lesson["online_url"] = row.online_url
            if row.subgroup_id is not None:
                lesson["subgroup_id"] = str(row.subgroup_id)
            if row.cancelled:
                lesson["status"] = "cancelled"
        lessons.extend(expanded)
    low = datetime.combine(start, datetime.min.time(), ZoneInfo(group.timezone))
    high = datetime.combine(end + timedelta(days=1), datetime.min.time(), ZoneInfo(group.timezone))
    exceptions = (
        await db.scalars(
            select(ScheduleException).where(
                ScheduleException.group_id == group.id,
                or_(
                    and_(
                        ScheduleException.occurrence_date >= start,
                        ScheduleException.occurrence_date <= end,
                    ),
                    and_(ScheduleException.starts_at >= low, ScheduleException.starts_at < high),
                ),
            )
        )
    ).all()
    for exception in exceptions:
        ident = f"{exception.pattern_id}:{exception.occurrence_date.isoformat()}"
        lessons = [l for l in lessons if l["id"] != ident]
        stamp = (
            exception.starts_at.replace(tzinfo=UTC)
            if exception.starts_at.tzinfo is None
            else exception.starts_at
        )
        if not start <= stamp.astimezone(ZoneInfo(group.timezone)).date() <= end:
            continue
        pattern = await db.get(SchedulePattern, exception.pattern_id)
        if pattern is None or pattern.group_id != group.id:
            continue
        lessons.append(
            {
                "id": ident,
                "subject": exception.subject or pattern.subject,
                "teacher": exception.teacher if exception.teacher_overridden else pattern.teacher,
                "starts_at": stamp.isoformat(),
                "ends_at": (
                    exception.ends_at.replace(tzinfo=UTC)
                    if exception.ends_at.tzinfo is None
                    else exception.ends_at
                ).isoformat(),
                "location": exception.location,
                "online_url": exception.online_url,
                "status": "cancelled" if exception.cancelled else "scheduled",
                **(
                    {"subgroup_id": str(exception.subgroup_id) if exception.subgroup_id else None}
                    if exception.subgroup_overridden
                    else {"subgroup_id": str(pattern.subgroup_id)}
                    if pattern.subgroup_id
                    else {}
                ),
            }
        )
    lessons.sort(key=lambda lesson: (lesson["starts_at"], lesson["id"]))
    from studgroup.online_lessons import overlay

    await overlay(db, group, lessons)
    return {
        "generated_at": datetime.now(UTC),
        "group_timezone": group.timezone,
        "start": start,
        "end": end,
        "week_state": "needs_clarification" if unresolved else "ready",
        "first_week_anchor": group.first_week_anchor,
        "selected_week": week_kind(start, group.first_week_anchor)
        if group.first_week_anchor
        else None,
        "lessons": lessons,
    }
