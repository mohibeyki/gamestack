import type { GameSummary } from './api';

export const SHORT_HOURS = 10; // "Short" games take less than this to beat

// The one estimate used for sorting, filtering and picking: the main story, else the rushed or full time. Null when unknown.
export function beatHours(game: GameSummary): number | null {
  const ttb = game.time_to_beat;
  return ttb ? ttb.normally ?? ttb.hastily ?? ttb.completely ?? null : null;
}

export function isShort(game: GameSummary): boolean {
  const hours = beatHours(game);
  return hours != null && hours < SHORT_HOURS;
}

function hours(value: number): string {
  return value < 10 ? String(Math.round(value * 10) / 10) : String(Math.round(value));
}

// "~12 h main · 20 h complete"; empty when IGDB has no figure.
export function timeToBeatText(game: GameSummary): string {
  const ttb = game.time_to_beat;
  if (!ttb) return '';
  const parts: string[] = [];
  if (ttb.normally != null) parts.push(`~${hours(ttb.normally)} h main`);
  else if (ttb.hastily != null) parts.push(`~${hours(ttb.hastily)} h rushed`);
  if (ttb.completely != null) parts.push(`${hours(ttb.completely)} h complete`);
  return parts.join(' · ');
}
