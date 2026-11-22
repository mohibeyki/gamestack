import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import App from './App';

const card = (id: number, name: string, stores: unknown[]) => ({ id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores, dlc: [] });
const store = (platform: string) => ({ platform, app_id: 'x', title: 'x', playtime_forever: 60, last_played_at: null });
const psnStore = (extra: object = {}) => ({ ...store('PlayStation'), platforms: ['PS4', 'PS5'], image_url: 'https://image.api.playstation.com/art.png', ...extra });
const board = { columns: [{ id: 1, name: 'Owned', position: 1, cards: [card(1, 'Hades', [store('Steam')]), card(2, 'Bloodborne', [psnStore({ trophy_progress: 63 })]), card(3, 'Celeste', [store('Steam'), store('PlayStation')]), card(4, 'Zelda', []), { ...card(5, 'Returnal', [psnStore({ platinum: true, perfect: true, ps_plus: true, owned: true, trophy_progress: 100 })]), game: { igdb_id: 5, name: 'Returnal', cover_url: null, release_date: '2021-04-30' } }] }] };

let psn: { configured: boolean; online_id: string | null; expires_at: string | null; needs_reconnect?: boolean };
let candidates: unknown[];
let boardData: typeof board;
let runList: unknown[];
let calls: { url: string; method: string }[];
const runs = [
  { id: 2, platform: 'psn', status: 'completed', started_at: '2026-11-17T10:00:00Z', summary: { psn_items: 5, already_matched: 1, matched_by_title: 2, unmatched: 1, removed: 0 } },
  { id: 1, platform: 'steam', status: 'completed', started_at: '2026-11-16T10:00:00Z', summary: { steam_items: 3 } },
];

