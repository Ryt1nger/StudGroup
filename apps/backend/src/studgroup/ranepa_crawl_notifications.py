"""Owner-only notification summaries; no credentials, URLs or CAPTCHA images.

Send through the existing DB-backed Telegram outbox. Never send directly from
a temporary GitHub runner. Counts describe verified/persisted source data,
not promises that every LMS course has a working online link.
"""

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from studgroup.bot_admin import enqueue_once
from studgroup.models import (
    Group,
    RanepaCrawlJob,
    RanepaCrawlObservation,
    User,
)
from studgroup.ranepa_crawl_jobs import retry_at, terminal_failure
from studgroup.ranepa_crawl_trace import LOGIN_STAGE_LABELS
from studgroup.ranepa_failure_diagnostics import DIAGNOSTIC_REASONS

_CAPTCHA_LOCATIONS = {
    "month": "месячное расписание",
    "week": "недельное расписание",
    "sdo": "переход к СДО",
}


@dataclass
class CrawlRunStats:
    successful_accounts: int = 0
    failed_accounts: int = 0
    saved_weeks: int = 0
    saved_lessons: int = 0
    saved_sdo_links: int = 0
    discovered_sdo_candidates: int = 0
    saved_sdo_courses: int = 0
    verified_sdo_accounts: int = 0
    timetable_only_accounts: int = 0
    failure_reasons: dict[str, int] = field(default_factory=dict)
    diagnostic_reasons: dict[str, int] = field(default_factory=dict)
    failed_accounts_detail: list[str] = field(default_factory=list)
    successful_accounts_detail: list[str] = field(default_factory=list)

    def add(self, other: "CrawlRunStats") -> None:
        self.successful_accounts += other.successful_accounts
        self.failed_accounts += other.failed_accounts
        self.saved_weeks += other.saved_weeks
        self.saved_lessons += other.saved_lessons
        self.saved_sdo_links += other.saved_sdo_links
        self.discovered_sdo_candidates += other.discovered_sdo_candidates
        self.saved_sdo_courses += other.saved_sdo_courses
        self.verified_sdo_accounts += other.verified_sdo_accounts
        self.timetable_only_accounts += other.timetable_only_accounts
        for code, count in other.failure_reasons.items():
            self.failure_reasons[code] = self.failure_reasons.get(code, 0) + count
        for code, count in other.diagnostic_reasons.items():
            self.diagnostic_reasons[code] = self.diagnostic_reasons.get(code, 0) + count
        self.failed_accounts_detail.extend(
            other.failed_accounts_detail[: max(0, 15 - len(self.failed_accounts_detail))]
        )
        self.successful_accounts_detail.extend(
            other.successful_accounts_detail[: max(0, 15 - len(self.successful_accounts_detail))]
        )


def _owner_id(value: int | None) -> bool:
    return type(value) is int and value > 0


def _run_key() -> str:
    run_id = os.getenv("GITHUB_RUN_ID", "")
    attempt = os.getenv("GITHUB_RUN_ATTEMPT", "1")
    if run_id.isdecimal() and attempt.isdecimal():
        return f"{run_id}:{attempt}"
    return str(uuid.uuid4())


async def notify_captcha_detected(
    engine,
    *,
    owner_id: int | None,
    job_id: uuid.UUID,
    attempt: int,
    location: str,
    user_id: uuid.UUID | None = None,
    student_name: str | None = None,
    telegram_group_name: str | None = None,
    group_code: str | None = None,
) -> bool:
    """Queue the first CAPTCHA sighting immediately, before paid solving.

    One sighting per account attempt. The normal failure outcome may later
    send a separate update if solving failed and the queue was paused.
    """
    if not _owner_id(owner_id):
        return False
    if location not in _CAPTCHA_LOCATIONS:
        raise ValueError("invalid_captcha_notice_location")
    label = _safe_label(student_name, fallback="Имя не указано")
    suffix = f" · ID {str(user_id)[:8]}" if user_id is not None else ""
    text = "\n".join(
        [
            "⚠️ StudGroup · обнаружена CAPTCHA",
            f"Студент: {label}{suffix} · попытка {attempt}",
            f"Группа ТГ: {_safe_label(telegram_group_name, fallback='не указана')}",
            f"Группа РАНХиГС: {_safe_label(group_code, fallback='не указана')}",
            f"Этап: {_CAPTCHA_LOCATIONS[location]}.",
            "Действие: автоматическая проверка в пределах бюджета; при неудаче — ручная помощь.",
        ]
    )
    async with AsyncSession(engine) as db:
        queued = await enqueue_once(
            db,
            "sendMessage",
            {"chat_id": owner_id, "text": text, "link_preview_options": {"is_disabled": True}},
            f"ranepa-captcha-seen:{job_id}:{attempt}",
        )
        await db.commit()
        return queued


