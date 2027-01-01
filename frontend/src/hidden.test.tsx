import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Card, Column } from './api';

const DAY = 86400000;
const played = (days: number) => [{ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: 120, last_played_at: new Date(Date.now() - days * DAY).toISOString() }];
const card = (id: number, name: string, extra: Partial<Card> = {}): Card => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores: [], dlc: [], ...extra });

let columns: Column[];
let hidden: (Card & { column_id: number })[];
let calls: { method: string; url: string; body: any }[];

function setHidden(ids: number[], value: boolean) {
  for (const id of ids) {
    if (value) {
      const column = columns.find(c => c.cards.some(x => x.id === id))!;
      hidden = [...hidden, { ...column.cards.find(x => x.id === id)!, hidden: true, column_id: column.id }];
      column.cards = column.cards.filter(x => x.id !== id);
    } else {
      const { column_id, ...rest } = hidden.find(x => x.id === id)!;
      columns.find(c => c.id === column_id)!.cards.push({ ...rest, hidden: false });
      hidden = hidden.filter(x => x.id !== id);
    }
  }
}

beforeEach(() => {
  window.history.replaceState({}, '', '/library');
  window.localStorage.clear();
  calls = [];
  columns = [
    { id: 1, name: 'Playing', position: 1, cards: [card(1, 'Hades', { stores: played(1) })] },
    { id: 2, name: 'Owned', position: 2, cards: [card(2, 'Celeste'), card(3, 'Zelda')] },
  ];
  hidden = [{ ...card(9, 'Secret Game', { stores: played(1), hidden: true }), column_id: 1 }];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ method: init?.method ?? 'GET', url, body });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, hidden, syncing: [] }), { status: 200 });
    if (url === '/api/v1/cards/hidden' && init?.method === 'POST') { setHidden(body.card_ids, body.hidden); return new Response(JSON.stringify({ ok: true, hidden: body.hidden, card_ids: body.card_ids }), { status: 200 }); }
    const one = /^\/api\/v1\/cards\/(\d+)$/.exec(url);
    if (one && init?.method === 'PATCH' && body && 'hidden' in body) { setHidden([Number(one[1])], body.hidden); return new Response('{}', { status: 200 }); }
    if (url === '/api/v1/games/9') return new Response(JSON.stringify({ game: hidden[0]?.game ?? card(9, 'Secret Game').game, card: { id: 9, column_id: 1, notes: '', hidden: hidden.length > 0 }, stores: [], dlc: [] }), { status: 200 });
    if (url === '/api/v1/stats') return new Response(JSON.stringify({
      game_count: 3, column_counts: [{ id: 1, name: 'Playing', count: 1 }, { id: 2, name: 'Owned', count: 2 }], store_counts: { steam: 1, playstation: 0, gog: 0 },
      playtime: { total_minutes: 120, steam_minutes: 120, playstation_minutes: 0, played_games: 1 }, finished_count: 0, perfect_count: 0, backlog: { hours: 0, games: 0, unknown: 0 },
      ratings: { average: null, rated: 0, unrated: 3, distribution: [1, 2, 3, 4, 5].map(stars => ({ stars, count: 0 })) }, finished_by_year: [],
      achievements: { total: 0, unlocked: 0, by_month: [], rarest: [] }, top_played: [{ igdb_id: 1, name: 'Hades', cover_url: null, minutes: 120 }] }), { status: 200 });
    if (url === '/api/v1/activity' || url.startsWith('/api/v1/activity?')) return new Response(JSON.stringify({ days: 7, from: '2026-01-01', to: '2026-01-07', total_minutes: 0, by_day: [], games: [] }), { status: 200 });
    if (url === '/api/v1/integrations') return new Response(JSON.stringify({ igdb: { configured: true }, steam: { configured: false }, psn: { configured: false, online_id: null, expires_at: null } }), { status: 200 });
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

const tile = (name: string) => screen.getByRole('button', { name });

