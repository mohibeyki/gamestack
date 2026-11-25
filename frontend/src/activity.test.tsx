import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import App from './App';
import { formatHours, lastDays, Sparkline, weeklyBuckets } from './activity';

const days = (minutes: number[]) => minutes.map((m, i) => ({ date: `2026-01-${String(i + 1).padStart(2, '0')}`, minutes: m }));

describe('activity helpers', () => {
  it('sums the last days of a window', () => {
    expect(lastDays(days([1, 2, 3, 4]), 2)).toBe(7);
    expect(lastDays(days([1, 2]), 30)).toBe(3);
  });

  it('groups days into 7-day weeks ending today and drops a partial first week', () => {
    const buckets = weeklyBuckets(days([5, 9, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 2]), 26); // 14 days: two weeks
    expect(buckets).toEqual([{ start: '2026-01-01', minutes: 19 }, { start: '2026-01-08', minutes: 3 }]);
    expect(weeklyBuckets(days([5, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 2]).slice(1), 26)).toEqual([{ start: '2026-01-08', minutes: 3 }]);
    expect(weeklyBuckets(days(Array(10).fill(1)), 26)).toHaveLength(1);
    expect(weeklyBuckets(days(Array(70).fill(1)), 4)).toHaveLength(4);
  });

  it('formats hours', () => {
    expect(formatHours(0)).toBe('0 h');
    expect(formatHours(90)).toBe('1.5 h');
    expect(formatHours(6000)).toBe('100 h');
  });
});

describe('Sparkline', () => {
  it('draws one path through all points, scaled by time and playtime', () => {
    const { container } = render(<Sparkline points={[{ date: '2026-01-01T00:00:00+00:00', minutes: 0 }, { date: '2026-01-03T00:00:00+00:00', minutes: 120 }, { date: '2026-01-05T00:00:00+00:00', minutes: 120 }]} />);
    const svg = screen.getByRole('img');
    expect(svg.getAttribute('aria-label')).toBe('Playtime history: 0 h to 2.0 h over 3 syncs');
    const d = container.querySelector('path')?.getAttribute('d') ?? '';
    expect(d.startsWith('M3.0 45.0 L')).toBe(true);
    expect(d.split('L')).toHaveLength(3);
    expect(d).toContain('L237.0 3.0');
  });
});

const card = { id: 1, igdb_id: 7, position: 1, notes: '', user_rating: null, finish_date: null, game: { igdb_id: 7, name: 'Hades', cover_url: null, release_date: null }, stores: [], dlc: [] };
let history: { date: string; minutes: number }[];

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.setItem('gamestack.profile', '1');
  history = [{ date: '2026-11-01T10:00:00+00:00', minutes: 60 }, { date: '2026-11-10T10:00:00+00:00', minutes: 180 }, { date: '2026-11-24T10:00:00+00:00', minutes: 300 }];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const responses: Record<string, unknown> = {
      '/api/v1/profiles': { profiles: [{ id: 1, name: 'Sam' }] },
      '/api/v1/board': { columns: [{ id: 1, name: 'Playing', position: 1, cards: [card] }] },
      '/api/v1/games/7/achievements': { igdb_id: 7, stores: [] },
      '/api/v1/games/7/activity': { igdb_id: 7, playtime_history: history },
    };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(responses[url]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Playtime history in a game', () => {
  it('shows a sparkline with its range from two or more snapshots', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
    const section = (await screen.findByRole('heading', { name: 'Playtime history' })).parentElement as HTMLElement;
    expect(within(section).getByRole('img').getAttribute('aria-label')).toBe('Playtime history: 1.0 h to 5.0 h over 3 syncs');
    expect(within(section).getByText('2026-11-01 to 2026-11-24 · 1.0 h to 5.0 h')).toBeTruthy();
  });

  it('is hidden with fewer than two snapshots', async () => {
    history = history.slice(0, 1);
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
    await screen.findByRole('dialog', { name: 'Hades' });
    await new Promise(r => setTimeout(r, 20));
    expect(screen.queryByRole('heading', { name: 'Playtime history' })).toBeNull();
  });
});
