import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';
import { Card } from './api';
import { GameDetail } from './game';

const NOTE = 'no play data yet: Nintendo records playtime from the day the console was paired';
const nintendoStore = { platform: 'Nintendo', app_id: '0100152000022000', title: 'Mario Kart 8 Deluxe', playtime_forever: 270, last_played_at: '2026-11-28T00:00:00Z', image_url: null };
const card = (id: number, name: string, stores: unknown[]) => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores, dlc: [] });
const board = { columns: [{ id: 1, name: 'Owned', position: 1, cards: [card(1, 'Hades', [{ platform: 'Steam', app_id: '1', title: 'Hades', playtime_forever: 60, last_played_at: null }]), card(2, 'Mario Kart 8 Deluxe', [nintendoStore])] }] };
let nintendo: { configured: boolean; nickname: string | null; needs_reconnect?: boolean };

beforeEach(() => {
  nintendo = { configured: true, nickname: 'Mohi' };
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const responses: Record<string, unknown> = {
      '/api/v1/board': board,
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: false }, psn: { configured: false, online_id: null, expires_at: null }, nintendo },
      '/api/v1/sync/runs': { runs: [{ id: 5, platform: 'nintendo', status: 'completed', started_at: '2026-11-29T10:00:00Z', summary: { nintendo_items: 0, already_matched: 0, matched_by_title: 0, unmatched: 0, note: NOTE } }] },
      '/api/v1/sync/step': { runs: [], advanced: null, pending: false },
      '/api/v1/sync/steam/unmatched': { items: [] },
      '/api/v1/sync/steam/items': { items: [] },
      '/api/v1/sync/psn/unmatched': { items: [] },
      '/api/v1/sync/psn/items': { items: [] },
      '/api/v1/sync/gog/unmatched': { items: [] },
      '/api/v1/sync/gog/items': { items: [] },
      '/api/v1/sync/nintendo/unmatched': { items: [{ title_id: '0100AAAA00000000', title: '0100AAAA00000000', app_type: 'game', igdb_id: null, playtime_forever: 90 }] },
      '/api/v1/sync/nintendo/items': { items: [{ title_id: '0100AAAA00000000', title: '0100AAAA00000000' }, { title_id: '0100152000022000', title: 'Mario Kart 8 Deluxe' }] },
      '/api/v1/sync/xbox/unmatched': { items: [] },
      '/api/v1/sync/xbox/items': { items: [] },
    };
    return new Response(JSON.stringify(url in responses ? responses[url] : {}), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Nintendo on the Sync page', () => {
  beforeEach(() => { window.history.replaceState({}, '', '/sync'); });

  it('shows the card, the count, the unnamed title and the no-data note of a run', async () => {
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Nintendo' })).toBeTruthy();
    expect(await screen.findByText('Signed in as Mohi')).toBeTruthy();
    expect(screen.getByText(/Synced .* · 2 in your library/)).toBeTruthy();
    expect(screen.getByText('Nintendo sync #5')).toBeTruthy();
    expect(screen.getAllByText(NOTE)).toHaveLength(2);
    expect(await screen.findByText(/Nintendo title 0100AAAA00000000 · 1\.5h/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Sync now\s+Nintendo/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /1 needs a match/ })).toBeTruthy();
  });

  it('asks to reconnect when Nintendo rejected the sign-in', async () => {
    nintendo = { configured: false, nickname: 'Mohi', needs_reconnect: true };
    render(<App />);
    expect(await screen.findByText('Sign-in expired — reconnect')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reconnect/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Sync now/ })).toBeNull();
  });
});

describe('Nintendo in the library', () => {
  beforeEach(() => { window.history.replaceState({}, '', '/library'); });

  it('labels the store on the card and filters by Nintendo', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.getByText('Nintendo · 2020')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Nintendo' }));
    expect(screen.queryByRole('button', { name: 'Hades' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Mario Kart 8 Deluxe' })).toBeTruthy();
  });
});

describe('Nintendo on the game page', () => {
  it('shows the playtime and the last played day in the store section', async () => {
    render(<MemoryRouter><GameDetail card={board.columns[0].cards[1] as unknown as Card} onClose={() => undefined} onSaved={async () => undefined} /></MemoryRouter>);
    const row = (await screen.findByText('Nintendo', { selector: 'strong' })).closest('.store-row')!;
    expect(row.textContent).toContain('4.5 h played');
    expect(row.textContent).toContain(`last played ${new Date('2026-11-28T00:00:00Z').toLocaleDateString()}`);
  });
});
