export type TimeToBeat = { hastily: number | null; normally: number | null; completely: number | null; count: number | null };
export type GameSummary = {
  igdb_id: number;
  name: string;
  slug?: string | null;
  cover_url?: string | null;
  aggregated_rating?: number | null;
  release_date?: string | null;
  time_to_beat?: TimeToBeat | null;
};

export type MatchRef = { igdb_id: number } | { igdb_ref: string };

export type UpcomingGame = {
  igdb_id: number; title: string; cover_url: string | null; release_date: string | null; date_precision: 'day' | 'month' | 'quarter' | 'year' | 'tba';
  date_label: string; released: boolean; platforms: string[]; library: { card_id: number; column_id: number; status: string } | null;
};
export type UpcomingPlatform = { key: string; label: string };
export type Upcoming = {
  today: string; from: string; count: number; groups: { key: string; label: string; games: UpcomingGame[] }[];
  platforms: { available: UpcomingPlatform[]; selected: string[]; from_stores: boolean };
};

export type Person = { id: number; name: string; avatar_url: string | null; me: boolean };
export type TogetherPerson = { id: number; status: 'owned' | 'wishlisted'; playtime_minutes: number | null; finished: boolean };
export type TogetherGame = {
  igdb_id: number; title: string; cover_url: string | null; platforms: string[]; modes: string[] | null; multiplayer: boolean | null;
  score: number; all_finished: boolean; reason: string; people: TogetherPerson[];
};
export type Together = { people: number[]; games: TogetherGame[]; total: number };

export type BulkPrevious = { card_id: number; column_id: number; position: number; before_card_id: number | null };

