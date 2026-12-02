"""Read-only browser navigation test for RANEPA personal cabinet and LMS.

Does not use APIs, log in, transfer cookies, solve CAPTCHA, or write StudGroup data.
Run: uv run --with playwright python scripts/ranepa_browser_ui_probe.py
"""

import argparse
import asyncio
import json
from datetime import date, datetime, timedelta
from urllib.parse import urlparse
from uuid import UUID
from zoneinfo import ZoneInfo

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from studgroup.ranepa_discovery import exact_code_match
from studgroup.ranepa_probe import SourceAccessError, public_group_url
from studgroup.ranepa_proxy import current_proxy_url, playwright_proxy_settings
from studgroup.ranepa_public import (
    extract_public_schedule,
    observed_public_days,
    public_group_slots,
    read_public_browser,
    scroll_public_page,
    visible_group_identity,
)
from studgroup.ranepa_schedule import group_code, normalized
from studgroup.ranepa_ui import page_status, source_diagnostics

SOURCES = {
    "cabinet": "https://my.ranepa.ru/lk/student/schedule",
    "public": "https://my.ranepa.ru/schedule/",
    "moodle": "https://lms.ranepa.ru/my/",
}
ALLOWED_HOSTS = {"my.ranepa.ru", "lms.ranepa.ru"}


async def select_group_in_interface(page, code: str) -> str:
    """Follow only visible group controls; do not guess a university UUID."""
    try:
        tab = page.get_by_text("Академ. группы", exact=False).first
        if await tab.is_visible():
            await tab.click(timeout=2000)
    except PlaywrightError:
        tab = None
    for selector in (
        'input[placeholder*="групп" i]',
        'input[role="combobox"]',
        'input[type="search"]',
    ):
        controls = page.locator(selector)
        for index in range(min(await controls.count(), 4)):
            control = controls.nth(index)
            try:
                if not await control.is_visible():
                    continue
                await control.fill(code, timeout=2500)
                await page.wait_for_timeout(900)
                options = page.get_by_role("option")
                for option_index in range(min(await options.count(), 25)):
                    option = options.nth(option_index)
                    if exact_code_match(await option.inner_text(), code):
                        await option.click(timeout=2500)
                        await page.wait_for_timeout(1200)
                        return "exact_group_selected"
                return "group_search_entered"
            except PlaywrightError:
                continue
    return "group_controls_not_found"


async def public_layout_diagnostic(page, code: str) -> dict:
    """Bounded public DOM sample for adapting the parser; no account or cookie data."""
    if urlparse(page.url).hostname != "my.ranepa.ru":
        return {}
    text = await page.locator("body").inner_text(timeout=5000)
    if not visible_group_identity(text, code):
        # This is an unauthenticated public URL. Do not emit HTML, URLs,
        # cookies or arbitrary error text; report only known page signals.
        title = await page.title()
        body = normalized(text)
        return {
            "group_identity_visible": False,
            "title": title[:120],
            "body_length": len(text),
            "signals": [
                marker
                for marker in (
                    "расписание",
                    "академ. группы",
                    "преподаватели",
                    "смотреть расписание",
                    "проверка",
                    "доступ",
                    "ожидайте",
                    "подождите",
                    "ошибка",
                    "запрос",
                    "access denied",
                    "forbidden",
                    "just a moment",
                    "captcha",
                    "security",
                    "robot",
                    "javascript",
                )
                if marker in body
            ],
        }
    return await page.evaluate(
        """() => {
            const nodes = [];
            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            for (let node; (node = walker.nextNode());) {
                const el = node.parentElement;
                const text = node.textContent.trim().replace(/\\s+/g, ' ');
                if (!el || !text || !el.getClientRects().length ||
                    el.closest('script,style,noscript,svg,[hidden],[aria-hidden="true"]') ||
                    getComputedStyle(el).visibility !== 'visible') continue;
                const ancestry = [];
                for (let p = el; p && ancestry.length < 5; p = p.parentElement) {
                    ancestry.push(p.tagName + '.' + String(p.className).slice(0, 100));
                }
                nodes.push({text: text.slice(0, 180), ancestry});
            }
            const dates = nodes.filter(n => /\\b\\d{1,2}[.\\/-]\\d{1,2}[.\\/-]\\d{4}\\b/.test(n.text));
            const clocks = nodes.map((n, i) => [n, i])
                .filter(([n]) => /\\d{1,2}\\s*:\\s*\\d{2}\\s*[-–—]\\s*\\d{1,2}\\s*:\\s*\\d{2}/.test(n.text));
            const anchor = nodes.findIndex(n => n.text.includes('Расписание:'));
            const first = clocks.length ? clocks[0][1] : Math.max(0, anchor);
            return {
                date_nodes: dates.slice(0, 32),
                clock_count: clocks.length,
                header_sample: nodes.slice(Math.max(0, anchor), Math.max(0, anchor) + 10),
                first_cards: nodes.slice(Math.max(0, first - 8), first + 34),
            };
        }"""
    )


