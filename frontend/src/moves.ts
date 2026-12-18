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

export async function restorePlaces(items: BulkPrevious[]): Promise<number[]> {
  const restored: number[] = [];
  for (const item of [...items].sort((a, b) => b.position - a.position)) {
    try { await putBack(item.card_id, item.column_id, item.before_card_id); restored.push(item.card_id); }
    catch (e) { if (!(e instanceof ApiError) || e.status !== 404) throw e; }
  }
  return restored;
}

export async function undoMoves(batches: BulkPrevious[][], stampedIds: number[]): Promise<void> {
  const restored = new Set<number>();
  for (const batch of [...batches].reverse()) for (const id of await restorePlaces(batch)) restored.add(id);
  for (const ids of chunks(stampedIds.filter(id => restored.has(id)), BULK_BATCH)) await api.clearFinishDates(ids);
}
