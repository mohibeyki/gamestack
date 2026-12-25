import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import App from './App';

type Reply = { status: number; body?: unknown; headers?: Record<string, string> };
let routes: Record<string, Reply>;
let posts: unknown[];
let replace: ReturnType<typeof vi.fn>;

const me: Reply = { status: 200, body: { auth: 'accounts', user: { id: 1, display_name: 'Alice', avatar_url: null, is_admin: false, providers: { discord: null, steam: null, xbox: null } } } };
const signedOut: Reply = { status: 401, body: { detail: 'Sign in required' }, headers: { 'X-Gamestack-Auth': 'required' } };
const pending = { client_name: 'Robot', verified: false, redirect_host: 'localhost', loopback: true, scopes: ['gamestack:read', 'gamestack:write'] };
const answer = (redirect_to: string): Reply => ({ status: 200, body: { redirect_to } });

beforeEach(() => {
  window.sessionStorage.clear();
  window.history.replaceState({}, '', '/connect/req_1-A');
  posts = [];
  routes = {
    'GET /api/auth/me': me,
    'GET /api/auth/providers': { status: 200, body: { providers: ['discord'] } },
    'GET /api/v1/connect/req_1-A': { status: 200, body: pending },
    'POST /api/v1/connect/req_1-A': answer('http://127.0.0.1:5000/cb?code=abc'),
  };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    if (method === 'POST') posts.push(JSON.parse(String(init?.body)));
    const found = routes[`${method} ${url}`] ?? { status: 500 };
    return new Response(JSON.stringify(found.body ?? {}), { status: found.status, headers: found.headers });
  }));
  replace = vi.fn();
  const real = window.location;
  vi.stubGlobal('location', new Proxy({}, { get: (_, key) => (key === 'replace' ? replace : Reflect.get(real, key)) }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const press = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }));

describe('approval page', () => {
  it('shows the request without the navigation, and can narrow to read only', async () => {
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Robot' })).toBeTruthy();
    expect(screen.getByText('Unverified app')).toBeTruthy();
    expect(screen.getByText(/on this computer/)).toBeTruthy();
    expect(screen.getByText('Alice')).toBeTruthy();
    expect(screen.queryByRole('navigation')).toBeNull();
    expect(screen.getAllByRole('radio').some(radio => (radio as HTMLInputElement).checked)).toBe(false);
    expect((screen.getByRole('button', { name: 'Allow' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('radio', { name: 'Read only' }));
    await press('Allow');
    expect(await screen.findByText('Done. You can close this tab.')).toBeTruthy();
    expect(posts).toEqual([{ approve: true, access: 'read' }]);
    expect(replace).toHaveBeenCalledWith('http://127.0.0.1:5000/cb?code=abc');
  });

  it('preselects read and change only for a verified app', async () => {
    routes['GET /api/v1/connect/req_1-A'] = { status: 200, body: { ...pending, verified: true } };
    render(<App />);
    expect((await screen.findByRole('radio', { name: 'Read and change' }) as HTMLInputElement).checked).toBe(true);
    await press('Allow');
    expect(await screen.findByText('Done. You can close this tab.')).toBeTruthy();
    expect(posts).toEqual([{ approve: true, access: 'write' }]);
  });

  it('cancels without a choice', async () => {
    render(<App />);
    await press('Cancel');
    expect(await screen.findByText('Done. You can close this tab.')).toBeTruthy();
    expect(posts).toEqual([{ approve: false, access: 'read' }]);
  });

  it('tells how to fix an app that is no longer known', async () => {
    window.history.replaceState({}, '', '/connect/unknown-app');
    render(<App />);
    expect(await screen.findByText("This app's registration is no longer known. Remove Gamestack from the app, then add it again.")).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Allow' })).toBeNull();
  });

  it('offers no choice when only reading was asked, and cancels', async () => {
    routes['GET /api/v1/connect/req_1-A'] = { status: 200, body: { ...pending, scopes: ['gamestack:read'] } };
    routes['POST /api/v1/connect/req_1-A'] = answer('https://app.example/cb?error=access_denied');
    render(<App />);
    await press('Cancel');
    expect(await screen.findByText('Done. You can close this tab.')).toBeTruthy();
    expect(screen.queryByRole('radio')).toBeNull();
    expect(posts).toEqual([{ approve: false, access: 'read' }]);
    expect(replace).toHaveBeenCalledWith('https://app.example/cb?error=access_denied');
  });

  it.each(['javascript:alert(1)', 'data:text/html,x', 'http://evil.example/cb', 'http://localhost.evil.example/', '/library'])('refuses to go to %s', async url => {
    routes['POST /api/v1/connect/req_1-A'] = answer(url);
    render(<App />);
    fireEvent.click(await screen.findByRole('radio', { name: 'Read only' }));
    await press('Allow');
    expect(await screen.findByText(/unsafe return address/)).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
  });

  it.each([
    ['/connect/req_1-A', 'GET'],
    ['/connect/req_1-A', 'POST'],
    ['/connect/invalid', 'GET'],
  ])('says %s has expired when %s finds nothing', async (path, method) => {
    window.history.replaceState({}, '', path);
    routes[`${method} /api/v1/connect/req_1-A`] = { status: 404 };
    render(<App />);
    if (method === 'POST') {
      fireEvent.click(await screen.findByRole('radio', { name: 'Read only' }));
      await press('Allow');
    }
    expect(await screen.findByText(/not valid or has expired/)).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
  });

  it('comes back after signing in, once', async () => {
    routes['GET /api/auth/me'] = signedOut;
    render(<App />);
    expect(await screen.findByText('Sign in to connect an app to Gamestack.')).toBeTruthy();
    cleanup();
    routes['GET /api/auth/me'] = me;
    window.history.replaceState({}, '', '/?linked=discord');
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Robot' })).toBeTruthy();
    expect(window.location.pathname).toBe('/connect/req_1-A');
    expect(window.sessionStorage.length).toBe(0);
  });

  it.each([
    ['an old request', { id: 'req_1-A', at: Date.now() - 16 * 60_000 }],
    ['a crafted id', { id: '../library', at: Date.now() }],
  ])('does not return to %s', async (_, stored) => {
    window.sessionStorage.setItem('gamestack.connect', JSON.stringify(stored));
    window.history.replaceState({}, '', '/?linked=discord');
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Account' })).toBeTruthy();
    expect(window.location.pathname).toBe('/account');
  });
});
