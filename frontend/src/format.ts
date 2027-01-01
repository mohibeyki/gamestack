import type { SteamPrice } from './api';
export const STORE_NAME: Record<string, string> = { steam: 'Steam', psn: 'PlayStation', gog: 'GOG', nintendo: 'Nintendo', xbox: 'Xbox' };

export function coverUrl(url: string | null | undefined, size = 'cover_big'): string | undefined {
  return url?.replace(/t_thumb/, `t_${size}`);
}

export function errorText(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

export const shortDay = (iso: string) => new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });

export const discountLabel = (percent: number) => `-${percent}%`;

export const livePrice = (price: SteamPrice, now = Date.now()): SteamPrice => price.ends_at && Date.parse(price.ends_at) <= now
  ? { ...price, original: null, discount_pct: 0, ends_at: null, on_sale: false, lowest_seen: false } : price;

export function daysUntil(expiresAt: string | null | undefined, now = Date.now()): number | null {
  if (!expiresAt) return null;
  const days = Math.ceil((Date.parse(expiresAt) - now) / 86400000);
  return Number.isNaN(days) ? null : days;
}

export function expiryHint(expiresAt?: string | null): string | null {
  const days = daysUntil(expiresAt);
  if (days == null || days > 14) return null;
  return days <= 0 ? 'Sign-in has expired' : `Sign-in expires in ${days} day${days === 1 ? '' : 's'}`;
}

export const userKey = (key: string, userId?: number | null) => (userId == null ? key : `${key}.u${userId}`);

export function timeAgo(time: number, now = Date.now()): string {
  const days = Math.floor((now - time) / 86400000);
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 14) return `${days} days ago`;
  if (days < 60) return `${Math.floor(days / 7)} weeks ago`;
  if (days < 730) return `${Math.floor(days / 30)} months ago`;
  return `${Math.floor(days / 365)} years ago`;
}

export function syncedAgo(time: number, now = Date.now()): string {
  const minutes = Math.floor((now - time) / 60000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} ${minutes === 1 ? 'minute' : 'minutes'} ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? `${hours} ${hours === 1 ? 'hour' : 'hours'} ago` : timeAgo(time, now);
}
