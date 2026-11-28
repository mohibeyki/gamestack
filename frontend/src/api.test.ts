import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AUTH_REQUIRED, AUTH_REQUIRED_EVENT, detailMessage, localDate, PROFILE_REQUIRED, PROFILE_REQUIRED_EVENT, TIMED_OUT, UNREACHABLE, downloadExport, getProfileId, request, setProfileId } from './api';

beforeEach(() => window.localStorage.clear());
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

  it('asks for the sign-in screen, and keeps the profile, when the session is missing', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"Sign in required"}', { status: 401, headers: { 'X-Gamestack-Auth': 'required' } })));
    setProfileId(7);
    const profile = vi.fn();
    const auth = vi.fn();
    window.addEventListener(PROFILE_REQUIRED_EVENT, profile);
    window.addEventListener(AUTH_REQUIRED_EVENT, auth);
    await expect(request('/api/v1/board')).rejects.toThrow(AUTH_REQUIRED);
    window.removeEventListener(PROFILE_REQUIRED_EVENT, profile);
    window.removeEventListener(AUTH_REQUIRED_EVENT, auth);
    expect(auth).toHaveBeenCalledOnce();
    expect(profile).not.toHaveBeenCalled();
    expect(getProfileId()).toBe(7);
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

describe('downloadExport', () => {
  it('keeps the object URL alive after the click so the download can start', async () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 200, headers: { 'Content-Disposition': 'attachment; filename="gamestack-sam.json"' } })));
      const create = vi.fn(() => 'blob:export');
      const revoke = vi.fn();
      vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke }));
      const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
      expect(await downloadExport('json')).toBe('gamestack-sam.json');
      expect(click).toHaveBeenCalledOnce();
      expect(revoke).not.toHaveBeenCalled(); // not revoked synchronously
      vi.advanceTimersByTime(60_000);
      expect(revoke).toHaveBeenCalledWith('blob:export');
      click.mockRestore();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('validation errors', () => {
  it('turns FastAPI 422 details into a readable message', async () => {
    const detail = [{ type: 'too_long', loc: ['body', 'card_ids'], msg: 'List should have at most 500 items', input: [] }, { loc: ['query', 'today'], msg: 'Input should be a valid date' }];
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail }), { status: 422 })));
    await expect(request('/api/v1/cards/move')).rejects.toThrow('card_ids: List should have at most 500 items; today: Input should be a valid date');
    expect(detailMessage('Plain')).toBe('Plain');
    expect(detailMessage({ code: 1 })).toBe('{"code":1}');
  });

  it('formats the local calendar date', () => {
    expect(localDate(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05');
  });
});

describe('timeout', () => {
  it('reports a timed out request readably', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('timed out', 'TimeoutError')));
    await expect(request('/api/v1/board')).rejects.toThrow(TIMED_OUT);
  });
});
