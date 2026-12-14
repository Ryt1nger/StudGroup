# Карта ядра StudGroup

База `26562ecfa4f9abf7622077d07a855b862ad042c1`. Пути Python ниже относительно `apps/backend/src/studgroup/`. Точки в именах соответствуют подкаталогам, расширение .py. Карта фиксирует имеющийся код, не подтверждает доступность внешних систем.

## Защищённые пути и данные

| Контур | Вход, обработка и выход | Зависимости и границы |
|---|---|---|
| API и бот | Dockerfile запускает Uvicorn с main:app. main.create_app, api, ingestion.webhook принимают HTTP и события Telegram. bot_start, bot_connect, bot_panels и bot_admin обслуживают команды и права. | main.Settings, security, models, SQLAlchemy, Redis, telegram_webhook_secret, telegram_bot_token, webapp_origin |
| ЛК | ranepa_worker.main, run_forever и run_batch используют задания ranepa_crawl_jobs. ranepa_login, ranepa_browser, ranepa_credential_store, ranepa_crawl_guard и ranepa_storage связывают учётную запись с сессией. | Playwright, шифрование, profile_encryption_key, настройки YDB и доступа. Сохранены обработчики ошибок, блокировки, конфигурация и образы. |
| Персональные данные | ranepa_personal.remember_personal, personal_period и personal_with_group_fallback сохраняют и выбирают данные периода для ranepa_personal_api. | ranepa_materialization, ranepa_group_links, ranepa_link_states и повторные попытки, совместимость схем |
| Общее расписание | ranepa_public.discover_public_group, extract_public_schedule, ranepa_schedule, ranepa_schedule_api и schedule преобразуют данные группы в занятия и представление календаря. | ranepa_public_scan_enabled, ranepa_schedule_view_enabled, subgroups, subjects, schedule_audit |
| СДО | ranepa_lms извлекает курсы и кандидатов ссылок. select_lesson_link, ranepa_personal.enrich_personal_links, urgent_sdo и sdo_student_notices участвуют в выборе, обновлении и доставке. | ranepa_lms_enrichment_enabled, очередь прогонов, повторные попытки и существующие форматы материалов. Полнота данных по реальным аккаунтам не проверялась. |
| CAPTCHA | Защищена вся область ranepa_captcha*, ranepa_manual_captcha*, ranepa_rotate*, связанные ресурсы, тесты, workflow, образы, точки входа и зависимости. | Только сверка идентичности. Механизмы не запускались. |

## От сообщения до выдачи

1. ingestion.store_message, sync_attachments и telegram_files работают с сообщениями, изменениями, вложениями и идентификаторами источника. models, processing и worker сохраняют состояние очереди.
2. runtime и worker используют analysis.dispatch.dispatch_next. Сохранены все маршруты, включая processing.process_next, analysis.shadow_worker и analysis.package_worker. Выбор зависит от конфигурации группы и флагов legacy_engine_enabled и new_engine_enabled.
3. analysis.context, batching, package_run, photo_reading и image_evidence готовят контекст и доказательства. ai, analysis.provider, contract_prompt и contracts задают обращение к модели и структуру ответа. Сохранены deepseek_model, image_analysis_mode, лимиты, клиент и настройки повторов.
4. analysis.output_adapter, validation, normalization, resolver, duplicate_guard, deadline_policy и deadline_application участвуют в разборе, проверке и определении сроков. analysis.writer.apply_validated_batch, publication и projection.project_item связывают результат с источником и проекцией.
5. student_cards.published_projection, projected_sources, homework, group_event_api и api предоставляют данные со ссылками на источники, датами и статусами. Защищены также packages/contracts, packages/shared-types и используемые клиентские представления. Это перечень связей разных режимов, не единая обязательная последовательность для всех событий.

## Инфраструктура и совместимость

deploy/server/compose.yml описывает api, redis, caddy и ranepa-worker. В infra/compose.pilot.yaml есть отдельные Celery worker и beat. Сохранены обе конфигурации, Dockerfile, Dockerfile.ranepa-worker, pyproject.toml, uv.lock, 72 файла в migrations/versions, фикстуры и схемы. Сохранены database_url, database_ca_file, redis_url и настройки фоновых пулов. Значения не выгружались. Статические ссылки не доказывают, какая конфигурация развёрнута.

