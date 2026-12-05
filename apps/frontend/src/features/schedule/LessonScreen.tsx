import { useQueryClient } from '@tanstack/react-query';
import type { LessonOccurrence, ScheduleResponse, TodayResponse } from '@studgroup/shared-types';
import { Link, useLocation, useParams } from 'react-router';
import { useLessonSubjectQuery, useScheduleQuery } from '../../api/queries';
import { queryKeys } from '../../api/keys';
import { ru } from '../../i18n/ru';
import { dayKey, formatLongDay, formatTime } from '../../lib/format';
import { useServerNow } from '../../lib/hooks';
import { copyLessonUrl, safeLessonUrl, safeRanepaCourseUrl, useLessonLinkClick } from '../../lib/lessonLink';
import { isHomeworkArchived } from '../../lib/homeworkArchive';
import { subjectStyle } from '../../lib/subjectColor';
import { SubjectMark } from '../../ui/SubjectMark';
import { useSessionServerNow } from '../../session/SessionProvider';
import { useGroupTimeZone } from '../../session/useGroupTimeZone';
import { BackTop } from '../../shell/TopBar';
import { Float } from '../../shell/AppRoot';
import { Empty, Skeleton } from '../../ui/Blocks';
import { RequestError } from '../../ui/RequestError';
import { Ic } from '../../ui/Ic';
import { useFeedback } from '../../ui/Feedback';
import { useTelegram } from '../../telegram/TelegramProvider';
import { HwCard } from '../shared/Cards';
import { Sec } from '../shared/Sec';
import { useToggleDone } from '../shared/useToggleDone';
import { weekKeys } from '../shared/WeekStrip';

interface LessonState {
  lesson?: LessonOccurrence;
  timeZone?: string;
}

/** The lesson comes from navigation state, else from any cached schedule or Today response, else from the week's schedule. */
function useLesson(lessonId: string, state: LessonState | null, fallbackTz: string, nowMs: number) {
  const queryClient = useQueryClient();
  let found: { lesson: LessonOccurrence; timeZone: string } | null = null;
  if (state?.lesson && state.lesson.id === lessonId) found = { lesson: state.lesson, timeZone: state.timeZone ?? fallbackTz };
  if (!found) {
    for (const [, data] of queryClient.getQueriesData<ScheduleResponse>({ queryKey: ['schedule'] })) {
      const lesson = data?.lessons.find((l) => l.id === lessonId);
      if (lesson && data) {
        found = { lesson, timeZone: data.group_timezone };
        break;
      }
    }
  }
  if (!found) {
    for (const [, data] of queryClient.getQueriesData<TodayResponse>({ queryKey: queryKeys.today })) {
      if (data?.next_lesson?.lesson.id === lessonId) {
        found = { lesson: data.next_lesson.lesson, timeZone: data.group_timezone };
        break;
      }
    }
  }
  // Navigation state and cached Today data can precede the SDO crawler's
  // update. For a remote lesson, re-check the authoritative schedule even
  // when the card was already found in navigation state.
  const isSdo = found?.lesson.location === 'СДО' || Boolean(found?.lesson.course_url);
  // Direct links carry the actual occurrence date in both supported ID formats.
  // Never look only in the current week when opening a different week's lesson.
  const encodedDay = lessonId.split(':')[1];
  const targetDay = found ? dayKey(Date.parse(found.lesson.starts_at), found.timeZone)
    : encodedDay && /^\d{4}-\d{2}-\d{2}$/.test(encodedDay) && Number.isFinite(Date.parse(encodedDay))
      ? encodedDay : dayKey(nowMs, fallbackTz);
  const days = weekKeys(targetDay);
  const week = useScheduleQuery(days[0]!, days[6]!, found === null || isSdo, isSdo, true);
  if (week.data) {
    const fresh = week.data.lessons.find((l) => l.id === lessonId);
    if (fresh && (!found || (isSdo && week.isFetchedAfterMount))) {
      found = { lesson: fresh, timeZone: week.data.group_timezone };
    }
  }
  return { found, loading: found === null && (week.isPending || week.isFetching), error: week.isError ? week.error : null, retry: week.refetch };
}

