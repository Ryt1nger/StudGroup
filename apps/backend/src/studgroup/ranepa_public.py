"""Conservative extraction of visible RANEPA timetable cards.

This parser produces preview data only. A successful parse does not establish
that the source returned every lesson in the requested week.
"""

import re
from datetime import date, time, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from studgroup.ranepa_discovery import exact_code_match
from studgroup.ranepa_probe import SCHEDULE_URL, SourceAccessError, _VisibleText, public_group_url
from studgroup.ranepa_schedule import (
    ExternalLesson,
    WeekSnapshot,
    group_code,
    is_choice_subject,
    normalized,
)

DAY_RE = re.compile(
    r"^(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})\s+"
    r"(понедельник|вторник|среда|четверг|пятница|суббота|воскресенье|сегодня|завтра|вчера)$"
)
DATE_RE = re.compile(r"^(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})$")
LESSON_TIME_RE = re.compile(r"^(\d{1,2})\s*:\s*(\d{2})\s*[-–—]\s*(\d{1,2})\s*:\s*(\d{2})$")
LESSON_TYPES = {
    "лекционные занятия",
    "практические занятия",
    "лабораторные занятия",
    "семинарские занятия",
}
SUBGROUP_RE = re.compile(r"^(?:подгруппа|группа|гр\.?)\s*№?\s*[1-6]$", re.IGNORECASE)
ALTERNATIVES_RE = re.compile(r"^(?:\+\s*\d+\s*)?др\.?\s*занятия(?:\s*\(\d+\))?$")


def _source_day(value: str, weekday: str, today: date | None = None) -> date:
    first, second, year = (int(part) for part in re.split(r"[/.-]", value))
    try:
        # Slash dates on the public timetable are month/day/year.
        day = date(year, first, second) if "/" in value else date(year, second, first)
    except ValueError:
        raise SourceAccessError("invalid_source_day") from None
    weekdays = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
    relative = {"сегодня": 0, "завтра": 1, "вчера": -1}
    if weekday in relative:
        if today is not None and day != today + timedelta(days=relative[weekday]):
            raise SourceAccessError("invalid_source_day")
    elif day.weekday() != weekdays.index(weekday):
        raise SourceAccessError("invalid_source_day")
    return day


def _calendar_chunks(values):
    """Join a split numeric date/weekday heading, without joining lesson fields."""
    chunks = [" ".join(value.split()) for value in values if value.strip()]
    result = []
    index = 0
    while index < len(chunks):
        chunk = chunks[index]
        if index + 1 < len(chunks):
            combined = f"{chunk} {chunks[index + 1]}"
            if DAY_RE.fullmatch(normalized(combined)):
                result.append(combined)
                index += 2
                continue
        result.append(chunk)
        index += 1
    return result


def observed_public_days(html: str, *, today: date | None = None) -> tuple[date, ...]:
    """Dates actually present in source headings, never the requested window."""
    parser = _VisibleText()
    parser.feed(html)
    days = set()
    for chunk in _calendar_chunks(parser.chunks):
        heading = DAY_RE.fullmatch(normalized(chunk))
        if heading:
            days.add(_source_day(*heading.groups(), today=today))
    return tuple(sorted(days))


