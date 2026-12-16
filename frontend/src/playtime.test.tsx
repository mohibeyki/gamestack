import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import App from './App';
import { playtimeUnknown } from './cards';
import type { SteamSource } from './api';

const store = (extra: Partial<SteamSource> = {}): SteamSource => ({ platform: 'PlayStation', app_id: 'x', title: 'X', ...extra });

describe('playtimeUnknown', () => {
  it('is true for no playtime when the game shows it was played', () => {
    expect(playtimeUnknown({ stores: [store({ playtime_forever: 0, trophy_progress: 15 })] })).toBe(true);
    expect(playtimeUnknown({ stores: [store({ trophy_progress: 15 })] })).toBe(true); // missing, not 0
    expect(playtimeUnknown({ stores: [store({ playtime_forever: 0, last_played_at: '2020-01-01T00:00:00Z' })] })).toBe(true);
    expect(playtimeUnknown({ stores: [store({ playtime_forever: 0, platinum: true })] })).toBe(true);
    expect(playtimeUnknown({ stores: [store({ platform: 'Steam', playtime_forever: 0, achievements_earned: 2 })] })).toBe(true);
    expect(playtimeUnknown({ stores: [store({ playtime_forever: 0 })], achievement_percent: 10 })).toBe(true);
  });

  it('is false with playtime, or with nothing to show it was played', () => {
    expect(playtimeUnknown({ stores: [store({ playtime_forever: 60, trophy_progress: 15 })] })).toBe(false);
    expect(playtimeUnknown({ stores: [store({ playtime_forever: 0, trophy_progress: 0 })] })).toBe(false);
    expect(playtimeUnknown({ stores: [store({ playtime_forever: 0 }), store({ playtime_forever: 30, trophy_progress: 5 })] })).toBe(false);
    expect(playtimeUnknown({ stores: [] })).toBe(false);
  });
});

const game = (id: number, name: string) => ({ igdb_id: id, name, cover_url: null, release_date: null });
const card = (id: number, name: string, stores: SteamSource[]) => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: game(id, name), stores, dlc: [] });

describe('playtime on cards', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/library');
    const board = { columns: [{ id: 1, name: 'Owned', position: 1, cards: [
      card(1, 'Red Dead', [store({ playtime_forever: 0, trophy_progress: 15 })]),
      card(2, 'Fresh Game', [store({ playtime_forever: 0, trophy_progress: 0 })]),
    ] }] };
    vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(url === '/api/v1/board' ? board : url.includes('achievements') ? { igdb_id: 1, stores: [] } : {}), { status: 200, headers: { 'Content-Type': 'application/json' } })));
  });
  afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

  it('shows Unplayed only where playtime is known to be zero, not where only trophies were earned', async () => {
    render(<App />);
    const red = (await screen.findByRole('button', { name: 'Red Dead' })).closest('article') as HTMLElement;
    expect(within(red).queryByText('Playtime unknown')).toBeNull();
    expect(within(red).queryByText('Unplayed')).toBeNull();
    const fresh = screen.getByRole('button', { name: 'Fresh Game' }).closest('article') as HTMLElement;
    expect(within(fresh).getByText('Unplayed')).toBeTruthy();
  });
});
