import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PROFILE_REQUIRED, PROFILE_REQUIRED_EVENT, UNREACHABLE, getProfileId, request, setProfileId } from './api';

beforeEach(() => window.sessionStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe('request', () => {
  it('sends the chosen profile with every request', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    setProfileId(7);
    await request('/api/v1/board');
    expect((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].headers).toMatchObject({ 'X-Gamestack-Profile': '7' });
  });

  it('forgets the profile and asks for the picker when the server says it is gone', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"Choose a profile to continue"}', { status: 401 })));
    setProfileId(7);
    const seen = vi.fn();
    window.addEventListener(PROFILE_REQUIRED_EVENT, seen);
    await expect(request('/api/v1/board')).rejects.toThrow(PROFILE_REQUIRED);
    window.removeEventListener(PROFILE_REQUIRED_EVENT, seen);
    expect(seen).toHaveBeenCalledOnce();
    expect(getProfileId()).toBeNull();
  });

  it('reports an unreachable server plainly', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    await expect(request('/api/v1/board')).rejects.toThrow(UNREACHABLE);
  });

  it('surfaces the server message for other errors', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"Column not found"}', { status: 404 })));
    await expect(request('/api/v1/columns/9')).rejects.toThrow('Column not found');
  });
});
