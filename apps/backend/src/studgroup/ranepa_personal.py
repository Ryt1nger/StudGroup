"""Persist complete account-local weeks immediately, without cross-user promotion."""

import json
import logging
import re
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_, select, update

from studgroup.models import (
    Group,
    GroupOfficialSubject,
    Membership,
    MemberSubgroup,
    RanepaMaterializationReceipt,
    RanepaPersonalSnapshot,
    Subgroup,
    SubjectSplit,
    UserProfile,
)
from studgroup.ranepa_link_states import LINK_STATES
from studgroup.ranepa_lms import (
    DATE,
    DATE_LIST,
    EXPLICITLY_TEMPORARY,
    LinkCandidate,
    meeting_url,
    select_lesson_link,
)
from studgroup.ranepa_schedule import (
    WeekSnapshot,
    has_unverified_subgroup_hint,
    is_choice_subject,
    normalized,
)
from studgroup.ranepa_storage import encode_rows, verified_public_period_state
from studgroup.subgroups import recognise
from studgroup.subject_identity import match_key, subject_uuid

# RANEPA uses broader official labels than the subgroup setup shown to students. Keep these
# aliases local to timetable projection: they must not merge homework subject identities or
# rename the split configured by the group administrator.
RANEPA_SPLIT_SUBJECT_ALIASES = {
    match_key("Иностранный язык"): {match_key("Английский язык")},
    match_key("Основы информатики"): {match_key("Информатика")},
}


def _split_for_ranepa_subject(splits, subject):
    """Return one compatible configured split, never an ambiguous match."""
    lesson_key = match_key(subject)
    compatible = {lesson_key, *RANEPA_SPLIT_SUBJECT_ALIASES.get(lesson_key, set())}
    found = [split for split in splits if match_key(split.subject_name) in compatible]
    return found[0] if len(found) == 1 else None


def explicit_choice_hint(value):
    """An explicit subgroup/stream label, rather than a whole-group course code."""
    return bool(
        re.search(r"\bподгрупп\w*|\bпоток\s+[\w-]+", normalized(value))
        and has_unverified_subgroup_hint(value)
    )


def _choice_name(subject, configured):
    key = match_key(subject)
    for name in configured:
        candidate = match_key(name)
        if key == candidate or candidate in RANEPA_SPLIT_SUBJECT_ALIASES.get(key, set()):
            return candidate
    return key


def _choice_known(row, configured):
    subject = row["subject"]
    return (
        is_choice_subject(subject)
        or any(_choice_name(subject, configured) == match_key(name) for name in configured)
        or bool(row.get("source_split_id") or row.get("subgroup_id") or row.get("choice_generic"))
        or explicit_choice_hint(row.get("stream_label"))
    )


def _choice_slot(row, configured):
    return (row["day"], row["starts"], row["ends"], _choice_name(row["subject"], configured))


def _generic_choice(row):
    """An occurrence is known, but its teacher, room and stream are not."""
    return {
        "day": row["day"],
        "starts": row["starts"],
        "ends": row["ends"],
        "subject": row["subject"],
        "teacher": None,
        "room": None,
        "lesson_type": None,
        "stream_label": None,
        "online_url": None,
        "course_url": None,
        "link_state": None,
        "cancelled": False,
        "choice_generic": True,
    }


def _choice_period(day):
    """Conservative semester boundaries; do not reuse across academic terms."""
    day = date.fromisoformat(day) if isinstance(day, str) else day
    if day.month >= 9:
        return f"{day.year}-fall"
    if day.month == 1:
        return f"{day.year - 1}-fall"
    return f"{day.year}-spring"


def update_choice_memory(memory, snapshot, configured, checked_at):
    """Record only unambiguous streams from a complete, verified own LK read."""
    records = dict(memory or {})
    candidates = {}
    for lesson in snapshot.indexed().values():
        if lesson.cancelled or not normalized(lesson.subgroup_hint):
            continue
        row = {"subject": lesson.subject, "stream_label": lesson.subgroup_hint}
        if not _choice_known(row, configured):
            continue
        if normalized(lesson.subgroup_hint) == normalized(snapshot.group_code):
            continue
        key = "|".join(
            (
                _choice_period(lesson.day),
                _choice_name(lesson.subject, configured),
                normalized(lesson.lesson_type),
            )
        )
        candidates.setdefault(key, []).append(lesson)
    for key, lessons in candidates.items():
        streams = {normalized(row.subgroup_hint) for row in lessons}
        old = records.get(key, {})
        if len(streams) != 1 or old.get("checked_at", "") > checked_at.isoformat():
            continue
        latest = max(lessons, key=lambda row: (row.day, row.starts))
        teachers = {normalized(row.teacher) for row in lessons}
        records[key] = {
            "stream_label": latest.subgroup_hint,
            "teacher": latest.teacher if len(teachers) == 1 else None,
            "checked_at": checked_at.isoformat(),
        }
    # Keep only current and observed academic periods; never grow unbounded.
    period = _choice_period(checked_at.date())
    allowed = {period, *(_choice_period(row.day) for row in snapshot.lessons)}
    return {key: value for key, value in records.items() if key.split("|", 1)[0] in allowed}


def _remembered_choice(personal, row):
    memory = personal.get("choice_memory", {})
    name = _choice_name(row["subject"], personal.get("choice_subjects", ()))
    prefix = f"{_choice_period(row['day'])}|{name}|"
    kind = normalized(row.get("lesson_type"))
    candidates = [
        value
        for key, value in memory.items()
        if key.startswith(prefix) and (not kind or key == prefix + kind)
    ]
    streams = {normalized(item.get("stream_label")) for item in candidates}
    if len(streams) != 1 or not next(iter(streams)):
        return None
    latest = max(candidates, key=lambda item: item["checked_at"])
    teachers = {normalized(item.get("teacher")) for item in candidates}
    # Without a lesson type, reuse a teacher only if all matching records agree.
    # Room is occurrence-specific. Only a matching source row can confirm it.
    return {
        "stream_label": latest["stream_label"],
        "teacher": latest.get("teacher") if len(teachers) == 1 and next(iter(teachers)) else None,
        "personalization_source": "memory",
    }


def _collapse_unresolved_public_alternatives(rows, configured):
    """Expose one explicitly unresolved occurrence, not several mandatory lessons.

    The raw source retains every candidate. Only the personal read projection
    combines alternatives; no invented teacher, room, link or subject is chosen.
    """
    alternatives = {}
    ordinary = []
    for row in rows:
        if row.get("alternative_slot") and not row.get("cancelled"):
            alternatives.setdefault(_choice_slot(row, configured)[:3], []).append(row)
        else:
            ordinary.append(row)
    for variants in alternatives.values():
        names = sorted({row["subject"] for row in variants}, key=str.casefold)
        if len({_choice_name(name, configured) for name in names}) < 2:
            ordinary.extend(variants)
            continue
        slot = _generic_choice(variants[0])
        slot["subject"] = "Уточняется: " + " / ".join(names)
        slot["schedule_source"] = "public"
        ordinary.append(slot)
    return ordinary


