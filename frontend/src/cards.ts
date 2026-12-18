import { Card, Column, IntegrationStatuses, SteamSource } from './api';
import { coverUrl, daysUntil } from './format';
import { beatHours, isShort, SHORT_HOURS } from './timetobeat';

export type SortKey = 'manual' | 'title' | 'played' | 'recent' | 'release' | 'rating' | 'beat';
export type FilterKey = 'short' | 'unplayed' | 'steam' | 'psn' | 'gog' | 'nintendo' | 'xbox' | 'platinum' | 'rated' | 'dlc';
export const DEFAULT_SORT: SortKey = 'recent';
export const SORTS: { key: SortKey; label: string }[] = [
  { key: 'recent', label: 'Recently played' },
  { key: 'manual', label: 'My order' },
  { key: 'title', label: 'Title A–Z' },
  { key: 'played', label: 'Most played' },
  { key: 'release', label: 'Newest release' },
  { key: 'rating', label: 'My rating' },
  { key: 'beat', label: 'Shortest to beat' },
];
export const FILTERS: { key: FilterKey; label: string; test: (card: Card) => boolean }[] = [
  { key: 'short', label: `Short (< ${SHORT_HOURS} h)`, test: card => isShort(card.game) },
  { key: 'unplayed', label: 'Unplayed', test: card => hoursPlayed(card) === 0 && !playtimeUnknown(card) },
  { key: 'steam', label: 'Steam', test: card => card.stores.some(store => store.platform === 'Steam') },
  { key: 'psn', label: 'PlayStation', test: card => card.stores.some(store => store.platform === 'PlayStation') },
  { key: 'gog', label: 'GOG', test: card => card.stores.some(store => store.platform === 'GOG') },
  { key: 'nintendo', label: 'Nintendo', test: card => card.stores.some(store => store.platform === 'Nintendo') },
  { key: 'xbox', label: 'Xbox', test: card => card.stores.some(store => store.platform === 'Xbox') },
  { key: 'platinum', label: 'Platinum / 100%', test: card => isCompleted(card) },
  { key: 'rated', label: 'Rated', test: card => card.user_rating != null },
  { key: 'dlc', label: 'Has DLC', test: card => card.dlc.length > 0 },
];

export const isWishlist = (columnName: string) => columnName.toLowerCase() === 'wishlist';
export const isPlaying = (columnName: string) => /^(now |currently )?playing$/i.test(columnName.trim());
export type Entry = { card: Card; column: Column };
const REAUTH_DAYS = 7;

export function psnStores(card: Card) { return card.stores.filter(store => store.platform === 'PlayStation'); }
export function isCompleted(card: Card): boolean { return card.stores.some(store => store.perfect) || card.no_achievements === true; }
export const NO_ACHIEVEMENTS_LABEL = 'No achievements: counts as platinum';
export function coverOf(card: Card): string | undefined {
  return coverUrl(card.game.cover_url) ?? card.stores.find(store => store.image_url)?.image_url ?? undefined;
}

export function reconnectNotice(psn: IntegrationStatuses['psn'] | undefined, now = Date.now()): string | null {
  if (!psn) return null;
  if (psn.needs_reconnect) return 'Your PlayStation sign-in has expired.';
  if (!psn.configured || !psn.expires_at) return null;
  const days = daysUntil(psn.expires_at, now);
  if (days == null || days > REAUTH_DAYS) return null;
  return days <= 0 ? 'Your PlayStation sign-in has expired.' : `Your PlayStation sign-in expires in ${days} day${days === 1 ? '' : 's'}.`;
}

export function gogReconnectNotice(gog: { needs_reconnect?: boolean } | undefined): string | null {
  return gog?.needs_reconnect ? 'Your GOG sign-in has expired.' : null;
}

const STORE_ORDER = ['Steam', 'PlayStation', 'Xbox', 'GOG', 'Nintendo'];

export function distinctStores(card: Card): string[] {
  return STORE_ORDER.filter(platform => card.stores.some(store => store.platform === platform));
}

export function storeLabel(card: Card): string {
  const names = distinctStores(card);
  if (names.length > 1) return names.map(name => name === 'PlayStation' ? 'PS' : name).join(' + ');
  return names[0] ?? (card.stores.length > 0 ? 'Store' : 'Library');
}

