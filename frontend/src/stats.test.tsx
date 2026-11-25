import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import App from './App';
import { Stats } from './api';
import { backlogNote, formatPlaytime } from './stats';

const stats: Stats = {
  game_count: 12,
  column_counts: [{ id: 1, name: 'Backlog', count: 9 }, { id: 2, name: 'Done & dusted', count: 3 }],
  store_counts: { steam: 7, playstation: 4, gog: 2 },
  playtime: { total_minutes: 4500, steam_minutes: 3000, playstation_minutes: 1500, played_games: 5 },
  finished_count: 3,
  perfect_count: 2,
  backlog: { hours: 142.4, games: 9, unknown: 3 },
  ratings: { average: 4.25, rated: 4, unrated: 8, distribution: [1, 2, 3, 4, 5].map(stars => ({ stars, count: stars === 4 ? 3 : stars === 5 ? 1 : 0 })) },
  finished_by_year: [{ year: 2001, count: 1 }, { year: 2024, count: 2 }],
  achievements: {
    total: 40, unlocked: 25,
    by_month: Array.from({ length: 12 }, (_, i) => ({ month: `2026-${String(i + 1).padStart(2, '0')}`, count: i === 11 ? 6 : 0 })),
    rarest: [{ igdb_id: 8, game_name: 'Celeste', cover_url: null, store: 'steam', game_key: '10', id: 'x', name: 'Summit Hunter', description: null, icon_url: null, trophy_type: null, earned_at: '2026-03-01T12:00:00Z', rarity: 0.8 }],
  },
  top_played: [{ igdb_id: 7, name: 'Hades', cover_url: null, minutes: 3000 }],
};
const empty: Stats = {
  store_counts: { steam: 0, playstation: 0, gog: 0 },
  game_count: 0, column_counts: [{ id: 1, name: 'Wishlist', count: 0 }],
  playtime: { total_minutes: 0, steam_minutes: 0, playstation_minutes: 0, played_games: 0 },
  finished_count: 0, perfect_count: 0, backlog: { hours: 0, games: 0, unknown: 0 },
  ratings: { average: null, rated: 0, unrated: 0, distribution: [1, 2, 3, 4, 5].map(stars => ({ stars, count: 0 })) },
  finished_by_year: [], top_played: [],
  achievements: { total: 0, unlocked: 0, by_month: [], rarest: [] },
};

function mockStats(body: Stats) {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const responses: Record<string, unknown> = {
      '/api/v1/profiles': { profiles: [{ id: 1, name: 'Sam' }] },
      '/api/v1/stats': body,
    };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(responses[url]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
}

beforeEach(() => {
  window.history.replaceState({}, '', '/stats');
  window.localStorage.setItem('gamestack.profile', '1');
});
afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe('Stats page', () => {
  it('is in the navigation and shows totals, charts and the most played games', async () => {
    mockStats(stats);
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Stats' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Stats' }).getAttribute('aria-current')).toBe('page');
    const tiles = within(screen.getByLabelText('Library totals'));
    expect(tiles.getByText('12')).toBeTruthy();
    expect(tiles.getByText('75 h')).toBeTruthy();
    expect(tiles.getByText('4.3 / 5')).toBeTruthy();
    expect(tiles.getByText('Backlog hours')).toBeTruthy();
    expect(tiles.getByText('142 h')).toBeTruthy();
    expect(tiles.getByText('To beat 9 games not finished; 3 without an estimate')).toBeTruthy();
    expect(tiles.getByText('Across 5 played games')).toBeTruthy();
    const statuses = within(screen.getByLabelText('Games per status'));
    expect(statuses.getByText('Done & dusted')).toBeTruthy();
    expect(within(screen.getByLabelText('Playtime by store')).getByText('50 h')).toBeTruthy();
    const perStore = within(screen.getByLabelText('Games per store'));
    expect(perStore.getByText('GOG')).toBeTruthy();
    expect(within(perStore.getByText('GOG').closest('li') as HTMLElement).getByText('2')).toBeTruthy();
    expect(within(screen.getByLabelText('Rating distribution')).getAllByRole('listitem')).toHaveLength(5);
    const years = within(screen.getByLabelText('Finished per year'));
    expect(years.getAllByRole('listitem').map(item => item.querySelector('.year-label')?.textContent)).toEqual(['2001', '2024']); // only years with data
    expect(years.getByText('2024')).toBeTruthy();
    expect(screen.getByText('8 unrated')).toBeTruthy();
    expect(screen.getByRole('link', { name: /Hades/ }).getAttribute('href')).toBe('/games/7');
    expect(screen.getByText('25 of 40 unlocked across your library')).toBeTruthy();
    expect(within(screen.getByLabelText('Unlocks per month')).getAllByRole('listitem')).toHaveLength(12);
    const rarest = within(screen.getByLabelText('Rarest unlocks'));
    expect(rarest.getByText('Summit Hunter')).toBeTruthy();
    expect(rarest.getByText('0.8%')).toBeTruthy();
    expect(rarest.getByRole('link', { name: /Celeste/ }).getAttribute('href')).toBe('/games/8');
  });

  it('handles an empty library without charts or errors', async () => {
    mockStats(empty);
    render(<App />);
    expect(await screen.findByText(/Add or sync some games/)).toBeTruthy();
    expect(screen.getByText('No playtime yet. Sync Steam or PlayStation to see it here.')).toBeTruthy();
    expect(screen.getByText('You have not rated any games yet.')).toBeTruthy();
    expect(screen.getByText('Add a finish date to a game to see your years.')).toBeTruthy();
    expect(screen.getByText('Games you have played will be ranked here.')).toBeTruthy();
    expect(screen.getByText('Sync Steam or PlayStation to see your achievements and trophies here.')).toBeTruthy();
    expect(within(screen.getByLabelText('Library totals')).getByText('—')).toBeTruthy();
  });

  it('formats playtime in hours', () => {
    expect(formatPlaytime(90)).toBe('1.5 h');
    expect(formatPlaytime(60000)).toBe('1,000 h');
  });
});

describe('backlogNote', () => {
  it('only mentions unknown games when there are some', () => {
    expect(backlogNote({ games: 1, unknown: 0 })).toBe('To beat 1 game not finished');
    expect(backlogNote({ games: 0, unknown: 2 })).toBe('To beat 0 games not finished; 2 without an estimate');
  });
});
