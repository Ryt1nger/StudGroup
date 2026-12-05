import {
  bootstrapSession,
  getAttachmentImage,
  getHomework,
  getSchedule,
  getMyRanepaSchedule,
  client,
  type RanepaPersonalSchedule,
  listHomework,
  getToday,
  getLessonSubject,
  listSubjects,
  listAcademicDeadlines,
  getAcademicDeadline,
  editHomework,
  getHomeworkFileLink,
  getDeadlineFileLink,
  editAcademicDeadline,
  recheckMembership,
  setHomeworkCompletion,
  createHomework,
  deleteHomework,
  createAcademicEvent,
  deleteAcademicEvent,
  undoCardRemoval,
  type CardRemoval,
  type CreateAcademicEventRequest,
  type CreateHomeworkRequest,
  getProfile,
  updateProfile,
  type UpdateProfileRequest,
  type UserProfile,
  type EditAcademicDeadlineRequest,
  type EditHomeworkRequest,
  type HomeworkDetail,
  type HomeworkListResponse,
  type ScheduleResponse,
  type SessionBootstrapResponse,
  type SessionContext,
  type TodayResponse,
  type LessonSubjectResponse,
  type SubjectListResponse,
} from '@studgroup/shared-types';
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { unwrap, isApiRequestError } from './errors';
import { queryKeys } from './keys';
import { detailQueryOptions, scheduleQueryOptions, shouldRetryCard, todayQueryOptions } from './cachePolicy';

/** Bound long-running academic requests so Telegram WebView cannot spin forever.
 * Abort releases the browser connection; unwrap maps the error to a retryable network state.
 */
export async function withRequestTimeout<T>(
  request: (signal: AbortSignal) => Promise<T>,
  timeoutMs = 20_000,
): Promise<T> {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<never>((_resolve, reject) => {
    timer = setTimeout(() => {
      controller.abort();
      reject(new Error('request_timeout'));
    }, timeoutMs);
  });
  try {
    // Do not rely on the transport honouring AbortSignal: always settle.
    return await Promise.race([request(controller.signal), deadline]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

export const HOMEWORK_PAGE_SIZE = 50;
export type HomeworkListFilter = NonNullable<
  NonNullable<Parameters<typeof listHomework>[0]>['query']
>['filter'] &
  string;

export const api = {
  bootstrap: (initData: string): Promise<SessionBootstrapResponse> =>
    unwrap(bootstrapSession({ body: { init_data: initData } })),
  profile: (): Promise<UserProfile> => unwrap(getProfile()),
  recheck: (): Promise<SessionContext> => unwrap(recheckMembership()),
  today: (day: 'today' | 'tomorrow' = 'today'): Promise<TodayResponse> =>
    unwrap(getToday({ query: { day } })),
  lessonSubject: (id: string): Promise<LessonSubjectResponse> =>
    unwrap(withRequestTimeout((signal) => getLessonSubject({ path: { lesson_id: id }, signal }))),
  subjects: (): Promise<SubjectListResponse> => unwrap(listSubjects()),
  deadlines: (archive = false, review = false) =>
    unwrap(listAcademicDeadlines({ query: { archive, ...(review ? { review: true } : {}) } })),
  event: (id: string) => unwrap(withRequestTimeout((signal) => getAcademicDeadline({ path: { deadline_id: id }, signal }))),
  schedule: (start: string, end: string): Promise<ScheduleResponse> =>
    unwrap(withRequestTimeout((signal) => getSchedule({ query: { start, end }, signal }))),
  listHomework: (filter: HomeworkListFilter, cursor?: string): Promise<HomeworkListResponse> =>
    unwrap(listHomework({ query: { filter, limit: HOMEWORK_PAGE_SIZE, ...(cursor ? { cursor } : {}) } })),
  attachmentImage: (id: string): Promise<Blob> =>
    unwrap(getAttachmentImage({ path: { attachment_id: id }, parseAs: 'blob' })) as Promise<Blob>,
  homework: (id: string): Promise<HomeworkDetail> => unwrap(withRequestTimeout((signal) => getHomework({ path: { homework_id: id }, signal }))),
  editHomework: (id: string, body: EditHomeworkRequest): Promise<HomeworkDetail> =>
    unwrap(editHomework({ path: { homework_id: id }, body })),
  homeworkFileLink: (id: string): Promise<string> =>
    unwrap(getHomeworkFileLink({ path: { homework_id: id } })).then((r) => r.url),
  eventFileLink: (id: string): Promise<string> =>
    unwrap(getDeadlineFileLink({ path: { deadline_id: id } })).then((r) => r.url),
  editEvent: (id: string, body: EditAcademicDeadlineRequest) =>
    unwrap(editAcademicDeadline({ path: { deadline_id: id }, body })),
  createHomework: (body: CreateHomeworkRequest): Promise<HomeworkDetail> => unwrap(createHomework({ body })),
  createEvent: (body: CreateAcademicEventRequest) => unwrap(createAcademicEvent({ body })),
  deleteHomework: (id: string, expectedRevision: number): Promise<CardRemoval> =>
    unwrap(deleteHomework({ path: { homework_id: id }, query: { expected_revision: expectedRevision } })),
  undoRemoval: (undoId: string) => unwrap(undoCardRemoval({ path: { undo_id: undoId } })),
  deleteEvent: (id: string, expectedRevision: number): Promise<CardRemoval> =>
    unwrap(deleteAcademicEvent({ path: { deadline_id: id }, query: { expected_revision: expectedRevision } })),
  setCompletion: (id: string, completed: boolean, expectedRevision: number): Promise<HomeworkDetail> =>
    unwrap(
      setHomeworkCompletion({
        path: { homework_id: id },
        body: { completed, expected_revision: expectedRevision },
      }),
    ),
};

export function useProfileQuery(options: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ['profile'],
    queryFn: api.profile,
    staleTime: 60_000,
    enabled: options.enabled ?? true,
  });
}

/** Saves only the sent fields; the response (without the password) replaces the cached profile. */
export function useUpdateProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: UpdateProfileRequest): Promise<UserProfile> => unwrap(updateProfile({ body })),
    onSuccess: (profile) => queryClient.setQueryData(['profile'], profile),
  });
}

