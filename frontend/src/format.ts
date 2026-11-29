export const STORE_NAME: Record<string, string> = { steam: 'Steam', psn: 'PlayStation', gog: 'GOG' };

// IGDB covers come as t_thumb URLs; the bigger variants are the same path with another size.
export function coverUrl(url: string | null | undefined, size = 'cover_big'): string | undefined {
  return url?.replace(/t_thumb/, `t_${size}`);
}

export function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

// Whole days until an ISO timestamp (rounded up), or null when it is missing or not a date.
export function daysUntil(expiresAt: string | null | undefined, now = Date.now()): number | null {
  if (!expiresAt) return null;
  const days = Math.ceil((Date.parse(expiresAt) - now) / 86400000);
  return Number.isNaN(days) ? null : days;
}

// Browser prefs that belong to one library are keyed by the signed-in user, so people sharing a browser don't share them.
// Without accounts (no user) the plain key is kept, so the owner's local prefs carry on.
export const userKey = (key: string, userId?: number | null) => (userId == null ? key : `${key}.u${userId}`);