export function hoursPlayed(card: Card): number | null {
  const known = card.stores.map(item => item.playtime_forever).filter((minutes): minutes is number => minutes != null);
  return known.length ? known.reduce((sum, minutes) => sum + minutes, 0) / 60 : null;
}
export function showsPlay(item: SteamSource): boolean {
  return (item.trophy_progress ?? 0) > 0 || !!item.platinum || (item.achievements_earned ?? 0) > 0 || !!item.last_trophy_at || !!item.last_played_at;
}
export function playtimeUnknown(card: Pick<Card, 'stores'> & Partial<Pick<Card, 'platinum' | 'achievement_percent'>>): boolean {
  if (card.stores.some(item => (item.playtime_forever ?? 0) > 0)) return false;
  return card.stores.some(showsPlay) || !!card.platinum || (card.achievement_percent ?? 0) > 0;
}
export const PLAYTIME_UNKNOWN = 'Playtime unknown';
export function lastPlayed(card: Card): number {
  return Math.max(0, ...card.stores.map(item => (item.last_played_at ? Date.parse(item.last_played_at) || 0 : 0)));
}
export function formatHours(hours: number): string {
  return hours === 0 ? '' : hours < 10 ? `${hours.toFixed(1)}h` : `${Math.round(hours)}h`;
}
export function joinList(items: string[]): string {
  return items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}
export function hueOf(text: string): number {
  let hash = 0;
  for (const char of text) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return hash % 360;
}
export function sortEntries(entries: Entry[], sort: SortKey): Entry[] {
  const by: Record<SortKey, (a: Entry, b: Entry) => number> = {
    manual: () => 0,
    title: (a, b) => a.card.game.name.localeCompare(b.card.game.name),
    played: (a, b) => (hoursPlayed(b.card) ?? -1) - (hoursPlayed(a.card) ?? -1),
    recent: (a, b) => {
      const [x, y] = [lastPlayed(a.card), lastPlayed(b.card)];
      return x === 0 && y === 0 ? 0 : y - x || a.card.game.name.localeCompare(b.card.game.name);
    },
    release: (a, b) => (b.card.game.release_date ?? '').localeCompare(a.card.game.release_date ?? ''),
    rating: (a, b) => (b.card.user_rating ?? -1) - (a.card.user_rating ?? -1),
    beat: (a, b) => (beatHours(a.card.game) ?? Infinity) - (beatHours(b.card.game) ?? Infinity) || a.card.game.name.localeCompare(b.card.game.name),
  };
  return sort === 'manual' ? entries : [...entries].sort(by[sort]);
}
export function pickCandidates(columns: Column[]): { cards: Card[]; source: string } {
  const named = (name: string) => columns.find(column => column.name.trim().toLowerCase() === name);
  const playlist = named('playlist')?.cards ?? [];
  const fromPlaylist = playlist.length > 0;
  const pool = fromPlaylist ? playlist : named('owned')?.cards ?? [];
  return { cards: pool.filter(card => !isCompleted(card) && card.target !== 'endless'), source: fromPlaylist ? 'Playlist' : 'Owned games' };
}
export const NOW_PLAYING_DAYS = 14;
export function nowPlaying(entries: Entry[], now = Date.now()): (Entry & { pinned: boolean })[] {
  const since = now - NOW_PLAYING_DAYS * 86400000;
  const rows = entries.flatMap(entry => {
    const pinned = isPlaying(entry.column.name);
    const recent = lastPlayed(entry.card) >= since && lastPlayed(entry.card) > 0 && !isWishlist(entry.column.name);
    return pinned || recent ? [{ ...entry, pinned, recent }] : [];
  });
  rows.sort((a, b) => Number(b.recent) - Number(a.recent) || lastPlayed(b.card) - lastPlayed(a.card) || b.card.id - a.card.id);
  return rows.map(({ recent: _recent, ...row }) => row);
}
export function splitEndless<T extends Entry>(rows: T[]): { main: T[]; endless: T[] } {
  const isEndless = (row: T) => row.card.target === 'endless';
  return { main: rows.filter(row => !isEndless(row)), endless: rows.filter(isEndless) };
}
export function remembered(key: string): string | null {
  try { return window.localStorage.getItem(`gamestack.${key}`); } catch { return null; }
}
export function remember(key: string, value: string): void {
  try { window.localStorage.setItem(`gamestack.${key}`, value); } catch { }
}

export const UP_NEXT_LIMIT = 5;