async def inspect(
    mode: str, code: str, week_start: date, *, group_uuid: UUID | None = None
) -> dict:
    """Follow the browser UI but fail closed on identity, login and challenge pages."""
    url = public_group_url(group_uuid) if mode == "public" and group_uuid else SOURCES[mode]
    async with async_playwright() as playwright:
        proxy_url = current_proxy_url()
        options = {"proxy": playwright_proxy_settings(proxy_url)} if proxy_url else {}
        browser = await playwright.chromium.launch(headless=True, **options)
        try:
            page = await browser.new_page(locale="ru-RU", timezone_id="Europe/Moscow")
            if mode == "public" and group_uuid is not None:
                # The canary must exercise the same reader as the actual worker.
                # A successful legacy preview is not a successful cutover check.
                try:
                    weeks = await read_public_browser(
                        page, code, group_uuid, datetime.now(ZoneInfo("Europe/Moscow")).date()
                    )
                except (SourceAccessError, PlaywrightError) as error:
                    details = {}
                    if isinstance(error, SourceAccessError) and str(error) in {
                        "public_date_coverage_unverified",
                        "public_card_coverage_unverified",
                        "incomplete_source_lesson",
                        "invalid_source_day",
                        "group_identity_not_confirmed",
                    }:
                        try:
                            details = await public_layout_diagnostic(page, code)
                        except PlaywrightError:
                            details = {}
                    return {
                        "mode": mode,
                        "status": "blocked",
                        "diagnostic": str(error)
                        if isinstance(error, SourceAccessError)
                        else "browser_unavailable",
                        "layout": details,
                    }
                return {
                    "mode": mode,
                    "status": "verified_public",
                    "complete": True,
                    "group_code": code,
                    "weeks": [
                        {
                            "start": week.week_start.isoformat(),
                            "end": week.week_end.isoformat(),
                            "lesson_count": len(week.lessons),
                        }
                        for week in weeks
                    ],
                }
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(1300)
            except PlaywrightError:
                return {"mode": mode, "status": "network_unavailable"}
            if urlparse(page.url).hostname not in ALLOWED_HOSTS:
                return {"mode": mode, "status": "unexpected_redirect"}
            if mode == "public" and group_uuid is None:
                await select_group_in_interface(page, code)
            try:
                text = await page.locator("body").inner_text(timeout=5000)
                password_input = await page.locator('input[type="password"]').count() > 0
            except PlaywrightError:
                return {"mode": mode, "status": "page_unreadable"}
            status = page_status(page.url, text, password_input=password_input)
            if status != "rendered":
                return {"mode": mode, "status": status}
            stats = source_diagnostics(
                text,
                table_count=await page.locator("table").count(),
                row_count=await page.locator("tr").count(),
            )
            if mode == "moodle":
                return {
                    "mode": mode,
                    "status": "moodle_calendar_is_not_group_timetable",
                    **stats,
                }
            if not stats["has_schedule_label"] and not stats["lesson_time_candidates"]:
                return {"mode": mode, "status": "no_timetable_in_rendered_shell", **stats}
            if normalized(code) not in normalized(text):
                return {"mode": mode, "status": "group_identity_unverified", **stats}
            try:
                if mode == "public":
                    await scroll_public_page(page)
                end = week_start + timedelta(days=13 if mode == "public" else 6)
                html = await page.content()
                observed = observed_public_days(html)
                snapshot = extract_public_schedule(html, code, week_start, end)
            except SourceAccessError as error:
                return {
                    "mode": mode,
                    "status": "unrecognized_schedule_layout",
                    "diagnostic": str(error),
                    **stats,
                }
            raw_count = len(snapshot.indexed())
            if mode == "public":
                snapshot = public_group_slots(snapshot)
            lessons = list(snapshot.indexed().values())
            if not lessons:
                return {"mode": mode, "status": "unrecognized_schedule_layout", **stats}
            return {
                "mode": mode,
                "status": "preview_only",
                "complete": False,
                "group_code": code,
                "week_start": week_start.isoformat(),
                "week_end": snapshot.week_end.isoformat(),
                "observed_day_headers": [day.isoformat() for day in observed],
                "observed_lesson_dates": sorted({row.day.isoformat() for row in lessons}),
                "raw_lesson_count": raw_count,
                "lesson_count": len(lessons),
                "lessons": [
                    {
                        "day": row.day.isoformat(),
                        "starts": row.starts.isoformat(timespec="minutes"),
                        "ends": row.ends.isoformat(timespec="minutes"),
                        "subject": row.subject,
                        "teacher": row.teacher,
                        "room": row.room,
                    }
                    for row in lessons
                ],
            }
        finally:
            await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=SOURCES, default="cabinet")
    parser.add_argument("--group-code", required=True)
    parser.add_argument("--week-start", type=date.fromisoformat)
    parser.add_argument("--group-uuid", type=UUID)
    args = parser.parse_args()
    code = group_code(args.group_code)
    today = datetime.now(ZoneInfo("Europe/Moscow")).date()
    week_start = args.week_start or today - timedelta(days=today.weekday())
    if week_start.weekday() != 0:
        parser.error("week_start must be Monday")
    if args.group_uuid and args.mode != "public":
        parser.error("--group-uuid requires --mode public")
    result = asyncio.run(inspect(args.mode, code, week_start, group_uuid=args.group_uuid))
    print(json.dumps(result, ensure_ascii=False))
    if args.mode == "public" and args.group_uuid and result["status"] != "verified_public":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
