export type GameSummary = {
  igdb_id: number;
  name: string;
  slug?: string | null;
  cover_url?: string | null;
  aggregated_rating?: number | null;
  release_date?: string | null;
};

export type DLC = GameSummary;
export type SteamSource = { platform: string; app_id: string; title: string; playtime_forever?: number | null; last_played_at?: string | null };
export type Card = {
  id: number;
  igdb_id: number;
  position: number;
  notes: string;
  user_rating?: number | null;
  finish_date?: string | null;
  game: GameSummary;
  stores: SteamSource[];
  dlc: DLC[];
};
export type Column = { id: number; name: string; position: number; cards: Card[] };
export type Board = { columns: Column[] };
export type SyncRun = { id: number; platform: string; status: string; started_at: string; finished_at?: string | null; summary: Record<string, number>; error_message?: string | null };
export type IntegrationStatuses = { igdb: { configured: boolean; shared?: boolean }; steam: { configured: boolean; steam_id_hint?: string | null; shared_key?: boolean } };
export type Profile = { id: number; name: string };
export type UnmatchedSteamItem = { app_id: string; title: string; app_type: string; playtime_forever?: number | null };

// The chosen profile lives in sessionStorage, so every new browser session starts at the picker.
// localStorage only remembers the last one used, to highlight it there.
const PROFILE_KEY = 'gamestack.profile';
const LAST_KEY = 'gamestack.lastProfile';
export const PROFILE_REQUIRED_EVENT = 'gamestack:profile-required';
export const PROFILE_REQUIRED = 'Choose a profile to continue.';
export const UNREACHABLE = 'Could not reach Gamestack. Check your connection and try again.';

function store(kind: 'session' | 'local'): Storage | null {
  try { return kind === 'session' ? window.sessionStorage : window.localStorage; } catch { return null; }
}
export function getProfileId(): number | null {
  const value = Number(store('session')?.getItem(PROFILE_KEY));
  return Number.isInteger(value) && value > 0 ? value : null;
}
export function getLastProfileId(): number | null {
  const value = Number(store('local')?.getItem(LAST_KEY));
  return Number.isInteger(value) && value > 0 ? value : null;
}
export function setProfileId(id: number): void {
  try { store('session')?.setItem(PROFILE_KEY, String(id)); store('local')?.setItem(LAST_KEY, String(id)); } catch { /* storage blocked */ }
}
export function clearProfile(): void {
  try { store('session')?.removeItem(PROFILE_KEY); } catch { /* storage blocked */ }
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const profile = getProfileId();
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(profile ? { 'X-Gamestack-Profile': String(profile) } : {}), ...(init?.headers ?? {}) },
    });
  } catch {
    throw new Error(UNREACHABLE);
  }
  if (response.status === 401) {
    // The chosen profile is missing or was deleted (maybe from another device): go back to the picker.
    clearProfile();
    window.dispatchEvent(new Event(PROFILE_REQUIRED_EVENT));
    throw new Error(PROFILE_REQUIRED);
  }
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body.detail) message = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail);
    } catch { /* response had no JSON body */ }
    throw new Error(message);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  profiles: () => request<{ profiles: Profile[] }>('/api/v1/profiles'),
  createProfile: (name: string) => request<Profile>('/api/v1/profiles', { method: 'POST', body: JSON.stringify({ name }) }),
  renameProfile: (id: number, name: string) => request<Profile>(`/api/v1/profiles/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  deleteProfile: (id: number) => request<void>(`/api/v1/profiles/${id}`, { method: 'DELETE' }),
  board: () => request<Board>('/api/v1/board'),
  createColumn: (name: string) => request<{ id: number; name: string; position: number }>('/api/v1/columns', { method: 'POST', body: JSON.stringify({ name }) }),
  renameColumn: (id: number, name: string) => request(`/api/v1/columns/${id}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  deleteColumn: (id: number) => request<void>(`/api/v1/columns/${id}`, { method: 'DELETE' }),
  reorderColumns: (column_ids: number[]) => request('/api/v1/columns/order', { method: 'PUT', body: JSON.stringify({ column_ids }) }),
  moveCard: (id: number, target_column_id: number, before_card_id: number | null) => request(`/api/v1/cards/${id}/move`, { method: 'PATCH', body: JSON.stringify({ target_column_id, before_card_id }) }),
  updateCard: (id: number, fields: { notes?: string; user_rating?: number | null; finish_date?: string | null }) => request(`/api/v1/cards/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  searchIGDB: (q: string) => request<{ results: GameSummary[] }>(`/api/v1/igdb/search?q=${encodeURIComponent(q)}`),
  addGame: (igdb_id: number, column_id?: number) => request<{ game: GameSummary; card_id: number | null; is_dlc: boolean }>('/api/v1/games', { method: 'POST', body: JSON.stringify({ igdb_id, column_id }) }),
  gameDetail: (id: number) => request<any>(`/api/v1/games/${id}`),
  integrations: () => request<IntegrationStatuses>('/api/v1/integrations'),
  saveIGDB: (client_id?: string, client_secret?: string) => request('/api/v1/integrations/igdb', { method: 'PUT', body: JSON.stringify({ client_id, client_secret }) }),
  testIGDB: () => request<{ connected: boolean; sample_result_count: number }>('/api/v1/integrations/igdb/test', { method: 'POST' }),
  saveSteam: (api_key?: string, steam_id?: string) => request('/api/v1/integrations/steam', { method: 'PUT', body: JSON.stringify({ api_key, steam_id }) }),
  testSteam: () => request<{ connected: boolean; persona_name: string }>('/api/v1/integrations/steam/test', { method: 'POST' }),
  startSteamSync: () => request<{ id: number; status: string }>('/api/v1/sync/steam', { method: 'POST' }),
  syncRuns: () => request<{ runs: SyncRun[] }>('/api/v1/sync/runs'),
  syncRun: (id: number) => request<SyncRun>(`/api/v1/sync/runs/${id}`),
  unmatched: () => request<{ items: UnmatchedSteamItem[] }>('/api/v1/sync/steam/unmatched'),
  matchSteam: (app_id: string, igdb_id: number) => request(`/api/v1/sync/steam/items/${encodeURIComponent(app_id)}/match`, { method: 'POST', body: JSON.stringify({ igdb_id }) }),
  classifySteam: (app_id: string, app_type: 'game' | 'dlc' | 'other') => request(`/api/v1/sync/steam/items/${encodeURIComponent(app_id)}/classification`, { method: 'PATCH', body: JSON.stringify({ app_type }) }),
  steamItems: () => request<{ items: UnmatchedSteamItem[] }>('/api/v1/sync/steam/items'),
};
