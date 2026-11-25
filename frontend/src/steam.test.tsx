import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';
import type { Card } from './api';

function card(id: number, name: string, stores: Card['stores']): Card {
  return { id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores, dlc: [] };
}
const steam = (extra: object = {}) => ({ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: 120, last_played_at: null, ...extra });
const half = steam({ trophy_progress: 50, achievements_earned: 5, achievements_total: 10, perfect: false, platinum: false });
const perfect = steam({ trophy_progress: 100, achievements_earned: 8, achievements_total: 8, perfect: true, platinum: false });
const board = { columns: [{ id: 1, name: 'Owned', position: 1, cards: [card(1, 'Hades', [half]), card(2, 'Celeste', [perfect]), card(3, 'Zelda', [steam()])] }] };
let runList: unknown[];
let steamSettings: unknown[];
let wishlistOn: boolean;

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.setItem('gamestack.profile', '1');
  runList = [];
  steamSettings = [];
  wishlistOn = true;
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/v1/integrations/steam/settings') { steamSettings.push(JSON.parse(String(init?.body))); return new Response(JSON.stringify({ import_wishlist: false }), { status: 200 }); }
    const responses: Record<string, unknown> = {
      '/api/v1/profiles': { profiles: [{ id: 1, name: 'Sam' }] },
      '/api/v1/board': board,
      '/api/v1/sync/runs': { runs: runList },
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: true, import_wishlist: wishlistOn }, psn: { configured: false, online_id: null, expires_at: null } },
      '/api/v1/sync/steam/unmatched': { items: [] },
      '/api/v1/sync/gog/unmatched': { items: [] },
      '/api/v1/sync/gog/items': { items: [] },
      '/api/v1/sync/psn/unmatched': { items: [] },
    };
    return new Response(JSON.stringify(responses[url] ?? {}), { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Steam achievements', () => {
  it('shows achievement progress on the cover and badges 100% games', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.getByText('50%', { exact: false }).textContent).toBe('50%');
    expect(screen.getByText('100%', { selector: '.tile-meta *' }).textContent).toBe('100%');
    expect(screen.getAllByTitle('Every trophy or achievement earned')).toHaveLength(1);
    expect(screen.queryByTitle('Platinum trophy earned')).toBeNull();
  });

  it('includes 100% Steam games in the Platinum / 100% filter', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('button', { name: 'Platinum / 100%' }));
    expect(screen.getByRole('button', { name: 'Celeste' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Hades' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Zelda' })).toBeNull();
  });

  it('shows achievements in the game detail', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
    expect(document.querySelector('.store-row')?.textContent).toContain('5 / 10 achievements · 50%');
    expect(document.querySelector('.pill-platinum')).toBeNull();
    cleanup();
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Celeste' }));
    expect(document.querySelector('.store-row')?.textContent).toContain('8 / 8 achievements · 100%');
    expect(document.querySelector('.pill-platinum')?.textContent).toBe('100%');
  });

  it('shows a game without achievements as before', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Zelda' }));
    expect(document.querySelector('.store-row')?.textContent).not.toContain('achievements');
  });

  it('reports skipped achievements in a Steam run', async () => {
    window.history.replaceState({}, '', '/sync');
    runList = [{ id: 4, platform: 'steam', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: { steam_items: 9, achievements_checked: 6, skipped_sources: [{ source: 'achievements', error: 'Steam achievement data is private; set your game details to public' }] } }];
    render(<App />);
    expect(await screen.findByText(/Achievements unavailable: Steam achievement data is private/)).toBeTruthy();
    expect(screen.getByText(/6 games checked for achievements/)).toBeTruthy();
  });
});

describe('Steam wishlist', () => {
  it('reports the wishlist in a Steam run', async () => {
    window.history.replaceState({}, '', '/sync');
    runList = [{ id: 5, platform: 'steam', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: { steam_items: 9, wishlist_items: 12, wishlist_added: 7, wishlist_unmatched: 2, skipped_sources: [] } }];
    render(<App />);
    expect(await screen.findByText(/12 wishlisted on Steam, 7 added · 2 not matched to IGDB/)).toBeTruthy();
  });

  it('says why the wishlist was skipped', async () => {
    window.history.replaceState({}, '', '/sync');
    runList = [{ id: 6, platform: 'steam', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: { steam_items: 9, skipped_sources: [{ source: 'wishlist', error: 'Steam Web API returned HTTP 403' }] } }];
    render(<App />);
    expect(await screen.findByText(/Wishlist unavailable: Steam Web API returned HTTP 403/)).toBeTruthy();
    expect(screen.queryByText(/wishlisted on Steam/)).toBeNull();
  });

  it('turns the import on or off per profile', async () => {
    window.history.replaceState({}, '', '/sync');
    render(<App />);
    const box = (await screen.findByLabelText('Import Steam wishlist')) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    await waitFor(() => expect(steamSettings).toEqual([{ import_wishlist: false }]));
    await waitFor(() => expect(box.checked).toBe(false));
  });

  it('shows the toggle off when the profile switched it off', async () => {
    window.history.replaceState({}, '', '/sync');
    wishlistOn = false;
    render(<App />);
    expect(((await screen.findByLabelText('Import Steam wishlist')) as HTMLInputElement).checked).toBe(false);
  });
});