def public_group_slots(snapshot: WeekSnapshot) -> WeekSnapshot:
    """Public elective cards establish only a subject and time, not membership.

    Keep raw extraction unchanged for diagnostics. Do not select any of the
    public elective teachers, rooms, streams or upstream variant IDs.
    """
    rows = list(snapshot.indexed().values())

    def slot(row):
        return (row.day, row.starts, row.ends, normalized(row.subject))

    variants = {}
    for row in rows:
        variants.setdefault(slot(row), set()).add(
            (
                normalized(row.teacher),
                normalized(row.room),
                normalized(row.subgroup_hint),
            )
        )
    # A stream label on the public page is not necessarily a personal
    # subgroup: common lectures are also labelled with their teaching stream.
    # Redact a slot only when its subject is explicitly optional, it has an
    # explicit subgroup marker, or the same subject/time has parallel cards.
    choice_keys = {
        slot(row)
        for row in rows
        if is_choice_subject(row.subject)
        or bool(SUBGROUP_RE.fullmatch(row.subgroup_hint or ""))
        or len(variants[slot(row)]) > 1
    }
    shared = {}
    ordinary = []
    for row in rows:
        key = slot(row)
        if key not in choice_keys:
            # Do not expose a source stream as a confirmed personal choice.
            ordinary.append(
                ExternalLesson(
                    day=row.day,
                    starts=row.starts,
                    ends=row.ends,
                    subject=row.subject,
                    teacher=row.teacher,
                    room=row.room,
                    lesson_type=row.lesson_type,
                    upstream_id=row.upstream_id,
                    cancelled=row.cancelled,
                    has_alternatives=row.has_alternatives,
                )
            )
            continue
        old = shared.get(key)
        shared[key] = ExternalLesson(
            day=row.day,
            starts=row.starts,
            ends=row.ends,
            subject=old.subject if old else row.subject,
            cancelled=row.cancelled and (old is None or old.cancelled),
            choice_generic=True,
            has_alternatives=row.has_alternatives or bool(old and old.has_alternatives),
        )
    return WeekSnapshot(
        snapshot.group_code,
        snapshot.week_start,
        snapshot.week_end,
        tuple(ordinary) + tuple(shared.values()),
    )


def verified_public_dom_weeks(days: list[dict], code: str, today: date) -> tuple[WeekSnapshot, ...]:
    """Build authoritative candidates from cards bound to their day containers.

    The public page uses two adjacent week columns. Flattening the whole page
    can associate a card with the wrong date and loses headings when controls
    occur between the numeric date and weekday. The browser therefore returns
    a small, deterministic projection of each ``.schedule-day`` container.
    """
    expected = group_code(code)
    if not isinstance(days, list) or len(days) != 14:
        raise SourceAccessError("public_date_coverage_unverified")
    observed = []
    lessons = []
    for item in days:
        if not isinstance(item, dict):
            raise SourceAccessError("public_date_coverage_unverified")
        date_text = " ".join(str(item.get("date") or "").split())
        weekday = normalized(str(item.get("weekday") or ""))
        match = DATE_RE.fullmatch(date_text)
        if match is None or not weekday:
            raise SourceAccessError("public_date_coverage_unverified")
        day = _source_day(match.group(1), weekday, today=today)
        observed.append(day)
        cards = item.get("cards")
        if not isinstance(cards, list):
            raise SourceAccessError("public_card_coverage_unverified")
        for card in cards:
            if not isinstance(card, dict):
                raise SourceAccessError("public_card_coverage_unverified")
            clock = LESSON_TIME_RE.fullmatch(" ".join(str(card.get("time") or "").split()))
            subject = " ".join(str(card.get("subject") or "").split())
            if clock is None or not subject:
                raise SourceAccessError("public_card_coverage_unverified")
            room = " ".join(str(card.get("room") or "").split()) or None
            teacher = " ".join(str(card.get("teacher") or "").split()) or None
            stream = (
                " | ".join(
                    value
                    for value in (
                        " ".join(str(raw).split())
                        for raw in (
                            card.get("groups") if isinstance(card.get("groups"), list) else []
                        )
                    )
                    if value
                )
                or None
            )
            try:
                lessons.append(
                    ExternalLesson(
                        day=day,
                        starts=time(int(clock[1]), int(clock[2])),
                        ends=time(int(clock[3]), int(clock[4])),
                        subject=subject,
                        teacher=teacher,
                        room=room,
                        subgroup_hint=stream,
                        cancelled=bool(card.get("cancelled"))
                        or bool(
                            re.search(
                                r"\bотмен(?:ено|ена|ены|ен|ён)\b",
                                str(card.get("status_text") or ""),
                                re.IGNORECASE,
                            )
                        ),
                        has_alternatives=bool(card.get("has_alternatives")),
                    )
                )
            except (TypeError, ValueError):
                raise SourceAccessError("invalid_source_lesson") from None
    start = observed[0]
    if (
        start.weekday() != 0
        or tuple(observed) != tuple(start + timedelta(days=index) for index in range(14))
        or not start <= today <= observed[-1]
        or not lessons
    ):
        raise SourceAccessError("public_date_coverage_unverified")
    try:
        raw = WeekSnapshot(expected, start, observed[-1], tuple(lessons))
        public = public_group_slots(raw)
    except ValueError:
        raise SourceAccessError("conflicting_source_lesson") from None
    return tuple(
        WeekSnapshot(
            public.group_code,
            monday,
            monday + timedelta(days=6),
            tuple(row for row in public.lessons if monday <= row.day <= monday + timedelta(days=6)),
        )
        for monday in (start, start + timedelta(days=7))
    )


