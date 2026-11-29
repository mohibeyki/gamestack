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
    stores: [{ platform: 'Steam', app_id: String(id), title: name, playtime_forever: 120, last_played_at: playedDaysAgo == null ? null : ago(playedDaysAgo) }], ...extra,
  };
}

let columns: Column[];
let calls: { url: string; init?: RequestInit }[];

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.clear();
  calls = [];
  columns = [
    { id: 1, name: 'Owned', position: 1, cards: [card(1, 'Recent Owned', 3), card(2, 'Ancient Owned', 40), card(3, 'Unplayed Owned', null)] },
    { id: 2, name: 'Playing', position: 2, cards: [card(4, 'Older Game', 10), card(5, 'Newest Game', 2, { platinum: true }), card(6, 'Halfway', 5, { achievement_percent: 50 })] },
    { id: 3, name: 'Finished', position: 3, cards: [card(7, 'Done Lately', 1)] },
  ];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, syncing: [] }), { status: 200 });
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Home', () => {
  it('shows only the Playing cards, most recently played first, with the count and last played', async () => {
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Now playing', level: 1 })).toBeTruthy();
    const grid = await screen.findByLabelText('Now playing', { selector: '.tile-grid' });
    const names = within(grid).getAllByRole('article').map(tile => tile.querySelector('.tile-name')?.textContent);
    expect(names).toEqual(['Newest Game', 'Halfway', 'Older Game']);
    expect(screen.getByText('3 games in progress')).toBeTruthy();
    expect(within(grid).getByText('Played 2 days ago')).toBeTruthy();
    expect(within(grid).getAllByText('2.0h played')).toHaveLength(3);
    expect(within(grid).getByRole('progressbar').getAttribute('aria-valuenow')).toBe('50');
    expect(within(grid).getByRole('img', { name: 'Platinum or 100% complete' })).toBeTruthy();
  });

  it('shows a friendly empty state with a link to the Library when nothing is Playing', async () => {
    columns = columns.map(column => column.name === 'Playing' ? { ...column, cards: [] } : column);
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Nothing is in progress' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Browse your library' }).getAttribute('href')).toBe('/library');
    expect(screen.getByRole('region', { name: 'Recently played' })).toBeTruthy(); // the strip stays
  });

  it('lists recently played games outside Playing, leaving out Playing and old or never played ones', async () => {
    render(<App />);
    const strip = await screen.findByRole('region', { name: 'Recently played' });
    const names = within(strip).getAllByRole('listitem').map(item => item.querySelector('b')?.textContent);
    expect(names).toEqual(['Done Lately', 'Recent Owned']);
  });

  it('moves a recently played game to Playing with the existing move call', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Move to Playing: Recent Owned' }));
    await waitFor(() => expect(calls.some(call => call.url === '/api/v1/cards/1/move')).toBe(true));
    const move = calls.find(call => call.url === '/api/v1/cards/1/move')!;
    expect(move.init?.method).toBe('PATCH');
    expect(JSON.parse(String(move.init?.body))).toEqual({ target_column_id: 2, before_card_id: null });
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
