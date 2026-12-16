import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import { localDate, Upcoming, UpcomingGame } from './api';
import { withLocalSession } from './testsession';

const game = (id: number, title: string, extra: Partial<UpcomingGame> = {}): UpcomingGame => ({
  igdb_id: id, title, cover_url: null, release_date: '2026-12-28', date_precision: 'day', date_label: 'Dec 28, 2026',
  released: false, platforms: ['PC', 'PS5'], library: null, ...extra,
});
const available = [{ key: 'pc', label: 'PC' }, { key: 'ps5', label: 'PS5' }, { key: 'switch', label: 'Switch' }];
const data: Upcoming = {
  today: '2026-12-15', from: '2026-12-01', count: 4,
  platforms: { available, selected: ['pc', 'ps5'], from_stores: true },
  groups: [
    { key: 'out-now', label: 'Out now', games: [game(1, 'Already Out', { release_date: '2026-12-10', date_label: 'Dec 10, 2026', released: true, library: { card_id: 5, column_id: 2, status: 'Playlist' } })] },
    { key: 'this-month', label: 'This month', games: [game(2, 'Hades II'), game(3, 'No Cover', { cover_url: '//images.igdb.com/t_thumb/a.jpg' })] },
    { key: 'tba', label: 'TBA', games: [game(4, 'Someday', { release_date: null, date_precision: 'tba', date_label: 'TBA' })] },
  ],
};

function mock(body: unknown, status = 200, addedTo = 'Wishlist') {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url.startsWith('/api/v1/games') && init?.method === 'POST') return new Response(JSON.stringify({ card_id: 9, column: { id: 3, name: addedTo } }), { status: 201, headers: { 'Content-Type': 'application/json' } });
    if (!url.startsWith('/api/v1/upcoming')) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', withLocalSession(fetchMock));
  return fetchMock;
}

beforeEach(() => { window.history.replaceState({}, '', '/upcoming'); });
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Upcoming', () => {
  it('lists games in fixed groups with date, platforms and the library badge', async () => {
    mock(data);
    render(<App />);
    const month = await screen.findByRole('region', { name: 'This month' });
    expect(within(month).getAllByRole('link', { name: 'Hades II' }).every(link => link.getAttribute('href') === '/games/2')).toBe(true);
    expect(within(month).getAllByText('Dec 28, 2026')).toHaveLength(2);
    expect(within(month).getAllByText('PC, PS5')).toHaveLength(2);
    expect(screen.getAllByRole('region').map(r => r.getAttribute('aria-label'))).toEqual(['Out now', 'This month', 'TBA']);
    expect(within(screen.getByRole('region', { name: 'Out now' })).getByText('In library · Playlist')).toBeTruthy();
    expect(within(screen.getByRole('region', { name: 'TBA' })).getByText('TBA', { selector: 'time' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Add Already Out to Wishlist' })).toBeNull();
  });

  it('adds a game to the Wishlist with one tap', async () => {
    const fetchMock = mock(data);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add Hades II to Wishlist' }));
    expect(await screen.findByText('In library · Wishlist')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Add Hades II to Wishlist' })).toBeNull();
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/games', expect.objectContaining({ method: 'POST', body: JSON.stringify({ igdb_id: 2 }) }));
  });

  it('filters by platform and can go back to the default', async () => {
    const fetchMock = mock(data);
    render(<App />);
    const filter = await screen.findByRole('group', { name: 'Platforms' });
    expect(within(filter).getByRole('button', { name: 'PC' }).getAttribute('aria-pressed')).toBe('true');
    expect(within(filter).getByRole('button', { name: 'Switch' }).getAttribute('aria-pressed')).toBe('false');
    expect(within(filter).queryByRole('button', { name: 'Reset' })).toBeNull();
    fireEvent.click(within(filter).getByRole('button', { name: 'Switch' }));
    await waitFor(() => expect(fetchMock.mock.calls.map(c => c[0])).toContain(`/api/v1/upcoming?today=${localDate()}&platforms=pc,ps5,switch`));
    fireEvent.click(await within(await screen.findByRole('group', { name: 'Platforms' })).findByRole('button', { name: 'Reset' }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(c => c[0] === `/api/v1/upcoming?today=${localDate()}`)).toHaveLength(2));
  });

  it('shows the status the game was added to, not a fixed name', async () => {
    mock(data, 200, 'Backlog');
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add Hades II to Wishlist' }));
    expect(await screen.findByText('In library · Backlog')).toBeTruthy();
  });

  it('builds each platform click from the pending choice, so quick clicks are not lost', async () => {
    const answers: Record<string, () => Promise<Response>> = {};
    const fetchMock = vi.fn((url: string) => answers[url]?.() ?? Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } })));
    vi.stubGlobal('fetch', withLocalSession(fetchMock));
    answers[`/api/v1/upcoming?today=${localDate()}&platforms=pc,ps5,switch`] = () => new Promise<Response>(() => {});
    render(<App />);
    const filter = await screen.findByRole('group', { name: 'Platforms' });
    fireEvent.click(within(filter).getByRole('button', { name: 'Switch' }));
    fireEvent.click(within(filter).getByRole('button', { name: 'PS5' }));
    await waitFor(() => expect(fetchMock.mock.calls.map(c => c[0])).toContain(`/api/v1/upcoming?today=${localDate()}&platforms=pc,switch`));
    expect(within(filter).getByRole('button', { name: 'PS5' }).getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByText('Updating…')).toBeTruthy();
  });

  it('keeps the chips as the list shows them when a reload fails', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.includes('platforms=pc,ps5,switch')) return new Response(JSON.stringify({ detail: 'IGDB is down' }), { status: 502, headers: { 'Content-Type': 'application/json' } });
      return new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } });
    });
    vi.stubGlobal('fetch', withLocalSession(fetchMock));
    render(<App />);
    const filter = await screen.findByRole('group', { name: 'Platforms' });
    fireEvent.click(within(filter).getByRole('button', { name: 'Switch' }));
    expect(await screen.findByText('IGDB is down')).toBeTruthy();
    expect(within(filter).getByRole('button', { name: 'Switch' }).getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(within(filter).getByRole('button', { name: 'PS5' }));
    await waitFor(() => expect(fetchMock.mock.calls.map(c => c[0])).toContain(`/api/v1/upcoming?today=${localDate()}&platforms=pc`));
  });

  it('shows an empty state', async () => {
    mock({ ...data, count: 0, groups: [] });
    render(<App />);
    expect(await screen.findByText('Nothing upcoming')).toBeTruthy();
    expect(screen.getByRole('group', { name: 'Platforms' })).toBeTruthy();
  });

  it('shows an error when the request fails', async () => {
    mock({ detail: 'IGDB request failed after retries' }, 502);
    render(<App />);
    expect(await screen.findByText('IGDB request failed after retries')).toBeTruthy();
  });

  it("asks for the user's local date", async () => {
    const fetchMock = mock(data);
    render(<App />);
    await screen.findByRole('region', { name: 'This month' });
    expect(fetchMock.mock.calls.map(c => c[0])).toContain(`/api/v1/upcoming?today=${localDate()}`);
  });
});
