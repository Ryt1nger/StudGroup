# Contract compatibility

## Core-only branch (0.24.0, 2026-12-14)

Breaking change approved for the retired WebApp. GET /onboarding, PUT /onboarding/progress and POST /onboarding/complete are removed. A missing route is not proof of consent or membership. The bot keeps its own admission flow. Historical schemas and SQL migrations remain intact. No replacement endpoints are provided here.

## Owner-only maintenance (2026-12-07)

When `MAINTENANCE_MODE` is enabled, student API calls and verified student bootstrap return the existing `503 service_unavailable` error with `details.maintenance=true`. Updated clients show a dedicated blocking screen; older clients remain denied by the API. `GET /v1/service-status` exposes only the boolean maintenance state. Existing owner authorization and Telegram webhook authentication remain unchanged. No academic records are deleted.

## University freshness and opt-in refresh (0.23.1, 2026-11-16)

The existing GET /ranepa-schedule returns the same required fields. Freshness and coverage fields are additive and optional in the OpenAPI contract so cached 0.23.0 clients may ignore them, while updated clients tolerate a backend which does not yet return them. last_success_at is still the latest successful timestamp for legacy use; an updated client must use oldest_required_checked_at, weeks and schedule_complete for a six-hour SLA. links_complete is independent of schedule coverage. Missing fields mean unknown, never fresh.

POST /ranepa-schedule/refresh records a consent-gated queue request; it never directly starts a paid crawl. state=queued does not mean verified new data. Old clients do not call this endpoint. Deployments of frontend and backend can differ, so do not enable features until the deployed SHAs and API capabilities match. A Moodle course_url must not display the Join action.
## Mandatory first-run legal acceptance (0.23.0, 2026-11-09)

`/onboarding/complete` now requires current, separately recorded acceptance of the terms and personal-data processing consent for every incomplete membership. It returns `503 legal_not_ready` while documents are unpublished, or `403 terms_required` / `consent_required` when acceptance is missing. `legal_required` remains in the response and is always true for first-run setup. Existing completed memberships still return complete without new consent. Cached older clients cannot bypass the server check and should show the returned error; users can resume on an updated client. SDO credential consent remains independent and optional. Public document routes return `503 legal_not_ready` until publication, without exposing draft operator placeholders.

Student schedule and Today projections omit lessons assigned to other subgroups after a student has chosen a subgroup for that subject. Editors and students without a choice retain the existing all-subgroup view. Response fields are unchanged.

The legal-to-appearance transition also checks both receipts, so direct progress calls cannot move past an unaccepted legal step.

## Multi-step first run (0.22.0, 2026-11-09)

Onboarding now supports `contacts` and `appearance` in addition to the existing stages. Responses remain membership-scoped and existing completed memberships continue to bypass the wizard. Old clients can still use their original legal-first student transitions and staff single-form finish. Personalization is client-side and reuses exactly the existing Telegram theme/accent cookies and display cookie; no user profile payload or new credential storage is introduced.

## Credential readiness (0.21.1, 2026-11-09)

`GET /legal/status` adds `credentials_ready` without changing `ready`. Older clients may ignore the field; the server still rejects password writes without a valid encryption key. Updated clients use `credentials_ready` to keep SDO/LK inputs disabled while allowing ordinary consent and onboarding to proceed.

## Membership onboarding (0.21.0, 2026-11-08)

Additive `/onboarding` routes are scoped to the bearer session's active membership. Older clients
can ignore them; the server never uses these routes to join a group. Progress is persisted per
membership and a completed membership cannot be moved back to a first-run step. Existing active
memberships are marked complete by migration 0053. The personal profile and subgroup choices
continue to use their existing endpoints. Completion requires an entered first name and all
applicable subgroup choices; when legal onboarding is enabled, the separate consent checks also
apply. The `legal_required` flag reports server configuration, not a client authorization grant.

## RANEPA account and official subjects (0.21.0, 2026-11-06)

