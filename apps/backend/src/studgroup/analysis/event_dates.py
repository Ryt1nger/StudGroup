"""Resolve unambiguous event date words against the evidence's local send date."""

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

_MONTHS = dict(
    zip(
        "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
        range(1, 13),
        strict=True,
    )
)
_RELATIVE = {"вчера": -1, "сегодня": 0, "завтра": 1, "послезавтра": 2, "через неделю": 7}
_WEEKDAYS = dict(
    zip(
        "понедельник вторник среду четверг пятницу субботу воскресенье".split(),
        range(7),
        strict=True,
    )
)
_DATE_WORD = re.compile(
    r"(?<!\w)(?:(?P<relative>послезавтра|завтра|сегодня|вчера|через неделю)"
    r"|в (?P<weekday>" + "|".join(_WEEKDAYS) + r")"
    r"|(?P<day>\d{1,2}) (?P<month>" + "|".join(_MONTHS) + r")"
    r"(?: (?P<year>\d{4})(?: года| г\.)?)?)(?!\w)"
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
    years = (
        [int(match["year"])]
        if match["year"]
        else [anchor.year - 1, anchor.year, anchor.year + 1]
    )
    candidates = []
    for year in years:
        try:
            candidates.append(date(year, _MONTHS[match["month"]], int(match["day"])))
        except ValueError:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda day: abs((day - anchor).days))
    if len(candidates) > 1 and abs(candidates[0] - anchor) == abs(candidates[1] - anchor):
        return None
    return candidates[0]


def resolve_event_date(when_text, source_text, sent_at, timezone):
    """Return verified (day, time or None); never use processing time or guess a range."""
    when, source = _text(when_text), _text(source_text)
    if not when or not source or sent_at is None or _AMBIGUOUS.search(when):
        return None
    words, evidence = list(_DATE_WORD.finditer(when)), list(_DATE_WORD.finditer(source))
    if len(words) != 1 or len(evidence) != 1:
        return None
    expected, actual = words[0], evidence[0]
    if any(expected[key] != actual[key] for key in ("relative", "weekday", "day", "month")):
        return None
    if expected["year"] and expected["year"] != actual["year"]:
        return None
    zone = ZoneInfo(timezone)
    stamp = sent_at if sent_at.tzinfo else sent_at.replace(tzinfo=UTC)
    day = _day(actual, stamp.astimezone(zone).date())
    if day is None:
        return None
    clocks, source_clocks = _CLOCK.findall(when), _CLOCK.findall(source)
    if len(clocks) > 1 or len(source_clocks) > 1:
        return None
    clock = None
    if clocks and source_clocks:
        pair = tuple(map(int, clocks[0]))
        if pair == tuple(map(int, source_clocks[0])):
            clock = time(*pair)
    return day, clock


def normalize_event_date(incoming, source_text, sent_at, timezone):
    """Keep ambiguous/multi-day events unchanged; anchor supported single-day events."""
    if incoming.multi_day or incoming.ends_at or incoming.ends_on:
        return incoming
    resolved = resolve_event_date(incoming.when_text, source_text, sent_at, timezone)
    if resolved is None:
        return incoming
    day, clock = resolved
    # A clock from the model alone cannot supply an exact time absent evidence.
    starts_at = datetime.combine(day, clock, ZoneInfo(timezone)) if clock else None
    return incoming.model_copy(update={"starts_on": day, "starts_at": starts_at})
