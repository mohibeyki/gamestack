import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';
import type { Card } from './api';
import { withLocalSession } from './testsession';

function card(id: number, name: string, stores: Card['stores']): Card {
  return { id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores, dlc: [] };
}
const steam = (extra: object = {}) => ({ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: 120, last_played_at: null, ...extra });
const half = steam({ trophy_progress: 50, achievements_earned: 5, achievements_total: 10, perfect: false, platinum: false });
const perfect = steam({ trophy_progress: 100, achievements_earned: 8, achievements_total: 8, perfect: true, platinum: false });
const board = { columns: [{ id: 1, name: 'Owned', position: 1, cards: [{ ...card(1, 'Hades', [half]), achievement_percent: 50 }, { ...card(2, 'Celeste', [perfect]), achievement_percent: 100, platinum: true }, card(3, 'Zelda', [steam()])] }] };
let runList: unknown[];
let steamSettings: unknown[];
let wishlistOn: boolean;

beforeEach(() => {
  window.history.replaceState({}, '', '/library');
  runList = [];
  steamSettings = [];
  wishlistOn = true;
  vi.stubGlobal('fetch', vi.fn(withLocalSession(async (url: string, init?: RequestInit) => {
    if (url === '/api/v1/integrations/steam/settings') { steamSettings.push(JSON.parse(String(init?.body))); return new Response(JSON.stringify({ import_wishlist: false }), { status: 200 }); }
    const responses: Record<string, unknown> = {
      '/api/v1/board': board,
      '/api/v1/sync/runs': { runs: runList },
      '/api/v1/sync/step': { runs: [], advanced: null, pending: false },
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: true, import_wishlist: wishlistOn }, psn: { configured: false, online_id: null, expires_at: null } },
      '/api/v1/sync/steam/unmatched': { items: [] },
      '/api/v1/sync/steam/items': { items: [] },
      '/api/v1/sync/psn/items': { items: [] },
      '/api/v1/sync/gog/unmatched': { items: [] },
      '/api/v1/sync/nintendo/unmatched': { items: [] },
      '/api/v1/sync/nintendo/items': { items: [] },
      '/api/v1/sync/xbox/unmatched': { items: [] },
      '/api/v1/sync/xbox/items': { items: [] },
      '/api/v1/sync/gog/items': { items: [] },
      '/api/v1/sync/psn/unmatched': { items: [] },
    };
    return new Response(JSON.stringify(responses[url] ?? {}), { status: 200 });
  })));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Steam achievements', () => {
  it('shows achievement progress on the cover and badges 100% games', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.getByText('50%', { exact: false }).textContent).toBe('50%');
    expect(screen.getByText('100%', { selector: '.tile-meta *' }).textContent).toBe('100%');
    expect(document.querySelectorAll('.tile.is-platinum')).toHaveLength(1);
    expect(screen.queryByTitle('Platinum trophy earned')).toBeNull();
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

  it('reports skipped achievements in a Steam run', async () => {
    window.history.replaceState({}, '', '/sync');
    runList = [{ id: 4, platform: 'steam', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: { steam_items: 9, achievements_checked: 6, skipped_sources: [{ source: 'achievements', error: 'Steam achievement data is private; set your game details to public' }] } }];
    render(<App />);
    expect((await screen.findAllByText(/Achievements unavailable: Steam achievement data is private/)).length).toBeGreaterThan(0);
    expect(screen.getByText(/6 games checked for achievements/)).toBeTruthy();
  });
});

describe('Steam wishlist', () => {
  it('reports the wishlist in a Steam run', async () => {
    window.history.replaceState({}, '', '/sync');
    runList = [{ id: 5, platform: 'steam', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: { steam_items: 9, wishlist_items: 12, wishlist_added: 7, wishlist_unmatched: 2, skipped_sources: [] } }];
    render(<App />);
    expect((await screen.findAllByText(/12 wishlisted on Steam, 7 added · 2 not matched to IGDB/)).length).toBeGreaterThan(0);
  });

  it('turns the import on or off', async () => {
    window.history.replaceState({}, '', '/sync');
    render(<App />);
    const box = (await screen.findByLabelText('Import Steam wishlist')) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    await waitFor(() => expect(steamSettings).toEqual([{ import_wishlist: false }]));
    await waitFor(() => expect(box.checked).toBe(false));
  });

  it('shows the toggle off when it is switched off', async () => {
    window.history.replaceState({}, '', '/sync');
    wishlistOn = false;
    render(<App />);
    expect(((await screen.findByLabelText('Import Steam wishlist')) as HTMLInputElement).checked).toBe(false);
  });
});