def personal_student_rows(personal, additional=()):
    """Choose one verified account-local variant, never a peer's private details."""
    configured = personal.get("choice_subjects", ())
    rows = _collapse_unresolved_public_alternatives(personal["lessons"], configured)
    groups = {}
    for row in [*rows, *additional]:
        groups.setdefault(_choice_slot(row, configured), []).append(row)
    choices = set()
    for key, variants in groups.items():
        streams = {
            normalized(row.get("stream_label")) for row in variants if row.get("stream_label")
        }
        if any(_choice_known(row, configured) for row in variants) or len(streams) > 1:
            choices.add(key)
    result = [row for row in rows if _choice_slot(row, configured) not in choices]
    for key in sorted(choices):
        variants = [row for row in rows if _choice_slot(row, configured) == key]
        if not variants:
            continue
        own = [
            row
            for row in variants
            if row.get("personal_verified") and not row.get("choice_generic")
        ]
        distinct = {}
        for row in own:
            identity = tuple(
                normalized(row.get(field)) for field in ("teacher", "room", "stream_label")
            )
            distinct.setdefault((identity, bool(row.get("cancelled"))), row)
        if len(distinct) == 1:
            selected = dict(next(iter(distinct.values())))
            selected["choice_slot"] = True
        else:
            active = [row for row in variants if not row.get("cancelled")]
            representative = active[0] if active else variants[0]
            selected = _generic_choice(representative)
            selected["cancelled"] = not active
            selected["lesson_type"] = representative.get("lesson_type")
            if representative.get("schedule_source"):
                selected["schedule_source"] = representative["schedule_source"]
            # Ambiguous or cancelled data is not a reason to guess from memory.
            remembered = (
                _remembered_choice(personal, representative) if active and not own else None
            )
            if remembered:
                selected.update(remembered)
            if active and not own:
                confirmed = [row for row in active if row.get("confirmed_subgroup_facts")]
                if len(confirmed) == 1:
                    selected.update(
                        {
                            field: confirmed[0].get(field)
                            for field in ("teacher", "room", "stream_label", "lesson_type")
                        }
                    )
                    selected.pop("personalization_source", None)
            selected["choice_slot"] = True
        result.append(selected)
    return sorted(result, key=lambda row: (row["day"], row["starts"], row["subject"]))


def _physical_location(value):
    name = normalized(value)
    return bool(
        name
        and name
        not in {
            "сдо",
            "онлайн",
            "дистант",
            "дистанционно",
            "online",
            "remote",
            "не указана",
            "не определена",
            "-",
        }
    )


def _safe_link(url: str) -> bool:
    try:
        return bool(url) and meeting_url(url) == url
    except ValueError:
        return False


def _safe_course(url: str) -> bool:
    parsed = urlsplit(url)
    parameters = parse_qsl(parsed.query, keep_blank_values=True)
    return (
        parsed.scheme == "https"
        and parsed.hostname == "lms.ranepa.ru"
        and parsed.path == "/course/view.php"
        and len(parameters) == 1
        and parameters[0][0] == "id"
        and parameters[0][1].isdigit()
        and not parsed.username
        and not parsed.password
        and not parsed.fragment
    )


LOGGER = logging.getLogger(__name__)


MAX_COURSE_CANDIDATES = 500


def _sdo_cache_key(row):
    return (
        normalized(row.get("subject")),
        normalized(row.get("teacher")),
        normalized(row.get("subgroup_hint")),
    )


def _sdo_subject_key(row):
    return (normalized(row.get("subject")), normalized(row.get("subgroup_hint")))


def _valid_candidate(record):
    if not isinstance(record, dict):
        return None
    url, label, course = (
        record.get("url"),
        record.get("label"),
        record.get("course_url"),
    )
    if (
        not isinstance(url, str)
        or not _safe_link(url)
        or not isinstance(label, str)
        or not (1 <= len(label) <= 500)
        or not isinstance(course, str)
        or not _safe_course(course)
    ):
        return None
    return {"url": url, "label": label, "course_url": course}


def _merge_course_candidates(previous, discovered, course, checked):
    """Retain validated history; a failed/empty refresh cannot erase old evidence."""
    merged = {}
    for item in previous or ():
        vetted = _valid_candidate(item)
        if vetted:
            merged[(vetted["course_url"], vetted["url"])] = {
                **vetted,
                "seen_at": item.get("seen_at") or checked,
            }
    if course and _safe_course(course):
        for link in discovered or ():
            if isinstance(link, LinkCandidate):
                url, label = link.url, link.label
            elif isinstance(link, dict):
                url, label = link.get("url"), link.get("label")
            else:
                continue
            if not isinstance(url, str) or not _safe_link(url):
                continue
            if not isinstance(label, str) or not (1 <= len(label) <= 500):
                continue
            merged[(course, url)] = {
                "url": url,
                "label": label,
                "course_url": course,
                "seen_at": checked,
            }
    return list(merged.values())[-MAX_COURSE_CANDIDATES:]


async def _verified_sdo_link_cache(db, group_id, user_id):
    """Account-local verified links and full per-course candidate history."""
    snapshots = (
        await db.scalars(
            select(RanepaPersonalSnapshot)
            .where(
                RanepaPersonalSnapshot.group_id == group_id,
                RanepaPersonalSnapshot.user_id == user_id,
                RanepaPersonalSnapshot.identity_verified.is_(True),
            )
            .order_by(RanepaPersonalSnapshot.checked_at.desc())
        )
    ).all()
    by_identity = {}
    by_course = {}
    by_subject = {}
    for snapshot in snapshots:
        for row in json.loads(snapshot.rows_json):
            if row.get("room") != "СДО" or row.get("source_scope") in {"common", "subgroup"}:
                continue
            url = row.get("online_url")
            course = row.get("course_url")
            if url is not None and not _safe_link(url):
                url = None
            if course is not None and not _safe_course(course):
                course = None
            if course is not None:
                by_subject.setdefault(_sdo_subject_key(row), set()).add(course)
            if (url is not None and row.get("link_state") == "matched") or course is not None:
                item = by_identity.setdefault(_sdo_cache_key(row), {})
                if (
                    url is not None
                    and row.get("link_state") == "matched"
                    and "online_url" not in item
                ):
                    item["online_url"] = url
                    item["online_checked_at"] = (
                        row.get("links_checked_at") or snapshot.checked_at.isoformat()
                    )
                    item["link_course_url"] = course
                if course is not None and "course_url" not in item:
                    item["course_url"] = course
                    item["course_checked_at"] = (
                        row.get("links_checked_at") or snapshot.checked_at.isoformat()
                    )
            for record in row.get("link_candidates", ()):
                vetted = _valid_candidate(record)
                if vetted:
                    course_map = by_course.setdefault(vetted["course_url"], {})
                    course_map.setdefault(vetted["url"], vetted)
    return by_identity, by_course, by_subject


def _previous_confirmed_meeting(row, course, by_course, identity):
    """Use a verified link for precisely this course, subject, teacher and stream.

    Explicit date/time or one-off labels override the default expectation of
    recurring Moodle meetings. Other users' private inventories are never read.
    """
    if (
        not course
        or not _safe_course(course)
        or not row.get("teacher")
        or not row.get("subgroup_hint")
    ):
        return None
    previous = identity.get(_sdo_cache_key(row), {})
    url = previous.get("online_url")
    if not isinstance(url, str) or not _safe_link(url) or previous.get("link_course_url") != course:
        return None
    candidate = by_course.get(course, {}).get(url)
    if candidate is not None:
        label = candidate["label"]
        if EXPLICITLY_TEMPORARY.search(normalized(label)):
            return None
        try:
            choice = select_lesson_link(
                (LinkCandidate(url, label),),
                teacher=row["teacher"],
                group_label=row["subgroup_hint"],
                day=date.fromisoformat(row["day"]),
                starts=time.fromisoformat(row["starts"]),
                lesson_type=row.get("lesson_type"),
            )
        except (KeyError, TypeError, ValueError):
            return None
        if choice.url != url:
            return None
    return url


