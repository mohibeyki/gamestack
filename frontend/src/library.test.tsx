import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import type { Card, Column } from './api';
import { beatHours, isShort, timeToBeatText } from './timetobeat';
import { hoursPlayed, pickCandidates, sortEntries, SORTS } from './cards';
import { PickModal } from './library/PickModal';

function card(id: number, name: string, extra: Partial<Card> = {}): Card {
  return { id, igdb_id: id, position: id, notes: '', user_rating: null, finish_date: null, game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01' }, stores: [], dlc: [], ...extra };
}
const steam = (minutes: number) => [{ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: minutes, last_played_at: null }];

let columns: Column[];
let calls: { url: string; init?: RequestInit }[];
let syncingReplies: string[][];

beforeEach(() => {
  window.history.replaceState({}, '', '/library');
  window.localStorage.clear();
  calls = [];
  syncingReplies = [];
  columns = [
    { id: 1, name: 'Playing', position: 1, cards: [card(1, 'Hades', { stores: steam(600) })] },
    { id: 2, name: 'Owned', position: 2, cards: [card(2, 'Celeste', { stores: steam(0) }), card(3, 'Zelda'), ...Array.from({ length: 70 }, (_, i) => card(100 + i, `Filler ${String(i).padStart(2, '0')}`))] },
  ];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    if (url === '/api/v1/board') return new Response(JSON.stringify({ columns, syncing: syncingReplies.length > 1 ? syncingReplies.shift() : syncingReplies[0] ?? [] }), { status: 200 });
    return new Response('{}', { status: 200 });
  }));
});
afterEach(() => { cleanup(); window.localStorage.clear(); window.localStorage.clear(); vi.unstubAllGlobals(); });

describe('Library', () => {
  it('sorts by recently played unless another sort was remembered, and lists it first in the menu', async () => {
    expect(SORTS[0].key).toBe('recent');
    expect(SORTS.some(item => item.key === 'manual')).toBe(true);
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect((screen.getByRole('combobox', { name: 'Sort by' }) as HTMLSelectElement).value).toBe('recent');
    cleanup();
    window.localStorage.setItem('gamestack.sort', 'manual');
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    expect((screen.getByRole('combobox', { name: 'Sort by' }) as HTMLSelectElement).value).toBe('manual');
  });

  it('puts unplayed games after played ones: played by date then title, unplayed in board order', () => {
    const played = (id: number, name: string, at: string | null) => ({ card: card(id, name, { stores: [{ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: 1, last_played_at: at }] }), column: columns[0] });
    const entries = [played(1, 'Zed', null), played(2, 'Beta', '2026-01-01T00:00:00Z'), played(3, 'Alpha', '2026-01-01T00:00:00Z'), played(4, 'Aaa', null), played(5, 'New', '2026-02-01T00:00:00Z')];
    expect(sortEntries(entries, 'recent').map(entry => entry.card.id)).toEqual([5, 3, 2, 1, 4]);
  });

  it('shows one status at a time and pages long lists', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('tab', { name: /^Owned/ }));
    expect(screen.queryByRole('button', { name: 'Hades' })).toBeNull();
    expect(screen.getByText('Showing 60 of 72')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Show 12 more' }));
    expect(screen.getByText('Showing 72 of 72')).toBeTruthy();
  });

  it('remembers the chosen status', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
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

  it('uses the server-computed perfect flag for the filter, and marks platinum cards', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [
      card(1, 'Has Platinum', { platinum: true, achievement_percent: 100, stores: [psn({ platinum: true, perfect: true, trophy_progress: 100 })] }),
      card(2, 'Full No Platinum', { platinum: true, achievement_percent: 100, stores: [psn({ perfect: true, trophy_progress: 100 })] }),
      card(3, 'Nearly', { achievement_percent: 97, stores: [psn({ trophy_progress: 97 })] }),
    ] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Has Platinum' });
    const tile = (name: string) => screen.getByRole('button', { name }).closest('article') as HTMLElement;
    expect(tile('Has Platinum').classList.contains('is-platinum')).toBe(true);
    expect(tile('Full No Platinum').classList.contains('is-platinum')).toBe(true);
    expect(tile('Nearly').classList.contains('is-platinum')).toBe(false);
    expect(tile('Has Platinum').querySelector('.tile-badge-text')).toBeNull();
    expect(screen.getByRole('button', { name: 'Has Platinum' }).getAttribute('aria-describedby')).toBeTruthy();
    expect(tile('Has Platinum').querySelector('.tile-badge.is-platinum')?.getAttribute('aria-label')).toContain('Platinum');
    expect(tile('Nearly').querySelector('.tile-badge.is-platinum')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Platinum / 100%' }));
    expect(screen.getByRole('button', { name: 'Full No Platinum' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Has Platinum' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Nearly' })).toBeNull();
  });
});