`GET /ranepa-schedule` is additive. It returns only the caller's group and
personal cache, plus conservative group fallback when subgroups are confirmed.
Its optional `link_state` is an advisory diagnostic; older clients may ignore it.
The optional `course_url` is a Moodle course fallback, not a meeting link; older clients may ignore it.
The existing `GET /schedule` shape is unchanged. With the optional server-side
view switch enabled for a configured group, its rows come from the personal
cache; incomplete coverage reports `week_state=needs_clarification` and never
falls back to an unfiltered group timetable. Lesson detail accepts the new
`ranepa:` occurrence IDs. Older clients can keep using the existing routes.

The new account route is optional for existing clients. Credentials are write-only
and encrypted server-side; GET returns no login or password. A client can collect
them during onboarding, but must treat a 503 as a failed connection. The subject
list response shape is unchanged; it may contain additional names from verified
university snapshots for the active group. Subject IDs retain the existing
casefold-only formula. This release does not enable an automatic crawl or modify
the published schedule.

## Mini App card materials (0.20.0, 2026-10-31)

Additive operations under `/cards/{kind}/{card_id}/materials`. Existing clients can continue using the bot file link; existing card and material response fields are unchanged. The server checks group membership and card revision for every change. File uploads use multipart form data and retain the existing signed read URL shape; no raw Telegram file ID is exposed to clients. A client should refresh the card after a successful material change.

## Subject subgroups (0.18.0, 2026-10-24)

Additive wire change. Older clients ignore the optional `subgroup` object and never call the two new
membership endpoints; server-side filtering still gives them only common cards and cards for the
student's chosen subgroup. A student with no choice sees every subgroup until answering, preventing
a silent missed assignment. Editors always see every subgroup. An unrecognised subgroup produces a
common visible card marked for editor review, so filtering never hides uncertain information.

## Undoing a removal (0.17.0)

The two delete operations change their success status from 204 to 200 with a small JSON body. A 0.16.0
client that only checks for a 2xx status is unaffected; one that expects an empty body must not parse
it. `undoCardRemoval` is new and optional. Restoring does not notify students, as removing did not.

## Creating and removing cards in the Mini App (0.16.0)

Additive only: new operations `createHomework`, `createAcademicEvent`, `deleteHomework`,
`deleteAcademicEvent` and the permission value `homework.create`. Older clients never call them. A
client MUST NOT treat the permission as authorization: students get 403 on every one of them.
A removed card answers 404/410 on every read afterwards and is absent from lists, including the
archive; students receive no notification for the removal. Removal is soft: the audit row keeps the
data and the bot's correction journal restores it while the row exists.

## Review queue (0.14.0, 2026-10-23)

Additive only. Existing filters, query flags and fields keep their meaning. A 0.13.0 client never
sends `filter=review` or `review=true` and may ignore the new optional `review_count`. A client
that validates the `filter` enum strictly must add `review`. Students never receive `review_count`
and get 403 `permission_denied` for the review queue; the server re-checks the role on every
request, `permissions` stays a UI hint.

## Headman/deputy cabinet API (0.12.0, 2026-10-21)

Additive only: existing student routes, fields and enums keep their meaning. New optional
fields `Deadline.label` and `AcademicDeadline.deadline_label` may be ignored by older clients.
Clients that switch on `ApiError.code` must tolerate the new `action_rejected`.

- `/staff/*` routes return 403 `permission_denied` for students and re-check the role on every
  request; session `permissions` is a UI hint only. Group settings are headman-only; deputies
  can edit lessons, days without lessons and card deadlines, as in the headman bot.
- Lesson edits reuse the bot's revision guards: a stale `pattern_revision`/`override_revision`
  or a deputy changing a headman-confirmed lesson gets 409 `action_rejected`.
- Every group timetable change (bot, cabinet, undo, reviewed publication) writes one
  `schedule_changes` row and bumps `schedule_version`, then recomputes `schedule_inferred`
  deadlines in the same transaction. Locked, explicit/relative and past deadlines are not
  changed; no notification is sent.
- Days without lessons affect deadline inference only in this version; the student schedule
  still lists lessons on such days until the owner decides how they are shown.
- A set or confirmed deadline locks the `deadline` field; `set` stores basis `explicit` with
  reason `headman_set`. Field locks are shared by headman and deputy: either can release them.
