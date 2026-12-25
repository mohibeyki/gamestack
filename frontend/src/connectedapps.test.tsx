import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ConnectedAppsPage from './connectedapps';
import SettingsPage from './settings';

const app = { id: 7, name: 'Robot', verified: false, redirect_host: 'robot.example', access: 'read', created_at: '2026-12-01T00:00:00+00:00', last_used_at: null };
let apps: unknown[];
let calls: string[];

beforeEach(() => {
  apps = [app];
  calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${url}`);
    if (init?.method === 'DELETE') { apps = []; return new Response(null, { status: 204 }); }
    return new Response(JSON.stringify({ mcp_url: 'https://games.example/mcp', apps, changes: [{ id: 1, app: 'Robot', summary: 'Moved Hades II to Playing', created_at: '2026-12-02T00:00:00+00:00' }] }), { status: 200 });
  }));
  Object.assign(navigator, { clipboard: { writeText: vi.fn(async () => {}) } });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('connected apps', () => {
  it('has a Settings row after Statuses', () => {
    render(<MemoryRouter><SettingsPage /></MemoryRouter>);
    const links = screen.getAllByRole('link').map(link => link.getAttribute('href'));
    expect(links.indexOf('/connected-apps')).toBe(links.indexOf('/library?manage=statuses') + 1);
  });

  it('copies the command, and revokes an app only after a confirmation', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    render(<ConnectedAppsPage />);
    const revoke = await screen.findByRole('button', { name: /Revoke\s+Robot/ });
    expect(screen.getByText('Read only · Never used')).toBeTruthy();
    expect(screen.getByText('Returns to robot.example')).toBeTruthy();
    expect(screen.getByText('Moved Hades II to Playing')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: 'Copy' })[1]);
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('claude mcp add --transport http gamestack https://games.example/mcp');
    fireEvent.click(revoke);
    expect(calls).toEqual(['GET /api/v1/connected-apps']);
    confirm.mockReturnValue(true);
    fireEvent.click(revoke);
    expect(await screen.findByText('No apps connected yet.')).toBeTruthy();
    await waitFor(() => expect(calls).toContain('DELETE /api/v1/connected-apps/7'));
  });
});
