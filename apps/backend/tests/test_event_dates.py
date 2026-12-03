from datetime import UTC, date, datetime, time

import pytest

from studgroup.analysis.event_dates import normalize_event_date, resolve_event_date
from studgroup.analysis.image_contracts import ImageEvent


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("сегодня", date(2026, 11, 16)),
        ("завтра", date(2026, 11, 17)),
        ("послезавтра", date(2026, 11, 18)),
        ("в пятницу", date(2026, 11, 20)),
        ("через неделю", date(2026, 11, 23)),
        ("16 ноября", date(2026, 11, 16)),
        ("16 ноября 2025", date(2025, 11, 16)),
    ],
)
def test_event_date_uses_source_timestamp_not_processing_date(words, expected):
    sent = datetime(2026, 11, 15, 22, 30, tzinfo=UTC)
    assert resolve_event_date(words, f"Встреча {words}", sent, "Europe/Moscow") == (
        expected,
        None,
    )


def test_year_boundary_and_explicit_clock():
    sent = datetime(2026, 12, 31, 16, tzinfo=UTC)
    assert resolve_event_date(
        "завтра в 15:00", "Завтра будет встреча в 15:00", sent, "Europe/Moscow"
    ) == (date(2027, 1, 1), time(15))
    assert resolve_event_date("2 января", "Встреча 2 января", sent, "Europe/Moscow") == (
        date(2027, 1, 2),
        None,
    )


@pytest.mark.parametrize(
    ("when", "source"),
    [
        ("завтра", "Встреча сегодня"),
        ("завтра или послезавтра", "Встреча завтра или послезавтра"),
        ("завтра", "Сегодня объявили: встреча завтра"),
        ("в пятницу", "Встреча в пятницу"),
    ],
)
def test_ambiguous_evidence_is_not_guessed(when, source):
    sent = datetime(2026, 11, 20, 12, tzinfo=UTC)
    assert resolve_event_date(when, source, sent, "Europe/Moscow") is None


def test_reprocessing_does_not_move_event_date():
    source = "Завтра будет встреча в 15:00"
    sent = datetime(2026, 11, 16, 12, tzinfo=UTC)
    incoming = ImageEvent(
        title="Встреча",
        when_text="завтра в 15:00",
        starts_at=datetime(2026, 12, 4, 12, tzinfo=UTC),
        audience="group",
    )
    fixed = normalize_event_date(incoming, source, sent, "Europe/Moscow")
    assert fixed.starts_on == date(2026, 11, 17)
    assert fixed.starts_at.isoformat() == "2026-11-17T15:00:00+03:00"
    assert normalize_event_date(fixed, source, sent, "Europe/Moscow") == fixed
