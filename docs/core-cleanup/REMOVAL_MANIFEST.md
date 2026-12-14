# Реестр удаления

Коммит [1a703fe079296bf0b17a7a49b4e2550759b8e40a](https://github.com/Ryt1nger/StudGroup/commit/1a703fe079296bf0b17a7a49b4e2550759b8e40a). На первом шаге удалены только фрагменты кода.

| Путь | REMOVE | Назначение и обоснование |
|---|---|---|
| apps/frontend/src/lib/format.ts | formatDateTile, DayParts | Сборка частей даты для плитки. Тип использовался только в удалённой сигнатуре. |
| apps/frontend/src/lib/format.ts | formatDayKey | Длинная подпись дня. Вызовов и реэкспорта не найдено. Действующие formatLongDay и formatShortDate остались. |
| apps/frontend/src/features/shared/Cards.tsx | tomorrowKey и его импорт addDays | Обёртка вычисляла ключ следующего дня без побочных эффектов. Остальной файл addDays не использует. Сама функция addDays в format.ts сохранена. |

В 685 просмотренных текстовых файлах каждое из четырёх имён найдено только в файле определения. Дополнительно проверены HTML, CSS и пример окружения фронтенда. В исходниках клиента не найдено динамического выбора этих экспортов, вызовов через пространство имён или конфигурационных ссылок. Пакет приватный. Функции не регистрируют обработчики при импорте. После удаления совпадений нет. В изменённых файлах не менялись JSX, обработка входящих карточек, API или хранилища.

Контроль дерева после коммита показал 1 037 файлов, из них 1 035 совпали с базой по режиму, пути и SHA. Разница +1/−25 строк. Для частичного восстановления на отдельной ветке выполнить `git revert 1a703fe079296bf0b17a7a49b4e2550759b8e40a` и повторить проверки.

## Производные файлы дизайна

Коммит [f44d5040d61a4377c0913d78e9cee1d42b64dd5b](https://github.com/Ryt1nger/StudGroup/commit/f44d5040d61a4377c0913d78e9cee1d42b64dd5b). Ни один путь не участвует в приложении, CI, сборке или загрузке ресурсов. Упоминания каталогов в документации Stage 0 описывают прошлую поставку. В design/extracted/README.md сохранены ссылки на неё. В manifest.json оставлены 122 существующих PNG, проверено точное равенство множеств путей.

- **A** — миниатюры B5/B6. Для каждой проверено полное совпадение RGBA с фрагментом оригинала по source_bbox. Исходные листы сохранены.
- **B** — обзорные листы этапа подготовки дизайна. Производные превью, отсутствуют в каталоге используемых ресурсов. Оригиналы, отдельные элементы и ссылка на архив обзора сохранены.

| Путь | Основание | Байт |
|---|---|---:|
| `design/extracted/_preview/contact-illustrations-dark.png` | B | 817521 |
| `design/extracted/_preview/contact-illustrations-light.png` | B | 539903 |
| `design/extracted/_preview/contact-ui-dark.png` | B | 527986 |
| `design/extracted/_preview/contact-ui-light.png` | B | 367322 |
| `design/extracted/_preview/nav-dark.png` | B | 57657 |
| `design/extracted/_preview/nav-light.png` | B | 63642 |
| `design/extracted/backgrounds-lowres/C-01-glass-card.dark.png` | A | 17797 |
| `design/extracted/backgrounds-lowres/C-02-glass-card-active.dark.png` | A | 17823 |
| `design/extracted/backgrounds-lowres/C-03-subtle-gradient-card.dark.png` | A | 16521 |
| `design/extracted/backgrounds-lowres/C-04-elevated-card.dark.png` | A | 20393 |
| `design/extracted/backgrounds-lowres/C-05-wave-accent-card.dark.png` | A | 22315 |
| `design/extracted/backgrounds-lowres/C-06-banner-highlight.dark.png` | A | 19063 |
| `design/extracted/backgrounds-lowres/D-01-soft-wave.dark.png` | A | 20961 |
| `design/extracted/backgrounds-lowres/D-02-layered-waves.dark.png` | A | 22784 |
| `design/extracted/backgrounds-lowres/D-03-orb-light-flow.dark.png` | A | 26451 |
| `design/extracted/backgrounds-lowres/D-04-gradient-sweep.dark.png` | A | 18508 |
| `design/extracted/backgrounds-lowres/DS-01-gentle-wave.light.png` | A | 10380 |
| `design/extracted/backgrounds-lowres/DS-02-layered-waves.light.png` | A | 10609 |
| `design/extracted/backgrounds-lowres/DS-03-floating-orbs.light.png` | A | 11058 |
| `design/extracted/backgrounds-lowres/DS-04-curved-gradient.light.png` | A | 10562 |
| `design/extracted/backgrounds-lowres/EL-01-card-base.light.png` | A | 15016 |
| `design/extracted/backgrounds-lowres/EL-02-elevated-card.light.png` | A | 15594 |
| `design/extracted/backgrounds-lowres/EL-03-header.light.png` | A | 16303 |
| `design/extracted/backgrounds-lowres/EL-04-accent-card.light.png` | A | 15788 |
| `design/extracted/backgrounds-lowres/EL-05-glass-panel.light.png` | A | 15060 |
| `design/extracted/backgrounds-lowres/EL-06-tag.light.png` | A | 15723 |
| `design/extracted/backgrounds-lowres/FS-01-main.dark.png` | A | 52297 |
| `design/extracted/backgrounds-lowres/FS-01-subtle-blobs.light.png` | A | 44758 |
| `design/extracted/backgrounds-lowres/FS-02-soft-waves.light.png` | A | 45732 |
| `design/extracted/backgrounds-lowres/FS-02-waves-flow.dark.png` | A | 50898 |
| `design/extracted/backgrounds-lowres/FS-03-orb-gradient.dark.png` | A | 49155 |
| `design/extracted/backgrounds-lowres/FS-03-orb-gradient.light.png` | A | 45159 |
| `design/extracted/backgrounds-lowres/H-01-hero-gradient.dark.png` | A | 54666 |
| `design/extracted/backgrounds-lowres/H-02-abstract-waves.dark.png` | A | 54145 |
| `design/extracted/backgrounds-lowres/H-03-orb-composition.dark.png` | A | 49815 |
| `design/extracted/backgrounds-lowres/HB-01-hero-gradient.light.png` | A | 35386 |
| `design/extracted/backgrounds-lowres/HB-02-wave-flow.light.png` | A | 36398 |
| `design/extracted/backgrounds-lowres/HB-03-orb-composition.light.png` | A | 36738 |
| `design/extracted/backgrounds-lowres/O-01-large-orb.dark.png` | A | 19832 |
| `design/extracted/backgrounds-lowres/O-02-dual-orbs.dark.png` | A | 20335 |
| `design/extracted/backgrounds-lowres/O-03-wave-shape.dark.png` | A | 18698 |
| `design/extracted/backgrounds-lowres/O-04-corner-glow.dark.png` | A | 16688 |
| `design/extracted/backgrounds-lowres/SH-01-top-left-orb.light.png` | A | 8488 |
| `design/extracted/backgrounds-lowres/SH-02-bottom-right-orb.light.png` | A | 8570 |
| `design/extracted/backgrounds-lowres/SH-03-wave-shape.light.png` | A | 9373 |
| `design/extracted/backgrounds-lowres/SH-04-dual-orbs.light.png` | A | 9671 |

Для восстановления всей группы вместе с каталогом использовать `git revert f44d5040d61a4377c0913d78e9cee1d42b64dd5b` в отдельной ветке и повторную проверку.

## Этап 01.2

Состояние до удаления — d3511dc75026f28861bf2bfa82a901b7085938f8. Восстанавливать логическими группами в отдельной ветке с повторной проверкой зависимостей.

- A · e16cdd3afd2dbc7305adc126bb2f983655bf9ac3 — клиент и демонстрационная поставка. Все пути внутри apps/frontend принадлежали удаляемому пакету. Общие контракты вынесены за его пределы. Удалены вызывающие команды workspace, сборка Caddy и автопубликация. Старый клиент больше не является потребителем результатов.
- B · 9da0f496752535a7ed55e7052c35d24ea0bb1c8a — автономный просмотр архива и его тест. Прямых рабочих потребителей нет. В src/studgroup/onboarding.py удалены обработчики старых шагов, в tests/test_onboarding.py вместо тестирования снятых операций проверяется их отсутствие. Сохранены модели и миграции. Снятые операции перечислены в packages/contracts/COMPATIBILITY.md.

| Путь удалённого файла | Группа |
|---|---|
| `.github/workflows/pages-demo.yml` | A |
| `apps/backend/src/studgroup/local_preview.py` | B |
| `apps/backend/tests/test_preview_schedule.py` | B |
| `apps/frontend/.env.example` | A |
| `apps/frontend/.prettierignore` | A |
| `apps/frontend/.prettierrc.json` | A |
| `apps/frontend/CARD_READINESS.md` | A |
| `apps/frontend/DESIGN_HANDOFF.md` | A |
| `apps/frontend/FRONTEND_ARCHITECTURE.md` | A |
| `apps/frontend/README.md` | A |
| `apps/frontend/e2e/academicCache.spec.ts` | A |
| `apps/frontend/e2e/admin-mobile.spec.ts` | A |
| `apps/frontend/e2e/botRegistrationRemoved.spec.ts` | A |
| `apps/frontend/e2e/completion.spec.ts` | A |
| `apps/frontend/e2e/fixtures.ts` | A |
| `apps/frontend/e2e/groupEvents.spec.ts` | A |
| `apps/frontend/e2e/imageScheduleReview.spec.ts` | A |
| `apps/frontend/e2e/mobile-layout.spec.ts` | A |
| `apps/frontend/e2e/selectCalendarDate.ts` | A |
| `apps/frontend/eslint.config.js` | A |
| `apps/frontend/index.html` | A |
| `apps/frontend/package.json` | A |
| `apps/frontend/playwright.config.ts` | A |
| `apps/frontend/public/favicon.svg` | A |
| `apps/frontend/public/studgroup-logo.png` | A |
| `apps/frontend/scripts/check-dist.mjs` | A |
| `apps/frontend/scripts/create-demo-fallback.mjs` | A |
| `apps/frontend/scripts/screenshots.mjs` | A |
| `apps/frontend/src/App.tsx` | A |
| `apps/frontend/src/api/academicCache.ts` | A |
| `apps/frontend/src/api/cachePolicy.ts` | A |
| `apps/frontend/src/api/client.ts` | A |
| `apps/frontend/src/api/errors.ts` | A |
| `apps/frontend/src/api/keys.ts` | A |
| `apps/frontend/src/api/legal.ts` | A |
| `apps/frontend/src/api/queries.ts` | A |
| `apps/frontend/src/api/sdoLaunchPrompt.ts` | A |
| `apps/frontend/src/features/cardEdit/CardEditForm.tsx` | A |
| `apps/frontend/src/features/cardEdit/EditCardScreens.tsx` | A |
| `apps/frontend/src/features/cardEdit/MaterialEditor.tsx` | A |
| `apps/frontend/src/features/cardEdit/materialApi.ts` | A |
| `apps/frontend/src/features/deadlines/AcademicDeadlineScreen.tsx` | A |
| `apps/frontend/src/features/deadlines/DeadlinesScreen.tsx` | A |
| `apps/frontend/src/features/deadlines/formatEventDate.ts` | A |
| `apps/frontend/src/features/deadlines/upcomingDeadlines.ts` | A |
| `apps/frontend/src/features/events/EventCard.tsx` | A |
| `apps/frontend/src/features/events/EventReviewDetailScreen.tsx` | A |
| `apps/frontend/src/features/events/EventsScreen.tsx` | A |
| `apps/frontend/src/features/events/api.ts` | A |
| `apps/frontend/src/features/events/calendar.ts` | A |
| `apps/frontend/src/features/homework/HomeworkScreen.tsx` | A |
| `apps/frontend/src/features/homework/cardViewModel.ts` | A |
| `apps/frontend/src/features/homework/confirmedSubject.ts` | A |
| `apps/frontend/src/features/profile/ProfileScreen.tsx` | A |
| `apps/frontend/src/features/profile/SdoCredentialsScreen.tsx` | A |
| `apps/frontend/src/features/schedule/CalendarCard.tsx` | A |
| `apps/frontend/src/features/schedule/ImageScheduleReviewScreen.tsx` | A |
| `apps/frontend/src/features/schedule/LessonScreen.tsx` | A |
| `apps/frontend/src/features/schedule/ScheduleManageScreen.tsx` | A |
| `apps/frontend/src/features/schedule/ScheduleScreen.tsx` | A |
| `apps/frontend/src/features/schedule/cabinetScheduleApi.ts` | A |
| `apps/frontend/src/features/schedule/imageReviewApi.ts` | A |
| `apps/frontend/src/features/schedule/schedulePosition.test.ts` | A |
| `apps/frontend/src/features/schedule/schedulePosition.ts` | A |
| `apps/frontend/src/features/shared/CardParts.tsx` | A |
| `apps/frontend/src/features/shared/Cards.tsx` | A |
| `apps/frontend/src/features/shared/DeleteCard.tsx` | A |
| `apps/frontend/src/features/shared/Hero.tsx` | A |
| `apps/frontend/src/features/shared/Materials.tsx` | A |
| `apps/frontend/src/features/shared/Sec.tsx` | A |
| `apps/frontend/src/features/shared/WeekStrip.tsx` | A |
| `apps/frontend/src/features/shared/useToggleDone.ts` | A |
| `apps/frontend/src/features/subjects/LessonSubjectScreen.tsx` | A |
| `apps/frontend/src/features/subjects/SubjectScreen.tsx` | A |
| `apps/frontend/src/features/subjects/SubjectView.tsx` | A |
| `apps/frontend/src/features/subjects/SubjectsScreen.tsx` | A |
| `apps/frontend/src/features/tasks/TasksScreen.tsx` | A |
| `apps/frontend/src/features/tasks/taskFilters.ts` | A |
| `apps/frontend/src/features/tasks/useTaskList.ts` | A |
| `apps/frontend/src/features/today/DayView.tsx` | A |
| `apps/frontend/src/features/today/SdoLaunchAnnouncement.tsx` | A |
| `apps/frontend/src/features/today/TodayScreen.tsx` | A |
| `apps/frontend/src/features/today/cardStatus.ts` | A |
| `apps/frontend/src/features/today/homeworkStats.ts` | A |
| `apps/frontend/src/features/today/useAllHomework.ts` | A |
| `apps/frontend/src/i18n/ru.ts` | A |
| `apps/frontend/src/lib/deeplink.ts` | A |
| `apps/frontend/src/lib/format.ts` | A |
| `apps/frontend/src/lib/homeworkArchive.ts` | A |
| `apps/frontend/src/lib/hooks.ts` | A |
| `apps/frontend/src/lib/lessonLink.ts` | A |
| `apps/frontend/src/lib/lib.test.ts` | A |
| `apps/frontend/src/lib/photoMaterials.ts` | A |
| `apps/frontend/src/lib/processingPoll.test.tsx` | A |
| `apps/frontend/src/lib/processingPoll.ts` | A |
| `apps/frontend/src/lib/subjectColor.ts` | A |
| `apps/frontend/src/lib/telegramUrl.ts` | A |
| `apps/frontend/src/lib/zoned.ts` | A |
| `apps/frontend/src/main.tsx` | A |
| `apps/frontend/src/mocks/data.ts` | A |
| `apps/frontend/src/mocks/groupEvents.ts` | A |
| `apps/frontend/src/mocks/handlers.ts` | A |
| `apps/frontend/src/mocks/homeworkList.ts` | A |
| `apps/frontend/src/mocks/imageSchedule.ts` | A |
| `apps/frontend/src/mocks/profile.ts` | A |
| `apps/frontend/src/mocks/reviewedDemoData.ts` | A |
| `apps/frontend/src/mocks/scenarios.ts` | A |
| `apps/frontend/src/mocks/start.ts` | A |
| `apps/frontend/src/mocks/staticDemoFetch.ts` | A |
| `apps/frontend/src/router.tsx` | A |
| `apps/frontend/src/session/AccessGate.tsx` | A |
| `apps/frontend/src/session/SessionProvider.tsx` | A |
| `apps/frontend/src/session/support.ts` | A |
| `apps/frontend/src/session/useGroupTimeZone.ts` | A |
| `apps/frontend/src/shell/AppRoot.tsx` | A |
| `apps/frontend/src/shell/AppShell.tsx` | A |
| `apps/frontend/src/shell/Shade.tsx` | A |
| `apps/frontend/src/shell/TopBar.tsx` | A |
| `apps/frontend/src/shell/appearanceOptions.ts` | A |
| `apps/frontend/src/shell/display.ts` | A |
| `apps/frontend/src/shell/useBack.ts` | A |
| `apps/frontend/src/shell/useBackButton.ts` | A |
| `apps/frontend/src/styles/app.css` | A |
| `apps/frontend/src/telegram/TelegramProvider.tsx` | A |
| `apps/frontend/src/telegram/adapter.ts` | A |
| `apps/frontend/src/telegram/demoAdapter.ts` | A |
| `apps/frontend/src/telegram/globals.d.ts` | A |
| `apps/frontend/src/telegram/loadAdapter.ts` | A |
| `apps/frontend/src/telegram/localPreviewAdapter.ts` | A |
| `apps/frontend/src/telegram/mockAdapter.ts` | A |
| `apps/frontend/src/telegram/realAdapter.ts` | A |
| `apps/frontend/src/ui/Blocks.tsx` | A |
| `apps/frontend/src/ui/EndSentinel.tsx` | A |
| `apps/frontend/src/ui/Feedback.tsx` | A |
| `apps/frontend/src/ui/Ic.tsx` | A |
| `apps/frontend/src/ui/RequestError.tsx` | A |
| `apps/frontend/src/ui/SubjectMark.tsx` | A |
| `apps/frontend/src/ui/iconData.ts` | A |
| `apps/frontend/tests/academicCache.test.ts` | A |
| `apps/frontend/tests/apiBaseUrl.test.ts` | A |
| `apps/frontend/tests/app.test.tsx` | A |
| `apps/frontend/tests/archive.test.ts` | A |
| `apps/frontend/tests/cardEdit.test.tsx` | A |
| `apps/frontend/tests/cardManage.test.tsx` | A |
| `apps/frontend/tests/cardReadiness.test.tsx` | A |
| `apps/frontend/tests/cardStatus.test.tsx` | A |
| `apps/frontend/tests/deadlines.test.tsx` | A |
| `apps/frontend/tests/demoTelegramAdapter.test.ts` | A |
| `apps/frontend/tests/groupEvents.test.tsx` | A |
| `apps/frontend/tests/helpers.tsx` | A |
| `apps/frontend/tests/imageScheduleReview.test.tsx` | A |
| `apps/frontend/tests/lesson.test.tsx` | A |
| `apps/frontend/tests/lessonLink.test.ts` | A |
| `apps/frontend/tests/lessonSdoLink.test.tsx` | A |
| `apps/frontend/tests/navigationStability.test.tsx` | A |
| `apps/frontend/tests/profile.test.tsx` | A |
| `apps/frontend/tests/schedule.test.tsx` | A |
| `apps/frontend/tests/scheduleManage.test.tsx` | A |
| `apps/frontend/tests/scheduleProgress.test.tsx` | A |
| `apps/frontend/tests/sdoLaunchAnnouncement.test.tsx` | A |
| `apps/frontend/tests/sdoRequestTimeout.test.ts` | A |
| `apps/frontend/tests/setup.ts` | A |
| `apps/frontend/tests/staticDemoFetch.test.ts` | A |
| `apps/frontend/tests/support.test.ts` | A |
| `apps/frontend/tests/tasks.test.tsx` | A |
| `apps/frontend/tests/todayExpiry.test.ts` | A |
| `apps/frontend/tests/upcomingDeadlines.test.ts` | A |
| `apps/frontend/tests/weekAndStats.test.tsx` | A |
| `apps/frontend/tsconfig.json` | A |
| `apps/frontend/vite.config.ts` | A |
