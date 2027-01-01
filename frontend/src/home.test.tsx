import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Card, Column } from './api';
import { timeAgo } from './format';

const DAY = 86400000;
const ago = (days: number) => new Date(Date.now() - days * DAY).toISOString();
function card(id: number, name: string, playedDaysAgo: number | null, extra: Partial<Card> = {}): Card {
  return {
    id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, dlc: [], game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' },
    stores: [{ platform: 'Steam', app_id: String(id), title: name, playtime_forever: playedDaysAgo == null ? 0 : 120, last_played_at: playedDaysAgo == null ? null : ago(playedDaysAgo) }], ...extra,
  };
}

let columns: Column[];
let calls: { url: string; init?: RequestInit }[];
let queue: number[];
let outNow: number[];
let playNext: number[] | null;
let psn: { configured: boolean; online_id: string | null; expires_at: string | null; needs_reconnect?: boolean };

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.clear();
  calls = [];
  queue = [];
  outNow = [];
  playNext = [];
  psn = { configured: true, online_id: 'sam_ps', expires_at: new Date(Date.now() + 40 * DAY).toISOString() };
  columns = [
    { id: 0, name: 'Wishlist', position: 0, cards: [card(20, 'Wished And Played', 2)] },
    { id: 1, name: 'Owned', position: 1, cards: [card(1, 'Recent Owned', 3), card(2, 'Ancient Owned', 40), card(3, 'Unplayed Owned', null), card(8, 'Just Inside', 13.9), card(9, 'Just Outside', 14.1)] },
    { id: 2, name: 'Playing', position: 2, cards: [card(4, 'Older Game', 10), card(5, 'Newest Game', 0.5, { platinum: true }), card(6, 'Halfway', 5, { achievement_percent: 50 }),
      card(10, 'Never Played', null), card(11, 'Stale Pinned', 30)] },
    { id: 3, name: 'Finished', position: 3, cards: [card(7, 'Done Lately', 1)] },
  ];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, syncing: [] }), { status: 200 });
    if (url === '/api/v1/up-next') {
      if (init?.method === 'PUT') queue = (JSON.parse(String(init.body)) as { card_ids: number[] }).card_ids;
      const all = columns.flatMap(column => column.cards);
      return new Response(JSON.stringify({ cards: queue.map(id => all.find(item => item.id === id)) }), { status: 200 });
    }
    if (url.startsWith('/api/v1/play-next')) return playNext == null ? new Response('{}', { status: 500 })
      : new Response(JSON.stringify({ options: playNext.map(id => ({ card_id: id, name: `Pick ${id}`, reason: `Reason ${id}.` })) }), { status: 200 });
    if (url.startsWith('/api/v1/out-now')) return new Response(JSON.stringify({ cards: columns.flatMap(column => column.cards).filter(item => outNow.includes(item.id)) }), { status: 200 });
    if (url === '/api/v1/integrations') return new Response(JSON.stringify({ igdb: { configured: true }, steam: { configured: false }, psn }), { status: 200 });
    if (url.endsWith('/move')) return new Response(JSON.stringify({ finish_date_set: [] }), { status: 200 });
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

const names = (grid: HTMLElement) => within(grid).getAllByRole('article').map(tile => tile.querySelector('.tile-name')?.textContent);
const firstPage = async () => { render(<App />); return screen.findByLabelText('Now playing', { selector: '.tile-grid' }); };
const home = async () => { const grid = await firstPage(); const more = screen.queryByRole('button', { name: /^Show all/ }); if (more) fireEvent.click(more); return grid; };

