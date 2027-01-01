import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';
import { withLocalSession } from './testsession';

const card = (id: number, name: string, stores: unknown[]) => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores, dlc: [] });
const store = (platform: string, extra: object = {}) => ({ platform, app_id: 'x', title: 'x', playtime_forever: platform === 'GOG' ? null : 60, last_played_at: null, ...extra });
const board = { columns: [{ id: 1, name: 'Owned', position: 1, cards: [card(1, 'Hades', [store('Steam')]), card(2, 'Witcher', [store('GOG')]), card(3, 'Celeste', [store('Steam'), store('PlayStation'), store('GOG')]), card(4, 'Zelda', []), card(5, 'Art Only', [store('GOG', { image_url: 'https://images.gog.test/art.jpg' })])] }] };

const LOGIN_URL = 'https://auth.example.test/auth?client_id=1&response_type=code';
let gog: { configured: boolean; username: string | null; needs_reconnect?: boolean; login_url?: string };
let calls: { url: string; method: string; body?: string }[];
let runList: unknown[];

beforeEach(() => {
  gog = { configured: true, username: 'galaxy_fan', login_url: LOGIN_URL };
  calls = []; runList = [
    { id: 3, platform: 'gog', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: { gog_items: 6, already_matched: 1, matched_by_gog_id: 2, matched_by_title: 1, unmatched: 1, removed: 0, other_items: 1 } },
  ];
  window.history.replaceState({}, '', '/sync');
  vi.stubGlobal('fetch', vi.fn(withLocalSession(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    calls.push({ url, method, body: init?.body as string | undefined });
    const responses: Record<string, unknown> = {
      '/api/v1/board': board,
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: false }, psn: { configured: false, online_id: null, expires_at: null }, gog },
      '/api/v1/sync/runs': { runs: runList },
      '/api/v1/sync/step': { runs: [], advanced: null, pending: false },
      '/api/v1/sync/steam/unmatched': { items: [] },
      '/api/v1/sync/steam/items': { items: [] },
      '/api/v1/sync/psn/unmatched': { items: [] },
      '/api/v1/sync/psn/items': { items: [] },
      '/api/v1/sync/gog/unmatched': { items: [{ product_id: '1207658924', title: 'Mystery Game', app_type: 'game', igdb_id: null, image_url: 'https://images.gog.test/m.jpg' }] },
      '/api/v1/sync/nintendo/unmatched': { items: [] },
      '/api/v1/sync/nintendo/items': { items: [] },
      '/api/v1/sync/xbox/unmatched': { items: [] },
      '/api/v1/sync/xbox/items': { items: [] },
      '/api/v1/sync/gog/items': { items: [{ product_id: '1207658924', title: 'Mystery Game' }, { product_id: '2', title: 'Other' }] },
      '/api/v1/integrations/gog': method === 'PUT' ? { configured: true, username: 'galaxy_fan' } : undefined,
      '/api/v1/integrations/gog/test': { connected: true, username: 'galaxy_fan' },
      '/api/v1/igdb/search?q=Mystery%20Game': { results: [{ igdb_id: 999, name: 'Mystery Game', cover_url: null }] },
      '/api/v1/sync/gog/items/1207658924/match': {},
      '/api/v1/sync/gog/items/1207658924/classification': {},
      '/api/v1/sync/gog': { id: 9, status: 'queued' },
      '/api/v1/sync/runs/9': { id: 9, platform: 'gog', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: {} },
    };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    if (method === 'DELETE') { gog = { configured: false, username: null }; return new Response(null, { status: 204 }); }
    return new Response(JSON.stringify(responses[url]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  })));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('GOG sync page', () => {
  it('shows the GOG card, run summary, count and the unmatched row', async () => {
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'GOG' })).toBeTruthy();
    expect(await screen.findByText('Signed in as galaxy_fan')).toBeTruthy();
    expect(screen.getByText('GOG sync #3')).toBeTruthy();
    expect(screen.getByText(/6 entries · 1 already linked · 2 ID matches · 1 title matches · 1 unmatched · 0 removed · 1 non-games ignored/)).toBeTruthy();
    expect(screen.getByText(/Synced .* · 2 in your library/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /needs? a match/ })).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'GOG' }).closest('article')!.querySelector('svg.provider-icon')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /Sync now/ })).toHaveLength(1);
    expect(await screen.findByText('Mystery Game')).toBeTruthy();
    expect(screen.getByText(/GOG product 1207658924/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Sync now\s+GOG/ })).toBeTruthy();
  });

  it('starts a GOG sync', async () => {
    render(<App />);
    await screen.findByText('Signed in as galaxy_fan');
    await waitFor(() => expect(screen.getByRole('button', { name: /Sync now\s+GOG/ }).hasAttribute('disabled')).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: /Sync now\s+GOG/ }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/sync/gog' && c.method === 'POST')).toBe(true));
    expect(await screen.findByText('GOG sync completed.')).toBeTruthy();
  });

  it('matches and hides GOG titles through the GOG endpoints', async () => {
    render(<App />);
    await screen.findByText('Mystery Game');
    fireEvent.click(screen.getByRole('button', { name: /Find match/ }));
    fireEvent.click(await screen.findByRole('button', { name: /IGDB #999/ }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/sync/gog/items/1207658924/match' && c.method === 'POST' && c.body === '{"igdb_id":999}')).toBe(true));
    fireEvent.click(screen.getByRole('button', { name: /Not a game/ }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/sync/gog/items/1207658924/classification' && c.method === 'PATCH')).toBe(true));
  });

  it('connects with a pasted code or URL (saved then tested), and disconnects', async () => {
    gog = { configured: false, username: null, login_url: LOGIN_URL };
    render(<App />);
    await screen.findByText('Mystery Game');
    fireEvent.click(screen.getByRole('button', { name: /Connect\s+GOG/ }));
    expect((await screen.findByRole('link', { name: 'the GOG sign-in page' })).getAttribute('href')).toBe(LOGIN_URL);
    expect(screen.queryByRole('button', { name: 'Disconnect' })).toBeNull();
    expect(screen.queryByText(/replaces the old account/)).toBeNull();
    const url = 'https://embed.gog.com/on_login_success?origin=client&code=abc123';
    fireEvent.change(screen.getByLabelText('Code or redirect URL'), { target: { value: url } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    await waitFor(() => expect(screen.getByText('Connected to GOG as galaxy_fan.')).toBeTruthy());
    expect(calls.filter(c => c.url.startsWith('/api/v1/integrations/gog')).map(c => `${c.method} ${c.url}`)).toEqual(['PUT /api/v1/integrations/gog', 'POST /api/v1/integrations/gog/test']);
    expect(JSON.parse(calls.find(c => c.method === 'PUT')?.body ?? '{}')).toEqual({ code: url });

    gog = { configured: true, username: 'galaxy_fan' };
    cleanup();
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Configure\s+GOG/ }));
    expect(screen.getByText("If you connect a different GOG account, it replaces the old account's data.")).toBeTruthy();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect' }));
    expect(calls.some(c => c.method === 'DELETE')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Disconnect' }));
    expect(confirm).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(screen.getByText('GOG disconnected.')).toBeTruthy());
    expect(calls.some(c => c.method === 'DELETE' && c.url === '/api/v1/integrations/gog')).toBe(true);
  });

  it('shows the Reconnect state on the card', async () => {
    gog = { configured: false, username: 'galaxy_fan', needs_reconnect: true };
    render(<App />);
    expect(await screen.findByText('Sign-in expired — reconnect')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reconnect/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Sync now/ })).toBeNull();
  });
});