def extract_public_schedule(
    html: str,
    expected_group_code: str,
    week_start: date,
    week_end: date,
    *,
    today: date | None = None,
) -> WeekSnapshot:
    """Parse bounded cards; reject ambiguous partial cards rather than silently lose lessons."""
    code = group_code(expected_group_code)
    parser = _VisibleText()
    parser.feed(html)
    chunks = _calendar_chunks(parser.chunks)
    visible = normalized(" ".join(chunks))
    if any(marker in visible for marker in ("captcha", "капча", "recaptcha")):
        raise SourceAccessError("captcha_required")
    if normalized(code) not in visible:
        raise SourceAccessError("group_identity_not_confirmed")

    current_day = None
    lessons: dict[tuple[str, ...], ExternalLesson] = {}
    for index, chunk in enumerate(chunks):
        heading = DAY_RE.fullmatch(normalized(chunk))
        if heading:
            current_day = _source_day(*heading.groups(), today=today)
            continue
        if current_day is None or not week_start <= current_day <= week_end:
            continue
        clock = LESSON_TIME_RE.fullmatch(chunk)
        if clock is None:
            continue
        # Stop at the next card or day. Never borrow missing fields from it.
        following = []
        for value in chunks[index + 1 :]:
            if DAY_RE.fullmatch(normalized(value)) or LESSON_TIME_RE.fullmatch(value):
                break
            following.append(value)
        kinds = [i for i, value in enumerate(following) if normalized(value) in LESSON_TYPES]
        if not kinds:
            continue  # Timeline labels alone are not lesson cards.
        if len(kinds) != 1 or kinds[0] != 2 or len(following) < 5:
            raise SourceAccessError("incomplete_source_lesson")
        room, subject, kind, teacher, card_code = following[:5]
        if normalized(group_code(card_code)) != normalized(code):
            raise SourceAccessError("group_identity_not_confirmed")
        trailing = following[5:]
        alternatives = any(ALTERNATIVES_RE.fullmatch(normalized(value)) for value in trailing)
        trailing = [value for value in trailing if not ALTERNATIVES_RE.fullmatch(normalized(value))]
        if len(trailing) > 1 or (trailing and not SUBGROUP_RE.fullmatch(trailing[0])):
            raise SourceAccessError("incomplete_source_lesson")
        try:
            starts = time(int(clock[1]), int(clock[2]))
            ends = time(int(clock[3]), int(clock[4]))
            row = ExternalLesson(
                day=current_day,
                starts=starts,
                ends=ends,
                subject=subject,
                room=room,
                teacher=teacher,
                lesson_type=kind,
                subgroup_hint=trailing[0] if trailing else None,
                has_alternatives=alternatives,
            )
        except (ValueError, TypeError):
            raise SourceAccessError("invalid_source_lesson") from None
        old = lessons.get(row.identity())
        if old is not None and old.attributes() != row.attributes():
            raise SourceAccessError("conflicting_source_lesson")
        lessons[row.identity()] = row

    return WeekSnapshot(code, week_start, week_end, tuple(lessons.values()))


async def scroll_public_page(page, *, max_steps: int = 120, settle_ms: int = 350):
    """Bounded read-only scroll; fail closed if the bottom never stabilizes.

    This is a browser probe, not proof of date coverage or of a full DOM.
    In particular a virtualized calendar may require card-by-card capture.
    """
    await page.evaluate("window.scrollTo(0, 0)")
    previous = None
    stable = 0
    for _ in range(max_steps):
        await page.wait_for_timeout(settle_ms)
        position = await page.evaluate(
            """() => {
                const root = document.scrollingElement || document.documentElement;
                return {top: root.scrollTop, height: root.scrollHeight,
                        viewport: root.clientHeight};
            }"""
        )
        bottom = position["top"] + position["viewport"] >= position["height"] - 2
        if bottom and position == previous:
            stable += 1
            if stable >= 2:
                return
        else:
            stable = 0
        previous = position
        if not bottom:
            await page.evaluate("window.scrollBy(0, Math.max(100, innerHeight * 0.75))")
    raise SourceAccessError("public_scroll_incomplete")


