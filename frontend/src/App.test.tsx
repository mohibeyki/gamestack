import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import { withLocalSession } from './testsession';

const board = { columns: [{
  id: 1, name: 'Owned', position: 1024, cards: [{
    id: 10, igdb_id: 1877, position: 1024, notes: '', user_rating: 4, finish_date: null,
    game: { igdb_id: 1877, name: 'Cyberpunk 2077', slug: 'cyberpunk-2077', cover_url: null, aggregated_rating: 87, release_date: '2020-12-10' },
    stores: [{ platform: 'Steam', app_id: '1091500', title: 'Cyberpunk 2077', playtime_forever: 120, last_played_at: null }],
    dlc: [{ igdb_id: 17000, name: 'Phantom Liberty', cover_url: null }],
  }],
}, { id: 2, name: 'Wishlist', position: 2048, cards: [] }] };

beforeEach(() => {
  window.history.replaceState({}, '', '/library');
  vi.stubGlobal('fetch', vi.fn(withLocalSession(async (url: string) => {
    const responses: Record<string, unknown> = {
      '/api/v1/board': board,
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: true }, psn: { configured: false, online_id: null, expires_at: null } },
      '/api/v1/sync/runs': { runs: [] },
      '/api/v1/sync/step': { runs: [], advanced: null, pending: false },
      '/api/v1/sync/steam/unmatched': { items: [] },
      '/api/v1/sync/steam/items': { items: [{ app_id: '1091500', title: 'Cyberpunk 2077' }] },
      '/api/v1/sync/gog/unmatched': { items: [] },
      '/api/v1/sync/nintendo/unmatched': { items: [] },
      '/api/v1/sync/nintendo/items': { items: [] },
      '/api/v1/sync/xbox/unmatched': { items: [] },
      '/api/v1/sync/xbox/items': { items: [] },
      '/api/v1/sync/gog/items': { items: [] },
      '/api/v1/sync/psn/unmatched': { items: [] },
      '/api/v1/sync/psn/items': { items: [] },
    };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(responses[url]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  })));
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe('Gamestack workspace', () => {
  it('shows status tabs with counts and opens a game without touching the DLC list', async () => {
    render(<App />);
    expect(await screen.findByRole('button', { name: 'Cyberpunk 2077' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^All\s*1$/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Owned\s*1$/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Wishlist\s*0$/ })).toBeTruthy();
    expect(screen.getByText('1 game across 2 statuses')).toBeTruthy();
    expect(screen.getByLabelText('Your rating: 4 out of 5')).toBeTruthy();
    expect(screen.queryByText('2.0h played')).toBeNull();

    fireEvent.click(screen.getByText('1 DLC / expansions'));
    expect(screen.queryByRole('button', { name: 'Save changes' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Cyberpunk 2077' }));
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeTruthy();
  });

  it('lists Home first in the navigation, opens on it, and keeps the Library at /library', async () => {
    window.history.replaceState({}, '', '/');
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Now playing' })).toBeTruthy();
    const links = within(screen.getByRole('navigation', { name: 'Main navigation' })).getAllByRole('link');
    expect(links.map(link => link.textContent)).toEqual(['Home', 'Library', 'Upcoming', 'Play together', 'Settings']);
    expect(links[0].getAttribute('aria-current')).toBe('page');
    fireEvent.click(links[1]);
    expect(await screen.findByRole('button', { name: 'Cyberpunk 2077' })).toBeTruthy();
    expect(window.location.pathname).toBe('/library');
    expect(screen.getByRole('link', { name: 'Library' }).getAttribute('aria-current')).toBe('page');
    expect(screen.getByRole('heading', { name: 'Library' })).toBeTruthy();
  });

  it('filters by search text, updates tab counts, and restores the grid when cleared', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Cyberpunk 2077' });
    fireEvent.change(screen.getByRole('textbox', { name: 'Find a game' }), { target: { value: 'missing' } });
    expect(screen.queryByRole('button', { name: 'Cyberpunk 2077' })).toBeNull();
    expect(screen.getByText('No games match')).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Owned\s*0$/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(screen.getByRole('button', { name: 'Cyberpunk 2077' })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Owned\s*1$/ })).toBeTruthy();
  });

  it('adds from the selected status rather than the default wishlist', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Cyberpunk 2077' });
    fireEvent.click(screen.getByRole('tab', { name: /^Owned/ }));
    fireEvent.click(screen.getByRole('button', { name: /Add game/ }));
    expect((screen.getByRole('combobox', { name: 'Put new game in' }) as HTMLSelectElement).value).toBe('1');
  });

  it('navigates to connections and displays real overview data', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Cyberpunk 2077' });
    expect(screen.getByRole('link', { name: 'Library' }).getAttribute('aria-current')).toBe('page');
    fireEvent.click(screen.getByRole('link', { name: 'Settings' }));
    fireEvent.click(await screen.findByRole('link', { name: 'Stores & Sync' }));
    expect(await screen.findByRole('heading', { name: 'Connections' })).toBeTruthy();
    await waitFor(() => expect(screen.getByLabelText('Sync overview').textContent).toContain('Library entries1'));
    expect(screen.getByRole('link', { name: 'Settings' }).getAttribute('aria-current')).toBe('page');
    expect(screen.getAllByText('Connected')).toHaveLength(1);
    fireEvent.click(screen.getByRole('link', { name: 'Library' }));
    expect(await screen.findByRole('button', { name: 'Cyberpunk 2077' })).toBeTruthy();
  });

  it('resumes tracking a sync that was already running when the page loaded', async () => {
    const run = { id: 7, platform: 'steam', status: 'running', started_at: '2026-11-17T10:00:00Z', finished_at: null, summary: {}, error_message: null };
    const base = (fetch as unknown as { getMockImplementation: () => (url: string) => Promise<Response> }).getMockImplementation();
    vi.stubGlobal('fetch', vi.fn(withLocalSession(async (url: string) => {
      if (url === '/api/v1/sync/runs') return new Response(JSON.stringify({ runs: [run] }), { status: 200 });
      if (url === '/api/v1/sync/step') return new Response(JSON.stringify({ runs: [run], advanced: null, pending: false }), { status: 200 });
      if (url === '/api/v1/sync/runs/7') return new Response(JSON.stringify(run), { status: 200 });
      return base(url);
    })));
    window.history.replaceState({}, '', '/sync');
    render(<App />);
    expect(await screen.findByRole('button', { name: /Syncing/ })).toBeTruthy();
  });
});