describe('Hidden games in the Library', () => {
  it('has a Hidden tab at the end with its count, and no hidden game in All or the status tabs', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    const tabs = screen.getAllByRole('tab').map(tab => tab.textContent);
    expect(tabs).toEqual(['All3', 'Playing1', 'Owned2', 'Hidden1']);
    expect(screen.getByText('Showing 3 of 3')).toBeTruthy();
    expect(screen.getByText('3 games across 2 statuses')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Secret Game' })).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: /^Playing/ }));
    expect(screen.queryByRole('button', { name: 'Secret Game' })).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: /^Hidden/ }));
    expect(tile('Secret Game')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Hades' })).toBeNull();
    expect(screen.getByText('Showing 1 of 1')).toBeTruthy();
  });

  it('does not offer to delete a status that holds only hidden games', async () => {
    columns = [{ ...columns[0], cards: [] }, columns[1]];
    window.history.replaceState({}, '', '/library?manage=statuses');
    render(<App />);
    expect((await screen.findByRole('button', { name: 'Delete Playing' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText('1 game, 1 hidden')).toBeTruthy();
  });

  it('shows no Hidden tab while nothing is hidden', async () => {
    hidden = [];
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.queryByRole('tab', { name: /^Hidden/ })).toBeNull();
  });

  it('unhides from the Hidden tab, back into its own status, and falls back to All when it was the last one', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('tab', { name: /^Hidden/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Unhide Secret Game' }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/cards/9' && c.method === 'PATCH' && c.body.hidden === false)).toBe(true));
    await waitFor(() => expect(screen.queryByRole('tab', { name: /^Hidden/ })).toBeNull());
    expect(await screen.findByRole('tab', { name: /^Playing\s*2$/ })).toBeTruthy();
    expect(tile('Secret Game')).toBeTruthy();
    expect(screen.getByText('Unhid Secret Game')).toBeTruthy();
  });

  it('hides from the Move menu and offers Undo', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('button', { name: 'Move Celeste' }));
    fireEvent.click(within(screen.getByRole('menu', { name: 'Move Celeste to' })).getByRole('menuitem', { name: 'Hide' }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/cards/2' && c.method === 'PATCH' && c.body.hidden === true)).toBe(true));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Celeste' })).toBeNull());
    expect(screen.getByRole('tab', { name: /^Hidden\s*2$/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Owned\s*1$/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(tile('Celeste')).toBeTruthy());
    expect(screen.getByRole('tab', { name: /^Hidden\s*1$/ })).toBeTruthy();
  });

  it('hides several selected games in one request', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Zelda'));
    fireEvent.click(within(screen.getByRole('region', { name: 'Selection' })).getByRole('button', { name: 'Hide' }));
    await waitFor(() => expect(calls.find(c => c.url === '/api/v1/cards/hidden')?.body).toEqual({ card_ids: [2, 3], hidden: true }));
    await waitFor(() => expect(screen.getByRole('tab', { name: /^Hidden\s*3$/ })).toBeTruthy());
    expect(screen.getByRole('tab', { name: /^Owned\s*0$/ })).toBeTruthy();
  });

  it('unhides several selected games from the Hidden tab', async () => {
    setHidden([2, 3], true);
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('tab', { name: /^Hidden/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    fireEvent.click(tile('Celeste'));
    fireEvent.click(tile('Secret Game'));
    fireEvent.click(within(screen.getByRole('region', { name: 'Selection' })).getByRole('button', { name: 'Unhide' }));
    await waitFor(() => expect(calls.find(c => c.url === '/api/v1/cards/hidden')?.body).toEqual({ card_ids: [9, 2], hidden: false }));
  });

  it('keeps search and filters working in the Hidden tab, with counts', async () => {
    hidden = [...hidden, { ...card(10, 'Another Hidden'), column_id: 2 }];
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('tab', { name: /^Hidden/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Find a game' }), { target: { value: 'another' } });
    expect(screen.getByText('Showing 1 of 1')).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Hidden\s*1$/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^All\s*0$/ })).toBeTruthy();
  });

  it('opens a hidden game with a Hidden note and an Unhide button', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('tab', { name: /^Hidden/ }));
    fireEvent.click(tile('Secret Game'));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/^Hidden:/)).toBeTruthy();
    expect(within(dialog).queryByRole('button', { name: 'Hide' })).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Unhide' }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/cards/9' && c.body?.hidden === false)).toBe(true));
  });

  it('offers Hide in a visible game dialog', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByText(/^Hidden:/)).toBeNull();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Hide' }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/cards/1' && c.body?.hidden === true)).toBe(true));
  });
});

describe('Hidden games on the game page', () => {
  it('shows the note and Unhide when opened directly', async () => {
    window.history.replaceState({}, '', '/games/9');
    render(<App />);
    expect(await screen.findByText(/^Hidden:/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Unhide' }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/cards/9' && c.body?.hidden === false)).toBe(true));
    await waitFor(() => expect(screen.queryByText(/^Hidden:/)).toBeNull());
  });
});

describe('Hidden games elsewhere', () => {
  it('stay off Home even when played today or in Playing', async () => {
    window.history.replaceState({}, '', '/');
    render(<App />);
    const grid = await screen.findByLabelText('Now playing', { selector: '.tile-grid' });
    expect(within(grid).getAllByRole('article').map(t => t.querySelector('.tile-name')?.textContent)).toEqual(['Hades']);
    expect(screen.getByText('1 game')).toBeTruthy();
  });

  it('are never fetched by Stats, which shows only what the server counted', async () => {
    window.history.replaceState({}, '', '/stats');
    render(<App />);
    expect(await screen.findByText('Hades')).toBeTruthy();
    expect(screen.queryByText('Secret Game')).toBeNull();
    expect(calls.some(c => c.url === '/api/v1/board')).toBe(false);
  });
});
