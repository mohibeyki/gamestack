import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import { AchievementIcon, dayLabel, groupUnlocks, legacyIconUrl } from './achievements';
import type { Achievement, GameAchievements, Unlock } from './api';
import { withLocalSession } from './testsession';

const ach = (id: string, name: string, extra: Partial<Achievement> = {}): Achievement => ({
  id, name, description: `${name} text`, icon_url: `https://cdn.steamstatic.com/${id}.jpg`, icon_locked_url: `https://cdn.steamstatic.com/${id}_gray.jpg`,
  hidden: false, earned: false, earned_at: null, rarity: null, trophy_type: null, group: null, ...extra,
});

const card = { id: 1, igdb_id: 7, position: 1, notes: '', user_rating: null, finish_date: null, game: { igdb_id: 7, name: 'Hades', cover_url: null, release_date: null }, stores: [], dlc: [] };
const board = { columns: [{ id: 1, name: 'Playing', position: 1, cards: [card] }] };

let detail: GameAchievements;
let revealed: GameAchievements;
let unlocks: Unlock[];
let requested: string[];

const unlock = (id: string, name: string, extra: Partial<Unlock> = {}): Unlock => ({
  igdb_id: 7, game_name: 'Hades', cover_url: null, store: 'steam', game_key: '10', id, name, description: null, icon_url: null, trophy_type: null, earned_at: '2026-03-02T12:00:00Z', rarity: 12, ...extra,
});