export type DLC = GameSummary;
export type SteamSource = {
  platform: string; app_id: string; title: string; playtime_forever?: number | null; last_played_at?: string | null;
  platforms?: string[]; image_url?: string | null; trophy_progress?: number | null; platinum?: boolean; ps_plus?: boolean; owned?: boolean; last_trophy_at?: string | null;
  achievements_earned?: number | null; achievements_total?: number | null; perfect?: boolean;
};
export type CardTarget = 'beat' | 'complete' | 'endless';
export type SteamPrice = {
  final: string; original: string | null; discount_pct: number; ends_at: string | null;
  on_sale: boolean; lowest_seen: boolean; url: string;
};
export type Card = {
  id: number;
  igdb_id: number;
  position: number;
  notes: string;
  user_rating?: number | null;
  finish_date?: string | null;
  target?: CardTarget | null;
  target_price_cents?: number | null;
  price?: SteamPrice | null;
  hidden?: boolean;
  up_next_position?: number | null;
  game: GameSummary;
  stores: SteamSource[];
  dlc: DLC[];
  platinum?: boolean;
  achievement_percent?: number | null;
  no_achievements?: boolean;
};
export type Column = { id: number; name: string; position: number; cards: Card[] };
export type Board = { columns: Column[]; hidden?: (Card & { column_id: number })[]; syncing?: string[] };
export type SkippedSource = { source: string; error: string };
export type SyncProgress = { stage: string | null; done: number | null; total: number | null };
export type SyncStep = { runs: SyncRun[]; advanced: number | null; pending: boolean };
export type SyncRun = { id: number; platform: string; status: string; progress?: SyncProgress; started_at: string; finished_at?: string | null; summary: { skipped_sources?: SkippedSource[]; note?: string; [key: string]: number | string | SkippedSource[] | undefined }; error_message?: string | null };
export type ServiceStatus = { configured: boolean; message: string | null };
export type IntegrationStatuses = { service?: { igdb: ServiceStatus; steam: ServiceStatus; xbox?: ServiceStatus }; steam: { configured: boolean; steam_id_hint?: string | null; linked?: boolean; import_wishlist?: boolean }; psn: { configured: boolean; online_id: string | null; expires_at: string | null; needs_reconnect?: boolean }; gog?: { configured: boolean; username: string | null; needs_reconnect?: boolean; login_url?: string }; nintendo?: { configured: boolean; nickname: string | null; needs_reconnect?: boolean }; xbox?: { configured: boolean; gamertag: string | null; needs_reconnect?: boolean } };
export type TrophyType = 'platinum' | 'gold' | 'silver' | 'bronze';
export type Achievement = {
  id: string; name: string; description: string | null; icon_url: string | null; icon_locked_url: string | null;
  hidden: boolean; earned: boolean; earned_at: string | null; rarity: number | null; trophy_type: TrophyType | null; group: string | null;
};
export type AchievementSource = 'steam' | 'psn' | 'xbox';
export type AchievementSummary = { total: number; earned: number; locked: number; percent: number; by_type?: Record<TrophyType, { earned: number; total: number }> };
export type Completion = 'complete' | 'platinum' | 'mastered';
export type AchievementGroup = { id: string; name: string; icon_url: string | null; earned: number; total: number; complete: boolean };
export type AchievementList = { store: AchievementSource; item_key: string; game_key: string; title: string; summary: AchievementSummary; completion?: Completion | null; groups?: AchievementGroup[]; achievements: Achievement[] };
export type GameAchievements = { igdb_id: number; no_achievements?: boolean; stores: AchievementList[] };
export type Unlock = { igdb_id: number; game_name: string; cover_url: string | null; store: AchievementSource; game_key: string; id: string; name: string; description: string | null; icon_url: string | null; trophy_type: TrophyType | null; earned_at: string | null; rarity: number | null };
export type AchievementStats = { total: number; unlocked: number; by_month: { month: string; count: number }[]; rarest: Unlock[] };
export type Stats = {
  game_count: number;
  column_counts: { id: number; name: string; count: number }[];
  playtime: { total_minutes: number; steam_minutes: number; playstation_minutes: number; nintendo_minutes?: number; xbox_minutes?: number; played_games: number };
  store_counts: { steam: number; playstation: number; gog: number; nintendo?: number; xbox?: number };
  finished_count: number;
  perfect_count: number;
  backlog?: { hours: number; games: number; unknown: number };
  ratings: { average: number | null; rated: number; unrated: number; distribution: { stars: number; count: number }[] };
  finished_by_year: { year: number; count: number }[];
  achievements: AchievementStats;
  top_played: { igdb_id: number; name: string; cover_url: string | null; minutes: number }[];
};
export type ActivityGame = { igdb_id: number; title: string; cover_url: string | null; minutes: number; last_active: string };
export type Activity = { days: number; from: string; to: string; total_minutes: number; by_day: { date: string; minutes: number }[]; games: ActivityGame[] };
export type PlaytimePoint = { date: string; minutes: number };
export type GameActivity = { igdb_id: number; playtime_history: PlaytimePoint[] };
export type ReviewGame = { igdb_id: number; title: string; cover_url: string | null };
export type YearReview = {
  year: number; years: number[]; empty: boolean;
  finished: { count: number; games: (ReviewGame & { finish_date: string; user_rating: number | null })[] };
  perfect: { count: number; platinums: number; games: (ReviewGame & { store: AchievementSource; kind: 'platinum' | 'complete'; earned_at: string })[] };
  achievements: { unlocked: number; rarest: Unlock | null };
  playtime: { available: boolean; partial: boolean; total_minutes: number | null; top_games: (ReviewGame & { minutes: number })[] };
  added: { count: number; games: ReviewGame[] };
  genres: { name: string; count: number }[];
  by_month: { month: string; finished: number; unlocks: number; minutes: number | null }[];
};
export type TrophyCaseEntry = {
  igdb_id: number; game_name: string; cover_url: string | null; store: AchievementSource; game_key: string; kind: 'platinum' | 'mastered'; no_achievements?: boolean;
  earned_at: string | null; total: number; rarest_rarity: number | null;
};
export type AlmostThere = {
  igdb_id: number; game_name: string; cover_url: string | null; store: AchievementSource; game_key: string;
  earned: number; total: number; percent: number; remaining: number; next: { id: string; name: string; rarity: number | null; hidden: boolean }[];
};
export type QuickWin = { igdb_id: number; game_name: string; cover_url: string | null; main_hours: number; played_hours: number; remaining_hours: number };
export type MaybeFinished = { card_id: number; igdb_id: number; game_name: string; cover_url: string | null; main_hours: number; played_hours: number };
export type TargetRow = { igdb_id: number; game_name: string; cover_url: string | null; target: Exclude<CardTarget, 'endless'>; met: boolean; progress: number | null };
export type ColdGame = { igdb_id: number; game_name: string; cover_url: string | null; played_hours: number; last_played: string; days_ago: number };
export type CompletionReport = {
  trophy_case: TrophyCaseEntry[];
  totals: { platinum: number; mastered: number; by_year: { year: number; count: number }[] };
  almost_there: AlmostThere[];
  quick_wins: QuickWin[];
  maybe_finished: MaybeFinished[];
  targets: TargetRow[];
  gone_cold: ColdGame[];
  pace: { finished_last_12_months: number; per_month: number; backlog: number; months_to_clear: number | null };
  burndown: { month: string; added: number; finished: number; backlog: number }[];
};
export type GoalProgress = { goal: number | null; done: number; expected_by_now: number | null; on_track: boolean | null };
export type Goals = { year: number; finished: GoalProgress; platinums: GoalProgress };
export type GoalsUpdate = { goal_finished_per_year: number | null; goal_platinums_per_year: number | null };
export type BadgeTier = { tier: number; threshold: number; earned_at: string | null };
export type Badge = { id: string; name: string; description: string; tiers: number[]; value: number; tier: number; next: number | null; earned: BadgeTier[] };
export type Milestone = { badge_id: string; name: string; tier: number; threshold: number; earned_at: string | null };
export type Badges = { badges: Badge[]; milestones: Milestone[] };
export type SignInProvider = 'discord' | 'steam' | 'xbox';
export const linkUrl = (provider: SignInProvider) => `/api/auth/${provider}/login?link=1`;
export type LinkedProvider = { id: string; name: string; avatar_url: string | null; linked_at: string };
export type PsnConnection = { online_id: string | null; avatar_url: string | null; linked_at: string | null; expires_at: string | null; needs_reconnect: boolean };
export type NintendoConnection = { nickname: string | null; linked_at: string | null; needs_reconnect: boolean };
export type GogConnection = { username: string | null; linked_at: string | null; needs_reconnect: boolean };
export type AuthUser = { id: number; display_name: string; avatar_url: string | null; is_admin: boolean; providers: Record<SignInProvider, LinkedProvider | null>; connections?: { psn: PsnConnection | null; gog?: GogConnection | null; nintendo?: NintendoConnection | null } };
export type SignUpMode = 'open' | 'invite';
export type Session = { auth: 'accounts' | 'none'; user: AuthUser | null; signup?: SignUpMode };
export type Invite = { id: number; status: 'pending' | 'used' | 'expired'; created_by: string | null; created_at: string; expires_at: string; used_by: string | null; used_at: string | null };
export type CreatedInvite = Invite & { token: string; url: string };
export type UnmatchedSteamItem = { app_id: string; title: string; app_type: string; playtime_forever?: number | null };
export type GOGItem = { product_id: string; title: string; app_type: string; igdb_id?: number | null; image_url?: string | null };
export type PSNItem = { title_id: string; title: string; app_type: string; igdb_id?: number | null; platforms?: string[] | null; playtime_forever?: number | null; last_played_at?: string | null; sources?: string[]; ps_plus?: boolean; image_url?: string | null; trophy_progress?: number | null; platinum?: boolean };
export type NintendoItem = { title_id: string; title: string; app_type: string; igdb_id?: number | null; playtime_forever?: number | null; first_played_at?: string | null; last_played_at?: string | null; image_url?: string | null };
export type XboxItem = { title_id: string; title: string; app_type: string; igdb_id?: number | null; playtime_forever?: number | null; last_played_at?: string | null; image_url?: string | null; achievements_earned?: number | null; achievements_total?: number | null; trophy_progress?: number | null };
export type Store = 'steam' | 'psn' | 'gog' | 'nintendo' | 'xbox';
export const STORES: Store[] = ['steam', 'psn', 'gog', 'nintendo', 'xbox'];
export type StoreItem = { steam: UnmatchedSteamItem; psn: PSNItem; gog: GOGItem; nintendo: NintendoItem; xbox: XboxItem };
export type AppAccess = 'read' | 'write';
export type ConnectRequest = { client_name: string; verified: boolean; redirect_host: string; loopback: boolean; scopes: string[] };
export type ConnectedApp = { id: number; name: string; verified: boolean; redirect_host: string | null; access: AppAccess; created_at: string; last_used_at: string | null };
export type AppChange = { id: number; app: string; summary: string; created_at: string };
export type ConnectedApps = { mcp_url: string; apps: ConnectedApp[]; changes: AppChange[] };
export type GameDetailResponse = {
  game: GameSummary;
  card: { id: number; column_id: number; notes: string; user_rating?: number | null; finish_date?: string | null; target?: CardTarget | null; target_price_cents?: number | null; price?: SteamPrice | null; hidden?: boolean } | null;
  stores: SteamSource[];
  dlc: DLC[];
};