function relative(startMs: number, endMs: number, nowMs: number): { text: string; kind: 'now' | 'done' | 'soon' } {
  if (nowMs >= endMs) return { text: ru.schedule.lesson.statusDone, kind: 'done' };
  if (nowMs >= startMs) return { text: ru.schedule.lesson.statusNow, kind: 'now' };
  const minutes = Math.max(1, Math.round((startMs - nowMs) / 60_000));
  if (minutes < 60) return { text: ru.schedule.lesson.inMinutes(minutes), kind: 'soon' };
  if (minutes < 24 * 60) return { text: ru.schedule.lesson.inHours(Math.floor(minutes / 60), minutes % 60), kind: 'soon' };
  return { text: ru.schedule.lesson.statusUpcoming, kind: 'soon' };
}

function JoinBar({ url, ended }: { url: string; ended: boolean }) {
  const open = useLessonLinkClick(url);
  const { toast } = useFeedback();
  const { adapter } = useTelegram();
  const copy = async () => {
    const copied = await copyLessonUrl(url);
    toast(copied ? 'Ссылка скопирована' : 'Не удалось скопировать ссылку');
    adapter?.haptic(copied ? 'success' : 'error');
  };
  return (
    <Float>
      <div className="cta-bar lesson-join-bar">
        <a className="btn lesson-join-main" href={url} target="_blank" rel="noopener noreferrer" onClick={open}>
          <Ic name="video" size={18} />
          {ended ? 'Открыть ссылку на занятие' : 'Подключиться к паре'}
        </a>
        <button
          className="btn lesson-join-copy"
          type="button"
          aria-label="Скопировать ссылку на пару"
          title="Скопировать ссылку"
          onClick={() => void copy()}
        >
          <Ic name="copy" size={22} />
        </button>
      </div>
    </Float>
  );
}

function CourseBar({ url }: { url: string }) {
  const open = useLessonLinkClick(url);
  return (
    <Float>
      <div className="cta-bar lesson-join-bar">
        <a className="btn lesson-join-main" href={url} target="_blank" rel="noopener noreferrer" onClick={open}>
          <Ic name="book" size={18} />
          Открыть курс СДО
        </a>
      </div>
    </Float>
  );
}

function CourseLink({ url }: { url: string }) {
  const open = useLessonLinkClick(url);
  return <a className="srow" href={url} target="_blank" rel="noopener noreferrer" onClick={open}>
    <span className="ri"><Ic name="book" size={18} /></span>
    <div><div className="st">Открыть курс СДО</div><div className="ss">Ссылка на занятие уточняется в курсе</div></div>
    <span className="sv"><Ic name="chev" /></span>
  </a>;
}

