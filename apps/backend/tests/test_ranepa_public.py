"""Validate visible-card extraction against representative RANEPA page structure."""

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from studgroup.ranepa_probe import SourceAccessError, public_group_url
from studgroup.ranepa_public import (
    discover_public_group,
    extract_public_schedule,
    observed_public_days,
    public_group_slots,
    read_public_browser,
    scroll_public_page,
    verified_public_dom_weeks,
    verified_public_weeks,
    visible_group_identity,
)

MON = date(2026, 11, 2)
SUN = date(2026, 11, 8)
CODE = "Э-ОБ-385-04-26-02"


def page(body):
    return f"<html><body><h1>{CODE}</h1>{body}</body></html>"


def card(room, name, kind, teacher):
    return "".join(
        f"<div>{value}</div>" for value in ["09 : 00 - 10 : 20", room, name, kind, teacher, CODE]
    )


def dom_days(*cards):
    labels = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
    start = date(2026, 11, 30)
    return [
        {
            "date": f"{day:%d.%m.%Y}",
            "weekday": labels[day.weekday()],
            "cards": list(cards) if index == 0 else [],
        }
        for index in range(14)
        for day in [start + timedelta(days=index)]
    ]


def test_extract_two_parallel_lessons_and_deduplicate_identical_cards():
    html = page(
        "<h2>11/2/2026 Понедельник</h2>"
        + card("1 - 303", "Иностранный язык", "Практические занятия", "Иванова Мария")
        + card("1 - 304", "Иностранный язык", "Практические занятия", "Петров Иван")
    )
    result = extract_public_schedule(html, CODE, MON, SUN)
    assert len(result.lessons) == 2
    assert len(result.indexed()) == 2
    assert {r.teacher for r in result.lessons} == {"Иванова Мария", "Петров Иван"}
    assert result.lessons[0].room == "1 - 303"
    assert result.lessons[0].day == MON


def test_rejects_foreign_group():
    html = "<html><h2>Чужая группа</h2></html>"
    with pytest.raises(SourceAccessError, match="group_identity_not_confirmed"):
        extract_public_schedule(html, CODE, MON, SUN)


def test_does_not_invent_rows_from_timeline_without_lesson_type():
    html = page("<h2>11/2/2026 Понедельник</h2><div>08:00</div><div>09:00</div>")
    assert not extract_public_schedule(html, CODE, MON, SUN).lessons


def test_rejects_malformed_lesson_time():
    html = page(
        "<h2>11/2/2026 Понедельник</h2>"
        + card("СДО", "Философия", "Лекционные занятия", "Иванов Иван").replace(
            "09 : 00 - 10 : 20", "20 : 00 - 12 : 00"
        )
    )
    with pytest.raises(SourceAccessError, match="invalid_source_lesson"):
        extract_public_schedule(html, CODE, MON, SUN)


def test_out_of_range_day_is_ignored():
    html = page(
        "<h2>11/9/2026 Понедельник</h2>"
        + card("СДО", "Философия", "Лекционные занятия", "Иванов Иван")
    )
    assert not extract_public_schedule(html, CODE, MON, SUN).lessons


def test_calendar_dates_and_weekday_must_agree():
    html = page(
        "<h2>03.11.2026 Вторник</h2>" + card("305", "Алгебра", "Лекционные занятия", "Иванов")
    )
    assert extract_public_schedule(html, CODE, MON, SUN).lessons[0].day == date(2026, 11, 3)
    with pytest.raises(SourceAccessError, match="invalid_source_day"):
        extract_public_schedule(html.replace("Вторник", "Среда"), CODE, MON, SUN)
    with pytest.raises(SourceAccessError, match="invalid_source_day"):
        extract_public_schedule(html.replace("03.11.2026", "31.11.2026"), CODE, MON, SUN)