describe('Games without achievements', () => {
  const dota = () => card(1, 'Dota 2', { platinum: true, no_achievements: true, achievement_percent: 100, stores: [{ platform: 'Steam', app_id: '570', title: 'Dota 2', playtime_forever: 600, last_played_at: null, platinum: false, perfect: false }] });

  it('counts as platinum: platinum tile, full ring, its own badge tooltip and the Platinum / 100% filter', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [dota(), card(2, 'Nearly', { achievement_percent: 60, stores: steam(60) })] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Dota 2' });
    const tile = (name: string) => screen.getByRole('button', { name }).closest('article') as HTMLElement;
    expect(tile('Dota 2').classList.contains('is-platinum')).toBe(true);
    expect(within(tile('Dota 2')).getByRole('progressbar', { name: 'Achievements earned' }).getAttribute('aria-valuenow')).toBe('100');
    const badge = tile('Dota 2').querySelector('.tile-badge.is-platinum')!;
    expect(badge.getAttribute('aria-label')).toBe('No achievements: counts as platinum');
    expect(badge.getAttribute('title')).toBe('No achievements: counts as platinum');
    expect(tile('Nearly').querySelector('.tile-badge.is-platinum')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Platinum / 100%' }));
    expect(screen.getByRole('button', { name: 'Dota 2' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Nearly' })).toBeNull();
  });

  it('keeps the normal platinum tooltip for a real platinum', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [card(1, 'Real', { platinum: true, achievement_percent: 100, stores: steam(60) })] }];
    render(<App />);
    const tile = (await screen.findByRole('button', { name: 'Real' })).closest('article') as HTMLElement;
    expect(tile.querySelector('.tile-badge.is-platinum')?.getAttribute('aria-label')).toBe('Platinum or 100% complete');
  });
});

describe('Cover marks', () => {
  it('shows no status label, only a Wishlist corner on wishlist cards, and keeps the status for screen readers', async () => {
    columns = [
      { id: 1, name: 'Owned', position: 1, cards: [card(1, 'Owned Game')] },
      { id: 2, name: 'wishlist', position: 2, cards: [card(2, 'Wanted Game')] },
    ];
    render(<App />);
    await screen.findByRole('button', { name: 'Owned Game' });
    const tile = (name: string) => screen.getByRole('button', { name }).closest('article') as HTMLElement;
    expect(document.querySelector('.tile-status')).toBeNull();
    expect(tile('Owned Game').querySelector('.tile-wishlist')).toBeNull();
    expect(tile('Wanted Game').querySelector('.tile-wishlist')?.getAttribute('aria-label')).toBe('Wishlist');
    expect(document.querySelectorAll('.tile-wishlist')).toHaveLength(1);
    expect(tile('Owned Game').querySelector('.sr-only')?.textContent).toContain('Owned');
  });

  it('draws the progress ring whenever achievement_percent is set, in both modes', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [
      card(1, 'Half', { achievement_percent: 50 }),
      card(2, 'Zero', { achievement_percent: 0 }),
      card(3, 'None', { achievement_percent: null }),
    ] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Half' });
    const bar = (name: string) => screen.getByRole('button', { name }).closest('article')?.querySelector('.tile-ring');
    expect(bar('Half')?.getAttribute('aria-valuenow')).toBe('50');
    expect(bar('Zero')?.getAttribute('aria-valuenow')).toBe('0');
    expect(bar('None')).toBeNull();
    expect(bar('Half')?.querySelector('.ring-fill')?.getAttribute('stroke-dasharray')).toBe('50 100');
    expect(bar('Half')?.querySelector('.ring-fill')?.getAttribute('pathLength')).toBe('100');
    expect(bar('Half')?.querySelector('.ring-track')).not.toBeNull();
    expect(screen.getByRole('button', { name: 'Half' }).closest('article')?.querySelector('.tile-meta')?.textContent).toContain('50%');
    fireEvent.click(screen.getByRole('button', { name: 'Compact' }));
    expect(document.querySelectorAll('.tile-ring')).toHaveLength(2);
  });
});