/** `/schedule/lesson/:lessonId`: only fields of the lesson occurrence, plus the subject's open homework. */
export function LessonScreen() {
  const { lessonId = '' } = useParams();
  const location = useLocation();
  const sessionTz = useGroupTimeZone();
  const deviceNow = useServerNow(undefined, 0);
  const sessionNow = useSessionServerNow();
  const nowMs = sessionNow() ?? deviceNow;
  const { found, loading, error, retry } = useLesson(lessonId, location.state as LessonState | null, sessionTz, nowMs);
  const subject = useLessonSubjectQuery(found ? lessonId : '');
  const { toggle, busy } = useToggleDone();

  if (!found) {
    return (
      <>
        <BackTop fallback="/schedule" />
        {loading ? <Skeleton label={ru.states.loading} /> : error ? (
          <RequestError error={error} onRetry={() => void retry()} homeLink />
        ) : (
          <>
            <Empty title={ru.schedule.lesson.notFoundTitle} body={ru.schedule.lesson.notFoundBody} />
            <div className="morew"><Link className="btn on sbtn" to="/schedule" replace>{ru.schedule.lesson.back}</Link></div>
          </>
        )}
      </>
    );
  }

  const { lesson, timeZone } = found;
  const startMs = Date.parse(lesson.starts_at);
  const endMs = Date.parse(lesson.ends_at);
  const rel = relative(startMs, endMs, nowMs);
  const range = `${formatTime(lesson.starts_at, timeZone)} — ${formatTime(lesson.ends_at, timeZone)}`;
  const minutes = Math.max(0, Math.round((endMs - startMs) / 60_000));
  const online = safeLessonUrl(lesson.online_url);
  const course = safeRanepaCourseUrl(lesson.course_url);
  // Permanent meeting links remain useful after the lesson ends. Do not
  // hide the only access path merely because the calendar time has passed.
  const hasLessonLink = online !== null && lesson.status !== 'cancelled';
  const canOpenCourse = online === null && course !== null
    && lesson.status !== 'cancelled' && endMs > nowMs;
  const homework = (subject.data?.homework ?? []).filter(
    (item) => item.my_state.completion !== 'completed' && !isHomeworkArchived(item, nowMs, timeZone),
  );
  const rows: Array<[string, string]> = [
    [ru.schedule.lesson.date, formatLongDay(lesson.starts_at, timeZone)],
    [ru.schedule.lesson.time, range],
    ...(minutes > 0 ? [[ru.schedule.lesson.duration, ru.schedule.lesson.durationValue(minutes)] as [string, string]] : []),
    ...(lesson.stream_label ? [['Учебный поток', lesson.stream_label] as [string, string]] : []),
    ...(lesson.teacher ? [[ru.schedule.lesson.teacher, lesson.teacher] as [string, string]] : []),
    ...(lesson.location || online ? [[ru.schedule.lesson.location, online ? 'Онлайн' : lesson.location!] as [string, string]] : []),
    [ru.schedule.lesson.status, lesson.status === 'cancelled' ? 'Отменена' : lesson.schedule_source === 'lk_preliminary' ? 'Предварительно' : ru.schedule.lesson.statusScheduled],
    ...(lesson.personalization_source === 'memory' ? [['Подгруппа', 'Последние подтверждённые данные ЛК'] as [string, string]] : []),
  ];

  return (
    <>
      <BackTop fallback="/schedule" />
      <div className="d-head" style={subjectStyle(lesson.subject)}>
        <span className="chipx"><b><SubjectMark name={lesson.subject} /></b>Пара</span>
        <h1>{lesson.subject}</h1>
        <div className="m">
          <span className={`chipx ${rel.kind === 'now' ? 'live' : rel.kind === 'done' ? 'mute' : 'ok'}`}>{rel.text}</span>
          <span className="when"><Ic name="clock" size={14} />{range}</span>
        </div>
      </div>
      <div className="block">
        <h3>{ru.schedule.lesson.detailsTitle}</h3>
        {rows.map(([label, value]) => (
          <div key={label} className="kv"><span>{label}</span><b>{value}</b></div>
        ))}
      </div>
      <div className="grp">
        {course && !online ? <CourseLink url={course} /> : null}
        <Link className="srow" to={`/subjects/lessons/${encodeURIComponent(lesson.id)}`}>
          <span className="ri"><Ic name="book" size={18} /></span>
          <div><div className="st">Всё по предмету</div><div className="ss">{lesson.subject}</div></div>
          <span className="sv"><Ic name="chev" /></span>
        </Link>
      </div>
      {homework.length ? (
        <Sec id="lesson-homework" title="Задания по предмету">
          {homework.map((item) => (
            <HwCard key={item.id} item={item} nowMs={nowMs} timeZone={timeZone} busy={busy.has(item.id)} onToggle={(card) => void toggle(card)} />
          ))}
        </Sec>
      ) : null}
      {hasLessonLink ? (
        <>
          <div className="cta-space" />
          <JoinBar url={online} ended={endMs <= nowMs} />
        </>
      ) : canOpenCourse ? (
        <>
          <div className="cta-space" />
          <CourseBar url={course} />
        </>
      ) : null}
    </>
  );
}