def test_repeated_card_is_one_lesson_and_parallel_subgroups_survive():
    first = card("305", "Язык", "Практические занятия", "Иванова") + "<div>Подгруппа 1</div>"
    second = card("306", "Язык", "Практические занятия", "Петров") + "<div>Подгруппа 2</div>"
    result = extract_public_schedule(
        page("<h2>11/2/2026 Понедельник</h2>" + first + second + first), CODE, MON, SUN
    )
    assert len(result.lessons) == 2
    assert {row.subgroup_hint for row in result.lessons} == {"Подгруппа 1", "Подгруппа 2"}


def test_partial_card_cannot_borrow_fields_from_next_card():
    partial = "<div>09:00-10:20</div><div>305</div><div>Язык</div><div>Практические занятия</div>"
    complete = card("306", "История", "Лекционные занятия", "Петров")
    with pytest.raises(SourceAccessError, match="incomplete_source_lesson"):
        extract_public_schedule(
            page("<h2>11/2/2026 Понедельник</h2>" + partial + complete), CODE, MON, SUN
        )


def test_card_with_other_group_is_rejected():
    html = page(
        "<h2>11/2/2026 Понедельник</h2>"
        + card("305", "Язык", "Практические занятия", "Иванова").replace(CODE, "Э-ОБ-385-04-26-03")
    )
    with pytest.raises(SourceAccessError, match="group_identity_not_confirmed"):
        extract_public_schedule(html, CODE, MON, SUN)


def test_captcha_and_hidden_script_group_do_not_pass():
    with pytest.raises(SourceAccessError, match="captcha_required"):
        extract_public_schedule(page("<div>reCAPTCHA</div>"), CODE, MON, SUN)
    with pytest.raises(SourceAccessError, match="group_identity_not_confirmed"):
        extract_public_schedule(f"<script>{CODE}</script><body>Вход</body>", CODE, MON, SUN)


def test_public_scroll_reaches_stable_bottom():
    class Page:
        top = 0

        async def evaluate(self, script):
            if script.startswith("window.scrollTo"):
                self.top = 0
            elif script.startswith("window.scrollBy"):
                self.top = min(self.top + 75, 200)
            else:
                return {"top": self.top, "height": 300, "viewport": 100}

        async def wait_for_timeout(self, _ms):
            pass

    page = Page()
    asyncio.run(scroll_public_page(page, settle_ms=0))
    assert page.top == 200


def test_public_scroll_timeout_is_not_complete():
    class Page:
        async def evaluate(self, script):
            if script.startswith("window."):
                return None
            return {"top": 0, "height": 300, "viewport": 100}

        async def wait_for_timeout(self, _ms):
            pass

    with pytest.raises(SourceAccessError, match="public_scroll_incomplete"):
        asyncio.run(scroll_public_page(Page(), max_steps=3, settle_ms=0))


def test_public_group_slots_do_not_publish_elective_variants():
    name = "Элективные дисциплины по физической культуре и спорту"
    html = page(
        "<h2>11/2/2026 Понедельник</h2>"
        + card("Стадион", name, "Практические занятия", "Иванов")
        + card("Бассейн", name, "Практические занятия", "Петров")
        + card("305", "История России", "Лекционные занятия", "Сидоров")
    )
    raw = extract_public_schedule(html, CODE, MON, SUN)
    assert len(raw.lessons) == 3
    public = public_group_slots(raw)
    assert len(public.lessons) == 2
    elective = next(row for row in public.lessons if row.subject == name)
    assert elective.teacher is None and elective.room is None
    assert elective.subgroup_hint is None and elective.upstream_id is None
    ordinary = next(row for row in public.lessons if row.subject == "История России")
    assert ordinary.teacher == "Сидоров" and ordinary.room == "305"


def test_public_observed_dates_do_not_invent_requested_coverage():
    html = page(
        "<h2>30.11.2026 Понедельник</h2>"
        + card("305", "История России", "Лекционные занятия", "Иванов")
        + "<h2>01.12.2026 Вторник</h2>"
    )
    assert observed_public_days(html) == (date(2026, 11, 30), date(2026, 12, 1))