def _reuse_verified_candidate(row, course, by_course, identity):
    """Prefer new unambiguous evidence, then the last confirmed recurring link."""
    if not course or not _safe_course(course):
        return None
    links = tuple(
        LinkCandidate(item["url"], item["label"]) for item in by_course.get(course, {}).values()
    )
    if links:
        choice = select_lesson_link(
            links,
            teacher=row.get("teacher") or "",
            group_label=row.get("subgroup_hint") or "",
            day=date.fromisoformat(row["day"]),
            starts=time.fromisoformat(row["starts"]),
            lesson_type=row.get("lesson_type"),
        )
        if choice.state == "matched":
            return choice.url
        if choice.state == "identity_missing":
            return None
        if choice.state == "ambiguous" and any(
            DATE.search(link.label) or DATE_LIST.search(link.label) for link in choice.candidates
        ):
            # Never resolve two explicitly dated competing meetings by guessing.
            return None
    return _previous_confirmed_meeting(row, course, by_course, identity)


def _display_link_from_candidates(row, historical_by_course=None, confirmed_by_identity=None):
    """Re-match this account's stored vetted meetings without a new SDO login."""
    if row.get("online_url") or row.get("room") != "СДО":
        return None
    if row.get("source_scope") in {"common", "subgroup"}:
        return None
    course = row.get("course_url")
    if not isinstance(course, str) or not _safe_course(course):
        return None
    links_by_url = {}
    for item in row.get("link_candidates") or ():
        vetted = _valid_candidate(item)
        if vetted is not None and vetted["course_url"] == course:
            links_by_url[vetted["url"]] = vetted
    if historical_by_course is not None:
        for item in historical_by_course.get(course, {}).values():
            vetted = _valid_candidate(item)
            if vetted is not None:
                links_by_url[vetted["url"]] = vetted
    try:
        return _reuse_verified_candidate(
            row, course, {course: links_by_url}, confirmed_by_identity or {}
        )
    except (KeyError, TypeError, ValueError):
        return None


async def reset_account_schedule(db, user_id, profile):
    """Retire only this account's private cache on identity change/revocation.

    Public schedules and other students' own snapshots remain untouched.
    A new account must establish its own verification from scratch.
    Caller holds the profile row lock and owns the transaction.
    """
    if profile is not None:
        profile.sdu_account_epoch = uuid4()
    await db.execute(
        update(Membership).where(Membership.user_id == user_id).values(ranepa_choice_memory=None)
    )
    await db.execute(
        delete(RanepaMaterializationReceipt).where(
            or_(
                RanepaMaterializationReceipt.source_user_id == user_id,
                RanepaMaterializationReceipt.recipient_user_id == user_id,
            )
        )
    )
    await db.execute(
        delete(RanepaPersonalSnapshot).where(RanepaPersonalSnapshot.user_id == user_id)
    )


async def assert_account_epoch(db, user_id, account_identity):
    """Lock the profile before all production crawl writes; no secrets are passed."""
    if account_identity is None:
        return  # Isolated fixtures and offline imports.
    profile = await db.get(UserProfile, user_id, with_for_update=True, populate_existing=True)
    if (
        profile is None
        or not profile.sdu_credential_id
        or (profile.sdu_credential_id, profile.sdu_account_epoch) != account_identity
    ):
        raise ValueError("account_identity_changed")


async def remember_personal(
    db,
    group_id,
    user_id,
    snapshot: WeekSnapshot,
    *,
    links=None,
    courses=None,
    link_states=None,
    group_identity_verified=False,
    source_complete=False,
    checked_at=None,
):
    group = await db.get(Group, group_id)
    member = await db.scalar(
        select(Membership).where(
            Membership.group_id == group_id,
            Membership.user_id == user_id,
            Membership.status == "active",
        )
    )
    if group is None or member is None or not group.academic_group_code:
        raise ValueError("inactive_or_unconfigured_group_member")
    if normalized(snapshot.group_code) != normalized(group.academic_group_code):
        raise ValueError("mismatched_group_code")
    if snapshot.week_start.weekday() != 0 or snapshot.week_end != snapshot.week_start + timedelta(
        days=6
    ):
        raise ValueError("invalid_week_coverage")
    if not snapshot.indexed() and not group_identity_verified:
        raise ValueError("empty_source_requires_review")
    existing = await db.get(
        RanepaPersonalSnapshot, (group_id, user_id, snapshot.week_start), with_for_update=True
    )
    if existing is not None and checked_at is not None:
        previous_check = existing.checked_at
        if previous_check.tzinfo is None:
            previous_check = previous_check.replace(tzinfo=UTC)
        current_check = checked_at if checked_at.tzinfo else checked_at.replace(tzinfo=UTC)
        if previous_check > current_check:
            return "ignored"
    if (
        existing is not None
        and existing.source_complete
        and not (group_identity_verified and source_complete)
    ):
        # Incomplete refresh cannot replace a last complete source version.
        return "ignored"
    cached_links, course_candidates, subject_courses = await _verified_sdo_link_cache(
        db, group_id, user_id
    )
    previous = {}
    if existing is not None:
        for old in json.loads(existing.rows_json):
            key = (
                old["day"],
                old["starts"],
                old["ends"],
                old["subject"],
                old["teacher"],
                old["room"],
            )
            previous[key] = old
    rows = json.loads(encode_rows(snapshot))
    links = links or {}
    courses = courses or {}
    link_states = link_states or {}
    # Preserve already materialized peer facts absent from a new account read.
    # A missing source row is never evidence of cancellation.
    own_keys = {
        (row["day"], row["starts"], row["ends"], row["subject"], row["teacher"], row["room"])
        for row in rows
    }
    for key, old in previous.items():
        if key not in own_keys and old.get("source_scope") in {"common", "subgroup"}:
            rows.append(dict(old))
    for row in rows:
        key = (row["day"], row["starts"], row["ends"], row["subject"], row["teacher"], row["room"])
        old = previous.get(key, {})
        # A schedule-only refresh cannot erase previously verified link data.
        # Explicit link-state enrichment is allowed to replace that data.
        url = links.get(key, old.get("online_url") if key not in link_states else None)
        course = courses.get(key, old.get("course_url") if key not in link_states else None)
        if url is not None and not _safe_link(url):
            raise ValueError("unsafe_lms_link")
        if course is not None and not _safe_course(course):
            raise ValueError("unsafe_lms_course")
        if course is not None and row["room"] != "СДО":
            raise ValueError("course_without_sdo")
        state = link_states.get(key, old.get("link_state"))
        cached = cached_links.get(_sdo_cache_key(row), {}) if row["room"] == "СДО" else {}
        link_cached = False
        if course is None and cached.get("course_url"):
            course = cached["course_url"]
            row["course_cached_at"] = cached.get("course_checked_at")
            link_cached = True
        if course is None and row["room"] == "СДО":
            unique_courses = subject_courses.get(_sdo_subject_key(row), set())
            if len(unique_courses) == 1:
                # A single verified course for this subject + stream can be
                # reused even when the teacher changes between weeks.
                course = next(iter(unique_courses))
                row["course_cached_at"] = (
                    cached.get("course_checked_at") or datetime.now(UTC).isoformat()
                )
                link_cached = True
        if url is None and row["room"] == "СДО" and state != "identity_missing":
            url = _reuse_verified_candidate(row, course, course_candidates, cached_links)
            if url:
                state = "matched"
                row["link_cached_at"] = cached.get("online_checked_at")
                link_cached = True
        if row["room"] == "СДО":
            # Durable candidate list stays on the verified account-local row.
            row["link_candidates"] = _merge_course_candidates(
                old.get("link_candidates", ()),
                course_candidates.get(course, {}).values() if course else (),
                course,
                (checked_at or datetime.now(UTC)).isoformat(),
            )
        if link_cached:
            row["link_source"] = "cached"
        elif url is not None or course is not None:
            row["link_source"] = "live"
        if state is not None and state not in LINK_STATES:
            raise ValueError("unsafe_lms_state")
        if url is not None and state not in {None, "matched"}:
            raise ValueError("contradictory_lms_state")
        if state == "matched" and url is None:
            raise ValueError("contradictory_lms_state")
        row["online_url"] = url
        row["course_url"] = course
        row["link_state"] = state or (
            "matched" if url else "not_checked" if row["room"] == "СДО" else None
        )
    encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    digest = sha256(encoded.encode()).hexdigest()
    status = (
        "new" if existing is None else "unchanged" if existing.data_digest == digest else "changed"
    )
    if existing is None:
        existing = RanepaPersonalSnapshot(
            group_id=group_id, user_id=user_id, week_start=snapshot.week_start
        )
        db.add(existing)
    existing.week_end = snapshot.week_end
    existing.data_digest = digest
    existing.rows_json = encoded
    existing.checked_at = checked_at or datetime.now(UTC)
    # Verification describes THIS read, not a previous successful read.
    # A partial/unconfirmed refresh must never retain old source authority.
    existing.identity_verified = bool(group_identity_verified)
    existing.source_complete = bool(group_identity_verified and source_complete)
    existing.source_digest = snapshot.digest() if existing.source_complete else None
    profile = await db.get(UserProfile, user_id, with_for_update=True)
    if (
        group_identity_verified
        and source_complete
        and profile is not None
        and (profile.sdu_credential_id or profile.sdu_password_encrypted)
    ):
        # Membership is the existing durable scope for one student in one group.
        # Lock it before updating so concurrent verified weeks cannot lose a choice.
        member = await db.scalar(
            select(Membership).where(Membership.id == member.id).with_for_update()
        )
        configured = (
            await db.scalars(
                select(SubjectSplit.subject_name).where(SubjectSplit.group_id == group_id)
            )
        ).all()
        memory = json.loads(member.ranepa_choice_memory or "{}")
        updated = update_choice_memory(memory, snapshot, configured, existing.checked_at)
        member.ranepa_choice_memory = json.dumps(updated, ensure_ascii=False, sort_keys=True)
    if group_identity_verified:
        names = {}
        for lesson in snapshot.indexed().values():
            name = " ".join(lesson.subject.split())
            if not name or len(name) > 255:
                raise ValueError("invalid_official_subject")
            names.setdefault(name.casefold(), name)
        for key, name in names.items():
            subject = await db.get(GroupOfficialSubject, (group_id, key))
            if subject is None:
                db.add(
                    GroupOfficialSubject(
                        group_id=group_id,
                        name_key=key,
                        subject_id=subject_uuid(group_id, name),
                        name=name,
                        checked_at=existing.checked_at,
                    )
                )
            else:
                subject.checked_at = existing.checked_at
    await db.flush()
    return status