export const AUTH_REQUIRED_EVENT = 'gamestack:auth-required';
export const AUTH_REQUIRED = 'Sign in to continue.';
export const TIMED_OUT = 'Gamestack took too long to respond. Try again.';
const TIMEOUT_MS = 60_000;
const EXPORT_TIMEOUT_MS = 300_000;
const SYNC_STEP_TIMEOUT_MS = 310_000;
export const UNREACHABLE = 'Could not reach Gamestack. Check your connection and try again.';

export function detailMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map(item => {
      if (typeof item === 'string') return item;
      if (item && typeof item === 'object' && typeof (item as { msg?: unknown }).msg === 'string') {
        const loc = (Array.isArray((item as { loc?: unknown }).loc) ? (item as { loc: unknown[] }).loc : []).filter(part => part !== 'body' && part !== 'query');
        const msg = (item as { msg: string }).msg;
        return loc.length > 0 ? `${loc.join(' ')}: ${msg}` : msg;
      }
      return JSON.stringify(item);
    });
    return parts.join('; ');
  }
  return JSON.stringify(detail);
}

export type PlayNextStatus = { id: number; name: string };
export type PlayNextOption = {
  method: string; label: string; reason: string; details: string; card_id: number; igdb_id: number; name: string;
  cover_url: string | null; status: string; stores: string[]; hours_played: number | null; hours_to_beat: number | null; early_access: boolean;
};
export type PlayNext = {
  round: number; has_more: boolean; stores: { key: string; name: string }[];
  playing_status: PlayNextStatus | null; skip_status: PlayNextStatus | null; options: PlayNextOption[];
};

