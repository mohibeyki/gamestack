import type { GameSummary } from './api';

export const SHORT_HOURS = 10;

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

export function timeToBeatText(game: GameSummary): string {
  const ttb = game.time_to_beat;
  if (!ttb) return '';
  const parts: string[] = [];
  if (ttb.normally != null) parts.push(`~${hours(ttb.normally)} h main`);
  else if (ttb.hastily != null) parts.push(`~${hours(ttb.hastily)} h rushed`);
  if (ttb.completely != null) parts.push(`${hours(ttb.completely)} h complete`);
  return parts.join(' · ');
}