export function useTodayQuery(day: 'today' | 'tomorrow' = 'today') {
  return useQuery({
    queryKey: [...queryKeys.today, day],
    queryFn: () => api.today(day),
    ...todayQueryOptions,
    refetchInterval: 120_000,
  });
}

export function useLessonSubjectQuery(id: string) {
  return useQuery({
    queryKey: queryKeys.lessonSubject(id),
    queryFn: () => api.lessonSubject(id),
    enabled: id !== '',
    ...detailQueryOptions,
    retry: shouldRetryCard,
  });
}

export function useSubjectsQuery() {
  return useQuery({ queryKey: queryKeys.subjects, queryFn: api.subjects, ...todayQueryOptions });
}

export function useAcademicDeadlinesQuery(archive = false, review = false, enabled = true, liveArchive = false) {
  return useQuery({
    queryKey: ['academic-deadlines', archive, review],
    queryFn: () => api.deadlines(archive, review),
    enabled,
    ...todayQueryOptions,
    ...(liveArchive ? { staleTime: 0, refetchOnMount: 'always' as const } : {}),
  });
}

export function useAcademicDeadlineQuery(id: string) {
  return useQuery({
    queryKey: ['academic-deadline', id],
    queryFn: () => api.event(id),
    enabled: id !== '',
    ...detailQueryOptions,
    retry: shouldRetryCard,
  });
}

export type RanepaFreshness = RanepaPersonalSchedule & {
  account_connected?: boolean;
  oldest_required_checked_at?: string | null;
  oldest_links_checked_at?: string | null;
  schedule_complete?: boolean;
  links_complete?: boolean;
  source_checked?: boolean;
  user_materialized?: boolean;
  refresh_state?: 'idle' | 'queued' | 'running' | 'cooldown' | 'credentials_required';
  refresh_next_attempt_at?: string | null;
  last_success_at?: string | null;
  weeks?: Array<{
    week_start: string;
    source_checked_at: string | null;
    materialized_at: string | null;
    sdo_total: number;
    sdo_checked: number;
    direct_links: number;
    course_links: number;
  }>;
};

export type RanepaRefreshResponse = {
  state: 'queued' | 'running' | 'cooldown' | 'credentials_required' | 'unavailable';
  next_attempt_at: string | null;
  queued: boolean;
};