_ACCOUNT_FAILURE_REASONS = {
    "login_failed": "Не удалось войти в личный кабинет",
    "captcha": "Не удалось пройти проверку CAPTCHA",
    "source_unavailable": "Не удалось открыть сайт; точная причина неизвестна",
    "identity_unverified": "Не удалось подтвердить учебную группу",
    "parse_failed": "Сайт открылся, но данные расписания не удалось проверить",
    "internal": "Внутренний сбой StudGroup",
}

_WEEK_FAILURE_DETAILS = {
    "month_incomplete": "Месячное расписание загрузилось не полностью",
    "week_unreadable": "Недельное расписание не удалось прочитать",
    "week_month_mismatch": "Недельное расписание не совпало с месячным",
}

# Known reasons are separated from guessed password errors. An unreachable
# Moodle page or refused login does not establish invalid credentials.
_ACCOUNT_FAILURE_DETAILS = {
    "group_missing": "Учебная группа не найдена или не настроена",
    "profile_missing": "Профиль студента не найден",
    "credentials_missing": "Учётные данные СДО не подключены",
    "consent_missing": "Отсутствует действующее согласие на доступ к СДО",
    "legal_not_ready": "Не выполнены необходимые юридические настройки",
    "access_not_approved": "Нет разрешения на подключение к РАНХиГС",
    "credentials_unreadable": "Не удалось прочитать сохранённые данные входа",
    "login_rejected": "Личный кабинет не подтвердил вход; точная причина неизвестна",
    "captcha_unverified": "После CAPTCHA не удалось подтвердить открытие расписания",
}

_FAILURE_STAGE = {
    "group_missing": "Проверка группы",
    "profile_missing": "Проверка профиля",
    "credentials_missing": "Проверка подключения СДО",
    "consent_missing": "Проверка согласия",
    "legal_not_ready": "Проверка настроек",
    "access_not_approved": "Проверка разрешения",
    "credentials_unreadable": "Чтение сохранённых данных",
    "login_rejected": "Авторизация в личном кабинете",
    "captcha_unverified": "Проверка CAPTCHA и повторный вход",
    "month_incomplete": "Загрузка месячного расписания",
    "week_unreadable": "Загрузка недельного расписания",
    "week_month_mismatch": "Сверка расписания",
}

_ACTIONS = {
    "group_missing": "Проверьте группу и её код в админке.",
    "profile_missing": "Проверьте профиль студента.",
    "credentials_missing": "Студенту нужно подключить СДО в профиле.",
    "consent_missing": "Студенту нужно дать согласие на доступ к СДО.",
    "legal_not_ready": "Проверьте настройки обработки данных.",
    "access_not_approved": "Проверьте разрешение на подключение к РАНХиГС.",
    "credentials_unreadable": "Студенту нужно заново подключить СДО.",
    "login_rejected": "Проверьте вход в ЛК у студента; пароль мог измениться.",
    "captcha_unverified": "Проверьте CAPTCHA и состояние сессии. Повтор зависит от защиты очереди.",
}