export function localDate(now = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function send(url: string, init: RequestInit = {}, timeoutMs = TIMEOUT_MS): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(url, { signal: AbortSignal.timeout(timeoutMs), ...init });
  } catch (error) {
    throw new Error(error instanceof DOMException && error.name === 'TimeoutError' ? TIMED_OUT : UNREACHABLE);
  }
  if (response.status === 401 && response.headers.get('X-Gamestack-Auth')) {
    window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
    throw new Error(AUTH_REQUIRED);
  }
  return response;
}

export async function request<T>(url: string, init?: RequestInit, timeoutMs?: number): Promise<T> {
  const response = await send(url, { ...init, headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) } }, timeoutMs);
  if (!response.ok) {
    let message = `${response.status >= 500 ? 'Server error' : 'Request failed'} (${response.status})`;
    try {
      const body = await response.json();
      if (body.detail) message = detailMessage(body.detail);
    } catch { }
    throw new ApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export async function downloadExport(format: 'json' | 'csv'): Promise<string> {
  const response = await send(`/api/v1/export.${format}`, {}, EXPORT_TIMEOUT_MS);
  if (!response.ok) throw new Error(`Export failed (${response.status} ${response.statusText})`);
  const filename = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ?? `gamestack-export.${format}`;
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  return filename;
}

export async function getSession(): Promise<Session | null> {
  let response: Response;
  try { response = await fetch('/api/auth/me', { signal: AbortSignal.timeout(TIMEOUT_MS) }); }
  catch { throw new Error(UNREACHABLE); }
  if (response.status === 401) return null;
  if (!response.ok) throw new Error(`Could not check the sign-in (${response.status})`);
  return response.json() as Promise<Session>;
}

const postGame = (game: { igdb_id: number; column_id?: number; restore?: boolean }) => request<{ game: GameSummary; card_id: number | null; column: { id: number; name: string } | null; is_dlc: boolean }>('/api/v1/games', { method: 'POST', body: JSON.stringify(game) });

export const api = {
  logout: () => request<void>('/api/auth/logout', { method: 'POST' }),
  updateMe: (display_name: string) => request<Session>('/api/auth/me', { method: 'PATCH', body: JSON.stringify({ display_name }) }),
  deleteMe: (confirm: string) => request<void>('/api/auth/me', { method: 'DELETE', body: JSON.stringify({ confirm }) }),
  authProviders: () => request<{ auth: 'accounts' | 'none'; providers: SignInProvider[]; signup?: SignUpMode }>('/api/auth/providers'),
  unlinkProvider: (provider: SignInProvider) => request<void>(`/api/auth/${provider}`, { method: 'DELETE' }),
  invites: () => request<{ invites: Invite[] }>('/api/admin/invites'),
  createInvite: (days: number) => request<CreatedInvite>('/api/admin/invites', { method: 'POST', body: JSON.stringify({ days }) }),
  revokeInvite: (id: number) => request<void>(`/api/admin/invites/${id}`, { method: 'DELETE' }),
  connectRequest: (id: string) => request<ConnectRequest>(`/api/v1/connect/${id}`),
  decideConnect: (id: string, approve: boolean, access: AppAccess) => request<{ redirect_to: string }>(`/api/v1/connect/${id}`, { method: 'POST', body: JSON.stringify({ approve, access }) }),
  connectedApps: () => request<ConnectedApps>('/api/v1/connected-apps'),
  revokeApp: (id: number) => request<void>(`/api/v1/connected-apps/${id}`, { method: 'DELETE' }),
  stats: () => request<Stats>('/api/v1/stats'),
  activity: (days = 90) => request<Activity>(`/api/v1/activity?days=${days}`),
  upcoming: (platforms?: string[]) => request<Upcoming>(`/api/v1/upcoming?today=${localDate()}${platforms ? `&platforms=${platforms.join(',')}` : ''}`),
  people: () => request<{ people: Person[] }>('/api/v1/people'),
  together: (people: number[], multiplayer: boolean) => request<Together>(`/api/v1/together?people=${people.join(',')}${multiplayer ? '&multiplayer=1' : ''}`),
  review: (year: number) => request<YearReview>(`/api/v1/review/${year}`),
  gameActivity: (id: number) => request<GameActivity>(`/api/v1/games/${id}/activity`),
  board: () => request<Board>('/api/v1/board'),
  createColumn: (name: string) => request<{ id: number; name: string; position: number }>('/api/v1/columns', { method: 'POST', body: JSON.stringify({ name }) }),
  renameColumn: (id: number, name: string) => request(`/api/v1/columns/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  deleteColumn: (id: number) => request<void>(`/api/v1/columns/${id}`, { method: 'DELETE' }),
  reorderColumns: (column_ids: number[]) => request('/api/v1/columns/order', { method: 'PUT', body: JSON.stringify({ column_ids }) }),
  moveCards: (card_ids: number[], target_column_id: number) => request<{ ok: boolean; column_id: number; previous: BulkPrevious[]; finish_date_set: number[]; cards: Card[] }>('/api/v1/cards/move', { method: 'POST', body: JSON.stringify({ card_ids, target_column_id, today: localDate() }) }),
  moveCard: (id: number, target_column_id: number, before_card_id: number | null, stamp_finish = true) => request<{ finish_date_set: number[] }>(`/api/v1/cards/${id}/move`, { method: 'PATCH', body: JSON.stringify({ target_column_id, before_card_id, today: localDate(), stamp_finish }) }),
  clearFinishDates: (card_ids: number[]) => request('/api/v1/cards/clear-finish-date', { method: 'POST', body: JSON.stringify({ card_ids }) }),
  deleteCard: (id: number) => request<void>(`/api/v1/cards/${id}`, { method: 'DELETE' }),
  deleteCards: (card_ids: number[]) => request<void>('/api/v1/cards/delete', { method: 'POST', body: JSON.stringify({ card_ids }) }),
  updateCard: (id: number, fields: { notes?: string; user_rating?: number | null; finish_date?: string | null; target?: CardTarget | null; target_price_cents?: number | null }) => request(`/api/v1/cards/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  upNext: () => request<{ cards: Card[] }>('/api/v1/up-next'),
  outNow: () => request<{ cards: Card[] }>(`/api/v1/out-now?today=${localDate()}`),
  onSale: () => request<{ cards: Card[] }>('/api/v1/on-sale'),
  playNext: ({ maxHours, store, round }: { maxHours?: number | null; store?: string | null; round?: number }) => request<PlayNext>(`/api/v1/play-next?today=${localDate()}${maxHours ? `&max_hours=${maxHours}` : ''}${store ? `&store=${store}` : ''}${round ? `&round=${round}` : ''}`),
  snooze: (cardId: number) => request<{ card_id: number; snoozed_until: string }>(`/api/v1/play-next/${cardId}/snooze?today=${localDate()}`, { method: 'PUT' }),
  unsnooze: (cardId: number) => request<void>(`/api/v1/play-next/${cardId}/snooze`, { method: 'DELETE' }),
  setUpNext: (card_ids: number[]) => request<{ cards: Card[] }>('/api/v1/up-next', { method: 'PUT', body: JSON.stringify({ card_ids }) }),
  hideCard: (id: number, hidden: boolean) => request(`/api/v1/cards/${id}`, { method: 'PATCH', body: JSON.stringify({ hidden }) }),
  hideCards: (card_ids: number[], hidden: boolean) => request<{ ok: boolean; hidden: boolean; card_ids: number[] }>('/api/v1/cards/hidden', { method: 'POST', body: JSON.stringify({ card_ids, hidden }) }),
  searchIGDB: (q: string) => request<{ results: GameSummary[] }>(`/api/v1/igdb/search?q=${encodeURIComponent(q)}`),
  addGame: (igdb_id: number, column_id?: number) => postGame({ igdb_id, column_id }),
  restoreGame: (igdb_id: number, column_id?: number) => postGame({ igdb_id, column_id, restore: true }),
  gameDetail: (id: number) => request<GameDetailResponse>(`/api/v1/games/${id}`),
  gameAchievements: (id: number, reveal = false) => request<GameAchievements>(`/api/v1/games/${id}/achievements${reveal ? '?reveal=1' : ''}`),
  recentAchievements: (limit = 50) => request<{ unlocks: Unlock[] }>(`/api/v1/achievements/recent?limit=${limit}`),
  completion: () => request<CompletionReport>('/api/v1/completion'),
  goals: () => request<Goals>(`/api/v1/goals?today=${localDate()}`),
  setGoals: (goals: GoalsUpdate) => request<Goals>(`/api/v1/goals?today=${localDate()}`, { method: 'PUT', body: JSON.stringify(goals) }),
  badges: () => request<Badges>('/api/v1/badges'),
  integrations: () => request<IntegrationStatuses>('/api/v1/integrations'),
  saveSteam: (steam_id: string) => request('/api/v1/integrations/steam', { method: 'PUT', body: JSON.stringify({ steam_id }) }),
  setSteamSettings: (settings: { import_wishlist?: boolean }) => request<{ import_wishlist: boolean }>('/api/v1/integrations/steam/settings', { method: 'PUT', body: JSON.stringify(settings) }),
  testSteam: () => request<{ connected: boolean; persona_name: string }>('/api/v1/integrations/steam/test', { method: 'POST' }),
  startSync: (store: Store) => request<{ id: number; status: string }>(`/api/v1/sync/${store}`, { method: 'POST' }),
  syncStep: () => request<SyncStep>('/api/v1/sync/step', { method: 'POST' }, SYNC_STEP_TIMEOUT_MS),
  syncRuns: () => request<{ runs: SyncRun[] }>('/api/v1/sync/runs'),
  syncRun: (id: number) => request<SyncRun>(`/api/v1/sync/runs/${id}`),
  savePSN: (npsso: string) => request<{ configured: boolean; online_id: string | null }>('/api/v1/integrations/psn', { method: 'PUT', body: JSON.stringify({ npsso }) }),
  testPSN: () => request<{ connected: boolean; online_id: string | null }>('/api/v1/integrations/psn/test', { method: 'POST' }),
  disconnectPSN: () => request<void>('/api/v1/integrations/psn', { method: 'DELETE' }),
  storeItems: <S extends Store>(store: S) => request<{ items: StoreItem[S][] }>(`/api/v1/sync/${store}/items`),
  storeUnmatched: <S extends Store>(store: S) => request<{ items: StoreItem[S][] }>(`/api/v1/sync/${store}/unmatched`),
  matchItem: (store: Store, id: string, ref: MatchRef) => request(`/api/v1/sync/${store}/items/${encodeURIComponent(id)}/match`, { method: 'POST', body: JSON.stringify(ref) }),
  changeMatch: (igdbId: number, ref: MatchRef) => request<{ game: GameSummary; card_id: number | null }>(`/api/v1/games/${igdbId}/match`, { method: 'POST', body: JSON.stringify(ref) }),
  classifyItem: (store: Store, id: string, app_type: 'game' | 'dlc' | 'other') => request(`/api/v1/sync/${store}/items/${encodeURIComponent(id)}/classification`, { method: 'PATCH', body: JSON.stringify({ app_type }) }),
  psnCandidates: (title_id: string) => request<{ candidates: GameSummary[] }>(`/api/v1/sync/psn/items/${encodeURIComponent(title_id)}/candidates`),
  saveGOG: (code: string) => request<{ configured: boolean; username: string | null }>('/api/v1/integrations/gog', { method: 'PUT', body: JSON.stringify({ code }) }),
  testGOG: () => request<{ connected: boolean; username: string | null }>('/api/v1/integrations/gog/test', { method: 'POST' }),
  disconnectGOG: () => request<void>('/api/v1/integrations/gog', { method: 'DELETE' }),
  nintendoLogin: () => request<{ login_url: string }>('/api/v1/integrations/nintendo/login'),
  saveNintendo: (link: string) => request<{ configured: boolean; nickname: string | null }>('/api/v1/integrations/nintendo', { method: 'PUT', body: JSON.stringify({ link }) }),
  disconnectNintendo: () => request<void>('/api/v1/integrations/nintendo', { method: 'DELETE' }),
};
