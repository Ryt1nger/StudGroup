import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import type { LessonOccurrence, PublishedEvent } from '@studgroup/shared-types';
import { useRanepaFreshnessQuery, useScheduleQuery } from '../../api/queries';
import { ru } from '../../i18n/ru';
import { addDays, dayKey, formatTime } from '../../lib/format';
import { useServerNow } from '../../lib/hooks';
import { safeLessonUrl, useLessonLinkClick } from '../../lib/lessonLink';
import { subjectStyle } from '../../lib/subjectColor';
import { useSession, useSessionServerNow } from '../../session/SessionProvider';
import { useGroupTimeZone } from '../../session/useGroupTimeZone';
import { SectionTop } from '../../shell/TopBar';
import { Banner, Empty, Skeleton, StateView } from '../../ui/Blocks';
import { Ic } from '../../ui/Ic';
import { RequestError } from '../../ui/RequestError';
import { WeekStrip, weekKeys } from '../shared/WeekStrip';
import { ScheduleEventCards } from '../events/EventCard';
import { CalendarCard, CALENDAR_PX_PER_HOUR, calendarCardMinHeight } from './CalendarCard';
import { useEventCapabilities, useGroupEvents } from '../events/api';
import { groupEventOnDay } from '../events/calendar';
import { Sec } from '../shared/Sec';
import { lessonsOfDay } from '../today/DayView';
import { lessonAt, positionSchedule, scheduleCardLayout, scheduleY } from './schedulePosition';

const NO_EVENTS: readonly PublishedEvent[] = [];
const HR0 = 8;
const HR1 = 21;
const PX = CALENDAR_PX_PER_HOUR;
const WEEKDAYS = ['воскресенье', 'понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота'];
const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];

const minutesOf = (hhmm: string) => {
  const [h, m] = hhmm.split(':').map(Number) as [number, number];
  return (h - HR0) * 60 + m;
};

/** «Сейчас» of an online lesson: a link inside the card link, so a span with the link role. */
function JoinBadge({ url }: { url: string }) {
  const open = useLessonLinkClick(url);
  return (
    <span
      className="nowbadge"
      role="link"
      tabIndex={0}
      aria-label="Подключиться к занятию"
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        open(event);
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          window.open(url, '_blank', 'noopener,noreferrer');
        }
      }}
    >
      <Ic name="play" size={11} />
      {ru.schedule.now}
    </span>
  );
}

function Event({ lesson, timeZone, nowMs, isToday, timelineY, offset }: { lesson: LessonOccurrence; timeZone: string; nowMs: number; isToday: boolean; timelineY: (minute: number) => number; offset: number }) {
  const start = Date.parse(lesson.starts_at);
  const end = Date.parse(lesson.ends_at);
  const now = isToday && start <= nowMs && nowMs < end;
  const past = end <= nowMs;
  const from = formatTime(lesson.starts_at, timeZone);
  const to = formatTime(lesson.ends_at, timeZone);
  const minHeight = calendarCardMinHeight((end - start) / 60_000);
  const online = safeLessonUrl(lesson.online_url);
  const joinNow = now && online !== null;
  return (
    <CalendarCard
      className={`${now ? 'now ' : ''}${joinNow ? 'hasbadge ' : ''}${past ? 'past' : ''}`}
      data-start={start}
      data-end={end}
      data-start-minute={minutesOf(from)}
      data-end-minute={minutesOf(to)}
      style={{ ...subjectStyle(lesson.subject), top: timelineY(minutesOf(from)) + offset, minHeight }}
      to={`/schedule/lesson/${encodeURIComponent(lesson.id)}`}
      state={{ lesson, timeZone }}
      title={lesson.subject}
      when={`${from} – ${to}`}
      meta={[online ? 'Онлайн' : lesson.location, lesson.teacher].filter(Boolean).join(' · ')}
      badge={joinNow ? <JoinBadge url={online} /> : null}
      accessory={online ? <i className="vid"><Ic name="video" size={14} /></i> : null}
    />
  );
}