- `StaffItem.id` is the canonical card id, not the homework/deadline id students see.

## Files that stay in Telegram (0.11.0)

Additive. A material with a `kind` other than `link` may carry an API-relative signed `url`
(`/v1/files/...`). A 0.10.0 client that requires absolute https links simply hides such a material;
nothing else changes. New read-only operations `getHomeworkFileLink` / `getDeadlineFileLink`
(headman/deputy only; students get 403). The signed path expires after 6 hours; re-reading the card
returns a fresh one.

## Card editing by the headman (0.10.0)

Additive only. New operations `editHomework` and `editAcademicDeadline` (PATCH), new permission values
and an optional `permissions` array on the academic-event detail. Clients built against 0.9.0 keep
working: they ignore the new array and never call the new operations. A client MUST NOT treat the
permissions as authorization; the backend decides on every request (403 for students, 409 when the
card changed, 422 for invalid values).

## AI uncertainty visibility (2026-10-10)

No new response field is added. A complete AI proposal is published even when its
confidence is below the automatic-confidence threshold. The stored homework
`verification_state` is `needs_clarification`, but that value is returned only to
an active headman or deputy; students receive the backward-compatible
`from_group_message` value for the same visible card. Missing task facts still stay
in the private review flow. This is a role-filtered presentation rule, not a change
to group card visibility or personal completion.

## Online lesson links from group messages (2026-10-09)

No wire-format change: use the existing optional LessonOccurrence.online_url in
Schedule, Today and lesson detail. Source-derived links are scoped to the group
and lesson occurrence; recurring links require explicit permanent-link evidence
and apply only to matching remote timetable patterns. Edited/expired sources revoke
automatic links; manual schedule URLs take precedence. Only validated HTTPS joining
URLs are returned, not course materials, quizzes or attendance QR links. Clients
can render an external "Подключиться" action without changing Today section order.
The learning platform may require its own university account; no credentials are
copied or supplied by StudGroup.

## Headman bot and manual group data (0.8.0)

Additive material-link arrays on detail/subject responses; academic-event revisions
and cancellation timestamp; optional lesson online_url. Lesson status now includes
cancelled; notification entity_type includes schedule (navigate to Schedule, not
event detail). The /st workflow is Telegram-only and permission-scoped to active
headman/deputy memberships. Owner /admin can explicitly assign roles; no automatic
promotion. Manual confirmations lock out AI overwrites, changes use revision checks
and transactional audit/outbox, invitations expire after 24h and require verified
Telegram group membership. Schedule exceptions affect one occurrence; recurring
changes require a separate explicit confirmation. Materials are links, not file/OCR
processing. No paid hosting or new provider calls are required for manual workflows.

## Homework lesson-time binding (owner decision, 2026-10-07)

No schema change. A homework deadline with a date but no time is bound to the end
of the first scheduled lesson of that subject on that date, when known. Explicit
clock times and explicit end-of-day/week windows are preserved; no matching lesson
means the existing calendar-day deadline remains. Inferred next-lesson deadlines
remain due at lesson start. Control points are unchanged. Migration 0012 repairs
retained date-only homework without AI calls or new-change announcements. Timed
homework leaves active lists at its deadline, including Today, without layout changes.

## Source-anchored homework age (owner decision, 2026-10-07)

No schema change. Undated homework uses the next known subject lesson after the
original message timestamp, never after import/processing/current time. Missing
historical timetable coverage leaves the deadline unknown. Homework without an
explicit deadline (unknown or timetable-inferred) older than seven elapsed days
from its original source moves to Archive and is omitted from Today and subject
active homework. Explicit future deadlines remain active regardless of source age.
Academic deadlines/control points are not subject to this homework age cutoff;
their existing event date/archive rules remain unchanged. Migration 0011 repairs
existing inferred dates without provider calls or fake change notifications.

## Event detail (0.6.1)

Additive GET /deadlines/{deadline_id}, operation getAcademicDeadline. Returns
generated_at, group_timezone and item (existing AcademicDeadline schema). Active
group only, retained archived events are readable; unknown/foreign/expired IDs
return 404. No homework completion endpoint is reused for assessments.
Event cards display subject as heading and title as task; click opens detail.

