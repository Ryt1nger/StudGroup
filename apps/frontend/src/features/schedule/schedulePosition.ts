import type { LessonOccurrence } from '@studgroup/shared-types';

/**
 * A timetable is positioned by clock time, but a short lesson or a long teacher/location
 * label can need more height than its nominal slot. Extend the time axis *after* each
 * overflowing lesson so subsequent cards and hour markers never cover its text.
 */
export interface ScheduleCardSize {
  startMinute: number;
  endMinute: number;
  height: number;
}

export interface ScheduleExpansion {
  endMinute: number;
  extra: number;
}

/** Stack overlapping time slots at full card width; reserve their space once at the cluster end. */
export function scheduleCardLayout(cards: readonly ScheduleCardSize[], pxPerHour: number): {
  expansions: ScheduleExpansion[];
  offsets: number[];
} {
  const expansions: ScheduleExpansion[] = [];
  const offsets = cards.map(() => 0);
  const ordered = cards.map((card, index) => ({ ...card, index }))
    .filter((card) => card.endMinute > card.startMinute)
    .sort((a, b) => a.startMinute - b.startMinute || a.index - b.index);
  let clusterStart = 0;
  let clusterEnd = -Infinity;
  let bottom = -Infinity;
  const flush = () => {
    const extra = bottom - (clusterEnd - clusterStart) * pxPerHour / 60;
    if (extra > 0.5 && Number.isFinite(extra)) expansions.push({ endMinute: clusterEnd, extra });
  };
  for (const card of ordered) {
    if (card.startMinute >= clusterEnd) {
      flush();
      clusterStart = card.startMinute;
      clusterEnd = card.endMinute;
      bottom = -Infinity;
    } else {
      clusterEnd = Math.max(clusterEnd, card.endMinute);
    }
    const nominalTop = (card.startMinute - clusterStart) * pxPerHour / 60;
    const top = Math.max(nominalTop, bottom);
    offsets[card.index] = top - nominalTop;
    bottom = top + Math.max(0, card.height) + 4;
  }
  flush();
  return { expansions, offsets };
}

export function scheduleExpansions(cards: readonly ScheduleCardSize[], pxPerHour: number): ScheduleExpansion[] {
  return scheduleCardLayout(cards, pxPerHour).expansions;
}

export function scheduleY(minute: number, pxPerHour: number, expansions: readonly ScheduleExpansion[]): number {
  return (minute * pxPerHour) / 60 +
    expansions.reduce((offset, item) => offset + (item.endMinute <= minute ? item.extra : 0), 0);
}

/** True while the current-time line geometrically crosses a lesson card. */
export function lessonAt(lessons: readonly LessonOccurrence[], nowMs: number): boolean {
  return lessons.some((lesson) => {
    const start = Date.parse(lesson.starts_at);
    const end = Date.parse(lesson.ends_at);
    return start <= nowMs && nowMs < end;
  });
}

/**
 * Position the schedule on the useful point when its screen opens.
 * The lesson in progress wins; otherwise today follows the live line, then the next/last lesson.
 */
export function positionSchedule(scroll: HTMLElement, nowMs: number): void {
  const pinned = scroll.querySelector<HTMLElement>('.pinned')?.offsetHeight ?? 0;
  const events = [...scroll.querySelectorAll<HTMLElement>('.ev')];
  const current = events.find(
    (event) => Number(event.dataset.start) <= nowMs && nowMs < Number(event.dataset.end),
  );
  if (current) {
    const y =
      current.getBoundingClientRect().top -
      scroll.getBoundingClientRect().top +
      scroll.scrollTop -
      pinned -
      20;
    scroll.scrollTop = Math.max(0, y);
    return;
  }

  const line = scroll.querySelector<HTMLElement>('.nowline');
  if (line) {
    const y =
      line.getBoundingClientRect().top -
      scroll.getBoundingClientRect().top +
      scroll.scrollTop -
      pinned -
      140;
    scroll.scrollTop = Math.max(0, y);
    return;
  }

  const target =
    events.find((event) => Number(event.dataset.start) > nowMs) ?? events[events.length - 1];
  if (!target) return;
  const y =
    target.getBoundingClientRect().top -
    scroll.getBoundingClientRect().top +
    scroll.scrollTop -
    pinned -
    40;
  scroll.scrollTop = Math.max(0, y);
}