beforeEach(() => {
  psn = { configured: true, online_id: 'sam_ps', expires_at: new Date(Date.now() + 3 * 86400000).toISOString() };
  calls = []; boardData = board; runList = runs;
  candidates = [{ igdb_id: 777, name: 'Astro Bot Rescue', cover_url: null, release_date: '2018-10-02' }];
  window.history.replaceState({}, '', '/sync');
  window.localStorage.setItem('gamestack.profile', '1');
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    calls.push({ url, method });
    const responses: Record<string, unknown> = {
      '/api/v1/profiles': { profiles: [{ id: 1, name: 'Sam' }] },
      '/api/v1/board': boardData,
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: true }, psn },
      '/api/v1/sync/runs': { runs: runList },
      '/api/v1/sync/steam/unmatched': { items: [] },
      '/api/v1/sync/steam/items': { items: [] },
      '/api/v1/sync/gog/unmatched': { items: [] },
      '/api/v1/sync/gog/items': { items: [] },
      '/api/v1/sync/psn/unmatched': { items: [{ title_id: 'concept:123', title: 'Astro Bot', app_type: 'game', platforms: ['PS5'], playtime_forever: 90, sources: ['purchased', 'played'], ps_plus: true, image_url: 'https://image.api.playstation.com/astro.png', trophy_progress: 42 }] },
      '/api/v1/sync/psn/items/concept%3A123/candidates': { candidates },
      '/api/v1/sync/psn/items/concept%3A1/candidates': { candidates },
      '/api/v1/sync/psn/items/concept%3A1/match': {},
      '/api/v1/sync/psn/items': { items: [{ title_id: 'concept:123', title: 'Astro Bot' }] },
      '/api/v1/integrations/psn': method === 'PUT' ? { configured: true, online_id: 'sam_ps' } : undefined,
      '/api/v1/integrations/psn/test': { connected: true, online_id: 'sam_ps' },
      '/api/v1/igdb/search?q=Astro%20Bot': { results: [{ igdb_id: 999, name: 'Astro Bot', cover_url: null }] },
      '/api/v1/sync/psn/items/concept%3A123/match': {},
    };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    if (method === 'DELETE') { psn = { configured: false, online_id: null, expires_at: null }; return new Response(null, { status: 204 }); }
    return new Response(JSON.stringify(responses[url]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('PlayStation sync', () => {
  it('shows the PlayStation card with online id, expiry, run labels and the unmatched row', async () => {
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'PlayStation' })).toBeTruthy();
    expect(await screen.findByText('Signed in as sam_ps')).toBeTruthy();
    expect(screen.getByText('Sign-in expires in 3 days')).toBeTruthy();
    expect(screen.getByText('PlayStation sync #2')).toBeTruthy();
    expect(screen.getByText('Steam sync #1')).toBeTruthy();
    expect(screen.getByText(/5 entries · 1 already linked · 2 title matches · 1 unmatched/)).toBeTruthy();
    expect(await screen.findByText('Astro Bot')).toBeTruthy();
    expect(screen.getByText(/PS5 · 1\.5h/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Sync PlayStation now/ })).toBeTruthy();
  });

  it('matches a PlayStation title through the PSN endpoint with an encoded id', async () => {
    render(<App />);
    await screen.findByText('Astro Bot');
    fireEvent.click(screen.getByRole('button', { name: /Find match/ }));
    fireEvent.click(await screen.findByRole('button', { name: /IGDB #999/ }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/sync/psn/items/concept%3A123/match' && c.method === 'POST')).toBe(true));
  });

  it('connects by saving then testing, and disconnects', async () => {
    psn = { configured: false, online_id: null, expires_at: null };
    render(<App />);
    await screen.findByText('Astro Bot');
    fireEvent.click(screen.getAllByRole('button', { name: /Configure/ })[2]);
    expect(screen.getByRole('link', { name: 'playstation.com' }).getAttribute('rel')).toBe('noreferrer');
    expect(screen.queryByRole('button', { name: 'Disconnect' })).toBeNull();
    fireEvent.change(screen.getByLabelText('NPSSO code'), { target: { value: 'abc' } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    await waitFor(() => expect(screen.getByText('Connected to PlayStation as sam_ps.')).toBeTruthy());
    expect(calls.filter(c => c.url.startsWith('/api/v1/integrations/psn')).map(c => `${c.method} ${c.url}`)).toEqual(['PUT /api/v1/integrations/psn', 'POST /api/v1/integrations/psn/test']);

    psn = { configured: true, online_id: 'sam_ps', expires_at: null };
    fireEvent.click(screen.getAllByRole('button', { name: /Configure/ })[2]);
    fireEvent.click(await screen.findByRole('button', { name: 'Disconnect' }));
    await waitFor(() => expect(screen.getByText('PlayStation disconnected.')).toBeTruthy());
    expect(calls.some(c => c.method === 'DELETE' && c.url === '/api/v1/integrations/psn')).toBe(true);
  });
});

describe('library store labels', () => {
  it('shows store meta and filters by PlayStation', async () => {
    window.history.replaceState({}, '', '/');
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.getByText('Steam + PS · 2020')).toBeTruthy();
    expect(screen.getByText('63%', { exact: false }).textContent).toBe('63%'); // trophy progress replaces the store label and year
    expect(screen.queryByText('PlayStation · 2020')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'PlayStation' }));
    expect(screen.queryByRole('button', { name: 'Hades' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Bloodborne' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Celeste' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Zelda' })).toBeNull();
  });

  it('falls back to the PlayStation artwork, badges platinum and PS Plus, and filters by Platinum', async () => {
    window.history.replaceState({}, '', '/');
    const { container } = render(<App />);
    await screen.findByRole('button', { name: 'Returnal' });
    expect(container.querySelector('img[src="https://image.api.playstation.com/art.png"]')).toBeTruthy();
    expect(screen.getByTitle('Platinum trophy earned')).toBeTruthy();
    expect(screen.getByTitle('PS Plus monthly game')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Platinum / 100%' }));
    expect(screen.getByRole('button', { name: 'Returnal' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Bloodborne' })).toBeNull();
  });

  it('shows PlayStation details in the game detail', async () => {
    window.history.replaceState({}, '', '/');
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Returnal' }));
    const row = document.querySelector('.store-row') as HTMLElement;
    expect(row.textContent).toContain('as “x”'); // the store title differs from the IGDB name
    expect(row.textContent).toContain('PS4, PS5 · 1.0 h played');
    expect([...row.querySelectorAll('.pill')].map(pill => pill.textContent)).toEqual(['Owned', 'PS Plus', '100%', 'Platinum']);
    expect(document.querySelector('.pill-platinum')?.textContent).toBe('Platinum');
  });
});

describe('PlayStation reconnect notice', () => {
  beforeEach(() => window.history.replaceState({}, '', '/'));
  it('appears when Sony rejected the sign-in, and can be dismissed', async () => {
    psn = { configured: true, online_id: 'sam_ps', expires_at: null, needs_reconnect: true };
    render(<App />);
    expect(await screen.findByText(/Your PlayStation sign-in has expired/)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Reconnect' }).getAttribute('href')).toBe('/sync');
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss reconnect notice' }));
    expect(screen.queryByText(/Your PlayStation sign-in/)).toBeNull();
  });
  it('appears when the sign-in expires within 7 days', async () => {
    render(<App />);
    expect(await screen.findByText(/Your PlayStation sign-in expires in 3 days/)).toBeTruthy();
  });
  it('stays away when far from expiry or never connected', async () => {
    psn = { configured: true, online_id: 'sam_ps', expires_at: new Date(Date.now() + 30 * 86400000).toISOString() };
    const view = render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.queryByText(/Your PlayStation sign-in/)).toBeNull();
    view.unmount();
    psn = { configured: false, online_id: null, expires_at: null, needs_reconnect: false };
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.queryByText(/Your PlayStation sign-in/)).toBeNull();
  });
});

describe('PlayStation sync page details', () => {
  it('shows the Reconnect state on the card', async () => {
    psn = { configured: true, online_id: 'sam_ps', expires_at: null, needs_reconnect: true };
    render(<App />);
    expect(await screen.findByText('Sign-in expired — reconnect')).toBeTruthy();
    expect(screen.getAllByText('Connected')).toHaveLength(2); // only IGDB and Steam
    expect(screen.getByRole('button', { name: /Reconnect/ })).toBeTruthy();
  });

  it('shows image, pills and suggestions on an unmatched row and matches from a suggestion', async () => {
    candidates = [{ igdb_id: 777, name: 'Astro Bot Rescue', cover_url: null, release_date: '2018-10-02' }];
    const { container } = render(<App />);
    await screen.findByText('Astro Bot');
    expect(container.querySelector('img.unmatched-thumb')?.getAttribute('src')).toBe('https://image.api.playstation.com/astro.png');
    for (const label of ['Owned', 'Played', 'PS Plus', '42%']) expect(screen.getByText(label)).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: 'Match Astro Bot Rescue' }));
    await waitFor(() => expect(calls.some(c => c.url === '/api/v1/sync/psn/items/concept%3A123/match' && c.method === 'POST')).toBe(true));
  });

  it('says so quietly when there are no suggestions', async () => {
    candidates = [];
    render(<App />);
    expect(await screen.findByText('No suggestions')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Find match/ })).toBeTruthy();
  });

  it('reports sources that were skipped in a run', async () => {
    runList = [{ id: 3, platform: 'psn', status: 'completed', started_at: '2026-11-18T10:00:00Z', summary: { psn_items: 4, matched_by_store_id: 2, trophy_titles: 3, skipped_sources: [{ source: 'purchased', error: 'Sony said no' }] } }];
    render(<App />);
    expect(await screen.findByText('Purchased list unavailable: Sony said no')).toBeTruthy();
    expect(screen.getByText(/2 ID matches/)).toBeTruthy();
    expect(screen.getByText(/3 trophy titles/)).toBeTruthy();
  });
});