## Граф внутренних импортов

198 файлов Python, 785 уникальных пар модулей. Для каждого файла собраны явные import studgroup.X и from studgroup.X import, включая локальные импорты внутри функций. Последний столбец показывает число достижимых модулей без самого узла, включая прямые связи. Циклы учтены один раз. Не раскрываются связи внутри закрытой области CAPTCHA. Относительные, динамические и конфигурационные вызовы не входят в счётчик. Ноль не служит основанием для удаления.

| Модуль | Прямые импорты | Достижимо |
|---|---|---:|
| `__init__` | — | 0 |
| `academic_context` | — | 0 |
| `academic_deadlines` | `api`, `lesson_archive`, `models`, `security`, `student_cards` | 155 |
| `admin_bot_monitor` | `admin_dashboard`, `admin_insights`, `admin_visuals`, `api`, `models` | 155 |
| `admin_dashboard` | `academic_deadlines`, `api`, `billing_manual`, `deadline_backfill`, `homework`, `models`, `process_control`, `ranepa_live_progress`, `ranepa_personal`, `security`, `support_session`, `urgent_sdo` | 155 |
| `admin_insights` | `admin_dashboard`, `api`, `models` | 155 |
| `admin_telemetry` | — | 0 |
| `admin_visuals` | `admin_dashboard`, `admin_insights`, `api`, `models` | 155 |
| `ai` | `academic_context`, `analysis.provider`, `deadlines`, `online_lessons` | 155 |
| `ai_schedule` | `models` | 1 |
| `analysis.__init__` | `analysis.contracts` | 2 |
| `analysis.backfill` | `analysis.card_editor`, `analysis.contracts`, `analysis.linking`, `analysis.routing`, `analysis.shadow_worker`, `analysis.stored`, `analysis.subject_catalog`, `analysis.writer`, `models`, `processing` | 155 |
| `analysis.batching` | `analysis.contracts` | 2 |
| `analysis.canary_finder` | `academic_context`, `models` | 2 |
| `analysis.candidates` | `analysis.contracts`, `analysis.text_hygiene` | 3 |
| `analysis.card_editor` | `academic_context`, `analysis.contracts`, `analysis.output_adapter`, `analysis.text_hygiene`, `analysis.title_builder` | 155 |
| `analysis.card_materials` | `analysis.contracts`, `analysis.review_text`, `photo_dedupe` | 5 |
| `analysis.context` | — | 0 |
| `analysis.context_linker` | `analysis.contracts`, `models` | 3 |
| `analysis.context_strategy` | `analysis.contracts`, `analysis.image_contracts`, `analysis.memory`, `analysis.provider` | 6 |
| `analysis.contract_prompt` | `analysis.contracts` | 2 |
| `analysis.contracts` | `analysis.image_contracts` | 1 |
| `analysis.deadline_application` | `analysis.deadline_policy`, `deadlines` | 155 |
| `analysis.deadline_policy` | `analysis.output_adapter`, `deadlines`, `subject_identity` | 155 |
| `analysis.deadline_updates` | `analysis.deadline_policy` | 155 |
| `analysis.dispatch` | `analysis.image_jobs`, `analysis.package_worker`, `analysis.shadow_worker`, `processing` | 155 |
| `analysis.duplicate_guard` | `models` | 1 |
| `analysis.entities` | — | 0 |
| `analysis.evaluation` | — | 0 |
| `analysis.event_dates` | — | 0 |
| `analysis.event_lifetime` | `api` | 155 |
| `analysis.evidence` | `models` | 1 |
| `analysis.extraction_pipeline` | `analysis.candidates`, `analysis.card_editor`, `analysis.contracts`, `analysis.image_evidence`, `analysis.linking`, `analysis.output_adapter`, `analysis.subject_catalog`, `analysis.validation` | 155 |
| `analysis.extraction_strategy` | `analysis.contract_prompt`, `analysis.contracts`, `analysis.extraction_pipeline`, `analysis.image_contracts`, `analysis.linking`, `analysis.provider`, `analysis.subject_catalog`, `analysis.validation` | 155 |
| `analysis.first_schedule` | `analysis.image_contracts`, `analysis.image_schedule`, `models`, `schedule_audit` | 155 |
| `analysis.group_events` | `analysis.candidates`, `analysis.event_dates`, `analysis.event_lifetime`, `analysis.image_contracts`, `analysis.image_jobs`, `analysis.image_schedule`, `api`, `models` | 155 |
| `analysis.hold_reconciliation` | `analysis.release_budget`, `models`, `processing` | 155 |
| `analysis.image_contracts` | — | 0 |
| `analysis.image_evaluation` | — | 0 |
| `analysis.image_evidence` | `analysis.image_contracts`, `analysis.image_jobs`, `analysis.image_schedule`, `api`, `image_display_coverage`, `models` | 155 |
| `analysis.image_jobs` | `ai`, `analysis.group_events`, `analysis.image_contracts`, `analysis.image_reading`, `analysis.image_schedule`, `analysis.photo_reading`, `analysis.release_budget`, `analysis.shadow`, `analysis.subject_catalog`, `image_display_coverage`, `models`, `photo_dedupe` | 155 |
| `analysis.image_reading` | `ai`, `analysis.image_contracts` | 155 |
| `analysis.image_schedule` | `analysis.first_schedule`, `analysis.image_contracts`, `analysis.image_jobs`, `analysis.image_reading`, `analysis.schedule_scope`, `api`, `headman_domain`, `models`, `schedule_audit`, `subject_identity` | 155 |
| `analysis.knowledge_policy` | — | 0 |
| `analysis.legacy_strategy` | `analysis.contracts` | 2 |
| `analysis.linking` | `analysis.card_editor`, `analysis.contracts`, `analysis.text_hygiene` | 155 |
| `analysis.manual_dedupe` | `analysis.duplicate_guard`, `models` | 2 |
| `analysis.memory` | `analysis.knowledge_policy`, `models` | 2 |
| `analysis.normalization` | `analysis.contracts` | 2 |
| `analysis.output_adapter` | `analysis.contracts`, `analysis.image_evidence`, `analysis.subject_catalog`, `analysis.text_hygiene`, `deadlines` | 155 |
| `analysis.package_merge` | — | 0 |
| `analysis.package_run` | `ai`, `analysis.context_strategy`, `analysis.contracts`, `analysis.extraction_strategy`, `analysis.provider`, `analysis.shadow` | 155 |
| `analysis.package_worker` | `ai`, `ai_schedule`, `analysis`, `analysis.backfill`, `analysis.context`, `analysis.contracts`, `analysis.group_events`, `analysis.image_evidence`, `analysis.image_jobs`, `analysis.manual_dedupe`, `analysis.package_run`, `analysis.product_outcomes`, `analysis.release_budget`, `analysis.shadow`, `analysis.shadow_worker`, `analysis.subject_catalog`, `analysis.subject_resolver`, `deadline_context`, `models`, `owner_updates`, `processing` | 155 |
| `analysis.photo_reading` | `ai`, `analysis.provider` | 155 |
| `analysis.pilot` | `analysis.routing`, `models` | 4 |
| `analysis.pilot_access` | `analysis.contracts`, `models` | 3 |
| `analysis.preview` | `analysis.backfill`, `analysis.card_editor`, `analysis.card_materials`, `analysis.contracts`, `analysis.review_text`, `analysis.stored`, `analysis.writer`, `models` | 155 |
| `analysis.product_outcomes` | `models` | 1 |
| `analysis.projection` | `analysis.card_editor`, `analysis.linking`, `headman_domain`, `models`, `subject_identity` | 155 |
| `analysis.provider` | — | 0 |
| `analysis.publication` | `analysis.contracts` | 2 |
| `analysis.release_budget` | `ai`, `models`, `processing` | 155 |
| `analysis.repair` | `ai`, `analysis.contract_prompt`, `analysis.contracts`, `analysis.extraction_pipeline`, `analysis.output_adapter`, `analysis.provider`, `analysis.subject_catalog` | 155 |
| `analysis.replay` | `analysis.contracts`, `analysis.normalization`, `analysis.publication`, `analysis.validation` | 5 |
| `analysis.resolver` | `analysis.card_editor`, `analysis.deadline_updates`, `analysis.entities`, `analysis.evidence`, `analysis.title_builder`, `models` | 155 |
| `analysis.review_text` | `analysis.card_materials` | 5 |
| `analysis.routing` | `analysis.contracts`, `models` | 3 |
| `analysis.schedule_scope` | `schedule` | 1 |
| `analysis.shadow` | `ai`, `analysis.context_strategy`, `analysis.extraction_strategy`, `analysis.provider`, `analysis.repair`, `models` | 155 |
| `analysis.shadow_replay` | `analysis.contracts`, `analysis.pilot`, `analysis.routing`, `analysis.shadow`, `models` | 155 |
| `analysis.shadow_worker` | `ai`, `analysis`, `analysis.context`, `analysis.contracts`, `analysis.group_events`, `analysis.image_evidence`, `analysis.release_budget`, `analysis.routing`, `analysis.shadow`, `analysis.subject_catalog`, `models`, `processing` | 155 |
| `analysis.stored` | `analysis.contracts`, `analysis.image_evidence`, `analysis.linking`, `analysis.output_adapter` | 155 |
| `analysis.subject_catalog` | `analysis.contracts`, `models`, `subgroups`, `subject_identity` | 155 |
| `analysis.subject_resolver` | `schedule`, `subject_identity` | 2 |
| `analysis.text_hygiene` | — | 0 |
| `analysis.title_builder` | `analysis.text_hygiene` | 1 |
| `analysis.validation` | `analysis.contracts` | 2 |
| `analysis.wave_preflight` | `analysis`, `models`, `processing_diagnostics` | 155 |
| `analysis.wave_results` | `analysis.contracts`, `analysis.preview`, `analysis.stored`, `analysis.subject_catalog`, `models` | 155 |
| `analysis.writer` | `analysis.card_editor`, `analysis.contracts`, `analysis.deadline_application`, `analysis.manual_dedupe`, `analysis.projection`, `analysis.resolver`, `analysis.stored`, `analysis.subject_resolver`, `api`, `models` | 155 |
| `analysis_admin` | `analysis.pilot`, `main` | 156 |
| `analysis_backfill` | `analysis`, `main`, `models` | 156 |
| `api` | `maintenance`, `models`, `online_lessons`, `process_control`, `profile`, `ranepa_personal`, `schedule`, `security`, `support_session` | 155 |
| `batch_reports` | `ai_schedule`, `models`, `owner_updates`, `run_reports` | 4 |
| `billing` | `billing_manual`, `billing_plans`, `bot_admin`, `models` | 155 |
| `billing_campaign` | `billing_manual`, `bot_admin`, `models` | 155 |
| `billing_manual` | `billing`, `billing_campaign`, `billing_plans`, `bot_admin`, `models` | 155 |
| `billing_plans` | — | 0 |
| `bot_admin` | `analysis.preview`, `analysis.review_text`, `analysis.shadow_replay`, `bot_connect`, `bot_panels`, `export_shadow_wave`, `models`, `process_runtime`, `profile`, `ranepa_crawl_guard`, `sdo_student_notices` | 155 |
| `bot_connect` | `analysis.pilot_access`, `group_structure`, `models` | 5 |
| `bot_info` | — | 0 |
| `bot_panels` | `models`, `sdo_student_notices` | 155 |
| `bot_start` | `bot_admin`, `homework`, `models`, `profile`, `security` | 156 |
| `cabinet_review_push` | `models` | 1 |
| `cabinet_schedule_api` | `analysis.image_schedule`, `analysis.photo_reading`, `analysis.release_budget`, `api`, `headman_domain`, `models`, `staff_api` | 155 |
| `cabinet_schedule_worker` | `ai`, `analysis.first_schedule`, `analysis.image_contracts`, `analysis.image_reading`, `analysis.release_budget`, `analysis.schedule_scope`, `api`, `cabinet_review_push`, `models`, `process_runtime` | 155 |
| `cabinet_vision_budget_bootstrap` | `analysis.release_budget`, `models` | 155 |
| `cabinet_vision_budget_topup` | `analysis.release_budget`, `cabinet_vision_budget_bootstrap`, `models` | 155 |
| `card_edit` | `academic_deadlines`, `api`, `bot_admin`, `homework`, `homework_timing`, `models`, `security`, `staff_api`, `subject_identity`, `support_session` | 155 |
| `chat_export` | — | 0 |
| `deadline_backfill` | `analysis.deadline_application`, `analysis.deadline_policy`, `deadline_context`, `deadline_rebuild`, `headman_domain`, `models` | 155 |
| `deadline_context` | `analysis.deadline_application`, `analysis.deadline_updates`, `api`, `deadlines`, `models`, `ranepa_personal`, `ranepa_schedule` | 155 |
| `deadline_eval` | `academic_context`, `ai`, `chat_export`, `main` | 157 |
| `deadline_rebuild` | `analysis.deadline_application`, `analysis.deadline_policy`, `analysis.deadline_updates`, `analysis.entities`, `analysis.projection`, `deadline_context`, `models` | 155 |
| `deadlines` | — | 0 |
| `explain` | `ai`, `models`, `processing` | 156 |
| `export_publication` | `ai`, `deadlines`, `models`, `processing` | 156 |
| `export_replay` | `chat_export`, `ingestion`, `models` | 157 |
| `export_shadow_wave` | `analysis.card_editor`, `analysis.contracts`, `analysis.preview`, `analysis.stored`, `main`, `models` | 155 |
| `first_run` | `group_structure`, `models` | 2 |
| `group_event_api` | `analysis.event_lifetime`, `analysis.group_events`, `analysis.image_contracts`, `api`, `models`, `staff_api`, `student_cards` | 155 |
| `group_import` | `chat_export`, `main`, `models`, `postgres_transfer`, `subject_identity` | 158 |
| `group_structure` | `models` | 1 |
| `headman_bot` | `api`, `bot_admin`, `deadlines`, `homework`, `homework_timing`, `models`, `schedule_audit`, `subject_identity` | 155 |
| `headman_digest` | `bot_admin`, `headman_bot`, `homework`, `models`, `security` | 155 |
| `headman_domain` | `academic_deadlines`, `homework`, `homework_timing`, `models`, `schedule_audit`, `security`, `subject_identity` | 155 |
| `headman_schedule` | `api`, `headman_domain`, `models`, `schedule_audit` | 156 |
| `homework` | `academic_deadlines`, `analysis.photo_reading`, `api`, `lesson_archive`, `materials`, `models`, `pagination`, `process_control`, `ranepa_personal`, `schedule`, `security`, `student_cards`, `support_session` | 155 |
| `homework_timing` | `api` | 155 |
| `image_display_coverage` | — | 0 |
| `image_review_api` | `analysis.image_jobs`, `analysis.image_schedule`, `api`, `headman_domain`, `models`, `staff_api`, `student_cards` | 155 |
| `import_probe` | `ai`, `chat_export`, `main` | 157 |
| `ingestion` | `ai_schedule`, `api`, `billing`, `billing_manual`, `bot_admin`, `bot_panels`, `group_structure`, `models`, `online_lessons` | 155 |
| `legal` | `api`, `models`, `profile`, `ranepa_crawl_jobs`, `ranepa_credential_store`, `ranepa_personal`, `sdo_student_notices` | 155 |
| `lesson_archive` | `api` | 155 |
| `local_preview` | `api`, `chat_export`, `deadlines`, `main`, `models`, `security`, `subject_identity` | 157 |
| `main` | `academic_deadlines`, `admin_bot_monitor`, `admin_dashboard`, `admin_insights`, `admin_telemetry`, `admin_visuals`, `analysis.canary_finder`, `analysis.first_schedule`, `analysis.pilot_access`, `analysis.shadow_worker`, `analysis.wave_preflight`, `analysis.wave_results`, `api`, `bot_admin`, `cabinet_schedule_api`, `cabinet_schedule_worker`, `cabinet_vision_budget_bootstrap`, `cabinet_vision_budget_topup`, `card_edit`, `group_event_api`, `homework`, `image_review_api`, `ingestion`, `legal`, `maintenance`, `notifications`, `onboarding`, `online_lessons`, `process_runtime`, `processing`, `processing_diagnostics`, `profile`, `ranepa_personal_api`, `ranepa_schedule_api`, `request_db_telemetry`, `reviewed_publication`, `runtime`, `staff_api`, `subgroup_api`, `subjects`, `support_session`, `telegram_files` | 155 |
| `maintenance` | `models`, `security`, `support_session` | 3 |
| `materials` | `models`, `telegram_files` | 155 |
| `migration_calendar` | `schedule` | 1 |
| `models` | — | 0 |
| `notifications` | `api`, `homework`, `models` | 155 |
| `onboarding` | `api`, `legal`, `models` | 155 |
| `online_lessons` | `api`, `deadlines`, `models`, `notifications` | 155 |
| `owner_updates` | `models` | 1 |
| `pagination` | `api` | 155 |
| `photo_dedupe` | `image_display_coverage` | 1 |
| `postgres_transfer` | `main`, `models` | 156 |
| `process_control` | `models` | 1 |
| `process_runtime` | `billing`, `billing_campaign`, `billing_manual`, `bot_admin`, `deadline_backfill`, `headman_digest`, `models`, `owner_updates`, `process_control`, `sdo_student_notices` | 155 |
| `processing` | `academic_context`, `ai`, `ai_schedule`, `analysis.release_budget`, `api`, `batch_reports`, `deadlines`, `group_structure`, `headman_domain`, `homework_timing`, `models`, `notifications`, `online_lessons`, `run_reports`, `subject_identity` | 155 |
| `processing_diagnostics` | `analysis.context_strategy`, `analysis.contracts`, `analysis.extraction_strategy`, `analysis.shadow_worker`, `models`, `processing` | 155 |
| `processing_health` | `analysis.image_jobs`, `analysis.release_budget`, `models` | 155 |
| `profile` | `api`, `legal`, `models`, `ranepa_crawl_jobs`, `ranepa_credential_store`, `ranepa_login`, `ranepa_personal`, `security` | 155 |
| `ranepa_browser` | `ranepa_cabinet`, `ranepa_crawl_trace`, `ranepa_failure_diagnostics`, `ranepa_link_states`, `ranepa_lms`, `ranepa_probe`, `ranepa_schedule`, `ranepa_ui` | 157 |
| `ranepa_browser_health` | — | 0 |
| `ranepa_cabinet` | `ranepa_probe`, `ranepa_schedule` | 155 |
| `ranepa_crawl_guard` | `bot_admin`, `models` | 155 |
| `ranepa_crawl_jobs` | `legal`, `models`, `ranepa_crawl_plan`, `ranepa_schedule` | 155 |
| `ranepa_crawl_notifications` | `bot_admin`, `models`, `ranepa_crawl_jobs`, `ranepa_crawl_trace`, `ranepa_failure_diagnostics` | 156 |
| `ranepa_crawl_plan` | — | 0 |
| `ranepa_crawl_trace` | `models`, `ranepa_failure_diagnostics` | 2 |
| `ranepa_credential_store` | — | 0 |
| `ranepa_discovery` | `ranepa_schedule` | 155 |
| `ranepa_failure_diagnostics` | — | 0 |
| `ranepa_group_links` | `models`, `ranepa_personal`, `ranepa_schedule` | 156 |
| `ranepa_link_states` | — | 0 |
| `ranepa_live_progress` | `models`, `ranepa_crawl_jobs`, `ranepa_crawl_trace` | 155 |
| `ranepa_lms` | `online_lessons`, `ranepa_cabinet`, `ranepa_link_states`, `ranepa_probe`, `ranepa_schedule`, `schedule` | 155 |
| `ranepa_login` | — | 0 |
| `ranepa_materialization` | `models`, `ranepa_personal`, `ranepa_schedule`, `ranepa_storage` | 156 |
| `ranepa_personal` | `models`, `ranepa_link_states`, `ranepa_lms`, `ranepa_schedule`, `ranepa_storage`, `subgroups`, `subject_identity` | 155 |
| `ranepa_personal_api` | `api`, `legal`, `models`, `profile`, `ranepa_crawl_jobs`, `ranepa_crawl_plan`, `ranepa_personal` | 155 |
| `ranepa_probe` | `ranepa_proxy`, `ranepa_schedule` | 155 |
| `ranepa_proxy` | — | 0 |
| `ranepa_public` | `ranepa_discovery`, `ranepa_probe`, `ranepa_schedule` | 155 |
| `ranepa_recovery_pilot` | `main`, `models`, `ranepa_crawl_guard`, `ranepa_worker` | 165 |
| `ranepa_retention` | `models` | 1 |
| `ranepa_retry_missing_weeks` | `main`, `models`, `ranepa_crawl_guard`, `ranepa_worker` | 165 |
| `ranepa_schedule` | `subgroups` | 155 |
| `ranepa_schedule_api` | `api`, `models`, `ranepa_probe`, `ranepa_public`, `ranepa_schedule`, `ranepa_storage`, `staff_api` | 155 |
| `ranepa_storage` | `models`, `process_control`, `ranepa_schedule`, `subject_identity` | 155 |
| `ranepa_ui` | `ranepa_schedule` | 156 |
| `ranepa_watchdog` | — | 0 |
| `ranepa_worker` | `legal`, `main`, `models`, `process_control`, `process_runtime`, `ranepa_browser`, `ranepa_browser_health`, `ranepa_crawl_guard`, `ranepa_crawl_jobs`, `ranepa_crawl_notifications`, `ranepa_crawl_trace`, `ranepa_credential_store`, `ranepa_failure_diagnostics`, `ranepa_group_links`, `ranepa_live_progress`, `ranepa_login`, `ranepa_materialization`, `ranepa_personal`, `ranepa_probe`, `ranepa_proxy`, `ranepa_public`, `ranepa_retention`, `ranepa_schedule`, `ranepa_storage`, `ranepa_worker_health`, `urgent_sdo` | 164 |
| `ranepa_worker_health` | — | 0 |
| `request_db_telemetry` | — | 0 |
| `review_import` | `chat_export`, `models`, `subject_identity` | 3 |
| `reviewed_publication` | `ai`, `deadlines`, `homework`, `ingestion`, `main`, `models`, `processing`, `schedule_audit` | 155 |
| `run_reports` | `batch_reports`, `models`, `owner_updates` | 4 |
| `runtime` | `analysis.dispatch`, `analysis.hold_reconciliation`, `process_runtime`, `processing`, `processing_health`, `worker` | 155 |
| `schedule` | — | 0 |
| `schedule_audit` | `deadline_rebuild`, `models` | 155 |
| `sdo_student_notices` | `bot_admin`, `legal`, `models`, `ranepa_crawl_jobs` | 155 |
| `security` | — | 0 |
| `staff_api` | `api`, `headman_domain`, `models`, `schedule_audit`, `support_session` | 155 |
| `staff_items` | `analysis.deadline_application`, `analysis.deadline_policy`, `analysis.deadline_updates`, `deadline_rebuild`, `models`, `student_cards` | 156 |
| `student_cards` | `analysis.contracts`, `analysis.deadline_policy`, `analysis.image_evidence`, `materials`, `models`, `photo_dedupe`, `subject_identity`, `telegram_files` | 155 |
| `subgroup_api` | `api`, `homework`, `models` | 155 |
| `subgroups` | `ai`, `analysis.provider`, `bot_admin`, `models`, `profile`, `subject_identity` | 155 |
| `subject_identity` | — | 0 |
| `subjects` | `academic_deadlines`, `api`, `homework`, `models`, `subject_identity` | 155 |
| `support_session` | `models`, `security` | 2 |
| `telegram_commands` | `bot_admin`, `main` | 156 |
| `telegram_files` | `api`, `models` | 155 |
| `two_pass_probe` | `ai`, `chat_export`, `export_publication`, `main`, `processing` | 158 |
| `urgent_sdo` | `bot_admin`, `legal`, `models`, `process_control`, `process_runtime`, `ranepa_crawl_jobs`, `ranepa_crawl_plan` | 155 |
| `worker` | `analysis.dispatch`, `main`, `models`, `process_runtime`, `processing` | 155 |