## Today updates section (owner decision, 2026-10-06)

new_or_changed no longer includes assignments simply because created_at is recent.
Only significant updates to already existing assignments within 24 hours qualify.
Import initialization/normalization and initial timetable fallback are not live edits.
Existing date-section priority and omission of empty sections remain unchanged.
No schema or enum change; clients still preserve server section order.

## Clarification presentation (owner decision, 2026-10-06)

No wire-format change. Homework clarification status stays unchanged in API responses.
Student UI hides the clarification badge when deadline.state=known and deadline.at
is present (including inferred timetable dates); unknown dates retain the warning.
Headman UI shows the original warning regardless of whether a date is available.
The viewer role comes from SessionContext.membership.role, not URL parameters.

## Tasks archive (0.4.0, owner-approved behavior change)

GET /homework adds filter=archive. all/today/week/mine now exclude archived items;
archive includes all cancelled and passed-deadline items within normal retention.
Cancellation archives immediately, even with unknown cancelled_at. Timed deadlines
archive at <= server time; date-only deadlines on the next group calendar day.
Today excludes archived items immediately. No completion marks or rows change.
This replaces all earlier 12-hour cancellation / 24-hour overdue display windows.
Clients must regenerate filter types and add Archive; old clients' all filter
no longer returns past/cancelled items. Cursor implementation is unchanged.

## Full Tasks list

Additive GET /homework returns HomeworkListResponse with existing HomeworkSummary
items. Requires the same active membership/session as Today and homework.read.
Filters use server time and the group's calendar; active versus archive semantics
are defined above. Personally completed active cards remain in all/mine.
Pagination order is immutable created_at then id ascending. Session-signed
cursors bind the group and filter, freeze selection time and expire in 15 minutes.
State changes are live, not a full snapshot; restart pagination after mutations.
Clients merge and deduplicate pages by id before local section grouping/sorting;
never independently render one section per page. Use generated_at for live time.
Other endpoints and completion revision semantics are unchanged.

## Cancellation timestamp

Optional nullable HomeworkSummary.cancelled_at records cancellation time, never
guessed from updated_at. It no longer controls visibility; status=cancelled is
sufficient for Archive. Stored rows, details and retention remain unchanged.

## Today personal completion clarification (owner update, 2026-10-05)

Personally completed items with a known active deadline remain eligible in their
normal Today sections with a completion indicator. Completed items without a known
deadline remain excluded. Archive rules still take precedence. Empty sections are
omitted; personal marks, details and retention remain unchanged. This replaces the
earlier rule excluding every completed card; no schema changes.

## Today deadline visibility

## Local real-data preview (development only)

An explicitly launched, loopback-only preview uses a separate SQLite database
containing owner-provided export candidates and one screenshot week. Candidates
are shown as needs_clarification for owner review, not published to a live group.
Authentication is a separate ephemeral local preview credential, not Telegram
identity verification. The normal production app has no preview login route.
Existing session/read/completion response schemas are unchanged. Imported sources
use the existing imported_history kind; absent Telegram chat IDs do not create
invented links. Nothing implies that a screenshot week repeats for the semester.

Today returns due_today/new_or_changed/upcoming and excludes archived cards as
defined above, even after recent edits. Unknown deadlines do not expire by time.
Clients preserve section order; details and retention are unchanged.

## Next lesson (0.2.1)

TodayResponse.next_lesson is an additive optional field; the backend supplies it
as null or {state: current|upcoming, lesson: LessonOccurrence}. Selection uses
server time and group timezone. Current means starts_at <= server_time < ends_at;
otherwise the earliest future lesson within the next 32 days is selected. Missing
week anchor never yields a guessed alternating lesson. Existing empty describes
homework sections only; next_lesson can be present when empty=true.

## Schedule integration (0.2.0)

