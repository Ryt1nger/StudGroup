"""Resolve unambiguous event date words against the evidence's local send date."""

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}
_RELATIVE = {"вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2, "через неделю": 7}
_WEEKDAYS = {
    "понедельник": 0,
    "вторник": 1,
    "среду": 2,
    "четверг": 3,
    "пятницу": 4,
    "субботу": 5,
    "воскресенье": 6,
}
_DATE_WORD = re.compile(
    r"(?<![\w./])(?:(?P<relative>послезавтра|завтра|сегодня|вчера|через неделю)"
    r"|в (?P<weekday>" + "|".join(_WEEKDAYS) + r")"
    r"|(?P<day>\d{1,2}) (?P<month>" + "|".join(_MONTHS) + r")"
    r"(?: (?P<year>\d{4})(?: года| г\.)?)?"
    r"|(?P<num_day>\d{1,2})\.(?P<num_month>\d{1,2})"
    r"(?:\.(?P<num_year>\d{4}|\d{2}))?)(?![\w/]|\.\d)"
)
_CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
_AMBIGUOUS = re.compile(r"\b(?:или|либо|примерно|ориентировочно|возможно)\b")


def _text(value):
    return " ".join((value or "").casefold().replace("ё", "е").split())


def _day(match, anchor):
    if match["relative"]:
        return anchor + timedelta(days=_RELATIVE[match["relative"]])
    if match["weekday"]:
        delta = (_WEEKDAYS[match["weekday"]] - anchor.weekday()) % 7
        return anchor + timedelta(days=delta) if delta else None
    year_text = match["year"] or match["num_year"]
    if year_text and len(year_text) == 2:
        century = anchor.year // 100 * 100
        years = [century + int(year_text) + offset for offset in (-100, 0, 100)]
    elif year_text:
        years = [int(year_text)]
    else:
        years = [anchor.year - 1, anchor.year, anchor.year + 1]
    day = int(match["day"] or match["num_day"])
    month = _MONTHS[match["month"]] if match["month"] else int(match["num_month"])
    candidates = []
    for year in years:
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda day: abs((day - anchor).days))
    if len(candidates) > 1 and abs(candidates[0] - anchor) == abs(candidates[1] - anchor):
        return None
    return candidates[0]


def resolve_event_date(when_text, source_text, sent_at, timezone):
    """Return a source-supported local day and optional exact clock, never a processing date."""
    when, source = _text(when_text), _text(source_text)
    if not when or not source or sent_at is None or _AMBIGUOUS.search(when):
        return None
    words = list(_DATE_WORD.finditer(when))
    evidence = list(_DATE_WORD.finditer(source))
    if len(words) != 1 or not evidence:
        return None
    expected = words[0]
    zone = ZoneInfo(timezone)
    stamp = sent_at if sent_at.tzinfo else sent_at.replace(tzinfo=UTC)
    anchor = stamp.astimezone(zone).date()
    day = _day(expected, anchor)
    if day is None:
        return None
    relative = bool(expected["relative"] or expected["weekday"])
    if relative:
        # A forwarded poster with an explicit date must not be reinterpreted
        # as tomorrow. A genuinely ambiguous relative phrase stays unresolved.
        if _AMBIGUOUS.search(source) or any(
            item["relative"] != expected["relative"] or item["weekday"] != expected["weekday"]
            for item in evidence
        ):
            return None
        matched = evidence
    else:
        # A message can announce several events or a registration deadline.
        # Match only the particular explicit calendar day named by this card.
        matched = [
            item
            for item in evidence
            if not (item["relative"] or item["weekday"]) and _day(item, anchor) == day
        ]
    if not matched:
        return None
    clocks, source_clocks = _CLOCK.findall(when), _CLOCK.findall(source)
    clock = None
    # Only an exact clock following the matching date is sufficient when
    # the announcement contains multiple times.
    if (
        len(clocks) == 1
        and clocks[0] in source_clocks
        and (
            len(set(source_clocks)) == 1
            or any(
                clocks[0] in _CLOCK.findall(source[item.end() : item.end() + 16])
                for item in matched
            )
        )
    ):
        clock = time(*map(int, clocks[0]))
    return day, clock


def normalize_event_date(incoming, source_text, sent_at, timezone):
    """Keep ambiguous/multi-day events unchanged; anchor supported single-day events."""
    if incoming.multi_day or incoming.ends_at or incoming.ends_on:
        return incoming
    resolved = resolve_event_date(incoming.when_text, source_text, sent_at, timezone)
    if resolved is None:
        return incoming
    day, clock = resolved
    return _apply_day(incoming, day, clock, timezone)


def _apply_day(incoming, day, clock, timezone, *, preserve_image_time=False):
    zone = ZoneInfo(timezone)
    if clock is not None:
        starts_at = datetime.combine(day, clock, zone)
    elif incoming.starts_at and incoming.starts_at.astimezone(zone).date() == day:
        starts_at = incoming.starts_at
    elif incoming.starts_at and preserve_image_time:
        # Text cannot disprove a time independently confirmed from a poster.
        return incoming
    else:
        starts_at = None
    return incoming.model_copy(update={"starts_on": day, "starts_at": starts_at})


def normalize_event_sources(incoming, sources, timezone, *, preserve_image_time=False):
    """Multiple evidence messages must agree on one date before it is stored."""
    resolved = set()
    for source in sources:
        result = resolve_event_date(incoming.when_text, source.text, source.message_date, timezone)
        if result is not None:
            resolved.add(result)
    days = {day for day, _ in resolved}
    if len(days) != 1 or incoming.multi_day or incoming.ends_at or incoming.ends_on:
        return incoming
    clocks = {clock for _, clock in resolved if clock is not None}
    clock = clocks.pop() if len(clocks) == 1 else None
    return _apply_day(
        incoming, days.pop(), clock, timezone, preserve_image_time=preserve_image_time
    )


def relative_date_words(value):
    return any(match["relative"] or match["weekday"] for match in _DATE_WORD.finditer(_text(value)))
