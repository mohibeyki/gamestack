import { afterEach, describe, expect, it, vi } from 'vitest';
import { request, SESSION_EXPIRED } from './api';

afterEach(() => vi.unstubAllGlobals());

describe('request', () => {
  it('explains an expired proxy session on 401', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"Missing identity header"}', { status: 401 })));
    await expect(request('/api/v1/board')).rejects.toThrow(SESSION_EXPIRED);
  });

  it('explains a redirect-to-login network failure the same way', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    await expect(request('/api/v1/board')).rejects.toThrow(SESSION_EXPIRED);
  });

  it('surfaces the server message for other errors', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"Column not found"}', { status: 404 })));
    await expect(request('/api/v1/columns/9')).rejects.toThrow('Column not found');
  });
});