def _stage(code: str, detail: str | None, last_step: str | None) -> str:
    if last_step in LOGIN_STAGE_LABELS:
        return LOGIN_STAGE_LABELS[last_step]
    if detail in _FAILURE_STAGE:
        return _FAILURE_STAGE[detail]
    if last_step in {"month_requested", "month_recheck"}:
        return "Загрузка месячного расписания"
    if last_step in {"week_requested", "week_recheck", "week_retry"}:
        return "Загрузка недельного расписания"
    if last_step in {"sdo_exits_requested", "sdo_exits_finished"}:
        return "Поиск ссылок на занятия СДО"
    if code == "login_failed":
        return "Авторизация в личном кабинете"
    if code == "captcha":
        return "Проверка CAPTCHA"
    if code == "internal":
        return "Внутренняя обработка"
    return "Обход СДО"


def _action(code: str, detail: str | None, attempt: int) -> str:
    if detail in _ACTIONS:
        return _ACTIONS[detail] + (" Автоповтор отключён." if code == "login_failed" else "")
    return _retry_summary(code, attempt)


def _retry_summary(code: str, attempt: int) -> str:
    if code == "login_failed":
        return "Нужна проверка входа или согласия. Автоповтор отключён."
    if terminal_failure(code, attempt):
        return (
            "Лимит автоматических попыток исчерпан. Нужна ручная проверка причины "
            "перед новым запуском."
        )
    now = datetime.now(UTC)
    scheduled = retry_at(now, failure_code=code, attempts=attempt)
    if scheduled is None:
        return "Автоповтор не запланирован."
    minutes = max(1, round((scheduled - now).total_seconds() / 60))
    if minutes < 60:
        interval = f"{minutes} мин"
    elif minutes % 60:
        interval = f"{minutes // 60} ч {minutes % 60} мин"
    else:
        interval = f"{minutes // 60} ч"
    return f"Автоповтор — не раньше чем через {interval}."


def _failure_summary(code: str, detail: str | None, diagnostic: str | None) -> str:
    if detail in _ACCOUNT_FAILURE_DETAILS:
        return _ACCOUNT_FAILURE_DETAILS[detail]
    if code == "parse_failed" and detail:
        return _WEEK_FAILURE_DETAILS[detail]
    if code in {"source_unavailable", "internal"} and diagnostic:
        return DIAGNOSTIC_REASONS[diagnostic]
    return _ACCOUNT_FAILURE_REASONS[code]


def _safe_label(value: str | None, *, fallback: str) -> str:
    """One printable, bounded line; reject hidden formatting or control characters."""
    cleaned = "".join(ch if ch.isprintable() else " " for ch in (value or ""))
    return " ".join(cleaned.split())[:72] or fallback


def failed_account_line(
    *,
    student_name: str | None,
    telegram_group_name: str | None,
    group_code: str | None,
    user_id: uuid.UUID,
    failure_code: str,
    failure_detail: str | None = None,
    diagnostic_code: str | None = None,
) -> str:
    """Owner-only safe overview; enough identity to distinguish same-name accounts."""
    if failure_code not in _ACCOUNT_FAILURE_REASONS:
        raise ValueError("invalid_crawl_failure_code")
    if failure_detail is not None and failure_detail not in (
        _WEEK_FAILURE_DETAILS | _ACCOUNT_FAILURE_DETAILS
    ):
        raise ValueError("invalid_crawl_failure_detail")
    if diagnostic_code is not None and diagnostic_code not in DIAGNOSTIC_REASONS:
        raise ValueError("invalid_crawl_diagnostic_code")
    return (
        f"{_safe_label(student_name, fallback='Имя не указано')} "
        f"(ID {str(user_id)[:8]}) · "
        f"{_safe_label(telegram_group_name, fallback='ТГ не указана')} / "
        f"{_safe_label(group_code, fallback='группа РАНХиГС не указана')} — "
        f"{_failure_summary(failure_code, failure_detail, diagnostic_code)}"
    )