def test_public_group_slots_redact_every_variant_if_one_has_subgroup_marker():
    html = page(
        "<h2>11/2/2026 Понедельник</h2>"
        + card("305", "Английский язык", "Практические занятия", "Иванова")
        + "<div>Подгруппа 1</div>"
        + card("306", "Английский язык", "Практические занятия", "Петров")
    )
    public = public_group_slots(extract_public_schedule(html, CODE, MON, SUN))
    assert len(public.lessons) == 1
    assert public.lessons[0].teacher is None and public.lessons[0].room is None


def test_public_complete_window_is_based_on_observed_dates_not_assumed_dates():
    labels = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
    start = date(2026, 11, 30)
    days = [
        f"<h2>{day:%d.%m.%Y} {labels[day.weekday()]}</h2>"
        + (card("305", "История", "Лекционные занятия", "Иванов") if i == 0 else "")
        for i in range(14)
        for day in [start + timedelta(days=i)]
    ]
    snapshots = verified_public_weeks(page("".join(days)), CODE, start)
    assert len(snapshots) == 2
    assert snapshots[0].week_start == start
    assert snapshots[1].week_end == start + timedelta(days=13)
    with pytest.raises(SourceAccessError, match="public_date_coverage_unverified"):
        verified_public_weeks(page("".join(days[:-1])), CODE, start)


def test_public_dom_cards_are_bound_to_dates_without_lesson_type_or_academic_card_code():
    weeks = verified_public_dom_weeks(
        dom_days(
            {
                "time": "09 : 00 - 10 : 20",
                "room": "5 - 325",
                "subject": "Культура личности и общества",
                "teacher": "Клишина Ольга Семеновна",
                "groups": ["Э-ОБ26-СГЯ-лек(43,44,45) / ОБИ"],
            }
        ),
        CODE,
        date(2026, 12, 1),
    )
    assert len(weeks) == 2
    assert weeks[0].lessons[0].day == date(2026, 11, 30)
    assert weeks[0].lessons[0].teacher == "Клишина Ольга Семеновна"
    assert weeks[0].lessons[0].room == "5 - 325"
    assert weeks[0].lessons[0].subgroup_hint is None


def test_public_dom_parallel_variants_are_one_generic_slot_but_other_subjects_survive():
    base = {
        "time": "09 : 00 - 10 : 20",
        "subject": "Основы информатики",
    }
    weeks = verified_public_dom_weeks(
        dom_days(
            {**base, "room": "С - 416", "teacher": "Захарченко", "groups": ["1.2 инф 1"]},
            {**base, "room": "С - 417", "teacher": "Никишов", "groups": ["1.2 инф 2"]},
            {
                "time": "09 : 00 - 10 : 20",
                "room": "5 - 325",
                "subject": "История России",
                "teacher": "Яковлев",
                "groups": ["общий поток"],
            },
        ),
        CODE,
        date(2026, 12, 1),
    )
    rows = weeks[0].lessons
    assert len(rows) == 2
    informatics = next(row for row in rows if row.subject == "Основы информатики")
    assert informatics.choice_generic
    assert informatics.teacher is None and informatics.room is None
    history = next(row for row in rows if row.subject == "История России")
    assert history.teacher == "Яковлев" and history.room == "5 - 325"


def test_public_dom_rejects_missing_day_or_partial_card():
    complete = dom_days(
        {
            "time": "09 : 00 - 10 : 20",
            "room": "305",
            "subject": "История России",
            "teacher": "Иванов",
            "groups": [],
        }
    )
    with pytest.raises(SourceAccessError, match="public_date_coverage_unverified"):
        verified_public_dom_weeks(complete[:-1], CODE, date(2026, 12, 1))
    complete[0]["cards"][0]["subject"] = ""
    with pytest.raises(SourceAccessError, match="public_card_coverage_unverified"):
        verified_public_dom_weeks(complete, CODE, date(2026, 12, 1))