async def enrich_personal_links(
    db,
    group_id,
    user_id,
    week_start: date,
    *,
    links=None,
    courses=None,
    link_states=None,
    candidates=None,
    checked_at=None,
    verified_run_id=None,
    peer_reused=False,
):
    """Update link fields only after schedule commit, in a separate transaction.

    An exception in this step must be rolled back by the caller without
    undoing the validated schedule. Timetable checked_at is not advanced.
    """
    stored = await db.get(
        RanepaPersonalSnapshot, (group_id, user_id, week_start), with_for_update=True
    )
    if stored is None or not stored.identity_verified:
        raise ValueError("unverified_personal_snapshot")
    links = links or {}
    courses = courses or {}
    link_states = link_states or {}
    candidates = candidates or {}
    rows = json.loads(stored.rows_json)
    cached_links, course_candidates, subject_courses = await _verified_sdo_link_cache(
        db, group_id, user_id
    )
    checked = (checked_at or datetime.now(UTC)).isoformat()
    for row in rows:
        key = (row["day"], row["starts"], row["ends"], row["subject"], row["teacher"], row["room"])
        if (
            key not in links
            and key not in courses
            and key not in link_states
            and key not in candidates
        ):
            continue
        url = links.get(key)
        direct_url = url
        row.pop("direct_link_run", None)
        course = courses.get(key) or row.get("course_url")
        state = link_states.get(key, "matched" if url else "not_checked")
        cached = cached_links.get(_sdo_cache_key(row), {}) if row["room"] == "СДО" else {}
        link_cached = False
        if course is None and cached.get("course_url"):
            course = cached["course_url"]
            row["course_cached_at"] = cached.get("course_checked_at")
            link_cached = True
        if course is None and row["room"] == "СДО":
            unique_courses = subject_courses.get(_sdo_subject_key(row), set())
            if len(unique_courses) == 1:
                # A single verified course for this subject + stream can be
                # reused even when the teacher changes between weeks.
                course = next(iter(unique_courses))
                row["course_cached_at"] = (
                    cached.get("course_checked_at") or datetime.now(UTC).isoformat()
                )
                link_cached = True
        if row["room"] == "СДО":
            # Store all candidates even for ambiguous or currently unmatched
            # lessons. The record is private to the verified source account.
            row["link_candidates"] = _merge_course_candidates(
                (
                    *row.get("link_candidates", ()),
                    *(course_candidates.get(course, {}).values() if course else ()),
                ),
                candidates.get(key, ()),
                course,
                checked,
            )
        if url is None and row["room"] == "СДО" and state != "identity_missing":
            historical = _reuse_verified_candidate(row, course, course_candidates, cached_links)
            if historical:
                url = historical
                link_cached = True
            else:
                # A previously unchosen meeting may become matchable after
                # the timetable supplies the exact teacher and stream.
                choices = tuple(
                    LinkCandidate(item["url"], item["label"])
                    for item in row.get("link_candidates", ())
                    if item["course_url"] == course
                )
                if choices:
                    selected = select_lesson_link(
                        choices,
                        teacher=row.get("teacher") or "",
                        group_label=row.get("subgroup_hint") or "",
                        day=date.fromisoformat(row["day"]),
                        starts=time.fromisoformat(row["starts"]),
                        lesson_type=row.get("lesson_type"),
                    )
                    url = selected.url
            if url:
                state = "matched"
                row["link_cached_at"] = cached.get("online_checked_at")
                link_cached = True
        if link_cached:
            row["link_source"] = "cached"
        elif url is not None or course is not None:
            row["link_source"] = "live"
        if state not in LINK_STATES:
            raise ValueError("unsafe_lms_state")
        if url is not None and not _safe_link(url):
            raise ValueError("unsafe_lms_link")
        if course is not None and not _safe_course(course):
            raise ValueError("unsafe_lms_course")
        if course is not None and row["room"] != "СДО":
            raise ValueError("course_without_sdo")
        if (url is not None and state != "matched") or (state == "matched" and url is None):
            raise ValueError("contradictory_lms_state")
        row["online_url"] = url
        row["course_url"] = course or row.get("course_url")
        row["link_state"] = state
        row["links_checked_at"] = checked
        if peer_reused and url is not None:
            row["link_source"] = "cached"
        elif (
            verified_run_id is not None
            and direct_url
            and direct_url == url
            and not link_cached
            and row.get("source_scope") not in {"common", "subgroup"}
        ):
            row["direct_link_run"] = str(verified_run_id)
    encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    updated = stored.data_digest != sha256(encoded.encode()).hexdigest()
    stored.rows_json = encoded
    stored.data_digest = sha256(encoded.encode()).hexdigest()
    await db.flush()
    return "changed" if updated else "unchanged"


