import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
  routes = { 'GET /api/auth/me': { status: 200, body: { auth: 'discord', user: { id: 1, username: 'Alice', avatar_url: null } } } };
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
  it('shows a Sign in with Discord button instead of the app when nobody is signed in', async () => {
    routes['GET /api/auth/me'] = signedOut;
    render(<AuthGate><p>the app</p></AuthGate>);
    const link = await screen.findByRole('link', { name: /Sign in with Discord/ });
    expect(link.getAttribute('href')).toBe('/api/auth/login');
    expect(screen.queryByText('the app')).toBeNull();
  });

  it('explains an allowlist refusal and removes the error from the address', async () => {
    routes['GET /api/auth/me'] = signedOut;
    window.history.replaceState({}, '', '/?auth_error=not_allowed&x=1');
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText(/isn’t on the allowlist/)).toBeTruthy();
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

  it('opens the app when the server has no sign-in', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: { auth: 'none', user: null } };
    render(<AuthGate><p>the app</p></AuthGate>);
    expect(await screen.findByText('the app')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Sign in/ })).toBeNull();
  });
});

describe('account badge', () => {
  it('shows who is signed in and signs out', async () => {
    const { AccountBadge } = await import('./auth');
    routes['POST /api/auth/logout'] = { status: 204 };
    window.localStorage.setItem('gamestack.profile', '3');
    window.localStorage.setItem('gamestack.lastProfile', '3');
    render(<AuthGate><AccountBadge /></AuthGate>);
    expect(await screen.findByText('Alice')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    expect(await screen.findByRole('link', { name: /Sign in with Discord/ })).toBeTruthy();
    expect(window.localStorage.getItem('gamestack.profile')).toBeNull();
    expect(window.localStorage.getItem('gamestack.lastProfile')).toBeNull();
    expect(calls.filter(call => call.method === 'POST')).toEqual([{ url: '/api/auth/logout', method: 'POST' }]);
  });

  it('has no Sign out when the server has no sign-in', async () => {
    const { AccountBadge } = await import('./auth');
    routes['GET /api/auth/me'] = { status: 200, body: { auth: 'none', user: null } };
    render(<AuthGate><AccountBadge /><p>the app</p></AuthGate>);
    await waitFor(() => expect(screen.getByText('the app')).toBeTruthy());
    expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull();
  });
});
