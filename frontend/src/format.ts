export const STORE_NAME: Record<string, string> = { steam: 'Steam', psn: 'PlayStation', gog: 'GOG', nintendo: 'Nintendo', xbox: 'Xbox' };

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

// A PlayStation sign-in worth a note: it has expired or expires within two weeks; null otherwise.
export function expiryHint(expiresAt?: string | null): string | null {
  const days = daysUntil(expiresAt);
  if (days == null || days > 14) return null;
  return days <= 0 ? 'Sign-in has expired' : `Sign-in expires in ${days} day${days === 1 ? '' : 's'}`;
}

// Browser prefs that belong to one library are keyed by the signed-in user, so people sharing a browser don't share them.
// Without accounts (no user) the plain key is kept, so the owner's local prefs carry on.
export const userKey = (key: string, userId?: number | null) => (userId == null ? key : `${key}.u${userId}`);

// "today", "yesterday", "3 days ago", "2 weeks ago", "5 months ago" for a time in the past (milliseconds since the epoch).
export function timeAgo(time: number, now = Date.now()): string {
  const days = Math.floor((now - time) / 86400000);
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 14) return `${days} days ago`;
  if (days < 60) return `${Math.floor(days / 7)} weeks ago`;
  if (days < 730) return `${Math.floor(days / 30)} months ago`;
  return `${Math.floor(days / 365)} years ago`;
}

// "just now", "5 minutes ago", "2 hours ago", then the day-based wording of timeAgo.
export function syncedAgo(time: number, now = Date.now()): string {
  const minutes = Math.floor((now - time) / 60000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} ${minutes === 1 ? 'minute' : 'minutes'} ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? `${hours} ${hours === 1 ? 'hour' : 'hours'} ago` : timeAgo(time, now);
}