def successful_account_line(
    *,
    student_name: str | None,
    telegram_group_name: str | None,
    group_code: str | None,
    user_id: uuid.UUID,
    stats: CrawlRunStats | None,
) -> str:
    """One owner-only line; discovered candidates are not confirmed meetings."""
    return (
        f"{_safe_label(student_name, fallback='Имя не указано')} "
        f"(ID {str(user_id)[:8]}) · "
        f"{_safe_label(telegram_group_name, fallback='ТГ не указана')} / "
        f"{_safe_label(group_code, fallback='группа РАНХиГС не указана')} — "
        f"недель {stats.saved_weeks}, пар {stats.saved_lessons}, "
        f"кандидатов {stats.discovered_sdo_candidates}, "
        f"подтверждённых ссылок {stats.saved_sdo_links}"
    )


async def notify_schedule_event(engine, *, owner_id, dedup_key, message):
    """Use the existing private, durable Telegram delivery lane."""
    if not _owner_id(owner_id):
        return False
    async with AsyncSession(engine) as db:
        queued = await enqueue_once(
            db,
            "sendMessage",
            {"chat_id": owner_id, "text": message, "link_preview_options": {"is_disabled": True}},
            dedup_key,
        )
        await db.commit()
        return queued


def duration_text(elapsed_ms):
    seconds = max(0, round(elapsed_ms / 1000))
    return f"{seconds // 60} мин {seconds % 60:02d} сек"


