import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Card, Column } from './api';

function card(id: number, name: string, extra: Partial<Card> = {}): Card {
  return { id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores: [], dlc: [], ...extra };
}
const steam = (minutes: number) => [{ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: minutes, last_played_at: null }];

let columns: Column[];
let calls: { url: string; init?: RequestInit }[];
let runReplies: { platform: string; status: string }[][];

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.clear();
  window.localStorage.setItem('gamestack.profile', '1');
  calls = [];
  runReplies = [];
  columns = [
    { id: 1, name: 'Playing', position: 1, cards: [card(1, 'Hades', { stores: steam(600) })] },
    { id: 2, name: 'Owned', position: 2, cards: [card(2, 'Celeste', { stores: steam(0) }), card(3, 'Zelda'), ...Array.from({ length: 70 }, (_, i) => card(100 + i, `Filler ${String(i).padStart(2, '0')}`))] },
  ];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url === '/api/v1/profiles') return new Response(JSON.stringify({ profiles: [{ id: 1, name: 'Sam' }] }), { status: 200 });
    if (url === '/api/v1/sync/runs') return new Response(JSON.stringify({ runs: (runReplies.shift() ?? []).map((run, i) => ({ id: i + 1, started_at: '2026-11-18T08:00:00Z', summary: {}, ...run })) }), { status: 200 });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns }), { status: 200 });
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Library', () => {
  it('shows one status at a time and pages long lists', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('tab', { name: /^Owned/ }));
    expect(screen.queryByRole('button', { name: 'Hades' })).toBeNull();
    expect(screen.getByText('Showing 60 of 72')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Show 12 more' }));
    expect(screen.getByText('Showing 72 of 72')).toBeTruthy();
  });

  it('remembers the chosen status and labels each cover with its status on the All tab', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.getAllByText('Playing').length).toBeGreaterThan(1); // tab + cover badge
    fireEvent.click(screen.getByRole('tab', { name: /^Playing/ }));
    cleanup();
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect(screen.getByRole('tab', { name: /^Playing/ }).getAttribute('aria-selected')).toBe('true');
  });

  it('filters by unplayed and sorts by title', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('tab', { name: /^Owned/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Steam' }));
    fireEvent.click(screen.getByRole('button', { name: 'Unplayed' }));
    expect(screen.getByRole('button', { name: 'Celeste' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Zelda' })).toBeNull();
    expect(screen.getByRole('tab', { name: /^Playing\s*0$/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort by' }), { target: { value: 'title' } });
    const names = screen.getAllByRole('button').map(button => button.getAttribute('aria-label')).filter(label => label && /^(Celeste|Filler 00|Filler 01)$/.test(label));
    expect(names).toEqual(["Celeste", "Filler 00", "Filler 01"]);
  });

  it('moves a game with the Move menu and updates the counts immediately', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('button', { name: 'Move Hades' }));
    fireEvent.click(within(screen.getByRole('menu', { name: 'Move Hades to' })).getByRole('menuitemradio', { name: 'Owned' }));
    expect(screen.getByRole('tab', { name: /^Playing\s*0$/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Owned\s*73$/ })).toBeTruthy();
    await waitFor(() => expect(calls.some(call => call.url === '/api/v1/cards/1/move' && String(call.init?.body).includes('"target_column_id":2'))).toBe(true));
  });

  it('puts a game back and shows the error when the move fails', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    const base = (fetch as unknown as { getMockImplementation: () => (url: string, init?: RequestInit) => Promise<Response> }).getMockImplementation();
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => url.endsWith('/move') ? new Response(JSON.stringify({ detail: 'Nope' }), { status: 400 }) : base(url, init)));
    fireEvent.click(screen.getByRole('button', { name: 'Move Hades' }));
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Owned' }));
    expect(await screen.findByText('Nope')).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Playing\s*1$/ })).toBeTruthy();
  });

  it('renames and adds statuses from the manager', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('button', { name: 'Manage statuses' }));
    const dialog = screen.getByRole('dialog', { name: 'Manage statuses' });
    expect((within(dialog).getByRole('button', { name: 'Delete Playing' }) as HTMLButtonElement).disabled).toBe(true);
    expect((within(dialog).getByRole('button', { name: 'Move Playing earlier' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Rename Playing' }));
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Status name' }), { target: { value: 'Now playing' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.some(call => call.url === '/api/v1/columns/1' && call.init?.method === 'PATCH' && String(call.init.body).includes('Now playing'))).toBe(true));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add status' }));
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Status name' }), { target: { value: 'Dropped' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.some(call => call.url === '/api/v1/columns' && call.init?.method === 'POST')).toBe(true));
  });

  it('shows a background store sync and reloads the library when it finishes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      runReplies = [[{ platform: 'steam', status: 'running' }], [{ platform: 'steam', status: 'completed' }]];
      render(<App />);
      expect(await screen.findByText('Updating from Steam…')).toBeTruthy();
      const boardLoads = () => calls.filter(call => call.url === '/api/v1/board').length;
      const before = boardLoads();
      columns[0].cards.push(card(9, 'Fresh From Steam'));
      await act(async () => { vi.advanceTimersByTime(4000); });
      expect(await screen.findByRole('button', { name: 'Fresh From Steam' })).toBeTruthy();
      expect(boardLoads()).toBe(before + 1);
      expect(screen.queryByText('Updating from Steam…')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