def verified_public_weeks(html: str, code: str, today: date) -> tuple[WeekSnapshot, ...]:
    """Fail closed: no replacement until all 14 calendar dates are observed.

    This conservative candidate contract must be calibrated against the real DOM.
    A preview can be useful while not satisfying the authoritative contract.
    """
    days = observed_public_days(html, today=today)
    if len(days) != 14:
        raise SourceAccessError("public_date_coverage_unverified")
    start = days[0]
    if (
        start.weekday() != 0
        or days != tuple(start + timedelta(days=i) for i in range(14))
        or not start <= today <= days[-1]
    ):
        raise SourceAccessError("public_date_coverage_unverified")
    raw = extract_public_schedule(html, code, start, days[-1], today=today)
    parser = _VisibleText()
    parser.feed(html)
    # A range-shaped visible card with no parsed subject must not disappear.
    # Duplicate labels cause a conservative rejection rather than a false cancel.
    clock_count = sum(bool(LESSON_TIME_RE.fullmatch(chunk.strip())) for chunk in parser.chunks)
    if clock_count != len(raw.lessons) or not raw.lessons:
        raise SourceAccessError("public_card_coverage_unverified")
    public = public_group_slots(raw)
    return tuple(
        WeekSnapshot(
            public.group_code,
            monday,
            monday + timedelta(days=6),
            tuple(row for row in public.lessons if monday <= row.day <= monday + timedelta(days=6)),
        )
        for monday in (start, start + timedelta(days=7))
    )


def visible_group_identity(text: str, code: str) -> bool:
    """Check the rendered schedule title, not a prefilled search input."""
    value = normalized(re.sub(r"[‐‑‒–—−]", "-", text))
    expected = normalized(group_code(code))
    return bool(re.search(r"расписание\s*:\s*" + re.escape(expected) + r"(?![\w-])", value))


async def read_public_browser(page, code: str, group_uuid: UUID, today: date):
    """Read the rendered public page without clicking alternative lesson variants."""
    response = await page.goto(
        public_group_url(group_uuid), wait_until="domcontentloaded", timeout=25000
    )
    if response is None or response.status != 200:
        raise SourceAccessError("source_http_error")
    url = urlsplit(page.url)
    params = parse_qs(url.query)
    if (
        url.scheme != "https"
        or url.hostname != "my.ranepa.ru"
        or params.get("by") != ["agroup"]
        or params.get("type") != ["schedule"]
        or params.get("f") != [str(group_uuid)]
    ):
        raise SourceAccessError("group_identity_not_confirmed")
    for _ in range(12):
        if "captcha" in normalized(await page.title()):
            raise SourceAccessError("captcha_required")
        text = await page.locator("body").inner_text(timeout=5000)
        body = normalized(text)
        if any(marker in body for marker in ("captcha", "капча", "проверка, что вы не робот")):
            raise SourceAccessError("captcha_required")
        if visible_group_identity(text, code):
            break
        await page.wait_for_timeout(1000)
    else:
        raise SourceAccessError("group_identity_not_confirmed")
    await scroll_public_page(page)
    # Bind each card to its own day container. The source lays two weeks out in
    # adjacent columns, and flattening all text can assign a card to a date in
    # the other column. Do not click the source's alternative-lesson controls.
    days = await page.evaluate(
        r"""() => {
            const text = (root, selector) => root.querySelector(selector)?.textContent?.trim() || '';
            return [...document.querySelectorAll('.schedule-day')].map((day) => ({
                date: text(day, '.schedule_day_date'),
                weekday: text(day, '.schedule_day_day'),
                cards: [...day.querySelectorAll('.pair')].map((pair) => {
                    const body = pair.innerText || '';
                    return {
                        time: text(pair, '.time'),
                        room: text(pair, '.room'),
                        subject: text(pair, '.disc'),
                        teacher: text(pair, '.lect'),
                        groups: [...pair.querySelectorAll('.groups')]
                            .map((node) => node.textContent.trim()).filter(Boolean),
                        status_text: body,
                        has_alternatives: /(?:^|\s)др\.?\s*занятия(?:\s|$)/i.test(body),
                    };
                }),
            }));
        }"""
    )
    if len(str(days).encode()) > 2_000_000:
        raise SourceAccessError("response_too_large")
    return verified_public_dom_weeks(days, code, today)