async def personal_period(db, group_id, user_id, start: date, end: date):
    if end < start or (end - start).days > 31:
        raise ValueError("invalid_period")
    snapshots = (
        await db.scalars(
            select(RanepaPersonalSnapshot)
            .where(
                RanepaPersonalSnapshot.group_id == group_id,
                RanepaPersonalSnapshot.user_id == user_id,
                RanepaPersonalSnapshot.week_start <= end,
                RanepaPersonalSnapshot.week_end >= start,
            )
            .order_by(RanepaPersonalSnapshot.week_start)
        )
    ).all()
    profile = await db.get(UserProfile, user_id)
    connected = bool(profile and (profile.sdu_credential_id or profile.sdu_password_encrypted))
    configured = (
        await db.scalars(select(SubjectSplit.subject_name).where(SubjectSplit.group_id == group_id))
    ).all()
    lessons = []
    covered = set()
    verified_covered = set()
    week_freshness = []
    link_checks = []
    materialized = False
    historical_by_course = None
    historical_by_identity = {}
    for row in snapshots:
        cursor = max(start, row.week_start)
        while cursor <= min(end, row.week_end):
            covered.add(cursor)
            if row.identity_verified and row.source_complete:
                verified_covered.add(cursor)
            cursor += timedelta(days=1)
        source_rows = json.loads(row.rows_json)
        # Legacy shared rows have no durable provenance; never render them as
        # independently confirmed timetable facts after the safe migration.
        source_rows = [
            lesson
            for lesson in source_rows
            if lesson.get("source_scope") not in {"common", "subgroup"}
            or (lesson.get("source_user_id") and lesson.get("source_snapshot_id"))
        ]
        if row.identity_verified:
            pending = [
                lesson
                for lesson in source_rows
                if lesson.get("room") == "СДО"
                and lesson.get("course_url")
                and not lesson.get("online_url")
                and lesson.get("source_scope") not in {"common", "subgroup"}
            ]
            if pending and historical_by_course is None:
                # Historical inventories are private to this exact user and
                # group, even when the relevant course was read in another week.
                historical_by_identity, historical_by_course, _ = await _verified_sdo_link_cache(
                    db, group_id, user_id
                )
            for lesson in pending:
                url = _display_link_from_candidates(
                    lesson, historical_by_course, historical_by_identity
                )
                if url is not None:
                    # Account-local read projection; original SQL is unchanged.
                    lesson["online_url"] = url
                    lesson["link_state"] = "matched"
        sdo_rows = [lesson for lesson in source_rows if lesson.get("room") == "СДО"]
        direct_links = sum(lesson.get("link_state") == "matched" for lesson in sdo_rows)
        sdo_checked = sum(
            lesson.get("link_state") not in {None, "not_checked"} for lesson in sdo_rows
        )
        dates_checked = [
            datetime.fromisoformat(lesson["links_checked_at"])
            for lesson in sdo_rows
            if lesson.get("links_checked_at")
        ]
        link_checks.extend(dates_checked)
        materialized = materialized or any(
            lesson.get("source_scope") in {"common", "subgroup"} for lesson in source_rows
        )
        week_freshness.append(
            {
                "week_start": row.week_start,
                "week_end": row.week_end,
                "source_checked_at": (
                    row.checked_at if row.identity_verified and row.source_complete else None
                ),
                "materialized_at": max(
                    (
                        datetime.fromisoformat(lesson["materialized_at"])
                        for lesson in source_rows
                        if lesson.get("materialized_at")
                    ),
                    default=None,
                ),
                "sdo_total": len(sdo_rows),
                "sdo_checked": sdo_checked,
                "direct_links": direct_links,
                "course_links": sum(bool(lesson.get("course_url")) for lesson in sdo_rows),
                "links_checked_at": min(dates_checked)
                if len(dates_checked) == len(sdo_rows) and dates_checked
                else None,
            }
        )
        for lesson in source_rows:
            if lesson.get("personal_only") and (
                not connected
                or not row.identity_verified
                or not row.source_complete
                or lesson.get("source_scope") in {"common", "subgroup"}
            ):
                continue
            if start <= date.fromisoformat(lesson["day"]) <= end:
                lessons.append(
                    {
                        "day": lesson["day"],
                        "starts": lesson["starts"],
                        "ends": lesson["ends"],
                        "subject": lesson["subject"],
                        "teacher": lesson["teacher"],
                        "room": lesson["room"],
                        "lesson_type": lesson["lesson_type"],
                        "stream_label": lesson["subgroup_hint"],
                        "cancelled": bool(lesson.get("cancelled", False)),
                        "source_scope": lesson.get("source_scope"),
                        "personal_verified": bool(
                            connected
                            and row.identity_verified
                            and lesson.get("source_scope") not in {"common", "subgroup"}
                        ),
                        "choice_generic": bool(lesson.get("choice_generic")),
                        "personal_complete": bool(
                            connected
                            and row.identity_verified
                            and row.source_complete
                            and lesson.get("source_scope") not in {"common", "subgroup"}
                        ),
                        **({"personal_only": True} if lesson.get("personal_only") else {}),
                        "source_split_id": lesson.get("source_split_id"),
                        "source_subgroup_id": lesson.get("source_subgroup_id"),
                        "online_url": lesson.get("online_url"),
                        "course_url": lesson.get("course_url"),
                        "link_state": lesson.get("link_state"),
                    }
                )
    # Filter materialized subgroup facts against CURRENT confirmed membership.
    # A subgroup change must not expose stale previously shared subgroup rows.
    member = await db.scalar(
        select(Membership).where(
            Membership.group_id == group_id,
            Membership.user_id == user_id,
            Membership.status == "active",
        )
    )
    if member is None:
        lessons = []
    else:
        chosen = (
            await db.scalars(
                select(MemberSubgroup).where(MemberSubgroup.membership_id == member.id)
            )
        ).all()
        current = {str(choice.split_id): str(choice.subgroup_id) for choice in chosen}
        lessons = [
            row
            if row.get("source_scope") != "subgroup"
            or (
                row.get("source_split_id")
                and current.get(row["source_split_id"]) == row.get("source_subgroup_id")
            )
            else _generic_choice(row)
            for row in lessons
        ]
    lessons.sort(key=lambda row: (row["day"], row["starts"], row["subject"]))
    dates = (end - start).days + 1
    return {
        "start": start,
        "end": end,
        "complete": len(covered) == dates,
        # Preserve the legacy cached-data timestamp for existing clients.
        # Source verification is conveyed separately by source_checked and
        # oldest_required_checked_at.
        "last_success_at": max((row.checked_at for row in snapshots), default=None),
        "oldest_required_checked_at": (
            min(
                row.checked_at for row in snapshots if row.identity_verified and row.source_complete
            )
            if len(verified_covered) == dates
            else None
        ),
        "schedule_complete": len(covered) == dates,
        "links_complete": all(week["sdo_checked"] == week["sdo_total"] for week in week_freshness)
        and len(covered) == dates,
        "source_checked": len(verified_covered) == dates,
        "user_materialized": materialized,
        "oldest_links_checked_at": min(link_checks, default=None),
        "weeks": week_freshness,
        "lessons": lessons,
        "covered_dates": sorted(day.isoformat() for day in covered),
        "fallback_used": False,
        "choice_subjects": list(configured),
        "choice_memory": json.loads(member.ranepa_choice_memory or "{}")
        if connected and member is not None
        else {},
    }


