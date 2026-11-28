import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AccountPage from './account';
import { AuthGate } from './auth';

type Reply = { status: number; body?: unknown };
let routes: Record<string, Reply>;
let calls: { url: string; method: string; body?: string }[];
let invites: unknown[];

const discord = { id: '1', name: 'alice', avatar_url: null, linked_at: '2026-01-01T00:00:00+00:00' };
const me = (user: object = {}, top: object = {}) => ({
  auth: 'accounts',
  user: { id: 1, display_name: 'Alice', avatar_url: null, is_admin: false, providers: { discord, steam: null }, ...user },
  signup: 'invite',
  ...top,
});
const linkedBoth = { discord: { id: '1', name: 'alice', avatar_url: null, linked_at: '2026-01-01T00:00:00+00:00' }, steam: { id: '76561198000000001', name: 'Gaby', avatar_url: null, linked_at: '2026-02-01T00:00:00+00:00' } };
const invite = (over: object = {}) => ({ id: 1, status: 'pending', created_by: 'Alice', created_at: '2026-11-01T00:00:00+00:00', expires_at: '2026-11-08T00:00:00+00:00', used_by: null, used_at: null, ...over });

beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState({}, '', '/account');
  calls = [];
  invites = [];
  routes = {
    'GET /api/auth/me': { status: 200, body: me() },
    'GET /api/auth/providers': { status: 200, body: { auth: 'accounts', signup: 'invite', providers: ['discord', 'steam'] } },
  };
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    calls.push({ url, method, body: init?.body as string | undefined });
    if (url === '/api/admin/invites' && method === 'GET') return new Response(JSON.stringify({ invites }), { status: 200 });
    const found = routes[`${method} ${url}`];
    return found ? new Response(found.status === 204 ? null : JSON.stringify(found.body ?? {}), { status: found.status }) : new Response(JSON.stringify({ detail: 'unexpected' }), { status: 500 });
  }));
  Object.assign(navigator, { clipboard: { writeText: vi.fn(async () => {}) } });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const renderPage = () => render(<MemoryRouter><AuthGate><AccountPage /></AuthGate></MemoryRouter>);

describe('account section', () => {
  it('offers to link the provider that is not linked, and cannot unlink the only one', async () => {
    renderPage();
    const link = await screen.findByRole('link', { name: /Link\s+Steam/ });
    expect(link.getAttribute('href')).toBe('/api/auth/steam/login?link=1');
    const unlink = screen.getByRole('button', { name: /Unlink\s+Discord/ }) as HTMLButtonElement;
    expect(unlink.disabled).toBe(true);
    expect(screen.queryByRole('link', { name: /Link\s+Discord/ })).toBeNull();
  });

  it('unlinks one of two methods and shows the result', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ providers: linkedBoth }) };
    routes['DELETE /api/auth/steam'] = { status: 204 };
    renderPage();
    const unlink = await screen.findByRole('button', { name: /Unlink\s+Steam/ });
    expect((unlink as HTMLButtonElement).disabled).toBe(false);
    routes['GET /api/auth/me'] = { status: 200, body: me() };
    fireEvent.click(unlink);
    expect(await screen.findByRole('link', { name: /Link\s+Steam/ })).toBeTruthy();
    expect(calls.filter(c => c.method === 'DELETE')).toEqual([{ url: '/api/auth/steam', method: 'DELETE', body: undefined }]);
  });

  it('says so when the server refuses an unlink', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ providers: linkedBoth }) };
    routes['DELETE /api/auth/steam'] = { status: 409, body: { detail: 'That is your only sign-in method' } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Unlink\s+Steam/ }));
    expect(await screen.findByText('That is your only sign-in method')).toBeTruthy();
  });

  it('does not offer a provider the server has not configured', async () => {
    routes['GET /api/auth/providers'] = { status: 200, body: { auth: 'accounts', providers: ['steam'] } };
    routes['GET /api/auth/me'] = { status: 200, body: me({ providers: { discord: null, steam: linkedBoth.steam } }) };
    renderPage();
    expect(await screen.findByText('Not available on this server')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Link\s+Discord/ })).toBeNull();
  });

  it('shows what happened after linking, and a refusal from the server', async () => {
    window.history.replaceState({}, '', '/?linked=steam');
    const { unmount } = renderPage();
    expect(await screen.findByText('Steam linked.')).toBeTruthy();
    expect(window.location.pathname).toBe('/account');
    unmount();
    window.history.replaceState({}, '', '/?auth_error=already_linked');
    renderPage();
    expect(await screen.findByText(/already belongs to another Gamestack user/)).toBeTruthy();
  });

  it('hides the invites panel from people who are not admins', async () => {
    renderPage();
    await screen.findByText('Sign-in methods');
    expect(screen.queryByText('Invites')).toBeNull();
    expect(calls.some(c => c.url === '/api/admin/invites')).toBe(false);
  });
});

describe('invites panel visibility', () => {
  const admin = { is_admin: true };

  it('is hidden from an admin while sign-up is open', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me(admin, { signup: 'open' }) };
    renderPage();
    await screen.findByText('Sign-in methods');
    expect(screen.queryByText('Invites')).toBeNull();
    expect(calls.some(c => c.url === '/api/admin/invites')).toBe(false);
  });

  it('is hidden from a non-admin in invite mode', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me() };
    renderPage();
    await screen.findByText('Sign-in methods');
    expect(screen.queryByText('Invites')).toBeNull();
  });

  it('shows for an admin in invite mode', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me(admin) };
    renderPage();
    expect(await screen.findByText('Invites')).toBeTruthy();
  });
});