async def discover_public_group(page, code: str) -> UUID:
    """Select an exact visible academic group, not a guessed UUID."""
    await page.goto(SCHEDULE_URL, wait_until="domcontentloaded", timeout=25000)
    # The root selector page loads its controls asynchronously and is notably
    # slower than a direct UUID page. Wait for the real group input instead of
    # assuming the first DOMContentLoaded shell is complete.
    for _ in range(25):
        if "captcha" in normalized(await page.title()):
            raise SourceAccessError("captcha_required")
        body = normalized(await page.locator("body").inner_text())
        if any(marker in body for marker in ("captcha", "капча", "проверка, что вы не робот")):
            raise SourceAccessError("captcha_required")
        tab = page.get_by_text("Академ. группы", exact=False).first
        if await tab.is_visible():
            await tab.click(timeout=3000)
        group_input = page.locator("input.schedule-control-input")
        if await group_input.count() and await group_input.first.is_visible():
            break
        await page.wait_for_timeout(1000)
    else:
        raise SourceAccessError("group_controls_not_found")
    for selector in (
        "input.schedule-control-input",
        'input[placeholder*="групп" i]',
        'input[role="combobox"]',
        'input[type="search"]',
        'input[autocomplete="off"]',
    ):
        controls = page.locator(selector)
        for index in range(min(await controls.count(), 8)):
            control = controls.nth(index)
            if not await control.is_visible():
                continue
            matches = []
            await control.fill("", timeout=3000)
            await control.press_sequentially(code, delay=75, timeout=5000)
            # The live site renders autocomplete rows as plain <li> nodes,
            # without an ARIA option role. Keep role support for compatible
            # layouts, but do not depend on it.
            options = page.locator('[role="option"], li')
            for _ in range(12):
                matches = []
                for n in range(min(await options.count(), 100)):
                    option = options.nth(n)
                    if await option.is_visible() and exact_code_match(
                        await option.inner_text(), code
                    ):
                        matches.append(option)
                if matches:
                    break
                await page.wait_for_timeout(500)
            if len(matches) > 1:
                raise SourceAccessError("ambiguous_group")
            if len(matches) != 1:
                continue
            await matches[0].click(timeout=3000)
            submit = page.get_by_role("button", name="Смотреть расписание")
            if await submit.is_visible():
                # The live control is continuously repositioned while the
                # autocomplete closes. It is already visible and the exact
                # academic code has been selected, so waiting for Playwright's
                # extra "stable" state creates intermittent false timeouts.
                await submit.click(timeout=3000, force=True)
            for _ in range(20):
                url = urlsplit(page.url)
                params = parse_qs(url.query)
                if url.hostname == "my.ranepa.ru" and params.get("by") == ["agroup"]:
                    break
                await page.wait_for_timeout(500)
            url = urlsplit(page.url)
            params = parse_qs(url.query)
            if url.hostname != "my.ranepa.ru" or params.get("by") != ["agroup"]:
                raise SourceAccessError("group_identity_not_confirmed")
            values = params.get("f", [])
            if len(values) != 1:
                raise SourceAccessError("group_identity_not_confirmed")
            try:
                discovered = UUID(values[0])
            except ValueError:
                raise SourceAccessError("group_identity_not_confirmed") from None
            # URL mutation starts before the full schedule navigation settles.
            # A second reader navigation during that transition is aborted by
            # Chromium, so wait for the discovered page before returning.
            await page.wait_for_load_state("domcontentloaded", timeout=25000)
            return discovered
    raise SourceAccessError("group_not_found")