beforeEach(() => {
  window.history.replaceState({}, '', '/');
  requested = [];
  detail = {
    igdb_id: 7,
    stores: [
      {
        store: 'steam', item_key: '10', game_key: '10', title: 'Hades', summary: { total: 4, earned: 2, locked: 2, percent: 50 },
        achievements: [
          ach('a', 'First Steps', { earned: true, earned_at: '2026-03-01T12:00:00Z', rarity: 80.5 }),
          ach('b', 'Rare One', { earned: true, earned_at: '2026-02-01T12:00:00Z', rarity: 1.2 }),
          ach('c', 'Common Locked', { rarity: 40 }),
          ach('d', 'Hidden achievement', { hidden: true, description: null, rarity: 5 }),
        ],
      },
      {
        store: 'psn', item_key: 'concept:1', game_key: 'NPWR1_00', title: 'Hades', summary: { total: 2, earned: 1, locked: 1, percent: 50, by_type: { platinum: { earned: 0, total: 1 }, gold: { earned: 1, total: 1 }, silver: { earned: 0, total: 0 }, bronze: { earned: 0, total: 0 } } },
        achievements: [
          ach('1', 'Golden Moment', { earned: true, earned_at: '2026-01-01T12:00:00Z', trophy_type: 'gold', rarity: 12 }),
          ach('0', 'Plat Trophy', { trophy_type: 'platinum', rarity: 3.4 }),
        ],
      },
    ],
  };
  revealed = { ...detail, stores: [{ ...detail.stores[0], achievements: detail.stores[0].achievements.map(a => a.id === 'd' ? { ...a, name: 'Secret Name', description: 'Secret text' } : a) }, detail.stores[1]] };
  unlocks = [unlock('a', 'First Steps', { rarity: 80.5 }), unlock('p', 'Golden Moment', { store: 'psn', trophy_type: 'gold', game_name: 'Celeste', igdb_id: 8 })];
  const stats = { game_count: 1, column_counts: [], store_counts: { steam: 1, playstation: 1, gog: 0 }, playtime: { total_minutes: 0, steam_minutes: 0, playstation_minutes: 0, played_games: 0 }, finished_count: 0, perfect_count: 0, ratings: { average: null, rated: 0, unrated: 0, distribution: [] }, finished_by_year: [], top_played: [], achievements: { total: 6, unlocked: 3, by_month: [], rarest: [unlock('b', 'Rare One', { rarity: 1.2 })] } };
  vi.stubGlobal('fetch', vi.fn(withLocalSession(async (url: string) => {
    requested.push(url);
    const responses: Record<string, unknown> = {
      '/api/v1/board': board,
      '/api/v1/games/7/achievements': detail,
      '/api/v1/games/7/achievements?reveal=1': revealed,
      '/api/v1/achievements/recent?limit=200': { unlocks },
      '/api/v1/stats': stats,
    };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    return new Response(JSON.stringify(responses[url]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  })));
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

async function openGame() {
  render(<App />);
  fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
  return screen.findByRole('group', { name: 'Steam Hades achievements' });
}

describe('A game without achievements', () => {
  it('says it counts as platinumed instead of an empty section', async () => {
    detail = { igdb_id: 7, no_achievements: true, stores: [] };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
    expect(await screen.findByText('This game has no achievements; it counts as platinumed.')).toBeTruthy();
    expect(screen.queryByRole('group', { name: /achievements$/ })).toBeNull();
  });

  it('shows nothing for a game with neither a list nor the flag', async () => {
    detail = { igdb_id: 7, no_achievements: false, stores: [] };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
    await waitFor(() => expect(requested).toContain('/api/v1/games/7/achievements'));
    expect(screen.queryByText(/counts as platinumed/)).toBeNull();
  });
});

describe('Achievements in a game', () => {
  it('shows progress per store with trophy types, rarity and dates', async () => {
    const steam = within(await openGame());
    expect(steam.getByText('2 / 4 · 50%')).toBeTruthy();
    expect(steam.getByRole('progressbar', { name: 'Steam Hades progress' }).getAttribute('aria-valuenow')).toBe('50');
    expect(steam.getByText('1.2%')).toBeTruthy();
    expect(steam.getByText('81%')).toBeTruthy();
    const psn = within(screen.getByRole('group', { name: 'PlayStation Hades achievements' }));
    expect(psn.getByText('Gold 1 / 1', { selector: 'span' })).toBeTruthy();
    expect(psn.getAllByRole('img', { name: 'Gold trophy' })).toHaveLength(1); // the row; the summary uses pips
    expect(psn.getByText('3.4%')).toBeTruthy();
  });

  it('shows locked icons in grey and filters earned and locked', async () => {
    const steam = within(await openGame());
    const locked = steam.getByText('Common Locked').closest('li') as HTMLElement;
    expect(locked.className).toContain('locked');
    expect(locked.querySelector('img')?.getAttribute('src')).toBe('https://cdn.steamstatic.com/c_gray.jpg');
    const earned = steam.getByText('First Steps').closest('li') as HTMLElement;
    expect(earned.querySelector('img')?.getAttribute('src')).toBe('https://cdn.steamstatic.com/a.jpg');
    fireEvent.change(steam.getByRole('combobox', { name: 'Filter' }), { target: { value: 'earned' } });
    expect(steam.queryByText('Common Locked')).toBeNull();
    expect(steam.getByText('Rare One')).toBeTruthy();
    fireEvent.change(steam.getByRole('combobox', { name: 'Filter' }), { target: { value: 'locked' } });
    expect(steam.queryByText('First Steps')).toBeNull();
    expect(steam.getByText('Common Locked')).toBeTruthy();
  });

  it('sorts by rarity and by name', async () => {
    const steam = within(await openGame());
    const names = () => steam.getAllByRole('listitem').map(li => li.querySelector('strong')?.textContent);
    expect(names()).toEqual(['First Steps', 'Rare One', 'Common Locked', 'Hidden achievement']);
    fireEvent.change(steam.getByRole('combobox', { name: 'Sort' }), { target: { value: 'rarest' } });
    expect(names()).toEqual(['Rare One', 'Hidden achievement', 'Common Locked', 'First Steps']);
    fireEvent.change(steam.getByRole('combobox', { name: 'Sort' }), { target: { value: 'name' } });
    expect(names()[0]).toBe('Common Locked');
  });

  it('keeps hidden achievements hidden until revealed', async () => {
    const steam = within(await openGame());
    expect(steam.getByText('Hidden achievement')).toBeTruthy();
    expect(steam.queryByText('Secret Name')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Reveal hidden achievements' }));
    expect(await steam.findByText('Secret Name')).toBeTruthy();
    expect(requested).toContain('/api/v1/games/7/achievements?reveal=1');
  });

  it('shows nothing for a game without achievements', async () => {
    detail = { igdb_id: 7, stores: [] };
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Hades' }));
    await waitFor(() => expect(requested).toContain('/api/v1/games/7/achievements'));
    expect(screen.queryByRole('heading', { name: 'Achievements' })).toBeNull();
  });
});

const GROUPS = [
  { id: 'default', name: 'Base game', icon_url: null, earned: 1, total: 2, complete: false },
  { id: '001', name: 'Frozen Wastes', icon_url: null, earned: 1, total: 1, complete: true },
  { id: '002', name: 'DLC 2', icon_url: null, earned: 0, total: 1, complete: false },
];

describe('Trophy groups', () => {
  const grouped = (groups: typeof GROUPS) => {
    const psn = detail.stores[1];
    detail = { ...detail, stores: [detail.stores[0], { ...psn, groups, achievements: [
      ach('1', 'Golden Moment', { earned: true, trophy_type: 'gold', group: 'default' }),
      ach('0', 'Plat Trophy', { trophy_type: 'platinum', group: 'default' }),
      ach('5', 'Ice Breaker', { earned: true, trophy_type: 'bronze', group: '001' }),
      ach('6', 'Deep Freeze', { trophy_type: 'silver', group: '002' }),
    ] }] };
  };

  it('groups the trophies under the base game and each DLC with their own progress', async () => {
    grouped(GROUPS);
    await openGame();
    const base = within(screen.getByRole('region', { name: 'Base game trophies' }));
    expect(base.getByText('1 / 2')).toBeTruthy();
    expect(base.getByText('Golden Moment')).toBeTruthy();
    expect(base.queryByText('Ice Breaker')).toBeNull();
    const pack = within(screen.getByRole('region', { name: 'Frozen Wastes trophies' }));
    expect(pack.getByText('Ice Breaker')).toBeTruthy();
    expect(pack.getByText('Complete')).toBeTruthy();
    expect(pack.getByRole('progressbar', { name: /Frozen Wastes progress/ }).getAttribute('aria-valuenow')).toBe('100');
    const last = within(screen.getByRole('region', { name: 'DLC 2 trophies' }));
    expect(last.getByRole('progressbar', { name: /DLC 2 progress/ }).getAttribute('aria-valuenow')).toBe('0');
    expect(last.getByText('Deep Freeze')).toBeTruthy();
  });

  it('keeps the flat list for a single group and for Steam', async () => {
    grouped(GROUPS.slice(0, 1));
    await openGame();
    expect(screen.queryByRole('region', { name: /trophies$/ })).toBeNull();
    expect(within(screen.getByRole('group', { name: 'PlayStation Hades achievements' })).getByText('Ice Breaker')).toBeTruthy();
    expect(within(screen.getByRole('group', { name: 'Steam Hades achievements' })).queryByRole('region')).toBeNull();
  });
});

describe('Trophy grade pips', () => {
  it('shows earned and total per grade with the grade colours', async () => {
    await openGame();
    const types = within(screen.getByRole('list', { name: 'Trophies by type' }));
    expect(types.getByText('Platinum 0 / 1')).toBeTruthy();
    expect(types.getByText('Gold 1 / 1')).toBeTruthy();
    expect(types.getByText('Bronze 0 / 0')).toBeTruthy();
    const pips = screen.getByRole('list', { name: 'Trophies by type' }).querySelectorAll('.ach-pip');
    expect([...pips].map(p => p.className.replace('ach-pip ', ''))).toEqual(['pip-platinum', 'pip-gold', 'pip-silver', 'pip-bronze']);
  });
});

describe('Achievements page', () => {
  it('is in the navigation and lists recent and rarest unlocks linking to games', async () => {
    window.history.replaceState({}, '', '/achievements');
    render(<App />);
    expect(await screen.findByRole('heading', { name: 'Achievements', level: 1 })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Achievements' }).getAttribute('aria-current')).toBe('page');
    const recent = within(screen.getByLabelText('Recent unlocks'));
    expect(recent.getAllByRole('listitem')).toHaveLength(2);
    expect(recent.getAllByRole('heading', { level: 3 }).length).toBeGreaterThan(0); // grouped by day
    expect(recent.getByRole('link', { name: /Celeste · PlayStation/ }).getAttribute('href')).toBe('/games/8');
    expect(recent.getByRole('link', { name: /Hades · Steam/ }).getAttribute('href')).toBe('/games/7');
    expect(recent.getByText('81%')).toBeTruthy();
    expect(within(screen.getByLabelText('Rarest unlocks')).getByText('Rare One')).toBeTruthy();
  });

  it('shows a placeholder, not an image, for a masked hidden achievement', () => {
    const { container } = render(<AchievementIcon item={{ icon_url: null, icon_locked_url: null, earned: false }} />);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('span.ach-icon')).toBeTruthy();
  });

  it('tries the legacy Steam icon URL once when the icon fails, then shows the placeholder', () => {
    const current = 'https://shared.fastly.steamstatic.com/community_assets/images/apps/4348910/abc.jpg';
    const { container } = render(<AchievementIcon item={{ icon_url: current, icon_locked_url: null, earned: true }} />);
    expect(container.querySelector('img')?.getAttribute('src')).toBe(current);
    fireEvent.error(container.querySelector('img')!);
    expect(container.querySelector('img')?.getAttribute('src')).toBe('https://steamcdn-a.akamaihd.net/steamcommunity/public/images/apps/4348910/abc.jpg');
    fireEvent.error(container.querySelector('img')!);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('span.ach-icon')).toBeTruthy();
  });

  it('shows the placeholder at once when an icon without a legacy form fails', () => {
    const { container } = render(<AchievementIcon item={{ icon_url: 'https://psnobj.prod.dl.playstation.net/t.png', icon_locked_url: null, earned: true }} />);
    fireEvent.error(container.querySelector('img')!);
    expect(container.querySelector('img')).toBeNull();
    expect(legacyIconUrl('https://cdn.steamstatic.com/a.jpg')).toBeNull();
  });

  it('explains an empty feed', async () => {
    unlocks = [];
    window.history.replaceState({}, '', '/achievements');
    render(<App />);
    expect(await screen.findByText('No unlocks yet.', { exact: false })).toBeTruthy();
  });
});

describe('groupUnlocks', () => {
  const now = new Date(2026, 10, 24, 15);
  const unlock = (id: string, game: number, at: Date) => ({ igdb_id: game, game_name: `G${game}`, cover_url: null, store: 'steam' as const, game_key: '10', id, name: id, description: null, icon_url: null, trophy_type: null, earned_at: at.toISOString(), rarity: null });
  it('labels days relative to today', () => {
    expect(dayLabel(new Date(2026, 10, 24, 1).toISOString(), now)).toBe('Today');
    expect(dayLabel(new Date(2026, 10, 23, 23).toISOString(), now)).toBe('Yesterday');
    expect(dayLabel(null, now)).toBe('Earlier');
  });  it('groups consecutive unlocks by day and then by game', () => {
    const days = groupUnlocks([unlock('a', 1, new Date(2026, 10, 24, 10)), unlock('b', 1, new Date(2026, 10, 24, 9)), unlock('c', 2, new Date(2026, 10, 24, 8)), unlock('d', 1, new Date(2026, 10, 23, 8))], now);
    expect(days.map(day => day.label)).toEqual(['Today', 'Yesterday']);
    expect(days[0].games.map(game => game.unlocks.length)).toEqual([2, 1]);
  });
});