export function useRanepaFreshnessQuery(start: string, end: string, enabled = true) {
  const queryClient = useQueryClient();
  const previous = useRef<{ range: string; revision: string; running: boolean } | null>(null);
  const query = useQuery({
    queryKey: ['ranepa-freshness', start, end],
    queryFn: () => unwrap(withRequestTimeout((signal) =>
      getMyRanepaSchedule({ query: { start, end }, signal }),
    )) as Promise<RanepaFreshness>,
    enabled,
    staleTime: 60_000,
    refetchInterval: (query) => {
      const state = (query.state.data as RanepaFreshness | undefined)?.refresh_state;
      return state === 'queued' || state === 'running' ? 20_000 : 60_000;
    },
    retry: false,
  });
  const freshness = query.data;
  // Each account publishes independently. A verified week or a terminal account
  // attempt (including partial results) invalidates all timetable projections,
  // not just the visible week. No dependency on a global batch state.
  const revision = freshness ? JSON.stringify([
    freshness.last_success_at ?? null, freshness.complete, freshness.lessons,
    freshness.weeks?.map((week) => [week.week_start, week.source_checked_at, week.materialized_at]),
  ]) : null;
  const running = freshness?.refresh_state === 'queued' || freshness?.refresh_state === 'running';
  const range = `${start}:${end}`;
  useEffect(() => {
    if (!enabled || revision === null) return;
    const before = previous.current;
    previous.current = { range, revision, running };
    if (before?.range !== range || (before.revision === revision && !(before.running && !running))) return;
    void queryClient.invalidateQueries({ queryKey: ['schedule'] });
    void queryClient.invalidateQueries({ queryKey: queryKeys.today });
    void queryClient.invalidateQueries({ queryKey: queryKeys.lessonSubjects });
  }, [enabled, range, revision, running, queryClient]);
  return query;
}

export function requestRanepaRefresh(timeoutMs = 15_000): Promise<RanepaRefreshResponse> {
  return unwrap<RanepaRefreshResponse>(
    withRequestTimeout(
      (signal) => client.post({ url: '/ranepa-schedule/refresh', signal }) as unknown as Promise<{
        data?: RanepaRefreshResponse;
        error?: unknown;
        response?: Response;
      }>,
      timeoutMs,
    ),
  );
}

export function useRequestRanepaRefresh() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => requestRanepaRefresh(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['ranepa-freshness'] });
      // Queue acknowledgement is not a completed crawl. Refresh visible
      // cached lessons once now, then again when the source timestamp changes.
      void queryClient.invalidateQueries({ queryKey: ['schedule'] });
    },
  });
}

export function useScheduleQuery(start: string, end: string, enabled = true, refreshOnMount = false, recoverCard = false) {
  return useQuery({
    queryKey: queryKeys.schedule(start, end),
    queryFn: () => api.schedule(start, end),
    enabled,
    ...scheduleQueryOptions,
    refetchInterval: 120_000,
    // Keep the main calendar's bounded loading behavior. A lesson opened
    // directly may recover from one temporary failure without another tap.
    retry: recoverCard ? (count, error) => count < 1 && shouldRetryCard(count, error) : false,
    ...(refreshOnMount ? { refetchOnMount: 'always' as const } : {}),
  });
}

/** The bytes of a photo material; the object URL is created and revoked by the component. */
export function useAttachmentImageQuery(id: string) {
  return useQuery({
    queryKey: queryKeys.attachmentImage(id),
    queryFn: () => api.attachmentImage(id),
    staleTime: 30 * 60 * 1000,
    gcTime: 30 * 60 * 1000,
  });
}

export function useHomeworkQuery(id: string) {
  return useQuery({
    queryKey: queryKeys.homework(id),
    queryFn: () => api.homework(id),
    enabled: id !== '',
    ...detailQueryOptions,
    retry: shouldRetryCard,
  });
}

interface CompletionVars {
  completed: boolean;
  expectedRevision: number;
}

/**
 * Personal "Выполнено мной" write. Optimistic on the detail card; rolled back on failure.
 * A 409 `revision_conflict` forces a refetch before the user can repeat the action.
 */
export function useCompletionMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ completed, expectedRevision }: CompletionVars) =>
      api.setCompletion(id, completed, expectedRevision),
    onMutate: async ({ completed }) => {
      await queryClient.cancelQueries({ queryKey: queryKeys.homework(id) });
      const previous = queryClient.getQueryData<HomeworkDetail>(queryKeys.homework(id));
      if (previous) {
        queryClient.setQueryData<HomeworkDetail>(queryKeys.homework(id), {
          ...previous,
          my_state: {
            ...previous.my_state,
            completion: completed ? 'completed' : 'pending',
          },
        });
      }
      return { previous };
    },
    onError: async (error, _vars, context) => {
      if (context?.previous) queryClient.setQueryData(queryKeys.homework(id), context.previous);
      if (isApiRequestError(error) && error.code === 'revision_conflict') {
        await queryClient.invalidateQueries({ queryKey: queryKeys.homework(id) });
        void queryClient.invalidateQueries({ queryKey: queryKeys.lessonSubjects });
        restartHomeworkLists(queryClient);
      }
    },
    onSuccess: (detail) => {
      queryClient.setQueryData(queryKeys.homework(id), detail);
      // The backend owns feed composition: completing a card can remove or return it.
      void queryClient.invalidateQueries({ queryKey: queryKeys.today });
      void queryClient.invalidateQueries({ queryKey: queryKeys.lessonSubjects });
      // Cursors are not valid across mutations: drop every loaded page and restart from the first.
      restartHomeworkLists(queryClient);
    },
  });
}