async def notify_account_crawl_result(
    engine,
    *,
    owner_id: int | None,
    job_id: uuid.UUID,
    attempt: int,
    user_id: uuid.UUID,
    group_code: str | None,
    student_name: str | None,
    failure_code: str | None,
    stats: CrawlRunStats,
    failure_detail: str | None = None,
    diagnostic_code: str | None = None,
    telegram_group_name: str | None = None,
    last_step: str | None = None,
    historical_replay: bool = False,
) -> bool:
    """One private message per finalized account attempt, even when extraction fails.

    A green *SDO extraction* result requires persisted source-backed links or
    course pages. Verified timetable-only reads are a separate warning, never
    presented as confirmed SDO extraction.
    """
    if not _owner_id(owner_id):
        return False
    if failure_code is not None and failure_code not in _ACCOUNT_FAILURE_REASONS:
        raise ValueError("invalid_crawl_failure_code")
    if attempt < 1:
        raise ValueError("invalid_crawl_attempt")
    if failure_detail is not None and failure_detail not in (
        _WEEK_FAILURE_DETAILS | _ACCOUNT_FAILURE_DETAILS
    ):
        raise ValueError("invalid_crawl_failure_detail")
    if diagnostic_code is not None and diagnostic_code not in DIAGNOSTIC_REASONS:
        raise ValueError("invalid_crawl_diagnostic_code")
    if (
        last_step is not None
        and last_step not in LOGIN_STAGE_LABELS
        and last_step
        not in {
            "month_requested",
            "month_recheck",
            "week_requested",
            "week_recheck",
            "week_retry",
            "sdo_exits_requested",
            "sdo_exits_finished",
        }
    ):
        raise ValueError("invalid_crawl_notification_stage")
    # The manual challenge prompt requests an action; it is not the finalized
    # account result. Every completed attempt gets its own deduplicated report.
    group = _safe_label(group_code, fallback="группа не указана")
    telegram_group = _safe_label(telegram_group_name, fallback="не указана")
    name = _safe_label(student_name, fallback="студент")
    if stats is None:
        result_line = (
            "Результат: количество сохранённых недель, занятий и ссылок не было записано в истории."
        )
        has_saved_schedule = False
    else:
        result_line = (
            f"Результат: недель {stats.saved_weeks}, "
            f"занятий {stats.saved_lessons}, "
            f"найдено ссылок {stats.discovered_sdo_candidates}, "
            f"подтверждено {stats.saved_sdo_links}."
        )
        has_saved_schedule = stats.saved_weeks > 0 or stats.saved_lessons > 0
    if failure_code is not None:
        cause = _failure_summary(failure_code, failure_detail, diagnostic_code)
        if last_step == "lk_explicit_rejection":
            cause = "Личный кабинет показал явный отказ в авторизации"
        action = _action(failure_code, failure_detail, attempt)
        if failure_code in {"source_unavailable", "parse_failed", "captcha"}:
            async with AsyncSession(engine) as db:
                job = await db.get(RanepaCrawlJob, job_id)
                if (
                    job is not None
                    and job.attempts == attempt
                    and job.finished_at is not None
                    and job.next_attempt_at is not None
                    and (job.next_attempt_at - job.finished_at).total_seconds() <= 60
                ):
                    action = (
                        "Повтор после основной очереди, без планового ожидания."
                        if failure_code == "captcha"
                        else "Быстрый автоповтор после основной очереди, не раньше чем через 1 мин."
                    )
        lines = [
            (
                "⚠️ StudGroup · обход СДО завершён частично"
                if has_saved_schedule
                else "❌ StudGroup · ошибка обхода СДО"
            ),
            f"Студент: {name} · ID {str(user_id)[:8]} · попытка {attempt}",
            f"Группа ТГ: {telegram_group}",
            f"Группа РАНХиГС: {group}",
            f"Этап: {_stage(failure_code, failure_detail, last_step)}",
            f"Причина: {cause}.",
            f"Что делать: {action}",
            result_line,
        ]
        if historical_replay:
            lines.append(
                "Источник: уведомление восстановлено из истории; новый обход СДО не запускался."
            )
        message = "\n".join(lines)
    else:
        if stats is None:
            heading = "ℹ️ StudGroup · результат обхода восстановлен"
            outcome = (
                "История содержит успешный технический результат, но не содержит доказательства "
                "количества сохранённых недель или ссылок."
            )
            saved_line = "Сохранённые недели и занятия: нет данных в истории."
            links_line = "Ссылки и страницы курсов: нет данных в истории."
            candidates_line = "Варианты ссылок: нет данных в истории."
        else:
            if stats.saved_sdo_links > 0 or stats.saved_sdo_courses > 0:
                heading = "✅ StudGroup · данные СДО извлечены"
                outcome = "Подтверждённые ссылки или страницы курсов успешно сохранены."
            elif stats.saved_weeks > 0:
                heading = "⚠️ StudGroup · данные СДО не извлечены"
                outcome = (
                    "Расписание сохранено, но подтверждённых ссылок или страниц курсов СДО "
                    "не найдено. Это не обязательно ошибка входа — требуется проверка "
                    "доступности материалов."
                )
            else:
                heading = "⚠️ StudGroup · данные СДО не подтверждены"
                outcome = "Подтверждённые данные расписания или СДО не получены."
            saved_line = f"Сохранено недель: {stats.saved_weeks}; занятий: {stats.saved_lessons}."
            links_line = (
                f"Ссылок СДО: {stats.saved_sdo_links}; страниц курсов: {stats.saved_sdo_courses}."
            )
            candidates_line = f"Обнаружено вариантов ссылок: {stats.discovered_sdo_candidates}."
        lines = [
            heading,
            f"Студент: {name}.",
            f"Группа ТГ: {telegram_group}. Группа РАНХиГС: {group}.",
            f"Учётка: {str(user_id)[:8]}. Попытка: {attempt}.",
            outcome,
            saved_line,
            links_line,
            candidates_line,
        ]
        if historical_replay:
            lines.append(
                "Источник: уведомление восстановлено из истории; новый обход СДО не запускался."
            )
        message = "\n".join(lines)
    async with AsyncSession(engine) as db:
        observation = await db.get(RanepaCrawlObservation, (job_id, attempt))
        if observation is not None:
            try:
                lk_only = any(
                    event.get("step") == "lk_only_mode"
                    for event in json.loads(observation.events_json)
                )
            except (ValueError, TypeError, AttributeError):
                lk_only = False
            if lk_only:
                if failure_code is not None:
                    heading = (
                        "⚠️ StudGroup · прогон ЛК завершён частично"
                        if has_saved_schedule
                        else "❌ StudGroup · ошибка прогона ЛК"
                    )
                    outcome = f"Причина: {_failure_summary(failure_code, failure_detail, diagnostic_code)}."
                elif has_saved_schedule:
                    heading = "✅ StudGroup · прогон ЛК завершён"
                    outcome = "Расписание сохранено."
                else:
                    heading = "⚠️ StudGroup · результат ЛК не подтверждён"
                    outcome = "Подтверждённое расписание не получено."
                message = "\n".join(
                    [
                        heading,
                        f"Студент: {name} · группа: {telegram_group}.",
                        f"Учётка: {str(user_id)[:8]}. Попытка: {attempt}.",
                        outcome,
                        (
                            f"Сохранено недель: {observation.saved_weeks}; "
                            f"занятий: {observation.saved_lessons}."
                        ),
                        "СДО/LMS: выключено.",
                    ]
                )
                if historical_replay:
                    message += "\nРезультат восстановлен из истории."
            message += f"\nВремя прогона: {duration_text(observation.elapsed_ms)}."
        queued = await enqueue_once(
            db,
            "sendMessage",
            {"chat_id": owner_id, "text": message, "link_preview_options": {"is_disabled": True}},
            f"ranepa-crawl-account:{job_id}:{attempt}",
        )
        if queued:
            observation = await db.get(RanepaCrawlObservation, (job_id, attempt))
            if observation is not None and observation.notification_state == "pending":
                observation.notification_state = "queued"
        await db.commit()
        return queued