describe('Home', () => {
  it('lists Out now below Up Next, hides it when empty, and opens the game', async () => {
    await home();
    expect(screen.queryByRole('region', { name: 'Out now' })).toBeNull();
    cleanup();
    queue = [1];
    outNow = [20];
    await home();
    const section = await screen.findByRole('region', { name: 'Out now' });
    expect(screen.getByRole('region', { name: 'Up Next' }).compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(calls.some(call => /^\/api\/v1\/out-now\?today=\d{4}-\d{2}-\d{2}$/.test(call.url))).toBe(true);
    fireEvent.click(within(section).getByText('Wished And Played'));
    expect(await screen.findByRole('dialog')).toBeTruthy();
  });

  it('shows three suggestions and hides the section when there are none or the request fails', async () => {
    for (const none of [[], null]) {
      playNext = none;
      await home();
      expect(screen.queryByRole('region', { name: 'What to play next' })).toBeNull();
      cleanup();
    }
    playNext = [1, 999, 2, 3, 8];
    await home();
    const section = await screen.findByRole('region', { name: 'What to play next' });
    expect(within(section).getAllByRole('listitem').map(row => row.textContent)).toEqual(['Pick 1Reason 1.', 'Pick 2Reason 2.', 'Pick 3Reason 3.']);
    expect(within(section).getByRole('link', { name: 'More options' }).getAttribute('href')).toBe('/play-next');
    fireEvent.click(within(section).getByText('Reason 1.'));
    expect(await screen.findByRole('dialog', { name: 'Recent Owned' })).toBeTruthy();
  });

  it('hides Up Next when empty and reorders and unpins from the section', async () => {
    await home();
    expect(screen.queryByRole('region', { name: 'Up Next' })).toBeNull();
    cleanup();
    queue = [1, 2, 3];
    await home();
    const section = await screen.findByRole('region', { name: 'Up Next' });
    const order = () => within(section).getAllByRole('listitem').map(row => row.textContent);
    expect(order()).toEqual(['Recent Owned', 'Ancient Owned', 'Unplayed Owned']);
    fireEvent.click(within(section).getByLabelText('Move Unplayed Owned up'));
    await waitFor(() => expect(order()).toEqual(['Recent Owned', 'Unplayed Owned', 'Ancient Owned']));
    expect(queue).toEqual([1, 3, 2]);
    fireEvent.click(within(section).getByLabelText('Remove Recent Owned from Up Next'));
    await waitFor(() => expect(order()).toEqual(['Unplayed Owned', 'Ancient Owned']));
    expect(queue).toEqual([3, 2]);
  });

  it('shows the union of the Playing status and games played in 14 days, once each, newest play first, then the rest of Playing', async () => {
    const grid = await firstPage();
    expect(await screen.findByRole('heading', { name: 'Now playing', level: 2 })).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Home', level: 1 })).toBeTruthy();
    expect(names(grid)).toEqual(['Newest Game', 'Done Lately', 'Recent Owned', 'Halfway', 'Older Game', 'Just Inside']);
    expect(screen.getByText('8 games')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Show all (8)' }));
    expect(names(grid)).toEqual(['Newest Game', 'Done Lately', 'Recent Owned', 'Halfway', 'Older Game', 'Just Inside', 'Stale Pinned', 'Never Played']);
    expect(new Set(names(grid)).size).toBe(8);
  });

  it.each([[2, 4], [3, 6], [5, 5]])('shows only full rows of Now playing with %i columns', async (columns, shown) => {
    const style = document.head.appendChild(document.createElement('style'));
    style.textContent = `.tile-grid { grid-template-columns: ${'1px '.repeat(columns)}; }`;
    try { expect(names(await firstPage())).toHaveLength(shown); }
    finally { style.remove(); }
  });

  it('includes a game played 13.9 days ago and leaves out one played 14.1 days ago, in any status but Wishlist', async () => {
    const list = names(await home());
    expect(list).toContain('Just Inside');
    expect(list).toContain('Done Lately');
    expect(list).not.toContain('Just Outside');
    expect(list).not.toContain('Ancient Owned');
    expect(list).not.toContain('Unplayed Owned');
  });

  it('leaves a recently played Wishlist game out of the dynamic part', async () => {
    expect(names(await home())).not.toContain('Wished And Played');
  });

  it('shows manual Playing cards even when never played or not played lately', async () => {
    const grid = await home();
    expect(within(grid).getByText('Not played yet')).toBeTruthy();
    expect(names(grid).slice(-2)).toEqual(['Stale Pinned', 'Never Played']);
  });

  it('does not call a game unplayed when the store has playtime but no last-played date', async () => {
    columns[2].cards.push(card(12, 'Played No Date', null, { stores: [{ platform: 'PlayStation', app_id: '12', title: 'Played No Date', playtime_forever: 300, last_played_at: null }] }));
    const grid = await home();
    expect(within(grid).getAllByText('Not played yet')).toHaveLength(1);
  });

  it('marks only the cards in Playing as Pinned and shows when each was last played', async () => {
    const grid = await home();
    const tile = (name: string) => within(grid).getAllByRole('article').find(item => item.querySelector('.tile-name')?.textContent === name)!;
    for (const name of ['Newest Game', 'Halfway', 'Older Game', 'Stale Pinned', 'Never Played']) expect(within(tile(name)).getByText('Pinned')).toBeTruthy();
    for (const name of ['Recent Owned', 'Done Lately', 'Just Inside']) expect(within(tile(name)).queryByText('Pinned')).toBeNull();
    expect(within(tile('Recent Owned')).getByText('Played 3 days ago')).toBeTruthy();
    expect(within(grid).getAllByText('Pinned')).toHaveLength(5);
    expect(within(grid).getByRole('progressbar').getAttribute('aria-valuenow')).toBe('50');
    expect(within(grid).getByRole('img', { name: 'Platinum or 100% complete' })).toBeTruthy();
  });

  it('has no Recently played strip and never calls the move API on load', async () => {
    await home();
    expect(screen.queryByRole('region', { name: 'Recently played' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Move to Playing/ })).toBeNull();
    expect(calls.map(call => call.url).filter(url => url.includes('/move'))).toEqual([]);
    expect(calls.filter(call => call.url !== '/api/v1/sync/step').every(call => (call.init?.method ?? 'GET') === 'GET')).toBe(true);
  });

  it('moves a game with the tile Move menu, the only way a card changes status', async () => {
    const grid = await home();
    fireEvent.click(within(grid).getByRole('button', { name: 'Move Recent Owned' }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Playing' }));
    await waitFor(() => expect(calls.some(call => call.url === '/api/v1/cards/1/move')).toBe(true));
    expect(JSON.parse(String(calls.find(call => call.url === '/api/v1/cards/1/move')!.init?.body))).toEqual({ target_column_id: 2, before_card_id: null, today: expect.any(String), stamp_finish: true });
  });

  it('offers Undo after a move that puts the game back without a finish date', async () => {
    const grid = await home();
    fireEvent.click(within(grid).getByRole('button', { name: 'Move Recent Owned' }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: 'Playing' }));
    await screen.findByText('Moved Recent Owned to Playing');
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(calls.filter(call => call.url === '/api/v1/cards/1/move')).toHaveLength(2));
    const undo = calls.filter(call => call.url === '/api/v1/cards/1/move')[1];
    expect(JSON.parse(String(undo.init?.body))).toMatchObject({ target_column_id: 1, stamp_finish: false });
  });

  it('shows a friendly empty state with a link to the Library when nothing was played lately and Playing is empty', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [card(2, 'Ancient Owned', 40)] }, { id: 2, name: 'Playing', position: 2, cards: [] }];
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Nothing is being played right now' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Browse your library' }).getAttribute('href')).toBe('/library');
    expect(screen.queryByLabelText('Now playing', { selector: '.tile-grid' })).toBeNull();
  });

  it('puts endless games in their own Endless section, ordered the same way, with the is-endless class and a count', async () => {
    columns[1].cards.push(card(30, 'Endless Recent', 1, { target: 'endless' }));
    columns[2].cards.push(card(31, 'Endless Pinned Old', 30, { target: 'endless' }), card(32, 'Endless Newest', 0.2, { target: 'endless' }));
    columns[1].cards.push(card(33, 'Endless Ancient', 60, { target: 'endless' }));
    const grid = await home();
    const endless = screen.getByLabelText('Endless', { selector: '.tile-grid' });
    expect(screen.getByRole('heading', { name: 'Endless', level: 2 })).toBeTruthy();
    expect(names(endless)).toEqual(['Endless Newest', 'Endless Recent', 'Endless Pinned Old']);
    expect(names(grid)).toEqual(['Newest Game', 'Done Lately', 'Recent Owned', 'Halfway', 'Older Game', 'Just Inside', 'Stale Pinned', 'Never Played']);
    expect(endless.querySelectorAll('.tile.is-endless')).toHaveLength(3);
    expect(grid.querySelectorAll('.is-endless')).toHaveLength(0);
    expect(screen.getByText('8 games · 3 endless')).toBeTruthy();
  });

  it('hides the Endless section when there are no endless games and the main section when only endless games exist', async () => {
    await home();
    expect(screen.queryByRole('heading', { name: 'Endless' })).toBeNull();
    cleanup();
    columns = [{ id: 2, name: 'Playing', position: 2, cards: [card(40, 'Only Endless', 1, { target: 'endless' })] }];
    render(<App />);
    expect(await screen.findByLabelText('Endless', { selector: '.tile-grid' })).toBeTruthy();
    expect(screen.queryByLabelText('Now playing', { selector: '.tile-grid' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Nothing is being played right now' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Now playing' })).toBeNull();
  });

  it('formats how long ago a game was played', () => {
    const now = Date.parse('2026-06-30T12:00:00Z');
    expect([0, 1, 2, 20, 90, 800].map(days => timeAgo(now - days * DAY, now))).toEqual(['today', 'yesterday', '2 days ago', '2 weeks ago', '3 months ago', '2 years ago']);
  });

  it('still shows the Library at /library', async () => {
    window.history.replaceState({}, '', '/library');
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Library', level: 1 })).toBeTruthy();
    expect(await screen.findByRole('tab', { name: /^All/ })).toBeTruthy();
  });
});

