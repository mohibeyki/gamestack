import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import App from './App';
import { withLocalSession } from './testsession';

let exportResponse: () => Response;
let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  window.history.replaceState({}, '', '/sync');
  exportResponse = () => new Response('{"format":"gamestack-export"}', { status: 200, headers: { 'Content-Disposition': 'attachment; filename="gamestack-sam-2026-11-21.json"' } });
  fetchMock = vi.fn(async (url: string) => {
    if (url.startsWith('/api/v1/export.')) return exportResponse();
    const responses: Record<string, unknown> = {
      '/api/v1/sync/runs': { runs: [] },
      '/api/v1/sync/step': { runs: [], advanced: null, pending: false },
      '/api/v1/integrations': { igdb: { configured: true }, steam: { configured: true }, psn: { configured: false, online_id: null, expires_at: null } },
      '/api/v1/sync/steam/unmatched': { items: [] },
      '/api/v1/sync/steam/items': { items: [] },
      '/api/v1/sync/psn/items': { items: [] },
      '/api/v1/sync/gog/unmatched': { items: [] },
      '/api/v1/sync/nintendo/unmatched': { items: [] },
      '/api/v1/sync/nintendo/items': { items: [] },
      '/api/v1/sync/xbox/unmatched': { items: [] },
      '/api/v1/sync/xbox/items': { items: [] },
      '/api/v1/sync/gog/items': { items: [] },
      '/api/v1/sync/psn/unmatched': { items: [] },
    };
    return new Response(JSON.stringify(responses[url] ?? {}), { status: 200 });
  });
  vi.stubGlobal('fetch', withLocalSession(fetchMock as never));
  URL.createObjectURL = vi.fn(() => 'blob:export');
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe('Export library', () => {
  it('offers JSON and CSV and downloads the file', async () => {
    const clicked: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { clicked.push(this.download); });
    render(<App />);
    expect(await screen.findByRole('button', { name: /Export CSV/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Export JSON/ }));
    expect(await screen.findByText('Saved gamestack-sam-2026-11-21.json.')).toBeTruthy();
    
    expect(clicked).toEqual(['gamestack-sam-2026-11-21.json']);
  });

  it('asks for CSV from the csv endpoint and reports a failure', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    exportResponse = () => new Response('{}', { status: 500, statusText: 'Server Error' });
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Export CSV/ }));
    expect(await screen.findByText('Export failed (500 Server Error)')).toBeTruthy();
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/v1/export.csv')).toBe(true);
  });
});