async def recover_account_crawl_notifications(
    engine, *, owner_id: int | None, limit: int = 20
) -> int:
    """Rebuild only new pending notices from durable privacy-safe outcomes.

    Legacy observations have ``notification_state=NULL`` and are intentionally ignored.
    The outbox dedup key makes a crash after enqueue but before marking the observation safe.
    """
    if not _owner_id(owner_id):
        return 0
    if not 1 <= limit <= 100:
        raise ValueError("invalid_notification_recovery_limit")
    async with AsyncSession(engine, expire_on_commit=False) as db:
        pending = (
            await db.execute(
                select(RanepaCrawlObservation, RanepaCrawlJob, Group, User)
                .join(RanepaCrawlJob, RanepaCrawlJob.id == RanepaCrawlObservation.job_id)
                .join(Group, Group.id == RanepaCrawlJob.group_id)
                .join(User, User.id == RanepaCrawlJob.user_id)
                .where(RanepaCrawlObservation.notification_state == "pending")
                .order_by(RanepaCrawlObservation.observed_at, RanepaCrawlObservation.job_id)
                .limit(limit)
            )
        ).all()
    recovered = 0
    for observation, job, group, user in pending:
        counts = (
            observation.saved_weeks,
            observation.saved_lessons,
            observation.saved_sdo_links,
            observation.discovered_sdo_candidates,
            observation.saved_sdo_courses,
        )
        stats = (
            CrawlRunStats(
                saved_weeks=counts[0],
                saved_lessons=counts[1],
                saved_sdo_links=counts[2],
                discovered_sdo_candidates=counts[3],
                saved_sdo_courses=counts[4],
            )
            if all(value is not None for value in counts)
            else None
        )
        failure_code = None if observation.result_code == "succeeded" else observation.result_code
        queued = await notify_account_crawl_result(
            engine,
            owner_id=owner_id,
            job_id=job.id,
            attempt=observation.attempt,
            user_id=user.id,
            group_code=group.academic_group_code,
            telegram_group_name=group.name,
            student_name=user.display_name,
            failure_code=failure_code,
            failure_detail=observation.failure_detail,
            diagnostic_code=observation.diagnostic_code,
            last_step=observation.last_step,
            stats=stats,
            historical_replay=True,
        )
        async with AsyncSession(engine) as db:
            saved = await db.get(
                RanepaCrawlObservation,
                (observation.job_id, observation.attempt),
                with_for_update=True,
            )
            if saved is not None and saved.notification_state == "pending":
                saved.notification_state = "queued"
                recovered += 1
                await db.commit()
            elif queued:
                recovered += 1
    return recovered


_REPORT_ERROR_NAMES = {
    "login_failed": "Не пройдена проверка входа, подключения или согласия",
    "captcha": "Не удалось пройти проверку CAPTCHA",
    "source_unavailable": "Сайт расписания недоступен",
    "identity_unverified": "Не подтверждена учебная группа",
    "parse_failed": "Данные источника не прошли проверку",
    "internal": "Внутренняя ошибка обработки",
}