describe('invites panel', () => {
  beforeEach(() => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ is_admin: true }) };
  });

  it('creates an invite and lets the admin copy the link', async () => {
    routes['POST /api/admin/invites'] = { status: 201, body: { ...invite({ id: 7 }), token: 'tok', url: 'https://games.example.com/invite/tok' } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Create invite link' }));
    const field = (await screen.findByLabelText('Invite link')) as HTMLInputElement;
    expect(field.value).toBe('https://games.example.com/invite/tok');
    fireEvent.click(screen.getByRole('button', { name: /Copy link/ }));
    await waitFor(() => expect(navigator.clipboard.writeText).toHaveBeenCalledWith('https://games.example.com/invite/tok'));
    expect(await screen.findByRole('button', { name: /Copied/ })).toBeTruthy();
    expect(calls.find(c => c.method === 'POST')?.body).toBe(JSON.stringify({ days: 7 }));
  });

  it('lists invites with their state and revokes one', async () => {
    invites = [invite({ id: 1 }), invite({ id: 2, status: 'used', used_by: 'Eve', used_at: '2026-11-02T00:00:00+00:00' }), invite({ id: 3, status: 'expired' })];
    routes['DELETE /api/admin/invites/1'] = { status: 204 };
    renderPage();
    expect(await screen.findByText('Waiting')).toBeTruthy();
    expect(screen.getByText('Used')).toBeTruthy();
    expect(screen.getByText('Expired')).toBeTruthy();
    expect(screen.getByText(/Eve,/)).toBeTruthy();
    invites = [invites[1], invites[2]];
    fireEvent.click(screen.getByRole('button', { name: 'Revoke invite 1' }));
    await waitFor(() => expect(screen.queryByText('Waiting')).toBeNull());
    expect(calls.filter(c => c.method === 'DELETE').map(c => c.url)).toEqual(['/api/admin/invites/1']);
  });

  it('shows the server’s refusal to create an invite', async () => {
    routes['POST /api/admin/invites'] = { status: 409, body: { detail: 'At most 50 unused invites at a time; revoke some first' } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Create invite link' }));
    expect(await screen.findByText(/At most 50 unused invites/)).toBeTruthy();
  });
});

describe('display name', () => {
  it('saves a new name with PATCH and shows the refreshed one', async () => {
    routes['PATCH /api/auth/me'] = { status: 200, body: me({ display_name: 'Alicia' }) };
    renderPage();
    const input = (await screen.findByLabelText('Name')) as HTMLInputElement;
    const save = screen.getByRole('button', { name: /Save/ }) as HTMLButtonElement;
    expect(save.disabled).toBe(true); // unchanged
    fireEvent.change(input, { target: { value: '  Alicia ' } });
    routes['GET /api/auth/me'] = { status: 200, body: me({ display_name: 'Alicia' }) };
    fireEvent.click(save);
    await waitFor(() => expect((screen.getByLabelText('Name') as HTMLInputElement).value).toBe('Alicia'));
    expect(calls.find(c => c.method === 'PATCH')).toEqual({ url: '/api/auth/me', method: 'PATCH', body: JSON.stringify({ display_name: 'Alicia' }) });
  });

  it('shows the server’s refusal', async () => {
    routes['PATCH /api/auth/me'] = { status: 422, body: { detail: 'Name is too long' } };
    renderPage();
    fireEvent.change(await screen.findByLabelText('Name'), { target: { value: 'Bob' } });
    fireEvent.click(screen.getByRole('button', { name: /Save/ }));
    expect(await screen.findByText('Name is too long')).toBeTruthy();
  });
});

describe('delete account', () => {
  it('stays disabled until the display name is typed, then deletes and returns to the sign-in screen', async () => {
    routes['DELETE /api/auth/me'] = { status: 204 };
    renderPage();
    const input = await screen.findByLabelText(/Type Alice to confirm/);
    const button = screen.getByRole('button', { name: /Delete account/ }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByRole('link', { name: 'Export your library' }).getAttribute('href')).toBe('/sync');
    fireEvent.change(input, { target: { value: 'alice' } });
    expect(button.disabled).toBe(true);
    fireEvent.change(input, { target: { value: 'Alice' } });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(await screen.findByRole('link', { name: /Sign in with Discord/ })).toBeTruthy();
    expect(calls.find(c => c.method === 'DELETE')).toEqual({ url: '/api/auth/me', method: 'DELETE', body: JSON.stringify({ confirm: 'Alice' }) });
  });

  it('keeps the account and says why when the server refuses', async () => {
    routes['DELETE /api/auth/me'] = { status: 400, body: { detail: 'Type your display name to confirm' } };
    renderPage();
    fireEvent.change(await screen.findByLabelText(/Type Alice to confirm/), { target: { value: 'Alice' } });
    fireEvent.click(screen.getByRole('button', { name: /Delete account/ }));
    expect(await screen.findByText('Type your display name to confirm')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Sign in with/ })).toBeNull();
  });
});

describe('local mode', () => {
  it('shows a note instead of account controls', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: { auth: 'none', user: null } };
    renderPage();
    expect(await screen.findByText(/Sign-in is off \(local mode\)/)).toBeTruthy();
    expect(screen.queryByText('Delete account')).toBeNull();
  });
});
