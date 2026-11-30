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
  { key: 'short', label: `Short (< ${SHORT_HOURS} h)`, test: card => isShort(card.game) }, // unknown time to beat is not short
  { key: 'unplayed', label: 'Unplayed', test: card => hoursPlayed(card) === 0 && !playtimeUnknown(card) }, // unknown playtime is not unplayed
  { key: 'steam', label: 'Steam', test: card => card.stores.some(store => store.platform === 'Steam') },
  { key: 'psn', label: 'PlayStation', test: card => card.stores.some(store => store.platform === 'PlayStation') },
  { key: 'gog', label: 'GOG', test: card => card.stores.some(store => store.platform === 'GOG') },
  { key: 'nintendo', label: 'Nintendo', test: card => card.stores.some(store => store.platform === 'Nintendo') },
  { key: 'xbox', label: 'Xbox', test: card => card.stores.some(store => store.platform === 'Xbox') },
  { key: 'platinum', label: 'Platinum / 100%', test: card => isCompleted(card) },
  { key: 'rated', label: 'Rated', test: card => card.user_rating != null },
  { key: 'dlc', label: 'Has DLC', test: card => card.dlc.length > 0 },
];

// The status the backend calls the Wishlist: matched by name, ignoring case.
export const isWishlist = (columnName: string) => columnName.toLowerCase() === 'wishlist';
// The status the owner reads as "I am playing this now": "Playing" (also "Now playing" / "Currently playing"), ignoring case.
export const isPlaying = (columnName: string) => /^(now |currently )?playing$/i.test(columnName.trim());
export type Entry = { card: Card; column: Column };
const REAUTH_DAYS = 7;

export function psnStores(card: Card) { return card.stores.filter(store => store.platform === 'PlayStation'); }
// Every trophy or achievement earned, as the server computes it for each store (a PlayStation platinum or 100%, every Steam achievement),
// or a game without achievements, which counts as platinumed.
export function isCompleted(card: Card): boolean { return card.stores.some(store => store.perfect) || card.no_achievements === true; }
export const NO_ACHIEVEMENTS_LABEL = 'No achievements: counts as platinum';
// The IGDB cover when there is one, else a store's artwork (PlayStation or GOG; used as is: it is not an IGDB thumbnail URL).
export function coverOf(card: Card): string | undefined {
  return coverUrl(card.game.cover_url) ?? card.stores.find(store => store.image_url)?.image_url ?? undefined;
}

// Why the PlayStation sign-in needs attention, or null when it is fine (or was never connected).
export function reconnectNotice(psn: IntegrationStatuses['psn'] | undefined, now = Date.now()): string | null {
  if (!psn) return null;
  if (psn.needs_reconnect) return 'Your PlayStation sign-in has expired.';
  if (!psn.configured || !psn.expires_at) return null;
  const days = daysUntil(psn.expires_at, now);
  if (days == null || days > REAUTH_DAYS) return null;
  return days <= 0 ? 'Your PlayStation sign-in has expired.' : `Your PlayStation sign-in expires in ${days} day${days === 1 ? '' : 's'}.`;
}

// Why the GOG sign-in needs attention. GOG sign-ins have no known expiry, so only a rejected refresh counts.
export function gogReconnectNotice(gog: { needs_reconnect?: boolean } | undefined): string | null {
  return gog?.needs_reconnect ? 'Your GOG sign-in has expired.' : null;
}

export function storeLabel(card: Card): string {
  const has = (platform: string) => card.stores.some(store => store.platform === platform);
  const names = [has('Steam') && 'Steam', has('PlayStation') && 'PlayStation', has('GOG') && 'GOG', has('Nintendo') && 'Nintendo', has('Xbox') && 'Xbox'].filter((name): name is string => !!name);
  if (names.length > 1) return names.map(name => name === 'PlayStation' ? 'PS' : name).join(' + ');
  return names[0] ?? (card.stores.length > 0 ? 'Store' : 'Library');
}

