import { api, ApiError, BulkPrevious } from './api';

export const BULK_BATCH = 500;

export function chunks<T>(items: T[], size: number): T[][] {
  const result: T[][] = [];
  for (let start = 0; start < items.length; start += size) result.push(items.slice(start, start + size));
  return result;
}

export async function putBack(cardId: number, columnId: number, before: number | null): Promise<void> {
  try { await api.moveCard(cardId, columnId, before, false); }
  catch (e) {
    if (before == null || !(e instanceof ApiError) || e.status !== 400) throw e;
    await api.moveCard(cardId, columnId, null, false);
  }
}

export async function restorePlaces(items: BulkPrevious[]): Promise<void> {
  for (const item of [...items].sort((a, b) => b.position - a.position)) await putBack(item.card_id, item.column_id, item.before_card_id);
}