async def personal_with_group_fallback(db, group_id, user_id, start: date, end: date):
    """One read projection: authoritative public coverage, then LK for the rest."""
    personal = await _personal_with_group_fallback(db, group_id, user_id, start, end)
    rows, covered, checked_at = await verified_public_period_state(db, group_id, start, end)
    result = overlay_verified_public(personal, rows, covered)
    if checked_at is not None:
        checks = [checked_at, personal.get("last_success_at")]
        result["last_success_at"] = max(
            value if value.tzinfo else value.replace(tzinfo=UTC)
            for value in checks
            if value is not None
        )
    await _fill_confirmed_subgroup_facts(db, group_id, user_id, result)
    return result


def _matching_choice_facts(personal, row, candidates, split, subgroup_options, selected):
    """Match only an exact dated occurrence, never an old room or another account's links."""
    configured = personal.get("choice_subjects", ())
    key = _choice_slot(row, configured)
    remembered = _remembered_choice(personal, row) if split is None else None
    if split is not None and split.id not in selected:
        return None
    if split is None and not remembered:
        return None
    matches = {}
    for item in candidates:
        if (
            item.get("source_scope") in {"common", "subgroup"}
            or item.get("personal_only")
            or item.get("choice_generic")
            or item.get("cancelled")
            or _choice_slot(item, configured) != key
        ):
            continue
        if split is not None:
            recognised = recognise(subgroup_options, text=item.get("teacher") or "")
            if recognised is None or recognised.id != selected[split.id]:
                continue
        elif normalized(item.get("subgroup_hint")) != normalized(remembered["stream_label"]):
            continue
        if not normalized(item.get("teacher")):
            continue
        identity = tuple(
            normalized(item.get(field))
            for field in ("teacher", "room", "subgroup_hint", "lesson_type")
        )
        matches.setdefault(identity, item)
    if len(matches) != 1:
        return None
    match = next(iter(matches.values()))
    return {
        "teacher": match.get("teacher"),
        "room": match.get("room"),
        "stream_label": match.get("subgroup_hint"),
        "lesson_type": match.get("lesson_type"),
        "confirmed_subgroup_facts": True,
    }


async def _fill_confirmed_subgroup_facts(db, group_id, user_id, personal):
    """Restore shared academic facts, with no transfer of account-private course URLs."""
    configured = personal.get("choice_subjects", ())
    own_slots = {
        _choice_slot(row, configured)
        for row in personal["lessons"]
        if row.get("personal_verified") and not row.get("choice_generic")
    }
    missing = {}
    for row in personal["lessons"]:
        key = _choice_slot(row, configured)
        if not row.get("cancelled") and key not in own_slots and _choice_known(row, configured):
            missing.setdefault(key, row)
    if not missing:
        return
    member = await db.scalar(
        select(Membership).where(
            Membership.group_id == group_id,
            Membership.user_id == user_id,
            Membership.status == "active",
        )
    )
    if member is None:
        return
    choices = (
        await db.scalars(select(MemberSubgroup).where(MemberSubgroup.membership_id == member.id))
    ).all()
    selected = {choice.split_id: choice.subgroup_id for choice in choices}
    splits = (await db.scalars(select(SubjectSplit).where(SubjectSplit.group_id == group_id))).all()
    options = (
        await db.scalars(select(Subgroup).where(Subgroup.split_id.in_([s.id for s in splits])))
    ).all()
    snapshots = (
        await db.scalars(
            select(RanepaPersonalSnapshot)
            .join(
                Membership,
                (Membership.group_id == RanepaPersonalSnapshot.group_id)
                & (Membership.user_id == RanepaPersonalSnapshot.user_id),
            )
            .where(
                RanepaPersonalSnapshot.group_id == group_id,
                RanepaPersonalSnapshot.identity_verified.is_(True),
                RanepaPersonalSnapshot.source_complete.is_(True),
                RanepaPersonalSnapshot.week_start <= personal["end"],
                RanepaPersonalSnapshot.week_end >= personal["start"],
                Membership.status == "active",
            )
        )
    ).all()
    by_slot = {}
    for snapshot in snapshots:
        for lesson in json.loads(snapshot.rows_json):
            key = _choice_slot(lesson, configured)
            if key in missing:
                by_slot.setdefault(key, []).append(lesson)
    for key, row in missing.items():
        split = _split_for_ranepa_subject(splits, row["subject"])
        facts = _matching_choice_facts(
            personal,
            row,
            by_slot.get(key, ()),
            split,
            [option for option in options if split is not None and option.split_id == split.id],
            selected,
        )
        if facts is not None:
            row.update(facts)


async def _personal_with_group_fallback(db, group_id, user_id, start: date, end: date):
    """Fill missing weeks only from peers with confirmed compatible subgroups."""
    result = await personal_period(db, group_id, user_id, start, end)
    if result["complete"]:
        return result
    members = (
        await db.scalars(
            select(Membership).where(
                Membership.group_id == group_id,
                Membership.status == "active",
            )
        )
    ).all()
    target = next((row for row in members if row.user_id == user_id), None)
    if target is None:
        return result
    member_by_user = {row.user_id: row for row in members}
    choices = (
        await db.scalars(
            select(MemberSubgroup).where(
                MemberSubgroup.membership_id.in_([row.id for row in members])
            )
        )
    ).all()
    by_member = {}
    for row in choices:
        by_member.setdefault(row.membership_id, {})[row.split_id] = row.subgroup_id
    splits = (await db.scalars(select(SubjectSplit).where(SubjectSplit.group_id == group_id))).all()
    own_weeks = set(
        (
            await db.scalars(
                select(RanepaPersonalSnapshot.week_start).where(
                    RanepaPersonalSnapshot.group_id == group_id,
                    RanepaPersonalSnapshot.user_id == user_id,
                    RanepaPersonalSnapshot.week_start <= end,
                    RanepaPersonalSnapshot.week_end >= start,
                )
            )
        ).all()
    )
    peers = (
        await db.scalars(
            select(RanepaPersonalSnapshot).where(
                RanepaPersonalSnapshot.group_id == group_id,
                RanepaPersonalSnapshot.user_id != user_id,
                RanepaPersonalSnapshot.identity_verified.is_(True),
                RanepaPersonalSnapshot.week_start <= end,
                RanepaPersonalSnapshot.week_end >= start,
            )
        )
    ).all()
    public_rows, public_dates, _ = await verified_public_period_state(db, group_id, start, end)
    public_days = set(public_dates)
    configured = [split.subject_name for split in splits]
    public_slots = {_choice_slot(row, configured) for row in public_rows}
    candidates = {}
    for source in peers:
        if source.week_start in own_weeks or source.user_id not in member_by_user:
            continue
        peer_choices = by_member.get(member_by_user[source.user_id].id, {})
        signature = frozenset(peer_choices.items())
        for lesson in json.loads(source.rows_json):
            # Re-shared rows are not independently verified by this account.
            # A subgroup change must not relabel another peer's lesson.
            if lesson.get("source_scope") in {"common", "subgroup"} or lesson.get("personal_only"):
                continue
            if not start <= date.fromisoformat(lesson["day"]) <= end:
                continue
            if (
                lesson["day"] in public_days
                and _choice_slot(lesson, configured) not in public_slots
            ):
                continue
            split = _split_for_ranepa_subject(splits, lesson["subject"])
            # A peer can establish the time of a split/choice lesson, not
            # which variant the recipient attends. No manual choice substitutes for LK.
            if (
                split is not None
                or is_choice_subject(lesson["subject"])
                or explicit_choice_hint(lesson.get("subgroup_hint"))
            ):
                key = (
                    lesson["day"],
                    lesson["starts"],
                    lesson["ends"],
                    lesson["subject"],
                    None,
                    None,
                    None,
                    None,
                )
                candidates.setdefault(key, []).append(
                    (source.user_id, signature, True, source.checked_at)
                )
                continue
            if has_unverified_subgroup_hint(lesson.get("subgroup_hint")):
                continue
            key = tuple(
                lesson.get(field)
                for field in (
                    "day",
                    "starts",
                    "ends",
                    "subject",
                    "teacher",
                    "room",
                    "lesson_type",
                    "subgroup_hint",
                )
            )
            candidates.setdefault(key, []).append(
                (source.user_id, signature, split is not None, source.checked_at)
            )
    for key, contributors in candidates.items():
        # A single identity-verified peer can confirm an ordinary group lesson.
        # Only subjects explicitly split by the headman require an exact matching
        # subgroup choice. The number of splits/subgroups is fully data-driven.
        day, starts, ends, subject, teacher, room, kind, stream = key
        result["lessons"].append(
            {
                "day": day,
                "starts": starts,
                "ends": ends,
                "subject": subject,
                "teacher": teacher,
                "room": room,
                "lesson_type": kind,
                "stream_label": stream,
                "online_url": None,
                "course_url": None,
                "link_state": None,
                "source_scope": "common",
                "choice_generic": any(item[2] for item in contributors),
            }
        )
        checked = max(item[3] for item in contributors)
        result["last_success_at"] = max(filter(None, (result["last_success_at"], checked)))
        result["fallback_used"] = True
    result["lessons"].sort(key=lambda row: (row["day"], row["starts"], row["subject"]))
    return result