`GET /v1/schedule?start=YYYY-MM-DD&end=YYYY-MM-DD` returns an inclusive range
of at most 32 days. Occurrences are ordered by starts_at and id. Week alternation
uses first_week_anchor, never ISO calendar parity. Missing anchor omits alternating
patterns and sets week_state=needs_clarification; the client must show this state.
selected_week refers to start. All timestamps include timezone offset.
Frontend regenerates the client for the new schedule.read permission and error enum.

## Versioning

- HTTP paths use the major prefix `/v1`.
- Adding an optional response field or a new endpoint is backward-compatible.
- Removing or renaming a field, changing its meaning, making an optional field
  required, or removing an enum value is breaking.
- Adding an enum value is treated as potentially breaking for generated clients
  and requires a changelog entry plus frontend coordination.
- Breaking changes require product-owner approval and a new major API prefix.

## Session token

- `POST /v1/session/bootstrap` accepts the raw Telegram Mini App `initData` in
  the `init_data` field. The backend validates its signature, bot identity and
  `auth_date`; data older than 10 minutes is rejected.
- The response contains 32 cryptographically random bytes encoded as unpadded
  base64url: exactly 43 characters matching `^[A-Za-z0-9_-]{43}$`. It is not a
  JWT and carries no client-readable claims.
- Only a SHA-256 hash of the token is stored by the backend.
- The token expires 12 hours after issue. Slice 1 has no refresh token: reopening
  the Mini App performs bootstrap again with fresh Telegram `initData`.
- The frontend sends `Authorization: Bearer <access_token>` and keeps the token
  in memory only. It must not write it to localStorage, IndexedDB, URL parameters,
  analytics, logs or error reports.
- Production CORS allows only the configured origin that actually serves the
  deployed WebApp (for the pilot, its Cloudflare Pages origin). Telegram itself
  is not added as a CORS origin. The policy allows
  `GET`, `POST`, `PUT` and the `Authorization`/`Content-Type` headers; browser
  credentials are disabled. Explicit local-development origins are configuration,
  never a production wildcard.
- Invitation expiry/consumption and a group rejected by the closed-pilot gate are
  handled in the bot flow. Session bootstrap does not return those errors: a user
  without an activated membership receives `access_state=no_active_group`.

## Concurrency

Every mutable homework representation has a monotonically increasing `revision`.
The completion mutation requires `expected_revision`. A stale write returns HTTP
409 with error code `revision_conflict`; the client refetches the resource, shows
the updated state and only then lets the user repeat the action.

The personal completion write does not increment the group-card `revision` and
does not alter its group `status`. `expected_revision` protects the user from
marking an obsolete card revision; repeating the same boolean value is idempotent.

## Today response size

Slice 1 returns the complete bounded Today feed without pagination. Backend rules
already limit `upcoming` to three cards and cards are de-duplicated across the four
sections. Pagination can be added only with an explicit section-merge contract.

## Telegram Mini App deep link

- Bot links use `startapp=hw_<homework-id-without-hyphens>`.
- `start_param` therefore matches `^hw_[0-9a-f]{32}$` and is 35 characters.
- The parameter is an untrusted navigation hint, not a credential or signature.
  The frontend restores the UUID hyphens, opens the detail route and lets the
  backend enforce session, membership and resource ownership.
- Invalid, unknown, inaccessible and expired identifiers resolve to the normal
  validation, 404, 403 and 410 states; they never bypass the Today gate.

## UI semantics fixed by the owner

- `urgency` is the only source of urgent styling. The frontend must not infer
  urgency from a deadline.
- `verification_state=manual_confirmed` is the only state labelled
  `Подтверждено`; `from_group_message` is labelled `Из сообщения группы`.
- The personal action is labelled `Выполнено мной`.
- Numeric confidence and revision values are never displayed to students.
- Source availability is a normal state. `unavailable` is not rendered as a
  generic application error.
- `source.action.url` is backend-built and, in Slice 1, may use only an HTTPS URL
  on the exact `t.me` host. Redirector and arbitrary external hosts are rejected.

## Published C+ card projection

The public enrichment boundary is `canonical_projection_links`, not the presence of a
canonical or shadow analysis row. Student endpoints may read canonical metadata and evidence
only through a link whose entity type/id matches the already-visible retained Homework or
AcademicDeadline row and whose group matches the active session. A shadow-only, held or
review-only item has no such link and cannot enrich or create a public response.

