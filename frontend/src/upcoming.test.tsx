import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import App from './App';
import { localDate, Upcoming } from './api';

const game = (id: number, title: string, extra: object = {}) => ({
  igdb_id: id, title, cover_url: null, release_date: '2026-12-05', date_precision: 'day' as const, date_label: 'Dec 5, 2026',
  released: false, platforms: ['PC', 'PS5'], card_id: id, column_id: 1, status: 'Wishlist', ...extra,
});
const data: Upcoming = {
  today: '2026-11-24', from: '2026-10-25', count: 4,
  groups: [
    { key: '2026-11', label: 'November 2026', games: [game(1, 'Already Out', { release_date: '2026-11-10', date_label: 'Nov 10, 2026', released: true, status: 'Playlist' })] },
    { key: '2026-12', label: 'December 2026', games: [game(2, 'Hades II'), game(3, 'No Platforms', { platforms: [], cover_url: '//images.igdb.com/t_thumb/a.jpg' })] },
    { key: '2027-Q2', label: 'Q2 2027', games: [game(4, 'Someday', { release_date: '2027-06-30', date_label: 'Q2 2027', date_precision: 'quarter' })] },
  ],
};

function mock(body: unknown, status = 200) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const responses: Record<string, unknown> = { '/api/v1/profiles': { profiles: [{ id: 1, name: 'Sam' }] }, '/api/v1/upcoming': body };
    url = url.replace(/\?today=\d{4}-\d{2}-\d{2}$/, '');
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(responses[url]), { status: url === '/api/v1/upcoming' ? status : 200, headers: { 'Content-Type': 'application/json' } });
  }));
}

beforeEach(() => { window.history.replaceState({}, '', '/upcoming'); window.localStorage.setItem('gamestack.profile', '1'); });
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Upcoming', () => {
  it('lists games grouped by period with date, platforms and status', async () => {
    mock(data);
    render(<App />);
    const december = await screen.findByRole('region', { name: 'December 2026' });
    expect(within(december).getByText('Hades II')).toBeTruthy();
    expect(within(december).getAllByText('Dec 5, 2026')).toHaveLength(2);
    expect(within(december).getAllByText('PC, PS5').length).toBe(1);
    expect(within(december).getByText('Platforms unknown')).toBeTruthy();
    expect(screen.getAllByRole('region').map(r => r.getAttribute('aria-label'))).toEqual(['November 2026', 'December 2026', 'Q2 2027']);
    const november = screen.getByRole('region', { name: 'November 2026' });
    expect(within(november).getByText('Out now · Playlist')).toBeTruthy();
    expect(within(screen.getByRole('region', { name: 'Q2 2027' })).getByText('Q2 2027', { selector: 'time' })).toBeTruthy();
  });

  it('links each game to its page', async () => {
    mock(data);
    render(<App />);
    const links = await screen.findAllByRole('link', { name: 'Hades II' });
    expect(links.every(link => link.getAttribute('href') === '/games/2')).toBe(true);
  });

  it('shows an empty state', async () => {
    mock({ today: '2026-11-24', from: '2026-10-25', count: 0, groups: [] });
    render(<App />);
    expect(await screen.findByText('Nothing upcoming')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Back to library' })).toBeTruthy();
  });

  it('shows an error when the request fails', async () => {
    mock({ detail: 'Boom' }, 500);
    render(<App />);
    expect(await screen.findByText('Boom')).toBeTruthy();
  });

  it('has an Upcoming entry in the navigation', async () => {
    mock(data);
    render(<App />);
    const nav = await screen.findByRole('navigation', { name: 'Main navigation' });
    const link = within(nav).getByRole('link', { name: 'Upcoming' });
    expect(link.getAttribute('aria-current')).toBe('page');
    fireEvent.click(within(nav).getByRole('link', { name: 'Library' }));
  });

  it("asks for the user's local date", async () => {
    mock(data);
    render(<App />);
    await screen.findByRole('region', { name: 'December 2026' });
    const urls = (fetch as unknown as { mock: { calls: [string][] } }).mock.calls.map(c => c[0]);
    expect(urls).toContain(`/api/v1/upcoming?today=${localDate()}`);
  });
});