def test_public_date_heading_can_be_split_and_alternative_marker_is_retained():
    html = page(
        "<h2>02.11.2026</h2><span>Понедельник</span>"
        + card("305", "История России", "Лекционные занятия", "Иванов")
        + "<span>др. занятия</span>"
    )
    assert observed_public_days(html) == (MON,)
    result = extract_public_schedule(html, CODE, MON, SUN)
    assert len(result.lessons) == 1
    assert result.lessons[0].has_alternatives


def test_public_today_heading_uses_numeric_date_and_checks_reference_day():
    html = page(
        "<h2>02.11.2026</h2><span>Сегодня</span>"
        + card("305", "История России", "Лекционные занятия", "Иванов")
    )
    assert observed_public_days(html, today=MON) == (MON,)
    assert len(extract_public_schedule(html, CODE, MON, SUN, today=MON).lessons) == 1
    with pytest.raises(SourceAccessError, match="invalid_source_day"):
        observed_public_days(html, today=MON + timedelta(days=1))


def test_public_identity_must_be_in_exact_rendered_title():
    assert visible_group_identity(f"Расписание: {CODE} / ФИТАД (02.11.2026)", CODE)
    assert visible_group_identity(f"Расписание:\n{CODE.replace('-', '‑')} / ФИТАД", CODE)
    assert not visible_group_identity(f"Академ. группы {CODE}", CODE)
    assert not visible_group_identity(f"Расписание: {CODE}0 / ФИТАД", CODE)


def test_public_browser_stops_on_challenge_page_title():
    class Page:
        async def goto(self, url, **kwargs):
            self.url = url
            return SimpleNamespace(status=200)

        async def title(self):
            return "Captcha"

        def locator(self, selector):
            raise AssertionError("challenge page must not be scanned")

    group_uuid = UUID("f3b592a3-4473-11f1-9fab-00620bc81861")
    page = Page()
    with pytest.raises(SourceAccessError, match="captcha_required"):
        asyncio.run(read_public_browser(page, CODE, group_uuid, MON))
    assert page.url == public_group_url(group_uuid)


def test_public_discovery_uses_plain_list_item_and_types_the_code():
    found = UUID("e51ee41f-4473-11f1-9fab-00620bc81861")

    class Locator:
        def __init__(self, page, kind, text=""):
            self.page = page
            self.kind = kind
            self.text = text
            self.first = self

        async def count(self):
            return 1

        def nth(self, _index):
            return self

        async def is_visible(self):
            return True

        async def inner_text(self):
            return self.text

        async def fill(self, value, **_kwargs):
            self.page.filled = value

        async def press_sequentially(self, value, **_kwargs):
            self.page.typed = value

        async def click(self, **_kwargs):
            if self.kind == "submit":
                self.page.url = public_group_url(found)

    class Page:
        url = "https://my.ranepa.ru/schedule/"
        filled = None
        typed = None

        async def goto(self, url, **_kwargs):
            self.url = url

        async def title(self):
            return "Расписание"

        def locator(self, selector):
            if selector == "body":
                return Locator(self, "body", "Расписание Академ. группы")
            if selector == '[role="option"], li':
                return Locator(self, "option", f"{CODE} / ФИТАД")
            return Locator(self, "input")

        def get_by_text(self, _text, **_kwargs):
            return Locator(self, "tab")

        def get_by_role(self, _role, **_kwargs):
            return Locator(self, "submit")

        async def wait_for_timeout(self, _milliseconds):
            pass

        async def wait_for_load_state(self, _state, **_kwargs):
            pass

    page = Page()
    assert asyncio.run(discover_public_group(page, CODE)) == found
    assert page.filled == "" and page.typed == CODE


@pytest.mark.parametrize("status", ["Отменено", "(отменена)", "Занятия отменены", "ОТМЕНЁН"])
def test_public_dom_cancelled_cyrillic_status(status):
    weeks = verified_public_dom_weeks(
        dom_days(
            {
                "time": "09 : 00 - 10 : 20",
                "subject": "История",
                "status_text": status,
            }
        ),
        CODE,
        date(2026, 12, 1),
    )
    assert weeks[0].lessons[0].cancelled
