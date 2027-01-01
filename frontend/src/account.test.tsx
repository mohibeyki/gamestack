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
const DAY = 86400000;
const NPSSO = 'a'.repeat(64);
const integrations = (psn: object = { configured: false, online_id: null, expires_at: null, needs_reconnect: false }, gog: object = { configured: false, username: null, needs_reconnect: false, login_url: 'https://auth.gog.com/auth?client_id=1' }) => ({ igdb: { configured: true }, steam: { configured: false }, psn, gog });
const gogLink = { username: 'galaxy_fan', linked_at: '2026-04-01T00:00:00+00:00', needs_reconnect: false };
const psnLink = { online_id: 'sam_ps', avatar_url: 'https://image.api.playstation.com/avatar.png', linked_at: '2026-03-01T00:00:00+00:00', expires_at: null, needs_reconnect: false };
const connectedStatus = (days = 40) => ({ configured: true, online_id: 'sam_ps', expires_at: new Date(Date.now() + days * DAY).toISOString(), needs_reconnect: false });
const invite = (over: object = {}) => ({ id: 1, status: 'pending', created_by: 'Alice', created_at: '2026-11-01T00:00:00+00:00', expires_at: '2026-11-08T00:00:00+00:00', used_by: null, used_at: null, ...over });

beforeEach(() => {
  window.localStorage.clear();
  window.history.replaceState({}, '', '/account');
  calls = [];
  invites = [];
  routes = {
    'GET /api/auth/me': { status: 200, body: me() },
    'GET /api/auth/providers': { status: 200, body: { auth: 'accounts', signup: 'invite', providers: ['discord', 'steam'] } },
    'GET /api/v1/integrations': { status: 200, body: integrations() },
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
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    fireEvent.click(unlink);
    expect(calls.some(c => c.method === 'DELETE')).toBe(false);
    expect(confirm).toHaveBeenLastCalledWith('Unlink Steam? This deletes your synced Steam games, playtime and achievements. It also removes library cards that no other store has and that you have not changed.');
    routes['GET /api/auth/me'] = { status: 200, body: me() };
    fireEvent.click(unlink);
    expect(await screen.findByRole('link', { name: /Link\s+Steam/ })).toBeTruthy();
    expect(calls.filter(c => c.method === 'DELETE')).toEqual([{ url: '/api/auth/steam', method: 'DELETE', body: undefined }]);
  });

  it('says so when the server refuses an unlink', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ providers: linkedBoth }) };
    routes['DELETE /api/auth/steam'] = { status: 409, body: { detail: 'That is your only sign-in method' } };
    renderPage();
    vi.spyOn(window, 'confirm').mockReturnValueOnce(true);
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
    expect(save.disabled).toBe(true);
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
  it('shows a note instead of account controls, but still lets PlayStation connect', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: { auth: 'none', user: null } };
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(connectedStatus()) };
    renderPage();
    expect(await screen.findByText(/Sign-in is off \(local mode\)/)).toBeTruthy();
    expect(screen.queryByText('Delete account')).toBeNull();
    expect(await screen.findByText('Connected as sam_ps')).toBeTruthy();
    expect(screen.queryByText(/Linked as/)).toBeNull();
    expect(screen.getByRole('button', { name: /Reconnect/ })).toBeTruthy();
  });
});