// Hours across stores, or null when no store reports playtime (GOG never does; a trophy-only PlayStation title may not):
// that is unknown, not "unplayed".
export function hoursPlayed(card: Card): number | null {
  const known = card.stores.map(item => item.playtime_forever).filter((minutes): minutes is number => minutes != null);
  return known.length ? known.reduce((sum, minutes) => sum + minutes, 0) / 60 : null;
}
// Whether a store entry shows the game was played: an earned achievement or trophy, or a last-played date.
export function showsPlay(item: SteamSource): boolean {
  return (item.trophy_progress ?? 0) > 0 || !!item.platinum || (item.achievements_earned ?? 0) > 0 || !!item.last_trophy_at || !!item.last_played_at;
}
// Sony's played-games list leaves out games last played long ago, so a game with progress can report no playtime:
// that is unknown, not "unplayed". True when playtime is 0 or missing and the stores show the game was played.
export function playtimeUnknown(card: Pick<Card, 'stores'> & Partial<Pick<Card, 'platinum' | 'achievement_percent'>>): boolean {
  if (card.stores.some(item => (item.playtime_forever ?? 0) > 0)) return false;
  return card.stores.some(showsPlay) || !!card.platinum || (card.achievement_percent ?? 0) > 0;
}
export const PLAYTIME_UNKNOWN = 'Playtime unknown';
export const PLAYTIME_UNKNOWN_HINT = "Sony's played list leaves out games last played long ago, so the hours are missing";
export function lastPlayed(card: Card): number {
  return Math.max(0, ...card.stores.map(item => (item.last_played_at ? Date.parse(item.last_played_at) || 0 : 0)));
}
export function formatHours(hours: number): string {
  return hours === 0 ? '' : hours < 10 ? `${hours.toFixed(1)}h` : `${Math.round(hours)}h`;
}
// "Steam", "Steam and GOG", "Steam, PlayStation and GOG".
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
    played: (a, b) => (hoursPlayed(b.card) ?? -1) - (hoursPlayed(a.card) ?? -1), // unknown playtime last
    // Played games newest first (ties by title), then the unplayed ones in the board order the sort is stable on.
    recent: (a, b) => {
      const [x, y] = [lastPlayed(a.card), lastPlayed(b.card)];
      return x === 0 && y === 0 ? 0 : y - x || a.card.game.name.localeCompare(b.card.game.name);
    },
    release: (a, b) => (b.card.game.release_date ?? '').localeCompare(a.card.game.release_date ?? ''),
    rating: (a, b) => (b.card.user_rating ?? -1) - (a.card.user_rating ?? -1),
    beat: (a, b) => (beatHours(a.card.game) ?? Infinity) - (beatHours(b.card.game) ?? Infinity) || a.card.game.name.localeCompare(b.card.game.name), // unknown last
  };
  return sort === 'manual' ? entries : [...entries].sort(by[sort]);
}
// Games worth suggesting for "what should I play next": the Playlist, else Owned, without the ones already done and the endless ones.
export function pickCandidates(columns: Column[]): { cards: Card[]; source: string } {
  const named = (name: string) => columns.find(column => column.name.trim().toLowerCase() === name);
  const playlist = named('playlist')?.cards ?? [];
  const fromPlaylist = playlist.length > 0;
  const pool = fromPlaylist ? playlist : named('owned')?.cards ?? [];
  return { cards: pool.filter(card => !isCompleted(card) && card.target !== 'endless'), source: fromPlaylist ? 'Playlist' : 'Owned games' };
}
// Games played most recently first (optionally only those played within `withinDays`), for the Home strip.
// Home's "Now playing" window: a game played within this many days shows there without being moved.
export const NOW_PLAYING_DAYS = 14;
// What Home shows: every card in the Playing status (manual) plus every card outside Wishlist played within the window
// (dynamic), each once. Games played in the window come first, newest play first; the rest (manual only) follow by
// their latest play, then the most recently added (highest id). Nothing here moves a card.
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
// Splits Home's list: games with an endless target (Dota 2, Factorio...) go to their own section, same order in each.
export function splitEndless<T extends Entry>(rows: T[]): { main: T[]; endless: T[] } {
  const isEndless = (row: T) => row.card.target === 'endless';
  return { main: rows.filter(row => !isEndless(row)), endless: rows.filter(isEndless) };
}
export function remembered(key: string): string | null {
  try { return window.localStorage.getItem(`gamestack.${key}`); } catch { return null; }
}
export function remember(key: string, value: string): void {
  try { window.localStorage.setItem(`gamestack.${key}`, value); } catch { /* storage blocked */ }
}
