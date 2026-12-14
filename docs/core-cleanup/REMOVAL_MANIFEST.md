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
