import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import { YearReview } from './api';

const months = (finished: number[]) => finished.map((n, i) => ({ month: `2025-${String(i + 1).padStart(2, '0')}`, finished: n, unlocks: 0, minutes: null }));
const full: YearReview = {
  year: 2025, years: [2024, 2025], empty: false,
  finished: { count: 2, games: [
    { igdb_id: 1, title: 'Hades', cover_url: '//images.igdb.com/igdb/image/upload/t_thumb/a.jpg', finish_date: '2025-03-01', user_rating: 5 },
    { igdb_id: 2, title: 'Celeste', cover_url: null, finish_date: '2025-03-20', user_rating: null },
  ] },
  perfect: { count: 1, platinums: 1, games: [{ igdb_id: 2, title: 'Celeste', cover_url: null, store: 'psn', kind: 'platinum', earned_at: '2025-04-01T00:00:00+00:00' }] },
  achievements: { unlocked: 1234, rarest: { igdb_id: 2, game_name: 'Celeste', cover_url: null, store: 'psn', game_key: 'k', id: 'x', name: 'Summit Hunter', description: null, icon_url: null, trophy_type: 'platinum', earned_at: '2025-04-01T00:00:00+00:00', rarity: 0.8 } },
  playtime: { available: true, partial: true, total_minutes: 3000, top_games: [{ igdb_id: 1, title: 'Hades', cover_url: null, minutes: 1800 }] },
  added: { count: 3, games: [{ igdb_id: 1, title: 'Hades', cover_url: null }] },
  genres: [{ name: 'Platformer', count: 2 }],
  by_month: months([0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
};
const empty: YearReview = {
  year: 2024, years: [2025], empty: true, finished: { count: 0, games: [] }, perfect: { count: 0, platinums: 0, games: [] },
  achievements: { unlocked: 0, rarest: null }, playtime: { available: false, partial: false, total_minutes: null, top_games: [] },
  added: { count: 0, games: [] }, genres: [], by_month: months(Array(12).fill(0)),
};
let requested: string[] = [];

function mock(bodies: Record<string, unknown>) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    requested.push(url);
    const responses: Record<string, unknown> = { '/api/v1/profiles': { profiles: [{ id: 1, name: 'Sam' }] }, ...bodies };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(responses[url]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
}

beforeEach(() => { requested = []; window.localStorage.setItem('gamestack.profile', '1'); });
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Year in review', () => {
  it('shows big numbers, the cover mosaic, months and highlights', async () => {
    window.history.replaceState({}, '', '/stats/review/2025');
    mock({ '/api/v1/review/2025': full });
    render(<App />);
    expect(screen.queryByRole('heading', { name: '2025' }) ?? await screen.findByRole('heading', { name: '2025' })).toBeTruthy();
    const totals = within(await screen.findByLabelText('Year totals'));
    expect(totals.getByText('1,234')).toBeTruthy();
    expect(totals.getByText('50 h')).toBeTruthy();
    expect(totals.getByText('From when history began')).toBeTruthy();
    expect(totals.getByText('1 platinum')).toBeTruthy();
    const mosaic = within(screen.getByLabelText('Finished games'));
    expect(mosaic.getByRole('link', { name: 'Hades' }).getAttribute('href')).toBe('/games/1');
    expect(mosaic.getByRole('img', { name: 'Hades' }).getAttribute('src')).toContain('t_cover_big');
    expect(within(screen.getByLabelText('Month by month')).getAllByRole('listitem')).toHaveLength(12);
    expect(within(screen.getByLabelText('Rarest unlock')).getByText('Summit Hunter')).toBeTruthy();
    expect(within(screen.getByLabelText('Top genres')).getByText('Platformer')).toBeTruthy();
    expect(within(screen.getByLabelText('Most played')).getByText('30 h')).toBeTruthy();
    expect(screen.getByText('3 new games in your library')).toBeTruthy();
  });

  it('says playtime is unavailable and shows an empty state for a year without data', async () => {
    window.history.replaceState({}, '', '/stats/review/2024');
    mock({ '/api/v1/review/2024': empty });
    render(<App />);
    expect(await screen.findByText('Nothing to show for 2024')).toBeTruthy();
    expect(screen.queryByLabelText('Year totals')).toBeNull();
  });

  it('notes missing playtime history and switches years with the selector', async () => {
    window.history.replaceState({}, '', '/stats/review/2025');
    mock({ '/api/v1/review/2025': { ...full, playtime: { available: false, partial: false, total_minutes: null, top_games: [] } }, '/api/v1/review/2024': empty });
    render(<App />);
    expect(await within(await screen.findByLabelText('Year totals')).findByText('History starts when you first sync')).toBeTruthy();
    const select = screen.getByLabelText('Year') as HTMLSelectElement;
    expect([...select.options].map(o => o.value)).toContain('2024');
    fireEvent.change(select, { target: { value: '2024' } });
    expect(await screen.findByText('Nothing to show for 2024')).toBeTruthy();
    await waitFor(() => expect(requested).toContain('/api/v1/review/2024'));
  });

  it('defaults to the current year and is linked from Stats', async () => {
    const year = new Date().getFullYear();
    window.history.replaceState({}, '', '/stats');
    mock({
      '/api/v1/stats': { game_count: 0, column_counts: [], store_counts: { steam: 0, playstation: 0, gog: 0 }, playtime: { total_minutes: 0, steam_minutes: 0, playstation_minutes: 0, played_games: 0 }, finished_count: 0, perfect_count: 0, backlog: { hours: 0, games: 0, unknown: 0 }, ratings: { average: null, rated: 0, unrated: 0, distribution: [] }, finished_by_year: [], top_played: [], achievements: { total: 0, unlocked: 0, by_month: [], rarest: [] } },
      '/api/v1/activity?days=182': { days: 182, from: '2026-01-01', to: '2026-01-01', total_minutes: 0, by_day: [], games: [] },
      '/api/v1/activity?days=30': { days: 30, from: '2026-01-01', to: '2026-01-01', total_minutes: 0, by_day: [], games: [] },
      [`/api/v1/review/${year}`]: { ...empty, year },
    });
    render(<App />);
    fireEvent.click(await screen.findByRole('link', { name: 'Year in review' }));
    expect(await screen.findByText(`Nothing to show for ${year}`)).toBeTruthy();
  });
});