describe('PlayStation notice', () => {
  beforeEach(() => window.sessionStorage.clear());
  afterEach(() => window.sessionStorage.clear());

  it('is hidden while the sign-in is healthy or was never connected', async () => {
    await home();
    expect(screen.queryByRole('link', { name: 'Reconnect' })).toBeNull();
    cleanup();
    psn = { configured: false, online_id: null, expires_at: null, needs_reconnect: false };
    await home();
    expect(screen.queryByRole('link', { name: 'Reconnect' })).toBeNull();
  });

  it('shows when the sign-in expires within a week, links to the Account page, and stays dismissed for the session', async () => {
    psn = { configured: true, online_id: 'sam_ps', expires_at: new Date(Date.now() + 3 * DAY).toISOString() };
    await home();
    expect(await screen.findByText(/Your PlayStation sign-in expires in 3 days/)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Reconnect' }).getAttribute('href')).toBe('/account');
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss PlayStation notice' }));
    expect(screen.queryByRole('link', { name: 'Reconnect' })).toBeNull();
    cleanup();
    await home();
    await waitFor(() => expect(calls.filter(c => c.url === '/api/v1/integrations').length).toBe(2));
    expect(screen.queryByRole('link', { name: 'Reconnect' })).toBeNull();
  });

  it('shows when the sign-in has expired', async () => {
    psn = { configured: false, online_id: 'sam_ps', expires_at: null, needs_reconnect: true };
    await home();
    expect(await screen.findByText(/Your PlayStation sign-in has expired/)).toBeTruthy();
  });
});