describe('Keyboard, picking and undo', () => {
  const played = (iso: string | null) => [{ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: 120, last_played_at: iso }];

  it('focuses the search box on / and ignores it while typing', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.keyDown(document.body, { key: '/' });
    const search = screen.getByRole('textbox', { name: 'Find a game' });
    expect(document.activeElement).toBe(search);
    fireEvent.change(search, { target: { value: 'a' } });
    fireEvent.keyDown(search, { key: '/' });
    expect((search as HTMLInputElement).value).toBe('a');
  });

  const moves = () => calls.filter(call => call.url.includes('/move')).map(call => JSON.parse(String(call.init?.body)));
  const moveCelesteToPlaying = async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    fireEvent.click(screen.getByRole('button', { name: 'Move Celeste' }));
    fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitemradio', { name: 'Playing' }));
    await screen.findByText('Moved Celeste to Playing');
  };

  it('undoes a move back to the original position', async () => {
    await moveCelesteToPlaying();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(moves()).toHaveLength(2));
    expect(moves()[0]).toEqual({ target_column_id: 1, before_card_id: null });
    expect(moves()[1]).toEqual({ target_column_id: 2, before_card_id: 3 }); // Celeste was followed by Zelda
    expect(screen.queryByText('Moved Celeste to Playing')).toBeNull(); // the toast goes away
  });

  it('undoes a later move to the card that followed it, too', async () => {
    await moveCelesteToPlaying();
    columns = [columns[0], { ...columns[1], cards: columns[1].cards.filter(item => item.id !== 3) }];
    fireEvent.click(screen.getByRole('button', { name: 'Move Zelda' }));
    fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitemradio', { name: 'Playing' }));
    await screen.findByText('Moved Zelda to Playing');
    fireEvent.click(screen.getByRole('button', { name: 'Undo' })); // this undoes Zelda's move
    await waitFor(() => expect(moves()).toHaveLength(3));
    expect(moves()[2].before_card_id).toBe(100); // the card after Zelda in Owned
  });

  it('reloads the board when a move fails instead of restoring an old copy', async () => {
    render(<App />);
    await screen.findByRole('button', { name: 'Hades' });
    const base = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (url, init) => url.toString().includes('/move') ? new Response(JSON.stringify({ detail: 'Nope' }), { status: 500 }) : base(url, init));
    const before = calls.filter(call => call.url === '/api/v1/board').length;
    fireEvent.click(screen.getByRole('button', { name: 'Move Celeste' }));
    fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitemradio', { name: 'Playing' }));
    await waitFor(() => expect(calls.filter(call => call.url === '/api/v1/board').length).toBe(before + 1));
    expect(await screen.findByText('Nope')).toBeTruthy();
    expect(screen.getByRole('tab', { name: /^Playing\s*1$/ })).toBeTruthy(); // the game is back where it was
  });

  it('picks a game from the Playlist, else Owned, skipping finished ones', () => {
    const col = (name: string, cards: Card[]): Column => ({ id: name.length, name, position: 1, cards });
    const done = card(3, 'Done', { stores: [{ platform: 'Steam', app_id: 'x', title: 'x', playtime_forever: 1, last_played_at: null, perfect: true }] });
    expect(pickCandidates([col('Owned', [card(1, 'A')]), col('Playlist', [card(2, 'B'), done])]).cards.map(c => c.game.name)).toEqual(['B']);
    expect(pickCandidates([col('Owned', [card(1, 'A')]), col('Playlist', [])]).cards.map(c => c.game.name)).toEqual(['A']);
    expect(pickCandidates([col('Wishlist', [card(1, 'A')])]).cards).toEqual([]);
  });

  it('moves focus into the game dialog, keeps Tab inside and returns focus on close', async () => {
    render(<App />);
    const opener = await screen.findByRole('button', { name: 'Hades' });
    opener.focus();
    fireEvent.click(opener);
    const dialog = screen.getByRole('dialog', { name: 'Hades' });
    expect(document.activeElement).toBe(dialog);
    const buttons = within(dialog).getAllByRole('button');
    buttons[buttons.length - 1].focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(dialog.contains(document.activeElement) && document.activeElement !== dialog).toBe(true);
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(dialog.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('has no Continue playing strip any more', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [card(1, 'Fresh', { stores: played('2026-01-01T00:00:00Z') })] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Fresh' });
    expect(screen.queryByRole('region', { name: 'Continue playing' })).toBeNull(); // Home shows what is being played now
  });
});