async def notify_batch_report(
    engine,
    *,
    owner_id: int | None,
    stats: CrawlRunStats,
    full_rescan: bool = False,
    planned: int | None = None,
    remaining: int = 0,
    stop_reason: str = "idle",
) -> bool:
    """One private owner summary per GitHub run, including failure-only shifts.

    An empty scheduled scan is silent, while an explicitly requested full scan
    always reports even if the circuit breaker stops it before the first login.
    """
    if not _owner_id(owner_id):
        return False
    if stop_reason not in {"idle", "paused", "time_limit"}:
        raise ValueError("invalid_crawl_stop_reason")
    if remaining < 0 or planned is not None and planned < 0:
        raise ValueError("invalid_crawl_report_counts")
    processed = stats.successful_accounts + stats.failed_accounts
    if not full_rescan and not processed:
        return False
    if full_rescan and planned is None:
        raise ValueError("full_rescan_requires_planned_count")
    completed = full_rescan and remaining == 0 and processed >= planned
    if not full_rescan and stats.failed_accounts:
        causes = []
        for code, count in sorted(stats.diagnostic_reasons.items()):
            if code in DIAGNOSTIC_REASONS:
                causes.append(f"{DIAGNOSTIC_REASONS[code]} — {count}")
        unknown_source = max(
            0,
            stats.failure_reasons.get("source_unavailable", 0)
            - sum(stats.diagnostic_reasons.values()),
        )
        if unknown_source:
            causes.append(f"Причина пока неизвестна — {unknown_source}")
        for code, count in sorted(stats.failure_reasons.items()):
            if code != "source_unavailable":
                causes.append(f"{_REPORT_ERROR_NAMES.get(code, 'Неизвестная ошибка')} — {count}")
        manual = stats.failure_reasons.get("login_failed", 0)
        automatic = stats.failed_accounts - manual
        lines = [
            "⚠️ StudGroup · итоги обхода СДО",
            f"Обработано: {processed}; успешно: {stats.successful_accounts}; ошибок: {stats.failed_accounts}.",
            (
                f"Ссылки: кандидатов {stats.discovered_sdo_candidates}; "
                f"подтверждено {stats.saved_sdo_links}."
            ),
            "Причины: " + "; ".join(causes[:4]) + ".",
        ]
        if stats.failed_accounts_detail:
            lines.append("У кого:")
            lines.extend(f"• {item}" for item in stats.failed_accounts_detail[:8])
            if len(stats.failed_accounts_detail) > 8:
                lines.append(f"• И ещё {len(stats.failed_accounts_detail) - 8} учёток.")
        if stats.successful_accounts_detail:
            lines.append("Успешно:")
            lines.extend(f"• {item}" for item in stats.successful_accounts_detail[:8])
            if len(stats.successful_accounts_detail) > 8:
                lines.append(f"• Ещё успешных: {len(stats.successful_accounts_detail) - 8}.")
        if manual:
            lines.append(f"Требует действий по учётке: {manual}; автоповтор отключён.")
        if automatic:
            lines.append(
                f"Ожидают автоматического повтора: {automatic}; "
                + (
                    "очередь приостановлена CAPTCHA."
                    if stop_reason == "paused"
                    else "запуск по расписанию очереди."
                )
            )
        async with AsyncSession(engine) as db:
            queued = await enqueue_once(
                db,
                "sendMessage",
                {
                    "chat_id": owner_id,
                    "text": "\n".join(lines),
                    "link_preview_options": {"is_disabled": True},
                },
                f"ranepa-crawl-report:{_run_key()}",
            )
            await db.commit()
            return queued
    if full_rescan:
        heading = (
            "✅ StudGroup · полный повторный обход СДО завершён"
            if completed
            else "⚠️ StudGroup · повторный обход СДО завершён частично"
        )
    else:
        heading = "📊 StudGroup · отчёт о плановом обходе СДО"
    lines = [heading]
    if planned is not None:
        lines.append(f"Запланировано учёток: {planned}.")
    lines.extend(
        [
            f"Обработано учёток: {processed}.",
            f"Успешных попыток: {stats.successful_accounts}.",
            f"Неудачных попыток: {stats.failed_accounts}.",
            f"С подтверждёнными данными СДО: {stats.verified_sdo_accounts}.",
            f"Только расписание, без подтверждённой СДО: {stats.timetable_only_accounts}.",
            f"Сохранено недель: {stats.saved_weeks}; занятий: {stats.saved_lessons}.",
            f"Подтверждённых ссылок СДО: {stats.saved_sdo_links}; страниц курсов: {stats.saved_sdo_courses}.",
            f"Обнаружено вариантов ссылок на курсах: {stats.discovered_sdo_candidates}.",
        ]
    )
    if stats.successful_accounts_detail:
        lines.append("Успешно обработаны:")
        lines.extend(f"• {item}" for item in stats.successful_accounts_detail[:8])
        if len(stats.successful_accounts_detail) > 8:
            lines.append(f"• Ещё успешных: {len(stats.successful_accounts_detail) - 8}.")
    if stats.failure_reasons:
        lines.append("Причины ошибок:")
        for code, count in sorted(stats.failure_reasons.items()):
            lines.append(f"• {_REPORT_ERROR_NAMES.get(code, 'Неизвестная ошибка')}: {count}.")
    if stats.failed_accounts_detail:
        lines.append("Ошибки учёток:")
        lines.extend(f"• {item}" for item in stats.failed_accounts_detail[:8])
        if len(stats.failed_accounts_detail) > 8:
            lines.append(f"• Ещё с ошибкой: {len(stats.failed_accounts_detail) - 8}.")
    if full_rescan:
        lines.append(f"Не завершено из запланированных: {remaining}.")
    if stop_reason == "paused":
        lines.append("Очередь остановлена защитой CAPTCHA; требуется проверка администратора.")
    elif stop_reason == "time_limit":
        lines.append(
            "Достигнут лимит времени запуска. Незавершённые учётки не считаются обработанными."
        )
    lines.append(
        "Для следующего обычного сканирования каждой завершённой учётки "
        "сохраняется интервал не менее 24 часов."
    )
    async with AsyncSession(engine) as db:
        queued = await enqueue_once(
            db,
            "sendMessage",
            {
                "chat_id": owner_id,
                "text": "\n".join(lines),
                "link_preview_options": {"is_disabled": True},
            },
            f"ranepa-crawl-report:{_run_key()}",
        )
        await db.commit()
        return queued