export function ScheduleScreen() {
  const timeZone = useGroupTimeZone();
  const { state } = useSession();
  const allowed = state.status === 'ready' && state.session.permissions.includes('schedule.read');
  const serverNow = useSessionServerNow();
  const [startMs] = useState(() => serverNow() ?? Date.now());
  const today = dayKey(startMs, timeZone);
  const [selectedKey, setSelectedKey] = useState(today);
  const [displayedWeek, setDisplayedWeek] = useState(today);
  const days = weekKeys(displayedWeek);
  const selected = days.indexOf(selectedKey);
  const query = useScheduleQuery(days[0]!, days[6]!, allowed);
  const ranepa = useRanepaFreshnessQuery(days[0]!, days[6]!, allowed);
  const freshness = ranepa.data;
  const knownSourceCheck = useRef<string | null>(null);

  // The queue acknowledgment is not a finished crawl. When a worker writes
  // fresher source data, automatically update the visible calendar.
  useEffect(() => {
    const checked = freshness?.last_success_at;
    if (!checked) return;
    if (knownSourceCheck.current === null) {
      knownSourceCheck.current = checked;
    } else if (knownSourceCheck.current !== checked) {
      knownSourceCheck.current = checked;
      void query.refetch();
    }
  }, [freshness?.last_success_at, query.refetch]);

  const features = useEventCapabilities();
  const groupEvents = useGroupEvents({ start: days[0]!, end: days[6]! });
  const eventItems = groupEvents.data?.events ?? NO_EVENTS;
  const data = query.data;
  const nowMs = useServerNow(data?.generated_at, query.dataUpdatedAt);
  const ref = useRef<HTMLDivElement>(null);
  const eventsRef = useRef<HTMLDivElement>(null);
  const anchored = useRef('');
  const [layout, setLayout] = useState<{ key: string; signature: string } & ReturnType<typeof scheduleCardLayout>>({ key: '', signature: '', expansions: [], offsets: [] });
  const key = selected >= 0 ? selectedKey : days[0]!;
  const lessons = data ? lessonsOfDay(data.lessons, key, timeZone) : [];
  const lessonSignature = lessons.map((lesson) =>
    [lesson.id, lesson.starts_at, lesson.ends_at, lesson.subject, lesson.location, lesson.teacher, lesson.online_url, lesson.schedule_source, lesson.stream_label].join(':'),
  ).join('|');
  const measured = layout.key === key && layout.signature === lessonSignature ? layout : null;
  const expansions = measured?.expansions ?? [];
  const timelineY = (minute: number) => scheduleY(minute, PX, expansions);

  useLayoutEffect(() => {
    const cards = [...(ref.current?.querySelectorAll<HTMLElement>('.ev') ?? [])];
    if (!cards.length) return;
    const measure = () => {
      const expanded = scheduleCardLayout(cards.map((card) => ({
        startMinute: Number(card.dataset.startMinute),
        endMinute: Number(card.dataset.endMinute),
        height: card.getBoundingClientRect().height,
      })), PX);
      setLayout((previous) => {
        if (previous.key === key && previous.signature === lessonSignature &&
            previous.expansions.length === expanded.expansions.length &&
            previous.expansions.every((item, i) => item.endMinute === expanded.expansions[i]?.endMinute && Math.abs(item.extra - (expanded.expansions[i]?.extra ?? 0)) < 0.5) &&
            previous.offsets.length === expanded.offsets.length &&
            previous.offsets.every((offset, i) => Math.abs(offset - (expanded.offsets[i] ?? 0)) < 0.5)) return previous;
        return { key, signature: lessonSignature, ...expanded };
      });
    };
    measure();
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    cards.forEach((card) => observer?.observe(card));
    window.addEventListener('resize', measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [key, lessonSignature]);
  const marked = new Set(days.filter((d) => lessonsOfDay(data?.lessons ?? [], d, timeZone).length > 0 || eventItems.some((item) => groupEventOnDay(item, d, timeZone))));

  useLayoutEffect(() => {
    if (!data) return;
    const dayEvents = eventItems.filter((item) => groupEventOnDay(item, key, timeZone));
    if (dayEvents.length) {
      const id = `${key}:events:${dayEvents.map((item) => `${item.id}:${item.revision}`).join('|')}`;
      if (anchored.current !== id) {
        anchored.current = id;
        const scroll = eventsRef.current?.closest<HTMLElement>('.scroll');
        if (scroll) scroll.scrollTop = 0;
      }
      return;
    }
    const anchorLessons = lessonsOfDay(data.lessons, key, timeZone);
    const id = `${key}:${anchorLessons.map((lesson) => `${lesson.id}:${lesson.starts_at}:${lesson.ends_at}`).join('|')}`;
    if (anchored.current === id || !anchorLessons.length) return;
    anchored.current = id;
    const position = () => {
      const scroll = ref.current?.closest<HTMLElement>('.scroll');
      if (scroll) positionSchedule(scroll, nowMs);
    };
    // React Router and Telegram WebView may settle their viewport after the layout effect. Position
    // once immediately and once on the next frame so their own restoration cannot undo the anchor.
    position();
    const frame = requestAnimationFrame(position);
    return () => cancelAnimationFrame(frame);
  }, [data, key, nowMs, timeZone, eventItems]);

  if (!allowed) {
    return (
      <>
        <SectionTop title="Расписание" />
        <StateView icon="lock" title={ru.schedule.forbiddenTitle} body={ru.schedule.forbiddenBody} />
      </>
    );
  }

  const [y, m, d] = key.split('-').map(Number) as [number, number, number];
  const label = `${WEEKDAYS[new Date(Date.UTC(y, m - 1, d, 12)).getUTCDay()]}, ${d} ${MONTHS[m - 1]}`;
  const clock = formatTime(new Date(nowMs).toISOString(), timeZone);
  const nowM = minutesOf(clock);
  const nowOn = key === today && nowM > 0 && nowM < (HR1 - HR0) * 60;
  const nowY = timelineY(nowM);
  const lineBehindLesson = nowOn && lessonAt(lessons, nowMs);
  const hours = Array.from({ length: HR1 - HR0 + 1 }, (_, i) => {
    const top = timelineY(i * 60);
    const covered = nowOn && Math.abs(nowY - top) < 19;
    return (
      <div key={i} className="hr" style={{ top }}>
        <span style={covered ? { visibility: 'hidden' } : undefined}>{String(HR0 + i).padStart(2, '0')}:00</span>
      </div>
    );
  });

  return (
    <>
      <div className="pinned">
        <SectionTop
          title="Расписание"
          titleAction={
            state.status === 'ready' && state.session.permissions.includes('schedule.write') ? (
              <Link
                className="schedule-edit-link"
                to="/schedule/manage"
                aria-label="Управление расписанием"
                title="Управление расписанием"
              >
                <Ic name="edit" size={18} />
              </Link>
            ) : undefined
          }
        />
        <h1 className="sr">{ru.nav.schedule}</h1>
        <div className="datel">{label}</div>
        <WeekStrip days={days} selected={selected} marked={marked} onSelect={(i) => { setSelectedKey(days[i]!); anchored.current = ''; }} onWeekChange={(direction) => {
          const next = addDays(days[0]!, direction * 7);
          setDisplayedWeek(next);
          setSelectedKey(next);
          anchored.current = '';
        }} />
      </div>
      {features.events && groupEvents.isError ? <RequestError error={groupEvents.error} onRetry={() => void groupEvents.refetch()} /> : null}
      {features.events && groupEvents.isPending ? <Skeleton count={1} label="Загрузка событий календаря" /> : null}
      {eventItems.some((item) => groupEventOnDay(item, key, timeZone)) ? <div ref={eventsRef} className="schedule-events"><Sec id="schedule-group-events" title="События"><ScheduleEventCards items={eventItems.filter((item) => groupEventOnDay(item, key, timeZone))} timeZone={timeZone} nowMs={nowMs} /></Sec></div> : null}
      {data?.week_state === 'needs_clarification' ? (
        <Banner tone="warning" icon="clock"><strong>{ru.schedule.clarifyTitle}.</strong> {ru.schedule.clarifyBody}</Banner>
      ) : null}
      {state.status === 'ready' && state.session.features?.owner_diagnostics === true && query.isError && data ? <Banner tone="warning" icon="clock">{ru.freshness.stale(formatTime(data.generated_at, data.group_timezone))}</Banner> : null}
      {query.isPending ? <Skeleton label={ru.states.loading} /> : null}
      {query.isError && !data ? <RequestError error={query.error} onRetry={() => void query.refetch()} /> : null}
      {data && lessons.length === 0 && data.week_state === 'ready' ? <Empty title="Пар нет" body="В этот день занятий не запланировано." /> : null}
      {data && lessons.length === 0 && data.week_state !== 'ready' ? <Empty title="Расписание ещё не подтверждено" body="Для этого дня пока нет проверенных данных." /> : null}
      {data && lessons.length > 0 ? (
        <div ref={ref} className="tline" style={{ height: timelineY((HR1 - HR0) * 60) + 20 }}>
          {hours}
          {nowOn ? <div className={`nowline${lineBehindLesson ? ' behind-event' : ''}`} style={{ top: nowY }}><span>{clock}</span></div> : null}
          {lessons.map((lesson, index) => <Event key={lesson.id} lesson={lesson} timeZone={data.group_timezone} nowMs={nowMs} isToday={key === today} timelineY={timelineY} offset={measured?.offsets[index] ?? 0} />)}
        </div>
      ) : null}
    </>
  );
}