const withBeat = (id: number, name: string, ttb: Card['game']['time_to_beat']) =>
  card(id, name, { game: { igdb_id: id, name, cover_url: null, release_date: '2020-01-01', time_to_beat: ttb } });

describe('Time to beat', () => {
  const long = { hastily: 20, normally: 40, completely: 90, count: 5 };
  const short = { hastily: 3, normally: 5.5, completely: 9, count: 2 };

  it('formats the estimate and treats a missing one as unknown', () => {
    expect(timeToBeatText(withBeat(1, 'A', { hastily: 8, normally: 12, completely: 20.3, count: 4 }).game)).toBe('~12 h main · 20 h complete');
    expect(timeToBeatText(withBeat(1, 'A', { hastily: 4.25, normally: null, completely: null, count: 1 }).game)).toBe('~4.3 h rushed');
    expect(timeToBeatText(withBeat(1, 'A', null).game)).toBe('');
    expect(timeToBeatText(card(1, 'A').game)).toBe('');
    expect(beatHours(withBeat(1, 'A', { hastily: 4, normally: null, completely: 30, count: 1 }).game)).toBe(4);
    expect(isShort(withBeat(1, 'A', { hastily: null, normally: 9.9, completely: null, count: 1 }).game)).toBe(true);
    expect(isShort(withBeat(1, 'A', { hastily: null, normally: 10, completely: null, count: 1 }).game)).toBe(false);
    expect(isShort(withBeat(1, 'A', null).game)).toBe(false);
  });

  it('shows it on the tile and the game detail, and nothing when unknown', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [withBeat(1, 'Quick', short), withBeat(2, 'Mystery', null)] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Quick' });
    expect(screen.getAllByText('~5.5 h main · 9 h complete')).toHaveLength(1);
    expect(document.querySelectorAll('.tile-beat')).toHaveLength(1); // only the game with a figure
    fireEvent.click(screen.getByRole('button', { name: 'Quick' }));
    expect(within(screen.getByRole('dialog', { name: 'Quick' })).getByText('Time to beat: ~5.5 h main · 9 h complete')).toBeTruthy();
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Quick' })).getByRole('button', { name: 'Close' }));
    fireEvent.click(screen.getByRole('button', { name: 'Mystery' }));
    expect(within(screen.getByRole('dialog', { name: 'Mystery' })).queryByText(/Time to beat/)).toBeNull();
  });

  it('sorts shortest first with unknown last, and filters to short games', async () => {
    columns = [{ id: 1, name: 'Owned', position: 1, cards: [withBeat(1, 'Long', long), withBeat(2, 'Unknown', null), withBeat(3, 'Short', short), withBeat(4, 'Tiny', { hastily: 1, normally: 2, completely: 3, count: 1 })] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Long' });
    const order = () => screen.getAllByRole('button').map(button => button.getAttribute('aria-label')).filter(label => label && /^(Long|Unknown|Short|Tiny)$/.test(label));
    fireEvent.change(screen.getByRole('combobox', { name: 'Sort by' }), { target: { value: 'beat' } });
    expect(order()).toEqual(['Tiny', 'Short', 'Long', 'Unknown']);
    fireEvent.click(screen.getByRole('button', { name: 'Short (< 10 h)' }));
    expect(order()).toEqual(['Tiny', 'Short']);
  });

  it('can limit Pick for me to short games', async () => {
    columns = [{ id: 1, name: 'Playlist', position: 1, cards: [withBeat(1, 'Long', long), withBeat(2, 'Short', short), withBeat(3, 'Unknown', null)] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Long' });
    fireEvent.click(screen.getByRole('button', { name: /Pick for me/ }));
    const dialog = screen.getByRole('dialog', { name: 'What should I play next?' });
    fireEvent.click(within(dialog).getByRole('checkbox', { name: /Short games only/ }));
    for (let i = 0; i < 5; i++) {
      expect(within(dialog).getByText('Short')).toBeTruthy();
      expect((within(dialog).getByRole('button', { name: /Another/ }) as HTMLButtonElement).disabled).toBe(true); // a single candidate
    }
    fireEvent.click(within(dialog).getByRole('button', { name: 'Open game' }));
    expect(screen.getByRole('dialog', { name: 'Short' })).toBeTruthy();
  });

  it('says so when no short game is known', async () => {
    columns = [{ id: 1, name: 'Playlist', position: 1, cards: [withBeat(1, 'Long', long)] }];
    render(<App />);
    await screen.findByRole('button', { name: 'Long' });
    fireEvent.click(screen.getByRole('button', { name: /Pick for me/ }));
    const dialog = screen.getByRole('dialog', { name: 'What should I play next?' });
    fireEvent.click(within(dialog).getByRole('checkbox', { name: /Short games only/ }));
    expect(within(dialog).getByText(/No short games here yet/)).toBeTruthy();
    expect((within(dialog).getByRole('button', { name: 'Open game' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(dialog).getByRole('checkbox', { name: /Short games only/ }));
    expect(within(dialog).getByText('Long')).toBeTruthy();
  });
});

describe('Pick for me', () => {
  it('keeps the drawn game when the board refreshes with new card objects', () => {
    const cards = [card(1, 'One'), card(2, 'Two'), card(3, 'Three')];
    const props = { source: 'Owned games', onClose: () => {}, onOpen: () => {} };
    const { rerender } = render(<PickModal candidates={cards} {...props} />);
    const shown = ['One', 'Two', 'Three'].find(name => screen.queryByText(name));
    const random = vi.spyOn(Math, 'random');
    rerender(<PickModal candidates={cards.map(c => ({ ...c, game: { ...c.game } }))} {...props} />);
    expect(random).not.toHaveBeenCalled();
    expect(screen.getByText(shown!)).toBeTruthy();
    random.mockRestore();
  });

  describe('Show wishlist switch', () => {
    const withWishlist = () => { columns = [{ id: 9, name: 'wishlist', position: 0, cards: [card(900, 'Hollow Knight'), card(901, 'Tunic')] }, ...columns]; };
    const toggle = () => screen.getByRole('switch', { name: 'Show wishlist' });

    it('hides wishlist games and counts on the All tab but not on the Wishlist tab', async () => {
      withWishlist();
      render(<App />);
      await screen.findByRole('button', { name: 'Hades' });
      expect(screen.getByRole('button', { name: 'Tunic' })).toBeTruthy();
      expect(screen.getByRole('tab', { name: /^All/ }).textContent).toBe('All75');
      fireEvent.click(toggle());
      expect((toggle() as HTMLInputElement).checked).toBe(false);
      expect(screen.queryByRole('button', { name: 'Tunic' })).toBeNull();
      expect(screen.getByRole('tab', { name: /^All/ }).textContent).toBe('All73');
      expect(screen.getByText('Showing 60 of 73')).toBeTruthy();
      fireEvent.click(screen.getByRole('tab', { name: /^wishlist/ }));
      expect(screen.getByRole('button', { name: 'Tunic' })).toBeTruthy();
      expect(screen.queryByRole('switch')).toBeNull();
      fireEvent.click(screen.getByRole('tab', { name: /^Playing/ }));
      expect(screen.getByRole('button', { name: 'Hades' })).toBeTruthy();
    });

    it('remembers the choice', async () => {
      withWishlist();
      render(<App />);
      await screen.findByRole('button', { name: 'Hades' });
      fireEvent.click(toggle());
      cleanup();
      render(<App />);
      await screen.findByRole('button', { name: 'Hades' });
      expect((toggle() as HTMLInputElement).checked).toBe(false);
      expect(screen.queryByRole('button', { name: 'Tunic' })).toBeNull();
      expect(window.localStorage.getItem('gamestack.wishlist')).toBe('hidden');
    });

    it('has no switch without a Wishlist status', async () => {
      render(<App />);
      await screen.findByRole('button', { name: 'Hades' });
      expect(screen.queryByRole('switch')).toBeNull();
    });
  });
});