def overlay_verified_public(personal, public_rows, covered_dates):
    """Replace only proven public coverage, never the farther LK horizon.

    Input rows are normalized snapshot rows; only a caller with verified
    complete date coverage may supply covered_dates. Individual-only lessons
    require explicit provenance to be treated as personal-only. Nonconflicting
    complete own LK observations may remain preliminary, never authoritative.
    """
    dates = set(covered_dates)
    if not dates:
        return {
            **personal,
            "lessons": [
                {**row, "schedule_source": "lk_preliminary"} for row in personal["lessons"]
            ],
        }
    configured = personal.get("choice_subjects", ())
    own_rows = personal["lessons"]
    public_keys = {_choice_slot(row, configured) for row in public_rows}
    by_day = {}
    for row in public_rows:
        by_day.setdefault(row["day"], []).append(row)

    # The public timetable sometimes lists mutually exclusive subjects as
    # separate simultaneous cards, with an explicit alternative marker on one.
    # A complete own LK observation may select an already-visible public subject
    # in that exact interval. Never infer a different subject from time alone.
    public_slots = {}
    for row in public_rows:
        if row["day"] in dates and not row.get("cancelled"):
            public_slots.setdefault(_choice_slot(row, configured)[:3], []).append(row)
    selected_subjects = {}
    unresolved_slots = set()
    for slot, variants in public_slots.items():
        subjects = {_choice_slot(row, configured)[-1] for row in variants}
        if len(subjects) < 2 or not any(row.get("has_alternatives") for row in variants):
            continue
        observed = {
            _choice_slot(item, configured)[-1]
            for item in own_rows
            if _choice_slot(item, configured)[:3] == slot
            and item.get("personal_verified")
            and item.get("personal_complete")
            and item.get("source_scope") not in {"common", "subgroup"}
            and not item.get("choice_generic")
            and not item.get("personal_only")
            and not item.get("cancelled")
        }
        if len(observed) == 1 and observed <= subjects:
            selected_subjects[slot] = next(iter(observed))
        else:
            unresolved_slots.add(slot)

    def retain_preliminary(row):
        if row["day"] not in dates:
            return True
        if not row.get("personal_verified") or row.get("source_scope") in {"common", "subgroup"}:
            return False
        key = _choice_slot(row, configured)
        if key in public_keys:
            return False
        if row.get("personal_only"):
            return True
        # The real LK has no individual-subject flag. A complete own read
        # establishes an observation, not that the subject is personal-only.
        # Keep a nonconflicting observation locally, never assert that it
        # overrides the public schedule or resurrect a moved same-day lesson.
        if not row.get("personal_complete") or row.get("choice_generic") or row.get("cancelled"):
            return False
        for common in by_day.get(row["day"], ()):
            if _choice_name(common["subject"], configured) == key[-1]:
                return False
            if time.fromisoformat(row["starts"]) < time.fromisoformat(common["ends"]) and (
                time.fromisoformat(common["starts"]) < time.fromisoformat(row["ends"])
            ):
                return False
        return True

    result = [
        {**row, "schedule_source": "lk_preliminary"} for row in own_rows if retain_preliminary(row)
    ]

    for row in public_rows:
        if row["day"] not in dates:
            continue
        occurrence = _choice_slot(row, configured)
        selected = selected_subjects.get(occurrence[:3])
        if selected is not None and occurrence[-1] != selected and not row.get("cancelled"):
            continue
        base = {
            **row,
            "stream_label": row.get("subgroup_hint"),
            "source_scope": "public",
            "personal_verified": False,
            "online_url": None,
            "course_url": None,
            "schedule_source": "public",
        }
        # A hidden alternative is not proof of a different subject. Keep the
        # visible public subject and redact unverified variant details.
        if row.get("has_alternatives"):
            base["choice_generic"] = True
        key = _choice_slot(base, configured)
        if _choice_known(base, configured):
            base = {
                **_generic_choice(base),
                "cancelled": bool(row.get("cancelled")),
                "source_scope": "public",
                "schedule_source": "public",
            }
            if not base["cancelled"]:
                matches = [
                    item
                    for item in own_rows
                    if item.get("personal_verified")
                    and not item.get("choice_generic")
                    and not item.get("cancelled")
                    and _choice_slot(item, configured) == key
                ]
                signatures = {
                    tuple(normalized(item.get(f)) for f in ("teacher", "room", "stream_label"))
                    for item in matches
                }
                if len(signatures) == 1:
                    base.update(
                        {
                            field: matches[0].get(field)
                            for field in ("teacher", "room", "stream_label", "lesson_type")
                        }
                    )
                    base["choice_generic"] = False
                    base["personal_verified"] = True
                elif not matches:
                    remembered = _remembered_choice(personal, row)
                    if remembered:
                        base.update(remembered)
        # Existing cached links are usable only on matching verified own
        # occurrences with the same room and teacher; never establish format.
        if not base.get("cancelled") and not _physical_location(base.get("room")):
            matches = [
                item
                for item in own_rows
                if item.get("personal_verified")
                and not item.get("cancelled")
                and _choice_slot(item, configured) == key
                and normalized(item.get("teacher")) == normalized(base.get("teacher"))
                and normalized(item.get("room")) == normalized(base.get("room"))
            ]
            if len(matches) == 1 and normalized(base.get("room")):
                meeting = matches[0].get("online_url")
                course = matches[0].get("course_url")
                if meeting and _safe_link(meeting):
                    base["online_url"] = meeting
                if course and _safe_course(course) and base.get("room") == "СДО":
                    base["course_url"] = course
        if occurrence[:3] in unresolved_slots and not base.get("cancelled"):
            base["alternative_slot"] = True
        result.append(base)
    covered = set(personal.get("covered_dates", ())) | dates
    return {
        **personal,
        "lessons": result,
        "covered_dates": sorted(covered),
        "public_covered_dates": sorted(dates),
        "complete": len(covered) == (personal["end"] - personal["start"]).days + 1,
        "schedule_complete": len(covered) == (personal["end"] - personal["start"]).days + 1,
    }


