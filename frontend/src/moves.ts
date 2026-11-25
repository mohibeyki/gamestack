import { api, ApiError, BulkPrevious } from './api';

// The server accepts at most 500 cards per bulk request.
export const BULK_BATCH = 500;

export function chunks<T>(items: T[], size: number): T[][] {
  const result: T[][] = [];
  for (let start = 0; start < items.length; start += size) result.push(items.slice(start, start + size));
  return result;
}

// Puts a card back in a status before another card. The server answers 400 when that card is no longer in the
// status (it moved or was removed meanwhile): then the card goes to the end instead.
export async function putBack(cardId: number, columnId: number, before: number | null): Promise<void> {
  try { await api.moveCard(cardId, columnId, before); }
  catch (e) {
    if (before == null || !(e instanceof ApiError) || e.status !== 400) throw e;
    await api.moveCard(cardId, columnId, null);
  }
}

// Undoes one move: highest old position first, so the card that followed each one is already back.
export async function restorePlaces(items: BulkPrevious[]): Promise<void> {
  for (const item of [...items].sort((a, b) => b.position - a.position)) await putBack(item.card_id, item.column_id, item.before_card_id);
}
