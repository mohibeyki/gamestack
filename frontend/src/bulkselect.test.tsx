import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Card, Column } from './api';

const card = (id: number, name: string): Card => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores: [], dlc: [] });
let columns: Column[];
let calls: { method: string; url: string; body: any }[];
let failBulk: boolean;

const take = (id: number) => columns.flatMap(c => c.cards).find(c => c.id === id)!;
function relocate(ids: number[], target: number, before: number | null = null) {
  const moved = ids.map(take);
  columns = columns.map(column => {
    const rest = column.cards.filter(c => !ids.includes(c.id));
    if (column.id !== target) return { ...column, cards: rest };
    const at = before == null ? -1 : rest.findIndex(c => c.id === before);
    return { ...column, cards: at < 0 ? [...rest, ...moved] : [...rest.slice(0, at), ...moved, ...rest.slice(at)] };
  });
}
const names = (columnId: number) => columns.find(c => c.id === columnId)!.cards.map(c => c.game.name);
const tile = (name: string) => screen.getByRole('button', { name });

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.clear();
  window.localStorage.setItem('gamestack.profile', '1');
  calls = [];
  failBulk = false;
  columns = [
    { id: 1, name: 'Playing', position: 1, cards: [card(1, 'Hades')] },
    { id: 2, name: 'Owned', position: 2, cards: [card(2, 'Celeste'), card(3, 'Zelda'), card(4, 'Dishonored')] },
    { id: 3, name: 'Wishlist', position: 3, cards: [card(5, 'Cyberpunk'), card(6, 'Hollow Knight')] },
  ];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ method: init?.method ?? 'GET', url, body });
    if (url === '/api/v1/profiles') return new Response(JSON.stringify({ profiles: [{ id: 1, name: 'Sam' }] }), { status: 200 });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, syncing: [] }), { status: 200 });
    if (url === '/api/v1/cards/move') {
      if (failBulk) return new Response(JSON.stringify({ detail: 'Card not found' }), { status: 404 });
      if (body.card_ids.length > 500) return new Response(JSON.stringify({ detail: [{ type: 'too_long', loc: ['body', 'card_ids'], msg: 'List should have at most 500 items after validation, not 501' }] }), { status: 422 });
      const previous = body.card_ids.map((id: number) => {
        const column = columns.find(c => c.cards.some(x => x.id === id))!;
        const index = column.cards.findIndex(x => x.id === id);
        return { card_id: id, column_id: column.id, position: (index + 1) * 1024, before_card_id: column.cards[index + 1]?.id ?? null };
      });
      relocate(body.card_ids, body.target_column_id);
      return new Response(JSON.stringify({ ok: true, column_id: body.target_column_id, previous, cards: [] }), { status: 200 });
    }
    if (url === '/api/v1/cards/delete' || (init?.method === 'DELETE' && /^\/api\/v1\/cards\/\d+$/.test(url))) {
      const ids: number[] = body ? body.card_ids : [Number(url.split('/').pop())];
      columns = columns.map(c => ({ ...c, cards: c.cards.filter(x => !ids.includes(x.id)) }));
      return new Response(null, { status: 204 });
    }
    if (url === '/api/v1/games' && init?.method === 'POST') {
      const column = columns.find(c => c.id === body.column_id)!;
      const id = 100 + body.igdb_id;
      column.cards = [...column.cards, card(id, `Re-added ${body.igdb_id}`)];
      column.cards[column.cards.length - 1].igdb_id = body.igdb_id;
      column.cards[column.cards.length - 1].game.igdb_id = body.igdb_id;
      return new Response(JSON.stringify({ game: {}, card_id: id, is_dlc: false }), { status: 201 });
    }
    const single = url.match(/^\/api\/v1\/cards\/(\d+)\/move$/);
    if (single) { relocate([Number(single[1])], body.target_column_id, body.before_card_id); return new Response('{}', { status: 200 }); }
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