def schedule_projection(personal, group, *, additional=(), keep_choice=False):
    """Existing app contract backed only by account-scoped or guarded peer rows."""
    zone = ZoneInfo(group.timezone)
    lessons = []
    for row in personal_student_rows(personal, additional):
        key = "\x1f".join(
            str(row.get(field) or "")
            for field in ("day", "starts", "ends", "subject", "teacher", "room", "stream_label")
        )
        identity = sha256(key.encode()).hexdigest()[:24]
        day = row["day"]
        if row.get("choice_generic"):
            identity = sha256(
                "\x1f".join(_choice_slot(row, personal.get("choice_subjects", ()))).encode()
            ).hexdigest()[:24]
        lessons.append(
            {
                "id": f"ranepa:{day}:{identity}",
                "subject": row["subject"],
                "teacher": row["teacher"] or None,
                "starts_at": datetime.fromisoformat(f"{day}T{row['starts']}")
                .replace(tzinfo=zone)
                .isoformat(),
                "ends_at": datetime.fromisoformat(f"{day}T{row['ends']}")
                .replace(tzinfo=zone)
                .isoformat(),
                "location": row["room"] or None,
                **(
                    {"stream_label": row["stream_label"]}
                    if row.get("choice_slot") and row.get("stream_label")
                    else {}
                ),
                **(
                    {"personalization_source": row["personalization_source"]}
                    if row.get("personalization_source")
                    else {}
                ),
                "online_url": None if _physical_location(row.get("room")) else row["online_url"],
                "course_url": None
                if _physical_location(row.get("room"))
                else row.get("course_url"),
                "status": "cancelled" if row.get("cancelled") else "scheduled",
                **(
                    {"schedule_source": row["schedule_source"]}
                    if row.get("schedule_source")
                    else {}
                ),
                **({"choice_slot": True} if keep_choice and row.get("choice_slot") else {}),
            }
        )
    return {
        "generated_at": datetime.now(UTC),
        "group_timezone": group.timezone,
        "start": personal["start"],
        "end": personal["end"],
        "week_state": "ready" if personal["complete"] else "needs_clarification",
        "first_week_anchor": group.first_week_anchor,
        "selected_week": None,
        "lessons": lessons,
    }


def schedule_with_group_fallback(personal, published, group, *, selected_subgroup_ids=()):
    """Merge individual occurrences without treating an absent row as cancellation.

    The published occurrence retains its stable public ID. Only an explicit
    verified source cancellation can mark it cancelled, and ambiguous matches
    preserve both original published entries instead of hiding either.
    """
    zone = ZoneInfo(group.timezone)
    configured = personal.get("choice_subjects", ())

    def raw(row):
        start = datetime.fromisoformat(row["starts_at"]).astimezone(zone)
        end = datetime.fromisoformat(row["ends_at"]).astimezone(zone)
        return {
            "day": start.date().isoformat(),
            "starts": start.time().isoformat(),
            "ends": end.time().isoformat(),
            "subject": row["subject"],
            "teacher": row.get("teacher"),
            "room": row.get("location"),
            "subgroup_id": row.get("subgroup_id"),
            "cancelled": row.get("status") == "cancelled",
        }

    public_dates = set(personal.get("public_covered_dates", ()))
    published_rows = [
        dict(row)
        for row in published["lessons"]
        if datetime.fromisoformat(row["starts_at"]).astimezone(zone).date().isoformat()
        not in public_dates
    ]
    additional = [raw(row) for row in published_rows]
    personal_view = schedule_projection(personal, group, additional=additional, keep_choice=True)
    choice_keys = {
        _choice_slot(raw(row), configured)
        for row in personal_view["lessons"]
        if row.get("choice_slot")
    }
    # The published calendar can itself contain several subgroup variants.
    published_choices = {}
    for row in published_rows:
        key = _choice_slot(raw(row), configured)
        if _choice_known(raw(row), configured) or key in choice_keys:
            published_choices.setdefault(key, []).append(row)
    for key in published_choices:
        choice_keys.add(key)
    result = [
        row for row in published_rows if _choice_slot(raw(row), configured) not in choice_keys
    ]
    selected_ids = {str(value) for value in selected_subgroup_ids}
    for key, variants in published_choices.items():
        active = [row for row in variants if row.get("status") != "cancelled"]
        matched = [row for row in active if str(row.get("subgroup_id")) in selected_ids]
        signatures = {
            (normalized(row.get("teacher")), normalized(row.get("location"))) for row in matched
        }
        selected = matched[0] if len(signatures) == 1 else None
        existing = [
            row
            for row in personal_view["lessons"]
            if _choice_slot(raw(row), configured) == key and row.get("choice_slot")
        ]
        if existing:
            # Editor-authored dates may fill an exact chosen subgroup, never a peer's
            # private LK data. Verified personal facts and public coverage still win.
            if len(existing) == 1 and selected and existing[0]["status"] != "cancelled":
                target = existing[0]
                if not target.get("teacher") or (
                    normalized(target.get("teacher")) == normalized(selected.get("teacher"))
                ):
                    for field in ("teacher", "location"):
                        if not target.get(field):
                            target[field] = selected.get(field)
            continue
        if active:
            row = dict(selected or active[0])
            row.update(online_url=None, course_url=None)
            if selected is None:
                row.update(teacher=None, location=None)
                row.pop("subgroup_id", None)
                remembered = _remembered_choice(personal, raw(row))
                if remembered:
                    row.update(remembered)
            result.append(row)
    conflicts = 0

    def occurrence(row):
        start_at = datetime.fromisoformat(row["starts_at"]).astimezone(zone)
        end_at = datetime.fromisoformat(row["ends_at"]).astimezone(zone)
        return (
            start_at.date(),
            start_at.time().replace(tzinfo=None),
            end_at.time().replace(tzinfo=None),
            normalized(row["subject"]),
        )

    for source in personal_view["lessons"]:
        if source.pop("choice_slot", False):
            result.append(source)
            continue
        key = occurrence(source)
        candidates = [
            index
            for index, published_row in enumerate(result)
            if occurrence(published_row) == key
            and (
                not normalized(source.get("teacher"))
                or not normalized(published_row.get("teacher"))
                or normalized(source.get("teacher")) == normalized(published_row.get("teacher"))
            )
        ]
        if len(candidates) != 1:
            if candidates:
                conflicts += 1
            result.append(source)
            continue
        index = candidates[0]
        old = result[index]
        if old.get("status") == "cancelled" and source["status"] != "cancelled":
            # A successful source read does not implicitly reverse editorial cancellation.
            continue
        merged = dict(old)
        if source.get("schedule_source"):
            merged["schedule_source"] = source["schedule_source"]
        for field in ("teacher", "location", "online_url", "course_url"):
            if source.get(field) is not None:
                merged[field] = source[field]
        if _physical_location(merged.get("location")):
            merged["online_url"] = None
            merged["course_url"] = None
        if source["status"] == "cancelled":
            merged["status"] = "cancelled"
        result[index] = merged
    if conflicts:
        LOGGER.warning("ranepa_schedule_occurrence_conflict count=%d", conflicts)
    for row in result:
        if _physical_location(row.get("location")):
            row["online_url"] = None
            if "course_url" in row:
                row["course_url"] = None
    result.sort(key=lambda row: (row["starts_at"], row["id"]))
    personal_view["lessons"] = result
    personal_view["week_state"] = (
        "ready"
        if personal["complete"]
        else published["week_state"]
        if published["lessons"]
        else "needs_clarification"
    )
    personal_view["selected_week"] = published["selected_week"]
    return personal_view
