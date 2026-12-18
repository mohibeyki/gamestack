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

const PASS_THROUGH_STATUSES = [401, 403];

export async function restorePlaces(items: BulkPrevious[]): Promise<{ restored: number[]; failed: number }> {
  const restored: number[] = [];
  let failed = 0;
  for (const item of [...items].sort((a, b) => b.position - a.position)) {
    try { await putBack(item.card_id, item.column_id, item.before_card_id); restored.push(item.card_id); }
    catch (e) {
      if (!(e instanceof ApiError) || PASS_THROUGH_STATUSES.includes(e.status)) throw e;
      failed += 1;
    }
  }
  return { restored, failed };
}

export async function undoMoves(batches: BulkPrevious[][], stampedIds: number[]): Promise<void> {
  const restored = new Set<number>();
  let total = 0;
  let failed = 0;
  let stop: unknown;
  try {
    for (const batch of [...batches].reverse()) {
      total += batch.length;
      const result = await restorePlaces(batch);
      result.restored.forEach(id => restored.add(id));
      failed += result.failed;
    }
  } catch (e) { stop = e; }
  try {
    for (const ids of chunks(stampedIds.filter(id => restored.has(id)), BULK_BATCH)) await api.clearFinishDates(ids);
  } catch (e) { stop ??= e; }
  if (stop) throw stop;
  if (failed > 0) throw new Error(`${failed} of ${total} ${total === 1 ? 'game' : 'games'} couldn't be put back.`);
}
