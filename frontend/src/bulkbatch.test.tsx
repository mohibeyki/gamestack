import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Card, Column } from './api';

// The server takes at most 500 cards per move request. The batch size is shrunk here so a handful of cards
// exercises the batching and the undo of every batch, instead of rendering and moving 501 of them.
vi.mock('./moves', async importOriginal => ({ ...(await importOriginal<typeof import('./moves')>()), BULK_BATCH: 2 }));

const card = (id: number, name: string): Card => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores: [], dlc: [] });
let columns: Column[];
let calls: { url: string; body: any }[];

function relocate(ids: number[], target: number, before: number | null = null) {
  const moved = ids.map(id => columns.flatMap(c => c.cards).find(c => c.id === id)!);
  columns = columns.map(column => {
    const rest = column.cards.filter(c => !ids.includes(c.id));
    if (column.id !== target) return { ...column, cards: rest };
    const at = before == null ? -1 : rest.findIndex(c => c.id === before);
    return { ...column, cards: at < 0 ? [...rest, ...moved] : [...rest.slice(0, at), ...moved, ...rest.slice(at)] };
  });
}
const names = (columnId: number) => columns.find(c => c.id === columnId)!.cards.map(c => c.game.name);

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.clear();
  window.localStorage.setItem('gamestack.profile', '1');
  calls = [];
  columns = [
    { id: 1, name: 'Playing', position: 1, cards: [] },
    { id: 2, name: 'Owned', position: 2, cards: [card(1, 'Alpha'), card(2, 'Beta'), card(3, 'Gamma')] },
  ];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ url, body });
    if (url === '/api/v1/profiles') return new Response(JSON.stringify({ profiles: [{ id: 1, name: 'Sam' }] }), { status: 200 });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, syncing: [] }), { status: 200 });
    if (url === '/api/v1/cards/move') {
      if (body.card_ids.length > 2) return new Response(JSON.stringify({ detail: 'Too many cards' }), { status: 422 });
      const previous = body.card_ids.map((id: number) => {
        const column = columns.find(c => c.cards.some(x => x.id === id))!;
        const index = column.cards.findIndex(x => x.id === id);
        return { card_id: id, column_id: column.id, position: (index + 1) * 1024, before_card_id: column.cards[index + 1]?.id ?? null };
      });
      relocate(body.card_ids, body.target_column_id);
      return new Response(JSON.stringify({ ok: true, column_id: body.target_column_id, previous, cards: [] }), { status: 200 });
    }
    const single = url.match(/^\/api\/v1\/cards\/(\d+)\/move$/);
    if (single) { relocate([Number(single[1])], body.target_column_id, body.before_card_id); return new Response('{}', { status: 200 }); }
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Bulk move in batches', () => {
  it('splits a big selection into requests of at most one batch and undoes every batch', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Alpha' });
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Alpha' }));
    fireEvent.click(screen.getByRole('button', { name: 'Gamma' }), { shiftKey: true });
    const bar = screen.getByRole('region', { name: 'Selection' });
    expect(within(bar).getByText('3 selected')).toBeTruthy();
    fireEvent.click(within(bar).getByRole('button', { name: /Move to/ }));
    fireEvent.click(within(screen.getByRole('menu', { name: 'Move selected games to' })).getByRole('menuitem', { name: 'Playing' }));
    expect(await screen.findByText('Moved 3 games to Playing')).toBeTruthy();
    expect(calls.filter(c => c.url === '/api/v1/cards/move').map(c => c.body.card_ids.length)).toEqual([2, 1]);
    expect(names(1)).toEqual(['Alpha', 'Beta', 'Gamma']);
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(names(2)).toEqual(['Alpha', 'Beta', 'Gamma']));
    expect(names(1)).toEqual([]);
  });
});
