import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Card, Column } from './api';
import { hoursPlayed, joinList } from './library';

function card(id: number, name: string, extra: Partial<Card> = {}): Card {
  return { id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores: [], dlc: [], ...extra };
}
const steam = (minutes: number) => [{ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: minutes, last_played_at: null }];

let columns: Column[];
let calls: { url: string; init?: RequestInit }[];
let syncingReplies: string[][];

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  window.localStorage.clear();
  window.localStorage.setItem('gamestack.profile', '1');
  calls = [];
  syncingReplies = [];
  columns = [
    { id: 1, name: 'Playing', position: 1, cards: [card(1, 'Hades', { stores: steam(600) })] },
    { id: 2, name: 'Owned', position: 2, cards: [card(2, 'Celeste', { stores: steam(0) }), card(3, 'Zelda'), ...Array.from({ length: 70 }, (_, i) => card(100 + i, `Filler ${String(i).padStart(2, '0')}`))] },
  ];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url === '/api/v1/profiles') return new Response(JSON.stringify({ profiles: [{ id: 1, name: 'Sam' }] }), { status: 200 });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, syncing: syncingReplies.length > 1 ? syncingReplies.shift() : syncingReplies[0] ?? [] }), { status: 200 });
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

  it('shows a background store sync from the board response and reloads until it is done', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      // The first board response already says Steam and GOG are syncing: no separate request to race.
      syncingReplies = [['steam', 'gog'], ['steam'], []];
      render(<App />);
      expect(await screen.findByText('Updating from Steam and GOG…')).toBeTruthy();
      await act(async () => {}); // let the polling timer register
      columns[0].cards.push(card(9, 'Fresh From Steam'));
      await act(async () => { vi.advanceTimersByTime(4000); });
      expect(await screen.findByText('Updating from Steam…')).toBeTruthy();
      await act(async () => { vi.advanceTimersByTime(4000); });
      expect(await screen.findByRole('button', { name: 'Fresh From Steam' })).toBeTruthy();
      expect(screen.queryByText(/Updating from/)).toBeNull();
      const loads = calls.filter(call => call.url === '/api/v1/board').length;
      await act(async () => { vi.advanceTimersByTime(12000); });
      expect(calls.filter(call => call.url === '/api/v1/board').length).toBe(loads); // stops polling when done
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('unknown playtime', () => {
  const gogStore = { platform: 'GOG', app_id: 'g', title: 'g', playtime_forever: null, last_played_at: null, perfect: false };
  const psnTrophyOnly = { platform: 'PlayStation', app_id: 'p', title: 'p', playtime_forever: null, last_played_at: null, trophy_progress: 40, perfect: false };

  it('is null when no store reports playtime, and sums only what is known', () => {
    expect(hoursPlayed(card(1, 'A', { stores: [gogStore] }))).toBeNull();
    expect(hoursPlayed(card(1, 'A', { stores: [] }))).toBeNull();
    expect(hoursPlayed(card(1, 'A', { stores: [gogStore, ...steam(90)] }))).toBe(1.5);
    expect(hoursPlayed(card(1, 'A', { stores: steam(0) }))).toBe(0);
  });

  it('shows no hours for GOG-only and trophy-only games, keeps them out of Unplayed, and sorts them last', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [
      card(1, 'Gog Only', { stores: [gogStore] }),
      card(2, 'Trophy Only', { stores: [psnTrophyOnly] }),
      card(3, 'Never Played', { stores: steam(0) }),
      card(4, 'Played', { stores: steam(120) }),
    ] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Gog Only' });
    const meta = (name: string) => screen.getByRole('button', { name }).closest('article')?.querySelector('.tile-meta')?.textContent ?? '';
    expect(meta('Gog Only')).not.toContain('Unplayed');
    expect(meta('Trophy Only')).not.toContain('Unplayed');
    expect(meta('Never Played')).toContain('Unplayed');
    expect(meta('Played')).toContain('2.0h played');
    fireEvent.click(screen.getByRole('button', { name: 'Unplayed' }));
    expect(screen.getByRole('button', { name: 'Never Played' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Gog Only' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Trophy Only' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort by' }), { target: { value: 'played' } });
    const order = screen.getAllByRole('button').map(button => button.getAttribute('aria-label')).filter(label => label && /^(Gog Only|Trophy Only|Never Played|Played)$/.test(label));
    expect(order).toEqual(['Played', 'Never Played', 'Gog Only', 'Trophy Only']);
  });
});

describe('Platinum / 100%', () => {
  const psn = (extra: object) => ({ platform: 'PlayStation', app_id: 'p', title: 'p', playtime_forever: 60, last_played_at: null, platinum: false, perfect: false, ...extra });

  it('uses the server-computed perfect flag for the filter and badge, labelled Platinum only with a platinum', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [
      card(1, 'Has Platinum', { stores: [psn({ platinum: true, perfect: true, trophy_progress: 100 })] }),
      card(2, 'Full No Platinum', { stores: [psn({ perfect: true, trophy_progress: 100 })] }),
      card(3, 'Nearly', { stores: [psn({ trophy_progress: 97 })] }),
    ] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Has Platinum' });
    const badge = (name: string) => screen.getByRole('button', { name }).closest('article')?.querySelector('.tile-badge-text')?.textContent ?? null;
    expect(badge('Has Platinum')).toBe('Platinum');
    expect(badge('Full No Platinum')).toBe('100%');
    expect(badge('Nearly')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Platinum / 100%' }));
    expect(screen.getByRole('button', { name: 'Full No Platinum' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Has Platinum' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Nearly' })).toBeNull();
  });
});

describe('joinList', () => {
  it('reads as a list', () => {
    expect(joinList([])).toBe('');
    expect(joinList(['Steam'])).toBe('Steam');
    expect(joinList(['Steam', 'GOG'])).toBe('Steam and GOG');
    expect(joinList(['Steam', 'PlayStation', 'GOG'])).toBe('Steam, PlayStation and GOG');
  });
});
