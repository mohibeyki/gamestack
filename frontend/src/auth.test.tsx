import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthGate } from './auth';
import { api } from './api';

type Reply = { status: number; body?: unknown; headers?: Record<string, string> };
let routes: Record<string, Reply>;
let calls: { url: string; method: string }[];

const reply = ({ status, body, headers }: Reply) => new Response(status === 204 ? null : JSON.stringify(body ?? {}), { status, headers });

beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState({}, '', '/');
  calls = [];
  routes = {
    'GET /api/auth/me': { status: 200, body: { auth: 'accounts', user: { id: 1, display_name: 'Alice', avatar_url: null, is_admin: false, providers: { discord: null, steam: null } } } },
    'GET /api/auth/providers': { status: 200, body: { auth: 'accounts', providers: ['discord', 'steam'] } },
  };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    calls.push({ url, method });
    const found = routes[`${method} ${url}`];
    return found ? reply(found) : reply({ status: 500, body: { detail: 'unexpected' } });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const signedOut: Reply = { status: 401, body: { detail: 'Sign in required' }, headers: { 'X-Gamestack-Auth': 'required' } };

describe('sign-in', () => {
  it('gives every provider an identical button with its icon', async () => {
    routes['GET /api/auth/me'] = signedOut;
    render(<AuthGate><p>the app</p></AuthGate>);
    const buttons = [await screen.findByRole('link', { name: /Sign in with Discord/ }), screen.getByRole('link', { name: /Sign in with Steam/ })];
    for (const button of buttons) {
      const icon = button.querySelector('svg');
      expect(icon).toBeTruthy();
      expect(icon?.getAttribute('aria-hidden')).toBe('true');
      expect(button.classList.contains('sign-in-button')).toBe(true);
    }
    expect(buttons[0].className.split(' ').filter(c => !c.startsWith('sign-in-') || c === 'sign-in-button'))
      .toEqual(buttons[1].className.split(' ').filter(c => !c.startsWith('sign-in-') || c === 'sign-in-button'));
  });

  it('shows Sign in with Discord and Steam buttons instead of the app when nobody is signed in', async () => {
    routes['GET /api/auth/me'] = signedOut;
    render(<AuthGate><p>the app</p></AuthGate>);
    const link = await screen.findByRole('link', { name: /Sign in with Discord/ });
    expect(link.getAttribute('href')).toBe('/api/auth/discord/login');
    expect(screen.getByRole('link', { name: /Sign in with Steam/ }).getAttribute('href')).toBe('/api/auth/steam/login');
    expect(screen.queryByText('the app')).toBeNull();
  });

  it('only offers the providers the server has configured', async () => {
    routes['GET /api/auth/me'] = signedOut;
    routes['GET /api/auth/providers'] = { status: 200, body: { auth: 'accounts', providers: ['steam'] } };
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByRole('link', { name: /Sign in with Steam/ })).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Sign in with Discord/ })).toBeNull();
  });

  it('offers both when the provider list cannot be loaded', async () => {
    routes['GET /api/auth/me'] = signedOut;
    delete routes['GET /api/auth/providers'];
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByRole('link', { name: /Sign in with Discord/ })).toBeTruthy();
    expect(screen.getByRole('link', { name: /Sign in with Steam/ })).toBeTruthy();
  });

  it('carries the invite token of /invite/<token> into both sign-in links', async () => {
    routes['GET /api/auth/me'] = signedOut;
    window.history.replaceState({}, '', '/invite/abc-123_x');
    render(<AuthGate><p>the app</p></AuthGate>);
    expect((await screen.findByRole('link', { name: /Sign in with Discord/ })).getAttribute('href')).toBe('/api/auth/discord/login?invite=abc-123_x');
    expect(screen.getByRole('link', { name: /Sign in with Steam/ }).getAttribute('href')).toBe('/api/auth/steam/login?invite=abc-123_x');
    expect(screen.getByText(/You have been invited/)).toBeTruthy();
  });

  it.each([
    ['invite_invalid', /invite link is no longer valid/],
    ['steam_error', /Steam didn’t confirm/],
    ['already_linked', /already belongs to another Gamestack user/],
  ])('has a friendly message for %s', async (code, text) => {
    routes['GET /api/auth/me'] = signedOut;
    window.history.replaceState({}, '', `/?auth_error=${code}`);
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText(text)).toBeTruthy();
  });

  it('explains an invite-required refusal and removes the error from the address', async () => {
    routes['GET /api/auth/me'] = signedOut;
    window.history.replaceState({}, '', '/?auth_error=invite_required&x=1');
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText(/invitation only/)).toBeTruthy();
    expect(window.location.search).toBe('?x=1');
  });

  it('has a plain message for codes it does not know', async () => {
    routes['GET /api/auth/me'] = signedOut;
    window.history.replaceState({}, '', '/?auth_error=whatever');
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText('Sign-in failed. Try again.')).toBeTruthy();
  });

  it('goes back to the sign-in screen when any request is answered 401 by the session check', async () => {
    routes['GET /api/v1/board'] = signedOut;
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText('the app')).toBeTruthy();
    await expect(api.board()).rejects.toThrow('Sign in to continue.');
    expect(await screen.findByRole('link', { name: /Sign in with Discord/ })).toBeTruthy();
    expect(screen.queryByText('the app')).toBeNull();
  });

  it('shows an error with Retry, not the app, when the session check fails', async () => {
    routes['GET /api/auth/me'] = { status: 503, body: { detail: 'Server down' } };
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText('Could not check the sign-in (503)')).toBeTruthy();
    expect(screen.queryByText('the app')).toBeNull();
    routes['GET /api/auth/me'] = { status: 200, body: { auth: 'none', user: null } };
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('the app')).toBeTruthy();
  });

  it('opens the app when the server has no sign-in', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: { auth: 'none', user: null } };
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText('the app')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Sign in/ })).toBeNull();
  });
});

describe('account badge', () => {
  it('shows the avatar initial and name as a link to the account page, and signs out', async () => {
    const { AccountBadge } = await import('./auth');
    routes['POST /api/auth/logout'] = { status: 204 };
    render(<MemoryRouter><AuthGate><AccountBadge /></AuthGate></MemoryRouter>);
    expect((await screen.findByRole('link', { name: /Alice/ })).getAttribute('href')).toBe('/account');
    expect(screen.getByText('A')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('link', { name: /Sign in with Discord/ })).toBeTruthy();
    expect(calls.filter(call => call.method === 'POST')).toEqual([{ url: '/api/auth/logout', method: 'POST' }]);
  });

  it('shows Local, with no link and no Sign out, when the server has no sign-in', async () => {
    const { AccountBadge } = await import('./auth');
    routes['GET /api/auth/me'] = { status: 200, body: { auth: 'none', user: null } };
    render(<MemoryRouter><AuthGate><AccountBadge /><p>the app</p></AuthGate></MemoryRouter>);
    await waitFor(() => expect(screen.getByText('the app')).toBeTruthy());
    expect(screen.getByText('Local')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Local/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull();
  });
});

describe('requests', () => {
  it('never send the old profile header', async () => {
    routes['GET /api/v1/board'] = { status: 200, body: { columns: [] } };
    const fetchMock = fetch as unknown as { mock: { calls: [string, RequestInit?][] } };
    render(<AuthGate><p>the app</p></AuthGate>);
    await screen.findByText('the app');
    await api.board();
    expect(fetchMock.mock.calls.length).toBeGreaterThan(1);
    for (const [, init] of fetchMock.mock.calls) expect(JSON.stringify(init?.headers ?? {}).toLowerCase()).not.toContain('x-gamestack-profile');
  });
});
