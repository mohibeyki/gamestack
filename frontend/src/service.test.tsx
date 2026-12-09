import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import SyncPage from './sync';
import { AuthGate } from './auth';

const discord = { id: '1', name: 'alice', avatar_url: null, linked_at: '2026-01-01T00:00:00+00:00' };
const steamLink = { id: '76561198000000001', name: 'Gaby', avatar_url: null, linked_at: '2026-02-01T00:00:00+00:00' };
const me = (steam: object | null) => ({ auth: 'accounts', signup: 'open', user: { id: 1, display_name: 'Alice', avatar_url: null, is_admin: false, providers: { discord, steam } } });
const ready = { igdb: { configured: true, message: null }, steam: { configured: true, message: null } };
const stores = { psn: { configured: false, online_id: null, expires_at: null }, gog: { configured: false, username: null }, nintendo: { configured: false, nickname: null } };

let session: unknown;
let integrations: unknown;
let calls: { url: string; method: string; body?: string }[];

beforeEach(() => {
  window.localStorage.clear();
  calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? 'GET', body: init?.body as string | undefined });
    if (url === '/api/auth/me') return new Response(JSON.stringify(session), { status: 200 });
    if (url === '/api/v1/integrations') return new Response(JSON.stringify(integrations), { status: 200 });
    if (url === '/api/v1/sync/runs') return new Response(JSON.stringify({ runs: [] }), { status: 200 });
    if (url === '/api/v1/sync/step') return new Response(JSON.stringify({ runs: [], advanced: null, pending: false }), { status: 200 });
    if (url === '/api/v1/sync/steam' && init?.method === 'POST') return new Response(JSON.stringify({ id: 3, status: 'queued' }), { status: 202 });
    if (url.startsWith('/api/v1/sync/')) return new Response(JSON.stringify({ items: [] }), { status: 200 });
    return new Response(JSON.stringify({}), { status: 200 });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const renderPage = () => render(<MemoryRouter><AuthGate><SyncPage /></AuthGate></MemoryRouter>);

describe('Sync page: server setup and per-user stores', () => {
  it('lists only the stores, with no IGDB card', async () => {
    session = me(steamLink);
    integrations = { service: ready, steam: { configured: true, linked: true, import_wishlist: true }, ...stores };
    renderPage();
    await screen.findByRole('heading', { name: 'Steam' });
    expect(screen.getAllByRole('heading', { level: 2 }).map(h => h.textContent)).toEqual(expect.arrayContaining(['Steam', 'PlayStation', 'GOG', 'Nintendo', 'Xbox']));
    expect(screen.queryByRole('heading', { name: 'IGDB' })).toBeNull();
    expect(screen.queryByText(/Twitch/)).toBeNull();
    expect(document.querySelectorAll('.integration-card')).toHaveLength(5);
  });

  it('shows the linked Steam account with a Sync button that starts the sync', async () => {
    session = me(steamLink);
    integrations = { service: ready, steam: { configured: true, linked: true, import_wishlist: true }, ...stores };
    renderPage();
    expect(await screen.findByText('Linked as Gaby')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /Sync now/ })).toHaveLength(1);
    expect(screen.getByLabelText('Import Steam wishlist').closest('article')).toBe(screen.getByRole('heading', { name: 'Steam' }).closest('article'));
    expect(screen.getByText('Not synced yet')).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Steam' }).closest('article')!.querySelector('svg.provider-icon')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Sync now/ }));
    expect(await screen.findByRole('button', { name: /Syncing/ })).toHaveProperty('disabled', true);
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({ url: '/api/v1/sync/steam', method: 'POST' })));
  });

  it('points to the Account page when Steam is not linked', async () => {
    session = me(null);
    integrations = { service: ready, steam: { configured: false, linked: false, import_wishlist: true }, ...stores };
    renderPage();
    expect(await screen.findByText('Link Steam on the Account page')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Link Steam' }).getAttribute('href')).toBe('/account');
    expect(screen.queryByLabelText(/Steam Web API key/)).toBeNull();
  });

  it('asks for a SteamID, and never a key, when the server has no sign-in', async () => {
    session = { auth: 'none', user: null };
    integrations = { service: ready, steam: { configured: false, linked: false, import_wishlist: true }, ...stores };
    renderPage();
    const steamCard = (await screen.findByRole('heading', { name: 'Steam' })).closest('article')!;
    fireEvent.click(steamCard.querySelector('button')!);
    expect(await screen.findByLabelText('SteamID64')).toBeTruthy();
    expect(screen.queryByLabelText(/API key/)).toBeNull();
  });

  it('tells an admin to set STEAM_API_KEY and others that Steam is not set up', async () => {
    session = me(steamLink);
    integrations = { service: { igdb: ready.igdb, steam: { configured: false, message: 'Set STEAM_API_KEY in .env' } }, steam: { configured: false, linked: true }, ...stores };
    renderPage();
    expect(await screen.findByText('Set STEAM_API_KEY in .env')).toBeTruthy();
    cleanup();
    integrations = { service: { igdb: ready.igdb, steam: { configured: false, message: 'Steam sync is not set up on this server yet' } }, steam: { configured: false, linked: true }, ...stores };
    renderPage();
    expect(await screen.findByText('Steam sync is not set up on this server yet')).toBeTruthy();
  });

  it('shows the IGDB not-configured message for an admin and for another user', async () => {
    session = me(steamLink);
    integrations = { service: { igdb: { configured: false, message: 'Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env' }, steam: ready.steam }, steam: { configured: true, linked: true }, ...stores };
    renderPage();
    expect(await screen.findByText('Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env')).toBeTruthy();
    cleanup();
    integrations = { service: { igdb: { configured: false, message: 'Game search is not set up on this server yet' }, steam: ready.steam }, steam: { configured: true, linked: true }, ...stores };
    renderPage();
    expect(await screen.findByText('Game search is not set up on this server yet')).toBeTruthy();
  });
});