async function open() {
  render(<App />);
  await screen.findByRole('button', { name: 'Hades' });
}
const bar = () => screen.getByRole('region', { name: 'Selection' });
const chooseTarget = (name: string) => {
  fireEvent.click(within(bar()).getByRole('button', { name: /Move to/ }));
  fireEvent.click(within(screen.getByRole('menu', { name: 'Move selected games to' })).getByRole('menuitem', { name }));
};

describe('Bulk select and move', () => {
  it('Select mode toggles covers instead of opening them and counts the selection', async () => {
    await open();
    expect(screen.queryByRole('region', { name: 'Selection' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    expect(within(bar()).getByText('0 selected')).toBeTruthy();
    expect((within(bar()).getByRole('button', { name: /Move to/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Zelda'));
    expect(within(bar()).getByText('2 selected')).toBeTruthy();
    expect(tile('Celeste').getAttribute('aria-pressed')).toBe('true');
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(tile('Celeste'));
    expect(within(bar()).getByText('1 selected')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Move Hades' })).toBeNull(); // the per-cover Move button is hidden
  });

  it('Cmd-click starts selecting and Shift-click selects a range', async () => {
    await open();
    fireEvent.click(tile('Celeste'), { metaKey: true });
    expect(within(bar()).getByText('1 selected')).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(tile('Cyberpunk'), { shiftKey: true });
    // Celeste, Zelda, Dishonored, Cyberpunk
    expect(within(bar()).getByText('4 selected')).toBeTruthy();
    expect(tile('Hades').getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(tile('Zelda'), { ctrlKey: true });
    expect(within(bar()).getByText('3 selected')).toBeTruthy();
  });

  it('a plain click still opens a game when not selecting, and Shift alone does not start a selection', async () => {
    await open();
    fireEvent.click(tile('Hades'), { shiftKey: true });
    expect(screen.queryByRole('region', { name: 'Selection' })).toBeNull();
    expect(screen.getByRole('dialog', { name: 'Hades' })).toBeTruthy();
  });

  it('moves the selection in library order with one request and offers Undo', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Cyberpunk')); // picked first, but the library order wins
    fireEvent.click(tile('Zelda'));
    chooseTarget('Playing');
    expect(await screen.findByText('Moved 2 games to Playing')).toBeTruthy();
    expect(calls.filter(c => c.url === '/api/v1/cards/move')).toEqual([{ method: 'POST', url: '/api/v1/cards/move', body: { card_ids: [3, 5], target_column_id: 1 } }]);
    expect(names(1)).toEqual(['Hades', 'Zelda', 'Cyberpunk']);
    expect(screen.queryByRole('region', { name: 'Selection' })).toBeNull(); // selection ends after the move
  });

  it('Undo puts every game back in its old status and place', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Dishonored'));
    fireEvent.click(tile('Hollow Knight'));
    chooseTarget('Playing');
    await screen.findByText('Moved 3 games to Playing');
    expect(names(2)).toEqual(['Zelda']);
    calls = [];
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(calls.filter(c => /\/cards\/\d+\/move/.test(c.url))).toHaveLength(3));
    expect(calls.filter(c => /\/cards\/\d+\/move/.test(c.url)).map(c => [c.url, c.body])).toEqual([
      ['/api/v1/cards/4/move', { target_column_id: 2, before_card_id: null }],
      ['/api/v1/cards/6/move', { target_column_id: 3, before_card_id: null }],
      ['/api/v1/cards/2/move', { target_column_id: 2, before_card_id: 3 }],
    ]);
    await waitFor(() => expect(names(2)).toEqual(['Celeste', 'Zelda', 'Dishonored']));
    expect(names(1)).toEqual(['Hades']);
    expect(names(3)).toEqual(['Cyberpunk', 'Hollow Knight']);
  });

  it('leaves out games that are already in the target', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Hades'));
    chooseTarget('Owned');
    await screen.findByText('Moved 1 game to Owned');
    expect(calls.find(c => c.url === '/api/v1/cards/move')?.body.card_ids).toEqual([1]);
  });

  it('says so when nothing needs to move', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    chooseTarget('Owned');
    expect(await screen.findByText('The selected games are already in Owned.')).toBeTruthy();
    expect(calls.some(c => c.url === '/api/v1/cards/move')).toBe(false);
    expect(within(bar()).getByText('1 selected')).toBeTruthy();
  });

  it('shows the error and keeps the selection when the server refuses', async () => {
    failBulk = true;
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    chooseTarget('Playing');
    expect(await screen.findByText('Card not found')).toBeTruthy();
    expect(within(bar()).getByText('1 selected')).toBeTruthy();
    expect(names(2)).toEqual(['Celeste', 'Zelda', 'Dishonored']);
    expect(screen.queryByText(/^Moved /)).toBeNull();
  });

  it('Clear empties the selection, Done and Escape leave select mode', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Zelda'));
    fireEvent.click(within(bar()).getByRole('button', { name: 'Clear' }));
    expect(within(bar()).getByText('0 selected')).toBeTruthy();
    fireEvent.click(tile('Celeste'));
    fireEvent.click(within(bar()).getByRole('button', { name: 'Done' }));
    expect(screen.queryByRole('region', { name: 'Selection' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Move Hades' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('region', { name: 'Selection' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    expect(within(bar()).getByText('0 selected')).toBeTruthy(); // the earlier selection was dropped
  });

  it('Escape closes the Move to menu first and only then leaves select mode', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(within(bar()).getByRole('button', { name: /Move to/ }));
    expect(screen.getByRole('menu', { name: 'Move selected games to' })).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('menu', { name: 'Move selected games to' })).toBeNull();
    expect(within(bar()).getByText('1 selected')).toBeTruthy();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('region', { name: 'Selection' })).toBeNull();
  });

  it('moves more than 500 games in batches of 500 and undoes them all', async () => {
    columns = [
      { id: 1, name: 'Playing', position: 1, cards: [] },
      { id: 2, name: 'Owned', position: 2, cards: Array.from({ length: 501 }, (_, i) => card(1000 + i, `Game ${String(i).padStart(3, '0')}`)) },
    ];
    await act(async () => { render(<App />); });
    await screen.findByRole('button', { name: 'Game 000' });
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    for (let i = 0; i < 9 && screen.queryByRole('button', { name: /^Show \d+ more/ }); i++) fireEvent.click(screen.getByRole('button', { name: /^Show \d+ more/ }));
    fireEvent.click(tile('Game 000'));
    fireEvent.click(tile('Game 500'), { shiftKey: true });
    expect(within(bar()).getByText('501 selected')).toBeTruthy();
    chooseTarget('Playing');
    expect(await screen.findByText('Moved 501 games to Playing', {}, { timeout: 5000 })).toBeTruthy();
    expect(calls.filter(c => c.url === '/api/v1/cards/move').map(c => c.body.card_ids.length)).toEqual([500, 1]);
    expect(columns[0].cards).toHaveLength(501);
    calls = [];
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(columns[1].cards).toHaveLength(501), { timeout: 20000 });
    expect(columns[1].cards.map(c => c.game.name).slice(0, 2)).toEqual(['Game 000', 'Game 001']);
    expect(columns[1].cards[500].game.name).toBe('Game 500');
  }, 30000);

  it('removes the selected games after a confirmation and Undo adds them back in their places', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Zelda'));
    fireEvent.click(within(bar()).getByRole('button', { name: /Remove from library/ }));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('2 games'));
    await screen.findByText('Removed 2 games from your library');
    expect(calls.find(c => c.url === '/api/v1/cards/delete')!.body).toEqual({ card_ids: [2, 3] });
    expect(names(2)).toEqual(['Dishonored']);
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(names(2)).toEqual(['Re-added 2', 'Re-added 3', 'Dishonored']));
    const adds = calls.filter(c => c.method === 'POST' && c.url === '/api/v1/games').map(c => c.body);
    expect(adds).toEqual([{ igdb_id: 3, column_id: 2 }, { igdb_id: 2, column_id: 2 }]);
    confirm.mockRestore();
  });

  it('Undo keeps going when one game cannot be added back and re-adds into the default status when the old one is gone', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Cyberpunk'));
    fireEvent.click(within(bar()).getByRole('button', { name: /Remove from library/ }));
    await screen.findByText('Removed 2 games from your library');
    const real = globalThis.fetch;
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      if (url === '/api/v1/games' && init?.method === 'POST') {
        if (body.igdb_id === 2 && body.column_id != null) return new Response(JSON.stringify({ detail: 'Choose a valid board column' }), { status: 400 });
        if (body.igdb_id === 2) {
          calls.push({ method: 'POST', url, body });
          columns.find(c => c.id === 2)!.cards.push({ ...card(102, 'Re-added 2'), igdb_id: 2 });
          return new Response(JSON.stringify({ game: {}, card_id: 102, is_dlc: false }), { status: 201 });
        }
        if (body.igdb_id === 5) return new Response(JSON.stringify({ detail: 'IGDB is down' }), { status: 502 });
      }
      return real(url, init);
    }));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await screen.findByText(/1 of 2 games could not be added back: IGDB is down/);
    const adds = calls.filter(c => c.method === 'POST' && c.url === '/api/v1/games').map(c => c.body);
    expect(adds).toContainEqual({ igdb_id: 2 });
    expect(names(2)).toContain('Re-added 2');
    confirm.mockRestore();
  });

  it('removes nothing when the confirmation is declined, and removes one game from its dialog', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    await open();
    fireEvent.click(tile('Hades'));
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Hades' })).getByRole('button', { name: /Remove from library/ }));
    expect(calls.some(c => c.method === 'DELETE')).toBe(false);
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Hades' })).getByRole('button', { name: /Remove from library/ }));
    await screen.findByText('Removed Hades from your library');
    expect(calls.find(c => c.method === 'DELETE')!.url).toBe('/api/v1/cards/1');
    expect(screen.queryByRole('dialog')).toBeNull();
    confirm.mockRestore();
  });

  it('saves unsaved edits in the dialog before removing the game, and not when nothing changed', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await open();
    fireEvent.click(tile('Hades'));
    const dialog = () => screen.getByRole('dialog', { name: 'Hades' });
    fireEvent.change(within(dialog()).getByLabelText('Notes'), { target: { value: 'loved it' } });
    fireEvent.click(within(dialog()).getByRole('button', { name: /Remove from library/ }));
    await screen.findByText('Removed Hades from your library');
    const order = calls.filter(c => c.method === 'PATCH' || c.method === 'DELETE');
    expect(order.map(c => c.method)).toEqual(['PATCH', 'DELETE']);
    expect(order[0].url).toBe('/api/v1/cards/1');
    expect(order[0].body).toMatchObject({ notes: 'loved it' });
    calls.length = 0;
    fireEvent.click(tile('Celeste'));
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Celeste' })).getByRole('button', { name: /Remove from library/ }));
    await screen.findByText('Removed Celeste from your library');
    expect(calls.some(c => c.method === 'PATCH')).toBe(false);
    confirm.mockRestore();
  });

  it('puts the toast and the selection bar in the same fixed stack, so the toast never overlaps the bar', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /^Select/ }));
    fireEvent.click(tile('Celeste'));
    expect(bar().parentElement!.className).toBe('float-stack');
    fireEvent.click(within(bar()).getByRole('button', { name: /Move to/ }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Wishlist' }));
    const toast = (await screen.findByText(/^Moved/)).closest('.toast')!;
    expect(toast.parentElement!.className).toBe('float-stack');
  });
});
