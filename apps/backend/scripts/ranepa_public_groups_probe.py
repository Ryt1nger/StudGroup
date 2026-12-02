"""Sequential read-only public timetable probe for configured academic groups.

The input is a JSON list with ``name``, ``academic_group_code`` and optional
``stored_uuid`` fields. This script never opens the StudGroup database and
never writes university data.
"""

import argparse
import asyncio
import json
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from time import monotonic
from zoneinfo import ZoneInfo

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from studgroup.ranepa_probe import SourceAccessError
from studgroup.ranepa_public import discover_public_group, read_public_browser
from studgroup.ranepa_schedule import group_code


def _number(path: str) -> int | None:
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def _cpu_usage_usec() -> int | None:
    try:
        rows = Path("/sys/fs/cgroup/cpu.stat").read_text().splitlines()
    except OSError:
        return None
    values = dict(row.split(maxsplit=1) for row in rows if " " in row)
    try:
        return int(values["usage_usec"])
    except (KeyError, ValueError):
        return None


async def _structure(page) -> dict:
    return await page.evaluate(
        """() => {
            const days = [...document.querySelectorAll('.schedule-day')];
            const pairs = days.flatMap((day) => [...day.querySelectorAll('.pair')]);
            return {
                day_count: days.length,
                dated_day_count: days.filter((day) => day.querySelector('.schedule_day_date')).length,
                weekday_count: days.filter((day) => day.querySelector('.schedule_day_day')).length,
                pair_count: pairs.length,
                pairs_missing_time: pairs.filter((pair) => !pair.querySelector('.time')).length,
                pairs_missing_subject: pairs.filter((pair) => !pair.querySelector('.disc')).length,
            };
        }"""
    )


async def _scan(browser, item: dict, today) -> dict:
    name = str(item.get("name") or "").strip()
    code = group_code(str(item.get("academic_group_code") or ""))
    stored_uuid = str(item.get("stored_uuid") or "").strip() or None
    started = monotonic()
    cpu_before = _cpu_usage_usec()
    context = await browser.new_context(locale="ru-RU", timezone_id="Europe/Moscow")
    page = await context.new_page()
    result = {
        "name": name,
        "academic_group_code": code,
        "stored_uuid": stored_uuid,
        "status": "failed",
        "captcha": False,
    }
    stage = "discovery"
    try:
        discovered = await discover_public_group(page, code)
        result["uuid"] = str(discovered)
        result["stored_uuid_matches"] = stored_uuid is None or stored_uuid == str(discovered)
        discovery_finished = monotonic()
        stage = "schedule"
        weeks = await read_public_browser(page, code, discovered, today)
        stage = "structure"
        result.update(
            {
                "status": "verified_public",
                "period_start": weeks[0].week_start.isoformat(),
                "period_end": weeks[-1].week_end.isoformat(),
                "lesson_count": sum(len(week.lessons) for week in weeks),
                "generic_choice_count": sum(
                    row.choice_generic for week in weeks for row in week.lessons
                ),
                "discovery_seconds": round(discovery_finished - started, 3),
                "structure": await _structure(page),
            }
        )
    except SourceAccessError as error:
        result["error"] = str(error)
        result["error_stage"] = stage
        result["captcha"] = str(error) == "captcha_required"
    except (PlaywrightError, TimeoutError) as error:
        result["error"] = "browser_unavailable"
        result["error_stage"] = stage
        result["browser_error_type"] = type(error).__name__
        result["browser_error_detail"] = " ".join(str(error).split())[:300]
    finally:
        with suppress(PlaywrightError, TimeoutError):
            await asyncio.wait_for(context.close(), timeout=5)
    cpu_after = _cpu_usage_usec()
    result["scan_seconds"] = round(monotonic() - started, 3)
    if cpu_before is not None and cpu_after is not None:
        result["cpu_seconds"] = round((cpu_after - cpu_before) / 1_000_000, 3)
    current = _number("/sys/fs/cgroup/memory.current")
    if current is not None:
        result["memory_current_mib"] = round(current / 1024 / 1024, 1)
    return result


async def run(groups: list[dict], pause_seconds: float) -> dict:
    started = monotonic()
    results = []
    verified_codes = {}
    async with async_playwright() as playwright:
        for index, item in enumerate(groups):
            code = group_code(str(item.get("academic_group_code") or ""))
            if code in verified_codes:
                result = {
                    **verified_codes[code],
                    "name": str(item.get("name") or "").strip(),
                    "stored_uuid": str(item.get("stored_uuid") or "").strip() or None,
                    "reused_academic_code": True,
                    "scan_seconds": 0,
                    "cpu_seconds": 0,
                }
            else:
                browser = await playwright.chromium.launch(headless=True)
                try:
                    result = await asyncio.wait_for(
                        _scan(
                            browser,
                            item,
                            datetime.now(ZoneInfo("Europe/Moscow")).date(),
                        ),
                        timeout=120,
                    )
                except TimeoutError:
                    result = {
                        "name": str(item.get("name") or "").strip(),
                        "academic_group_code": code,
                        "status": "failed",
                        "captcha": False,
                        "error": "group_timeout",
                        "scan_seconds": 120,
                    }
                except Exception:  # noqa: BLE001 -- one bad group must not stop the canary
                    result = {
                        "name": str(item.get("name") or "").strip(),
                        "academic_group_code": code,
                        "status": "failed",
                        "captcha": False,
                        "error": "internal_probe_error",
                        "scan_seconds": 0,
                    }
                finally:
                    with suppress(PlaywrightError, TimeoutError):
                        await asyncio.wait_for(browser.close(), timeout=5)
                if result["status"] == "verified_public":
                    verified_codes[code] = result.copy()
            results.append(result)
            print(json.dumps({"type": "group", **result}, ensure_ascii=False), flush=True)
            if index + 1 < len(groups):
                await asyncio.sleep(pause_seconds)
    peak = _number("/sys/fs/cgroup/memory.peak")
    summary = {
        "type": "summary",
        "groups": len(results),
        "successful": sum(row["status"] == "verified_public" for row in results),
        "captcha": sum(bool(row["captcha"]) for row in results),
        "cycle_seconds": round(monotonic() - started, 3),
        "memory_peak_mib": round(peak / 1024 / 1024, 1) if peak is not None else None,
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--groups-json", type=Path, required=True)
    parser.add_argument("--pause-seconds", type=float, default=120)
    args = parser.parse_args()
    groups = json.loads(args.groups_json.read_text())
    if not isinstance(groups, list) or not groups:
        parser.error("groups-json must contain a non-empty list")
    if not 0 <= args.pause_seconds <= 600:
        parser.error("pause-seconds must be between 0 and 600")
    asyncio.run(run(groups, args.pause_seconds))


if __name__ == "__main__":
    main()
