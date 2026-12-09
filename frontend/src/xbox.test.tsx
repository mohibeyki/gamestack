import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import App from './App';
import AccountPage from './account';
import { AuthGate } from './auth';

const discord = { id: '1', name: 'alice', avatar_url: null, linked_at: '2026-01-01T00:00:00+00:00' };
const xboxLink = { id: '2535', name: 'Master Chief', avatar_url: null, linked_at: '2026-02-01T00:00:00+00:00' };
const me = (xbox: object | null) => ({ auth: 'accounts', signup: 'open', user: { id: 1, display_name: 'Alice', avatar_url: null, is_admin: false, providers: { discord, steam: null, xbox } } });
const xboxStore = { platform: 'Xbox', app_id: '1234', title: 'Halo Infinite', playtime_forever: 600, last_played_at: '2026-11-28T00:00:00Z', image_url: null, achievements_earned: 5, achievements_total: 5, perfect: true };
const card = { id: 1, igdb_id: 1, position: 1, notes: '', user_rating: null, finish_date: null, game: { igdb_id: 1, name: 'Halo Infinite', cover_url: null, release_date: '2021-12-08' }, stores: [xboxStore], dlc: [] };
const base = { igdb: { configured: true }, steam: { configured: false }, psn: { configured: false, online_id: null, expires_at: null }, gog: { configured: false, username: null }, nintendo: { configured: false, nickname: null } };
const serviceOk = { igdb: { configured: true, message: null }, steam: { configured: true, message: null }, xbox: { configured: true, message: null } };

let session: unknown;
let integrations: unknown;
let providers: string[];

beforeEach(() => {
  window.localStorage.clear();
  providers = ['discord', 'xbox'];
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    const responses: Record<string, unknown> = {
      '/api/auth/me': session,
      '/api/auth/providers': { auth: 'accounts', signup: 'open', providers },
      '/api/v1/integrations': integrations,
      '/api/v1/board': { columns: [{ id: 1, name: 'Owned', position: 1, cards: [card] }] },
      '/api/v1/sync/runs': { runs: [] },
      '/api/v1/sync/step': { runs: [], advanced: null, pending: false },
      '/api/v1/sync/xbox/unmatched': { items: [{ title_id: '99', title: 'Forza', app_type: 'game', igdb_id: null, playtime_forever: 30, achievements_earned: 1, achievements_total: 4, trophy_progress: 25 }] },
      '/api/v1/sync/xbox/items': { items: [{ title_id: '99', title: 'Forza' }, { title_id: '1234', title: 'Halo Infinite' }] },
    };
    return new Response(JSON.stringify(url in responses ? responses[url] : url.startsWith('/api/v1/sync/') ? { items: [] } : {}), { status: 200 });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Xbox on the Sync page', () => {
  beforeEach(() => { window.history.replaceState({}, '', '/sync'); });

  it('shows the linked gamertag, the count, the sync button and the unmatched title', async () => {
    session = me(xboxLink);
    integrations = { ...base, service: serviceOk, xbox: { configured: true, gamertag: 'Master Chief', needs_reconnect: false } };
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Xbox' })).toBeTruthy();
    expect(await screen.findByText('Linked as Master Chief')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Sync now\s+Xbox/ })).toBeTruthy();
    expect(await screen.findByRole('button', { name: /1 needs a match/ })).toBeTruthy();
  });

  it('offers a link to sign in with Xbox when it is not linked', async () => {
    session = me(null);
    integrations = { ...base, service: serviceOk, xbox: { configured: false, gamertag: null, needs_reconnect: false } };
    render(<App />);
    expect((await screen.findByRole('link', { name: 'Link Xbox' })).getAttribute('href')).toBe('/api/auth/xbox/login?link=1');
  });

  it('asks to reconnect when the Xbox sign-in expired', async () => {
    session = me(xboxLink);
    integrations = { ...base, service: serviceOk, xbox: { configured: false, gamertag: 'Master Chief', needs_reconnect: true } };
    render(<App />);
    expect(await screen.findByText('Sign-in expired — reconnect')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Sync now\s+Xbox/ })).toBeNull();
  });

  it('shows the server message when Xbox is not set up', async () => {
    session = me(null);
    integrations = { ...base, service: { ...serviceOk, xbox: { configured: false, message: 'Set XBOX_CLIENT_ID and XBOX_CLIENT_SECRET in .env' } }, xbox: { configured: false, gamertag: null, needs_reconnect: false } };
    render(<App />);
    expect(await screen.findByText('Set XBOX_CLIENT_ID and XBOX_CLIENT_SECRET in .env')).toBeTruthy();
  });
});

describe('Xbox on the Account page', () => {
  beforeEach(() => { window.history.replaceState({}, '', '/account'); });
  const renderAccount = () => render(<MemoryRouter><AuthGate><AccountPage /></AuthGate></MemoryRouter>);

  it('links, and warns with a Reconnect link when the sign-in expired', async () => {
    session = me(xboxLink);
    integrations = { ...base, service: serviceOk, xbox: { configured: false, gamertag: 'Master Chief', needs_reconnect: true } };
    renderAccount();
    expect((await screen.findByRole('link', { name: /Reconnect\s+Xbox/ })).getAttribute('href')).toBe('/api/auth/xbox/login?link=1');
    expect(screen.getByText('Sign-in expired. Reconnect to keep syncing.')).toBeTruthy();
  });

  it('offers Link Xbox when it is not linked', async () => {
    session = me(null);
    integrations = { ...base, service: serviceOk };
    renderAccount();
    expect((await screen.findByRole('link', { name: /Link\s+Xbox/ })).getAttribute('href')).toBe('/api/auth/xbox/login?link=1');
  });

  it('shows why Xbox is missing when the server has no Azure app', async () => {
    providers = ['discord'];
    session = me(null);
    integrations = { ...base, service: { ...serviceOk, xbox: { configured: false, message: 'Xbox is not set up on this server yet' } } };
    renderAccount();
    expect(await screen.findByText('Xbox is not set up on this server yet')).toBeTruthy();
  });
});

describe('Xbox sign-in', () => {
  it('shows a Sign in with Xbox button and a clear error for an account without a profile', async () => {
    window.history.replaceState({}, '', '/?auth_error=xbox_no_profile');
    session = undefined;
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url === '/api/auth/me'
      ? new Response(JSON.stringify({ detail: 'Sign in required' }), { status: 401, headers: { 'X-Gamestack-Auth': 'required' } })
      : new Response(JSON.stringify({ auth: 'accounts', signup: 'open', providers: ['discord', 'xbox'] }), { status: 200 })));
    render(<AuthGate><p>the app</p></AuthGate>);
    expect((await screen.findByRole('link', { name: /Sign in with Xbox/ })).getAttribute('href')).toBe('/api/auth/xbox/login');
    expect(screen.getByText(/no Xbox profile/)).toBeTruthy();
  });
});