Homework keeps the legacy `type=homework`, non-null `subject` and singular `source_detail` so
older clients continue to render. New clients use `card_kind`, `confirmed_subject`, `sources[]`,
deadline `certainty`/`origin`, typed materials and `updates[]`. `confirmed_subject=null` is the
only new-client representation of a subject that was not established; the old placeholder
subject is compatibility data and must not be displayed by a new client.

Canonical semantic kinds are `homework`, `test`, `control_point`, `assessment`, `credit`,
`exam` and `other_academic_deadline`. The current writer maps only `homework` to Homework.
Every other kind remains an AcademicDeadline and does not gain personal completion semantics.
Lesson, announcement and material are not canonical card kinds and are not added to the enum.

`sources[]` contains evidence from exactly the currently projected canonical revision and keeps
`source_detail` equal to the first source. Attachment content is never fetched or analyzed.
Metadata-only attachments open the retained Telegram source message; no Telegram file id or
private file URL is exposed. `updates[]` is sanitized presentation metadata for the current
published revision, not AI reasoning or a shadow audit log.

# 0.4.1 — Today / Tomorrow switch

`GET /today?day=tomorrow` adds an optional, backward-compatible day selection.
Omitting `day` preserves the existing Today feed. Tomorrow contains only known
deadlines on the next group calendar day (including personal completion marks),
and that day's first scheduled lesson. Unknown deadlines are not assigned a day.
`due_today` is the existing section key for the selected day's deadlines; render
it as «Срок завтра» in tomorrow mode. Server timestamps remain actual current
timestamps, never a simulated future clock. No storage or archive rules change.

# 0.4.2 — Selected-day lesson state

Optional `TodayResponse.day_lessons_state` distinguishes `scheduled`, `finished`,
`empty` and `unknown`, computed on the server for today or tomorrow in group time.
Only a covered, resolved calendar with past scheduled lessons can be `finished`.
Today no longer presents tomorrow's lesson as today's class: the UI renders the
finished notice and leaves tomorrow's classes on the Tomorrow switch. `next_lesson`
keeps its existing shape/range for compatibility. Missing coverage is not an empty day.

# 0.5.0 — Subject page for a lesson

Adds `GET /lessons/{lesson_id}/subject`, keyed by the existing occurrence ID
(`pattern UUID:calendar date`). Authorization and subject identity come from the
active group's calendar, never client-provided subject text. The response includes
the lesson date/time, up to 100 relevant retained homework cards and total count.
Past/cancelled homework is excluded; future known deadlines after the selected
lesson day are omitted. Events/control points and materials explicitly report
`not_connected`; the frontend must not claim these collections are empty or invent
their contents. This additive route does not replace the schedule/list endpoints.

# 0.6.0 — Important deadlines are not homework

Adds `GET /deadlines?archive=false|true` and `AcademicDeadline` with separate
`control_point`, `assessment` and `test` classification. Control points never
enter homework lists or personal homework completion. Exact deadlines, explicit
date windows and approximate/unresolved `date_hint` remain distinct. A window
does not automatically become an exact submission deadline. Important is not
synonymous with urgent/red. Subject pages can now return `events_state=ready`
and a typed `events` array; `not_connected` is retained for older servers/mocks.
Migration 0007 adds independent persistence; local reclassification preserves old
source records and personal marks without destructive deletion.

# 0.7.0 — Real notification inbox

Adds authenticated active-group `GET /notifications` and `POST /notifications/read-all`.
Reads are personal and persistent, never a group-wide read marker. Historical imports
do not create fake new notifications. This is the in-app inbox for actual card changes;
scheduled Telegram reminders/digests remain outside this slice. Existing endpoints and
session/profile fields are unchanged. `/admin` is an owner-only private bot workflow,
not a frontend endpoint and does not confer headman rights on participants.

## Today order and changed window (owner decision, 2026-10-21)