/**
 * Headman/deputy edit of a homework card. The server decides (403 for students, 409 when the card
 * changed); on a conflict the card is refetched so the user sees the current data before retrying.
 */
export function useEditHomeworkMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: EditHomeworkRequest) => api.editHomework(id, body),
    onError: async (error) => {
      if (isApiRequestError(error) && error.code === 'revision_conflict') {
        await queryClient.invalidateQueries({ queryKey: queryKeys.homework(id) });
      }
    },
    onSuccess: (detail) => {
      queryClient.setQueryData(queryKeys.homework(id), detail);
      void queryClient.invalidateQueries({ queryKey: queryKeys.today });
      void queryClient.invalidateQueries({ queryKey: queryKeys.lessonSubjects });
      void queryClient.invalidateQueries({ queryKey: queryKeys.subjects });
      restartHomeworkLists(queryClient);
    },
  });
}

/** Headman/deputy edit of an academic event (test, control point, ...). */
export function useEditEventMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: EditAcademicDeadlineRequest) => api.editEvent(id, body),
    onError: async (error) => {
      if (isApiRequestError(error) && error.code === 'revision_conflict') {
        await queryClient.invalidateQueries({ queryKey: ['academic-deadline', id] });
      }
    },
    onSuccess: (response) => {
      queryClient.setQueryData(['academic-deadline', id], response);
      void queryClient.invalidateQueries({ queryKey: ['academic-deadlines'] });
      void queryClient.invalidateQueries({ queryKey: queryKeys.today });
      void queryClient.invalidateQueries({ queryKey: queryKeys.subjects });
    },
  });
}

/** Everything a created or removed card can appear in has to be fetched again. */
function refreshAfterCardChange(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: queryKeys.today });
  void queryClient.invalidateQueries({ queryKey: queryKeys.subjects });
  void queryClient.invalidateQueries({ queryKey: queryKeys.lessonSubjects });
  void queryClient.invalidateQueries({ queryKey: ['academic-deadlines'] });
  restartHomeworkLists(queryClient);
}

/** Headman/deputy creates a homework card; the server audits it and announces it like the bot does. */
export function useCreateHomework() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateHomeworkRequest) => api.createHomework(body),
    onSuccess: (detail) => {
      queryClient.setQueryData(queryKeys.homework(detail.id), detail);
      refreshAfterCardChange(queryClient);
    },
  });
}

/** Headman/deputy creates a graded event. */
export function useCreateEvent() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateAcademicEventRequest) => api.createEvent(body),
    onSuccess: () => refreshAfterCardChange(queryClient),
  });
}

/** Removes a card for everyone; `expected_revision` stops the removal of a card that changed meanwhile. */
export function useDeleteCard(kind: 'homework' | 'event', id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (expectedRevision: number) =>
      kind === 'homework' ? api.deleteHomework(id, expectedRevision) : api.deleteEvent(id, expectedRevision),
    onSuccess: () => {
      queryClient.removeQueries({ queryKey: kind === 'homework' ? queryKeys.homework(id) : ['academic-deadline', id] });
      refreshAfterCardChange(queryClient);
    },
    onError: async (error) => {
      if (isApiRequestError(error) && error.code === 'revision_conflict') {
        await queryClient.invalidateQueries({ queryKey: kind === 'homework' ? queryKeys.homework(id) : ['academic-deadline', id] });
      }
    },
  });
}

/** Brings a just-removed card back. A plain function: the undo bar outlives the screen that removed the card. */
export function useRestoreCard() {
  const queryClient = useQueryClient();
  return async (undoId: string) => {
    const restored = await api.undoRemoval(undoId);
    refreshAfterCardChange(queryClient);
    return restored;
  };
}

/** Drops loaded pages and cursor chains of every Tasks filter; active lists refetch their first page. */
export function restartHomeworkLists(queryClient: QueryClient): void {
  void queryClient.resetQueries({ queryKey: queryKeys.homeworkList });
  void queryClient.resetQueries({ queryKey: ['homework-counts'] });
}

export function resetLearningData(queryClient: QueryClient): void {
  queryClient.clear();
}
