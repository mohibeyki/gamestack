import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ProfileGate, useProfile } from './profiles';

function Inside() { const { profile, switchProfile } = useProfile(); return <div><p>Hello {profile.name}</p><button onClick={switchProfile}>switch</button></div>; }

let profiles: { id: number; name: string }[];
let calls: { url: string; method: string; profile: string | null }[];

beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
  profiles = [{ id: 1, name: 'Sam' }, { id: 2, name: 'Alex' }];
  calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET';
    calls.push({ url, method, profile: ((init?.headers ?? {}) as Record<string, string>)['X-Gamestack-Profile'] ?? null });
    if (url === '/api/v1/profiles' && method === 'GET') return new Response(JSON.stringify({ profiles }), { status: 200 });
    if (url === '/api/v1/profiles' && method === 'POST') {
      const created = { id: 3, name: JSON.parse(String(init!.body)).name };
      profiles = [...profiles, created];
      return new Response(JSON.stringify(created), { status: 201 });
    }
    if (url === '/api/v1/profiles/2' && method === 'DELETE') { profiles = profiles.filter(p => p.id !== 2); return new Response(null, { status: 204 }); }
    return new Response('{"detail":"unexpected"}', { status: 500 });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe('profile picker', () => {
  it('asks who is playing on startup and only opens the app after a choice', async () => {
    render(<ProfileGate><Inside /></ProfileGate>);
    expect(await screen.findByRole('heading', { name: 'Who’s playing?' })).toBeTruthy();
    expect(screen.queryByText(/Hello/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Play as Alex' }));
    expect(await screen.findByText('Hello Alex')).toBeTruthy();
    expect(window.sessionStorage.getItem('gamestack.profile')).toBe('2');
  });

  it('skips the picker on reload within the same session, and goes back via switch profile', async () => {
    window.sessionStorage.setItem('gamestack.profile', '1');
    render(<ProfileGate><Inside /></ProfileGate>);
    expect(await screen.findByText('Hello Sam')).toBeTruthy();
    fireEvent.click(screen.getByText('switch'));
    expect(await screen.findByRole('heading', { name: 'Who’s playing?' })).toBeTruthy();
    expect(window.sessionStorage.getItem('gamestack.profile')).toBeNull();
  });

  it('falls back to the picker when the remembered profile no longer exists', async () => {
    window.sessionStorage.setItem('gamestack.profile', '99');
    render(<ProfileGate><Inside /></ProfileGate>);
    expect(await screen.findByRole('heading', { name: 'Who’s playing?' })).toBeTruthy();
  });

  it('creates the first profile on a fresh install and enters it', async () => {
    profiles = [];
    render(<ProfileGate><Inside /></ProfileGate>);
    expect(await screen.findByRole('heading', { name: 'Welcome to Gamestack' })).toBeTruthy();
    fireEvent.change(screen.getByLabelText('New profile name'), { target: { value: 'Robin' } });
    fireEvent.click(screen.getByRole('button', { name: /Save/ }));
    expect(await screen.findByText('Hello Robin')).toBeTruthy();
  });

  it('deletes a profile only after confirmation', async () => {
    vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    render(<ProfileGate><Inside /></ProfileGate>);
    await screen.findByRole('heading', { name: 'Who’s playing?' });
    fireEvent.click(screen.getByRole('button', { name: 'Manage profiles' }));
    fireEvent.click(screen.getByRole('button', { name: 'Delete Alex' }));
    expect(calls.some(c => c.method === 'DELETE')).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Delete Alex' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Delete Alex' })).toBeNull());
    expect(calls.filter(c => c.method === 'DELETE')).toHaveLength(1);
  });
});