Section order becomes due_today, upcoming, new_or_changed. The changed window shrinks
from 24 to 5 hours, and assignments created within the last 5 hours are treated as new
and never listed in new_or_changed. After the window the card leaves that section only;
Tasks and detail are unaffected. No schema or enum change; clients that preserve server
order need no update. Example: an assignment created 3 days ago and edited 1 hour ago
→ new_or_changed; edited 6 hours ago → upcoming (if due within 7 days) or absent.

## One-notification read receipt and editable urgency (0.15.0)

Both additions are optional and additive. Old clients keep using `read-all` and never send
`urgency`; an old backend answers 404 to the new path, so the app falls back to `read-all`
semantics (it only hides the item locally). Existing responses are unchanged.

## Core v2 image pilot (2026-10-26)

No existing card field is removed or renamed. For materials processed by the new explicitly
allowlisted image pipeline, `replaces_description` is false: confirmed full task text remains
visible and photos supplement it. Legacy materials retain their existing flag semantics. New
internal SourceAttachment/ImageEvidence fields are not additions to the student API. The same
card image references and display-only selector are used for owner preview and student materials.

Image findings review and social-event endpoints are specified separately in
`image-findings.openapi.yaml` as an additive, disabled pilot contract. They do not extend the
seven academic kinds or replace `/deadlines`. Frontend/API adoption requires owner coordination.
Review and publication each require their own flag and a group allowlist. Existing clients and
existing EventRecord consumers remain compatible.


## Owner-approved Core v2 refinements (2026-10-27)

The image-findings contract 0.2.0 adds optional event end/date-only/multi-day fields and corrected
schedule rows with explicit group-local subject/subgroup IDs. Existing requests remain valid.
Published events use an independently approved snapshot and survive expiry of private sources
through the group-local event end date + 7 days inclusive. Retained past/cancelled event details
remain available; cancellation stays hidden from active lists. APIs will expose explicit source
availability instead of linking to expired private evidence. Public activation remains off pending
frontend handoff and separate permission. No existing academic card endpoint is replaced.

Core v2 editor confirmation (2026-10-27): `corrected_rows` is optional; original AI rows remain
immutable, confirmed rows and target revisions are retained separately. Subject/subgroup IDs
must belong to the same group and subject. `LessonOccurrence.subgroup_id` is additive and optional.
Existing group-wide schedule responses stay compatible. One-off replacements carry their own
subject/teacher/subgroup, including an explicitly cleared teacher. Frontend confirmation UI
and feature activation remain pending; all image review/publication flags default to off.

Release continuation 2026-10-27: internal SourceAttachment adds optional display_covers and
nullable display_readability for frozen preview consistency. These display-only properties are
excluded from both AI requests. Public card/API schemas are unchanged. Old image jobs without a
local visual proof remain visible unless their bytes are exactly identical; pHash/OCR similarity
alone no longer hides an attachment. Migration 0045 adds only nullable job metadata.

## Events/calendar integration — 2026-10-27

Main API 0.19.0 references the canonical Image Findings API 0.3.0 path definitions; generated
clients now consume those endpoints without duplicating event schemas. Existing paths and default
active-event filtering remain valid. Optional start/end inclusive group-local dates, status and
upcoming filters are additive; range requests reject missing boundaries, reversed ranges or more
than 366 days. Lists are chronological and multi-day events overlap every confirmed day.
Source URLs and rescheduled hints are additive, derived from retained same-group sources and
approved history. Expired sources never regain links from an approved event snapshot.

SessionContext adds optional per-group features (events/event_review/schedule_review). Missing
fields mean disabled. These are display hints; every read and write still rechecks active
membership, role, allowlist, feature flag, approval hash, audience and retention as appropriate.
Public list/detail and editor actions read persisted structured data and perform no AI calls.

Image Findings 0.3.1 adds optional current_schedule_version, group-scoped subgroup metadata and
retained schedule-source URLs. Existing confirmation bodies preserve their previous version
checks. The optional acknowledge_schedule_change flag permits an explicit editor re-review only
with full corrected_rows and the current official version; stale source/revision, role and
occurrence guards remain enforced. Confirmation history preserves both captured and applied
schedule versions and the acknowledgement. No manual review operation starts a vision call.