describe('connected accounts', () => {
  const connectRoutes = () => {
    routes['PUT /api/v1/integrations/psn'] = { status: 200, body: { configured: true, online_id: 'sam_ps' } };
    routes['POST /api/v1/integrations/psn/test'] = { status: 200, body: { connected: true, online_id: 'sam_ps' } };
  };

  it('offers Connect when PlayStation is not connected, with the sign-in caveat', async () => {
    renderPage();
    expect(await screen.findByRole('heading', { name: 'Connected accounts' })).toBeTruthy();
    expect(screen.getByText('Used to sync your games. These can’t be used to sign in.')).toBeTruthy();
    expect(await screen.findAllByText('Not connected')).toHaveLength(3);
    expect(screen.getByRole('button', { name: /Connect\s+PlayStation/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Disconnect/ })).toBeNull();
  });

  it('shows the linked account with its avatar, an expiry hint, Reconnect and Disconnect', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: psnLink } }) };
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(connectedStatus(3)) };
    const { container } = renderPage();
    expect(await screen.findByText(/Linked as sam_ps/)).toBeTruthy();
    expect(screen.getByText('Sign-in expires in 3 days')).toBeTruthy();
    expect(container.querySelector('img.account-avatar[src="https://image.api.playstation.com/avatar.png"]')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reconnect\s+PlayStation/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Disconnect\s+PlayStation/ })).toBeTruthy();
  });

  it('shows a warning with Reconnect when the sign-in expired', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: { ...psnLink, needs_reconnect: true } } }) };
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations({ configured: false, online_id: 'sam_ps', expires_at: null, needs_reconnect: true }) };
    const { container } = renderPage();
    expect(await screen.findByText(/Sign-in expired/)).toBeTruthy();
    expect(container.querySelector('.provider-row.is-warning')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reconnect\s+PlayStation/ })).toBeTruthy();
  });

  it('connects through the guided modal and shows the result', async () => {
    connectRoutes();
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Connect\s+PlayStation/ }));
    expect(screen.getByRole('heading', { name: 'Connect PlayStation' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'ca.account.sony.com/api/v1/ssocookie' })).toBeTruthy();
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(connectedStatus()) };
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: psnLink } }) };
    fireEvent.change(screen.getByLabelText('NPSSO code'), { target: { value: NPSSO } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    expect(await screen.findByText('Connected to PlayStation as sam_ps.')).toBeTruthy();
    expect(await screen.findByText(/Linked as sam_ps/)).toBeTruthy();
    expect(screen.queryByRole('heading', { name: 'Connect PlayStation' })).toBeNull();
    expect(JSON.parse(calls.find(c => c.method === 'PUT')?.body ?? '{}')).toEqual({ npsso: NPSSO });
  });

  it('shows the 409 message in the modal and stays open', async () => {
    const taken = 'This PlayStation account is already connected to another Gamestack account';
    routes['PUT /api/v1/integrations/psn'] = { status: 409, body: { detail: taken } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Connect\s+PlayStation/ }));
    fireEvent.change(screen.getByLabelText('NPSSO code'), { target: { value: NPSSO } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    expect(await screen.findByText(taken)).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Connect PlayStation' })).toBeTruthy();
  });

  it('disconnects after a confirmation, and not when it is declined', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: psnLink } }) };
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(connectedStatus()) };
    routes['DELETE /api/v1/integrations/psn'] = { status: 204 };
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    renderPage();
    const button = await screen.findByRole('button', { name: /Disconnect\s+PlayStation/ });
    fireEvent.click(button);
    expect(calls.some(c => c.method === 'DELETE')).toBe(false);
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations() };
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null } }) };
    fireEvent.click(button);
    expect(await screen.findByText('PlayStation disconnected.')).toBeTruthy();
    await waitFor(() => expect(screen.getAllByText('Not connected')).toHaveLength(3));
    expect(confirm).toHaveBeenCalledTimes(2);
    confirm.mockRestore();
  });
});

describe('connected accounts: GOG', () => {
  const gogStatus = (over: object = {}) => ({ configured: true, username: 'galaxy_fan', needs_reconnect: false, login_url: 'https://auth.gog.com/auth?client_id=1', ...over });

  it('offers Connect when GOG is not connected', async () => {
    renderPage();
    expect(await screen.findByRole('button', { name: /Connect\s+GOG/ })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Disconnect\s+GOG/ })).toBeNull();
  });

  it('shows the linked username with Reconnect and Disconnect', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null, gog: gogLink } }) };
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(undefined, gogStatus()) };
    renderPage();
    expect(await screen.findByText(/Linked as galaxy_fan/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reconnect\s+GOG/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Disconnect\s+GOG/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Connect\s+PlayStation/ })).toBeTruthy();
  });

  it('asks to reconnect when the sign-in expired', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null, gog: { ...gogLink, needs_reconnect: true } } }) };
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(undefined, gogStatus({ configured: false, needs_reconnect: true })) };
    const { container } = renderPage();
    expect(await screen.findByText(/Sign-in expired/)).toBeTruthy();
    expect(container.querySelector('.provider-row.is-warning')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reconnect\s+GOG/ })).toBeTruthy();
  });

  it('connects through the shared modal with the sign-in link', async () => {
    routes['PUT /api/v1/integrations/gog'] = { status: 200, body: { configured: true, username: 'galaxy_fan' } };
    routes['POST /api/v1/integrations/gog/test'] = { status: 200, body: { connected: true, username: 'galaxy_fan' } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Connect\s+GOG/ }));
    expect(screen.getByRole('link', { name: 'the GOG sign-in page' }).getAttribute('href')).toBe('https://auth.gog.com/auth?client_id=1');
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(undefined, gogStatus()) };
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null, gog: gogLink } }) };
    fireEvent.change(screen.getByLabelText('Code or redirect URL'), { target: { value: 'c'.repeat(40) } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    expect(await screen.findByText('Connected to GOG as galaxy_fan.')).toBeTruthy();
    expect(await screen.findByText(/Linked as galaxy_fan/)).toBeTruthy();
    expect(JSON.parse(calls.find(c => c.method === 'PUT')?.body ?? '{}')).toEqual({ code: 'c'.repeat(40) });
  });

  it('shows the 409 message in the modal and stays open', async () => {
    const taken = 'This GOG account is already connected to another Gamestack account';
    routes['PUT /api/v1/integrations/gog'] = { status: 409, body: { detail: taken } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Connect\s+GOG/ }));
    fireEvent.change(screen.getByLabelText('Code or redirect URL'), { target: { value: 'c'.repeat(40) } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    expect(await screen.findByText(taken)).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Connect GOG' })).toBeTruthy();
  });

  it('disconnects after a confirmation', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null, gog: gogLink } }) };
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations(undefined, gogStatus()) };
    routes['DELETE /api/v1/integrations/gog'] = { status: 204 };
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderPage();
    const button = await screen.findByRole('button', { name: /Disconnect\s+GOG/ });
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations() };
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null, gog: null } }) };
    fireEvent.click(button);
    expect(await screen.findByText('GOG disconnected.')).toBeTruthy();
    expect(calls.filter(c => c.method === 'DELETE')).toEqual([{ url: '/api/v1/integrations/gog', method: 'DELETE', body: undefined }]);
    confirm.mockRestore();
  });
});