describe('GOG in the library', () => {
  beforeEach(() => { window.history.replaceState({}, '', '/library'); });

  it('shows store labels and filters by GOG', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.getAllByText('GOG · 2020')).toHaveLength(2);
    expect(screen.getByText('Steam + PS + GOG · 2020')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Celeste, on Steam, PlayStation, GOG' }).closest('.tile')!.querySelectorAll('.tile-stores svg')).toHaveLength(3);
    expect(screen.getByRole('button', { name: 'Hades' }).closest('.tile')!.querySelector('.tile-stores')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'GOG' }));
    expect(screen.queryByRole('button', { name: 'Hades' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Witcher' })).toBeTruthy();
    expect(screen.getByRole('button', { name: /^Celeste/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Zelda' })).toBeNull();
  });

  it('falls back to the GOG artwork when IGDB has no cover', async () => {
    render(<App />);
    const open = await screen.findByRole('button', { name: 'Art Only' });
    expect(open.querySelector('img')?.getAttribute('src')).toBe('https://images.gog.test/art.jpg');
  });

  it('shows a reconnect banner when the GOG sign-in was rejected', async () => {
    gog = { configured: false, username: 'galaxy_fan', needs_reconnect: true };
    render(<App />);
    expect(await screen.findByText(/Your GOG sign-in has expired\./)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Reconnect' }).getAttribute('href')).toBe('/sync');
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss GOG reconnect notice' }));
    expect(screen.queryByText(/Your GOG sign-in has expired\./)).toBeNull();
  });

  it('lists the GOG store in the game detail', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Witcher' }));
    const row = (await screen.findByText('Stores')).closest('.detail-section') as HTMLElement;
    expect(row.textContent).toContain('GOG');
    expect(row.textContent).toContain('Owned');
    expect(row.textContent).not.toContain('h played');
  });
});