async def notify_successful_crawl(
    engine,
    *,
    owner_id: int | None,
    stats: CrawlRunStats,
    scope: str,
) -> bool:
    """One idempotent owner message per successful GitHub run or manual pilot."""
    if not _owner_id(owner_id) or stats.successful_accounts < 1:
        return False
    if scope not in {"batch", "pilot"}:
        raise ValueError("invalid_crawl_success_notice_scope")
    message = (
        "✅ StudGroup · обход СДО/ЛК завершён.\n"
        f"Успешно обработано учёток: {stats.successful_accounts}.\n"
        f"Не завершено учёток: {stats.failed_accounts}.\n"
        f"Сохранено недель расписания: {stats.saved_weeks}.\n"
        f"Подтверждено занятий: {stats.saved_lessons}.\n"
        f"Найдено ссылок на занятия в СДО: {stats.saved_sdo_links}.\n"
        f"Обнаружено вариантов ссылок на курсах: {stats.discovered_sdo_candidates}.\n"
        f"Найдено страниц курсов СДО: {stats.saved_sdo_courses}.\n"
        "Ссылки указываются только там, где источник их действительно подтвердил. "
        "Отсутствие ссылки не означает, что занятие не существует."
    )
    async with AsyncSession(engine) as db:
        queued = await enqueue_once(
            db,
            "sendMessage",
            {"chat_id": owner_id, "text": message, "link_preview_options": {"is_disabled": True}},
            f"ranepa-crawl-success:{scope}:{_run_key()}",
        )
        await db.commit()
        return queued