describe('connected accounts: Nintendo', () => {
  const LOGIN = 'https://accounts.nintendo.com/connect/1.0.0/authorize?client_id=x';
  const nintendoLink = { nickname: 'Mohi', linked_at: '2026-05-01T00:00:00+00:00', needs_reconnect: false };
  const withNintendo = (over: object = {}) => ({ ...integrations(), nintendo: { configured: true, nickname: 'Mohi', needs_reconnect: false, ...over } });

  it('shows the linked nickname with Reconnect and Disconnect', async () => {
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null, gog: null, nintendo: nintendoLink } }) };
    routes['GET /api/v1/integrations'] = { status: 200, body: withNintendo() };
    renderPage();
    expect(await screen.findByText(/Linked as Mohi/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reconnect\s+Nintendo/ })).toBeTruthy();
    expect(screen.getByRole('button', { name: /Disconnect\s+Nintendo/ })).toBeTruthy();
  });

  it('asks to reconnect when Nintendo rejected the sign-in', async () => {
    routes['GET /api/v1/integrations'] = { status: 200, body: withNintendo({ configured: false, needs_reconnect: true }) };
    const { container } = renderPage();
    expect(await screen.findByText(/Sign-in expired/)).toBeTruthy();
    expect(container.querySelector('.provider-row.is-warning')).toBeTruthy();
  });

  it('walks through the steps, shows the pairing note, and connects with the pasted link', async () => {
    routes['GET /api/v1/integrations/nintendo/login'] = { status: 200, body: { login_url: LOGIN } };
    routes['PUT /api/v1/integrations/nintendo'] = { status: 200, body: { configured: true, nickname: 'Mohi' } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Connect\s+Nintendo/ }));
    expect((await screen.findByRole('link', { name: 'the Nintendo login page' })).getAttribute('href')).toBe(LOGIN);
    expect(screen.getByRole('heading', { name: 'Connect Nintendo' })).toBeTruthy();
    expect(screen.getByText('Select this account', { selector: 'strong' })).toBeTruthy();
    expect(screen.getByText(/Nintendo Switch Parental Controls app/)).toBeTruthy();
    expect(screen.getByText(/only records playtime from the day it was paired/)).toBeTruthy();
    routes['GET /api/v1/integrations'] = { status: 200, body: withNintendo() };
    routes['GET /api/auth/me'] = { status: 200, body: me({ connections: { psn: null, gog: null, nintendo: nintendoLink } }) };
    const link = 'npf54789befb391a838://auth#session_token_code=abc';
    fireEvent.change(screen.getByLabelText('Copied link'), { target: { value: link } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    expect(await screen.findByText('Connected to Nintendo as Mohi.')).toBeTruthy();
    expect(JSON.parse(calls.find(c => c.method === 'PUT')?.body ?? '{}')).toEqual({ link });
    expect(await screen.findByText(/Linked as Mohi/)).toBeTruthy();
  });

  it('shows the 409 message in the modal and stays open', async () => {
    const taken = 'This Nintendo account is already connected to another Gamestack account';
    routes['GET /api/v1/integrations/nintendo/login'] = { status: 200, body: { login_url: LOGIN } };
    routes['PUT /api/v1/integrations/nintendo'] = { status: 409, body: { detail: taken } };
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /Connect\s+Nintendo/ }));
    fireEvent.change(screen.getByLabelText('Copied link'), { target: { value: 'npf54789befb391a838://auth#session_token_code=abc' } });
    fireEvent.click(screen.getByRole('button', { name: 'Connect & test' }));
    expect(await screen.findByText(taken)).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Connect Nintendo' })).toBeTruthy();
  });

  it('disconnects after a confirmation', async () => {
    routes['GET /api/v1/integrations'] = { status: 200, body: withNintendo() };
    routes['DELETE /api/v1/integrations/nintendo'] = { status: 204 };
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderPage();
    const button = await screen.findByRole('button', { name: /Disconnect\s+Nintendo/ });
    routes['GET /api/v1/integrations'] = { status: 200, body: integrations() };
    fireEvent.click(button);
    expect(await screen.findByText('Nintendo disconnected.')).toBeTruthy();
    expect(confirm).toHaveBeenCalledWith('Disconnect Nintendo? This deletes your synced Nintendo games, playtime and achievements. It also removes library cards that no other store has and that you have not changed. Nintendo playtime older than about 12 months cannot be restored.');
    expect(calls.filter(c => c.method === 'DELETE')).toEqual([{ url: '/api/v1/integrations/nintendo', method: 'DELETE', body: undefined }]);
    confirm.mockRestore();
  });
});
