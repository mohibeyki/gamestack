import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from './App';
import { Badges, CompletionReport, Goals, localDate } from './api';
import { dateText } from './achievements';
import { paceText, tierName } from './completion';
import { withLocalSession } from './testsession';

const completion: CompletionReport = {
  trophy_case: [
    { igdb_id: 1, game_name: 'Bloodborne', cover_url: null, store: 'psn', game_key: 'NPWR1', kind: 'platinum', earned_at: '2026-02-01T12:00:00+00:00', total: 40, rarest_rarity: 0.5 },
    { igdb_id: 2, game_name: 'Hades', cover_url: null, store: 'steam', game_key: '10', kind: 'mastered', earned_at: '2025-05-01T12:00:00+00:00', total: 49, rarest_rarity: 3.2 },
  ],
  totals: { platinum: 1, mastered: 1, by_year: [{ year: 2025, count: 1 }, { year: 2026, count: 1 }] },
  almost_there: [{ igdb_id: 7346, game_name: 'Celeste', cover_url: null, store: 'steam', game_key: '504230', earned: 30, total: 32, percent: 93, remaining: 2,
    next: [{ id: 'a', name: 'Summit Hunter', rarity: 3.1, hidden: false }, { id: 'b', name: 'Hidden achievement', rarity: 8, hidden: true }] }],
  quick_wins: [{ igdb_id: 1942, game_name: 'Short Game', cover_url: null, main_hours: 6, played_hours: 4.5, remaining_hours: 1.5 }],
  maybe_finished: [{ card_id: 99, igdb_id: 31, game_name: 'Portal 2', cover_url: null, main_hours: 8.5, played_hours: 11 }],
  targets: [
    { igdb_id: 11, game_name: 'Outer Wilds', cover_url: null, target: 'beat', met: false, progress: 40 },
    { igdb_id: 12, game_name: 'Hollow Knight', cover_url: null, target: 'complete', met: true, progress: 100 },
    { igdb_id: 13, game_name: 'Disco Elysium', cover_url: null, target: 'beat', met: false, progress: null },
  ],
  gone_cold: [{ igdb_id: 21, game_name: 'Elden Ring', cover_url: null, played_hours: 32.5, last_played: '2026-09-01T10:00:00+00:00', days_ago: 85 },
    { igdb_id: 22, game_name: 'Tunic', cover_url: null, played_hours: 2, last_played: '2026-10-25T10:00:00+00:00', days_ago: 1 }],
  pace: { finished_last_12_months: 28, per_month: 2.3, backlog: 84, months_to_clear: 37 },
  burndown: [{ month: '2025-12', added: 5, finished: 0, backlog: 90 }, { month: '2026-01', added: 1, finished: 4, backlog: 87 }, { month: '2026-11', added: 0, finished: 2, backlog: 84 }],
};
const badges: Badges = {
  badges: [
    { id: 'finisher', name: 'Finisher', description: 'Games finished', tiers: [1, 10, 25, 50, 100], value: 37, tier: 3, next: 50, earned: [] },
    { id: 'streak', name: 'Streak', description: 'Months in a row', tiers: [3, 6, 12], value: 0, tier: 0, next: 3, earned: [] },
  ],
  milestones: [{ badge_id: 'finisher', name: 'Finisher', tier: 3, threshold: 25, earned_at: '2026-03-20T00:00:00+00:00' }],
};
const goals: Goals = {
  year: 2026,
  finished: { goal: 12, done: 7, expected_by_now: 11, on_track: false },
  platinums: { goal: null, done: 2, expected_by_now: null, on_track: null },
};
const emptyCompletion: CompletionReport = { trophy_case: [], totals: { platinum: 0, mastered: 0, by_year: [] }, almost_there: [], quick_wins: [], maybe_finished: [], targets: [], gone_cold: [], pace: { finished_last_12_months: 0, per_month: 0, backlog: 0, months_to_clear: null }, burndown: [] };
const noGoals: Goals = { year: 2026, finished: { goal: null, done: 0, expected_by_now: null, on_track: null }, platinums: { goal: null, done: 0, expected_by_now: null, on_track: null } };

let bodies: { completion: CompletionReport; badges: Badges; goals: Goals };
let puts: unknown[];
let patches: { url: string; body: unknown }[];
let goalsLoads: number;
let failCompletion: boolean;

beforeEach(() => {
  window.history.replaceState({}, '', '/progress');
  bodies = { completion, badges, goals };
  puts = [];
  patches = [];
  goalsLoads = 0;
  failCompletion = false;
  vi.stubGlobal('fetch', vi.fn(withLocalSession(async (url: string, init?: RequestInit) => {
    if (url === '/api/v1/goals' && init?.method === 'PUT') {
      const body = JSON.parse(String(init.body));
      puts.push(body);
      const finished = body.goal_finished_per_year;
      return json({ ...bodies.goals, finished: { goal: finished, done: 7, expected_by_now: finished && 11, on_track: finished && false } });
    }
    if (url === '/api/v1/cards/99' && init?.method === 'PATCH') {
      patches.push({ url, body: JSON.parse(String(init.body)) });
      bodies.completion = { ...bodies.completion, maybe_finished: [] };
      return json({ id: 99 });
    }
    if (url === '/api/v1/goals') goalsLoads += 1;
    if (url === '/api/v1/completion' && failCompletion) return new Response('{}', { status: 500 });
    const responses: Record<string, unknown> = {
      '/api/v1/completion': bodies.completion, '/api/v1/badges': bodies.badges, '/api/v1/goals': bodies.goals,
      '/api/v1/board': { columns: [] },
    };
    if (!(url in responses)) throw new Error(`Unexpected request: ${url}`);
    return json(responses[url]);
  })));
});
afterEach(() => { vi.useRealTimers(); cleanup(); window.localStorage.clear(); vi.unstubAllGlobals(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });

describe('Progress page', () => {
  it('lists a game without achievements in the trophy case as "No achievements", without a date', async () => {
    const dota = { igdb_id: 570, game_name: 'Dota 2', cover_url: null, store: 'steam' as const, game_key: '570', kind: 'platinum' as const, no_achievements: true, earned_at: null, total: 0, rarest_rarity: null };
    bodies = { ...bodies, completion: { ...completion, trophy_case: [...completion.trophy_case, dota], totals: { ...completion.totals, platinum: 2 } } };
    render(<App />);
    const link = (await screen.findByRole('region', { name: 'Trophy case' })).querySelector('a[title="Dota 2"]') as HTMLElement;
    expect(within(link).getByText('No achievements')).toBeTruthy();
    expect(within(link).getByText('Platinum').getAttribute('title')).toBe('No achievements: counts as platinum');
    expect(link.closest('li')?.nextElementSibling).toBeNull(); // after the dated entries
  });

  it('shows every section from the data', async () => {
    render(<App />);
    const goalsPanel = await screen.findByRole('region', { name: 'Goals' });
    expect(within(goalsPanel).getByRole('heading', { name: 'Goals for 2026' })).toBeTruthy();
    expect(within(goalsPanel).getByText('7 / 12')).toBeTruthy();
    expect(within(goalsPanel).getByText('Behind by 4')).toBeTruthy();
    expect(within(goalsPanel).getByRole('button', { name: 'Set platinums goal' })).toBeTruthy();

    const almost = screen.getByRole('region', { name: 'Almost there' });
    expect(within(almost).getByRole('link', { name: /Celeste/ }).getAttribute('href')).toBe('/games/7346');
    expect(within(almost).getByText('2 to go')).toBeTruthy();
    expect(within(almost).getByText('30 / 32', { exact: false })).toBeTruthy();
    expect(within(almost).getByText('Summit Hunter')).toBeTruthy();
    expect(within(almost).getByText('3.1%')).toBeTruthy();

    const wins = screen.getByRole('region', { name: 'Quick wins' });
    expect(within(wins).getByText('about 1.5 h')).toBeTruthy();
    expect(within(wins).getByText(/Main story 6 h/)).toBeTruthy();
    expect(within(wins).getByRole('link', { name: /Short Game/ }).getAttribute('href')).toBe('/games/1942');

    const targets = screen.getByRole('region', { name: 'Your targets' });
    expect(within(targets).getByRole('link', { name: /Outer Wilds/ }).getAttribute('href')).toBe('/games/11');
    expect(within(within(targets).getByRole('link', { name: /Hollow Knight/ })).getByText('100% it')).toBeTruthy();
    expect(within(targets).getByRole('progressbar', { name: 'Outer Wilds target progress' }).getAttribute('aria-valuenow')).toBe('40');
    expect(within(targets).getByText('40%')).toBeTruthy();
    expect(within(targets).getByText('Target met')).toBeTruthy();
    expect(within(within(targets).getByRole('link', { name: /Hollow Knight/ })).queryByText('100%')).toBeNull();
    expect(within(targets).getByRole('link', { name: /Disco Elysium/ }).textContent).toContain('—');
    expect(goalsPanel.compareDocumentPosition(targets) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const cold = screen.getByRole('region', { name: 'Gone cold' });
    expect(within(cold).getByRole('link', { name: /Elden Ring/ }).getAttribute('href')).toBe('/games/21');
    expect(within(cold).getByText('Last played 85 days ago · 32.5 h played')).toBeTruthy();
    expect(within(cold).getByText('Last played 1 day ago · 2 h played')).toBeTruthy();
    expect(wins.compareDocumentPosition(cold) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    expect(screen.getByRole('region', { name: 'Pace' }).textContent).toContain('You finish about 2.3 games a month. At this pace your 84-game backlog clears in about 37 months.');

    const burndown = screen.getByRole('region', { name: 'Backlog burndown' });
    expect(within(burndown).getByText('Backlog down 6 this year')).toBeTruthy();
    expect(within(burndown).getByRole('img').getAttribute('aria-label')).toContain('Dec 90');

    const trophies = screen.getByRole('region', { name: 'Trophy case' });
    expect(within(trophies).getByText('Platinum')).toBeTruthy();
    expect(within(trophies).getByText('100%')).toBeTruthy();
    expect(within(trophies).getByText(/rarest 0.5%/)).toBeTruthy();
    expect(within(trophies).getByText('in 2026')).toBeTruthy();

    const badgeGrid = screen.getByRole('region', { name: 'Badges' });
    expect(within(badgeGrid).getByText('37 / 50')).toBeTruthy();
    expect(within(badgeGrid).getByText('Gold')).toBeTruthy();
    expect(within(badgeGrid).getByText('Locked')).toBeTruthy();
    expect(within(badgeGrid).getByRole('list', { name: 'Recent milestones' }).textContent).toContain('Finisher — Gold');
  });

  it('marks a maybe-finished game finished today and refreshes', async () => {
    render(<App />);
    const section = await screen.findByRole('region', { name: 'Did you finish these?' });
    expect(within(section).getByText(/Main story 8.5 h · 11 h played/)).toBeTruthy();
    expect(within(section).getByRole('link', { name: /Portal 2/ }).getAttribute('href')).toBe('/games/31');
    fireEvent.click(within(section).getByRole('button', { name: 'Mark Portal 2 finished' }));
    await waitFor(() => expect(patches).toEqual([{ url: '/api/v1/cards/99', body: { finish_date: localDate() } }]));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Did you finish these?' })).toBeNull());
  });

  it('marks finished with the local date, not the UTC date', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 10, 26, 23, 30));
    render(<App />);
    const section = await screen.findByRole('region', { name: 'Did you finish these?' });
    fireEvent.click(within(section).getByRole('button', { name: 'Mark Portal 2 finished' }));
    await waitFor(() => expect(patches).toEqual([{ url: '/api/v1/cards/99', body: { finish_date: '2026-11-26' } }]));
  });

  it('reloads the goals panel after marking a game finished', async () => {
    render(<App />);
    const section = await screen.findByRole('region', { name: 'Did you finish these?' });
    await screen.findByRole('region', { name: 'Goals' });
    expect(goalsLoads).toBe(1);
    fireEvent.click(within(section).getByRole('button', { name: 'Mark Portal 2 finished' }));
    await waitFor(() => expect(goalsLoads).toBe(2));
  });

  it('keeps the page when the reload after marking finished fails', async () => {
    render(<App />);
    const section = await screen.findByRole('region', { name: 'Did you finish these?' });
    failCompletion = true;
    fireEvent.click(within(section).getByRole('button', { name: 'Mark Portal 2 finished' }));
    await waitFor(() => expect(patches).toHaveLength(1));
    await waitFor(() => expect(goalsLoads).toBe(2));
    expect(screen.getByRole('region', { name: 'Quick wins' })).toBeTruthy();
    expect(screen.queryByText('Server error (500)')).toBeNull();
  });

  it('shows the error when the first load fails', async () => {
    failCompletion = true;
    render(<App />);
    await screen.findByText('Server error (500)');
    expect(screen.queryByRole('region', { name: 'Quick wins' })).toBeNull();
  });

  it('hides the finish section when there is nothing to ask', async () => {
    bodies.completion = { ...completion, maybe_finished: [] };
    render(<App />);
    await screen.findByRole('region', { name: 'Quick wins' });
    expect(screen.queryByRole('region', { name: 'Did you finish these?' })).toBeNull();
  });

  it('shows five rows and expands the rest in place with Show all', async () => {
    const many = (n: number) => Array.from({ length: n }, (_, i) => ({ igdb_id: 100 + i, game_name: `Quick ${i + 1}`, cover_url: null, main_hours: 6, played_hours: 1, remaining_hours: 5 }));
    bodies.completion = { ...completion, quick_wins: many(7) };
    render(<App />);
    const wins = await screen.findByRole('region', { name: 'Quick wins' });
    expect(within(wins).getAllByRole('link')).toHaveLength(5);
    fireEvent.click(within(wins).getByRole('button', { name: 'Show all (7)' }));
    expect(within(wins).getAllByRole('link')).toHaveLength(7);
    expect(within(wins).queryByRole('button', { name: /Show all/ })).toBeNull();
    // Lists of five or fewer have no button.
    expect(within(screen.getByRole('region', { name: 'Gone cold' })).queryByRole('button', { name: /Show all/ })).toBeNull();
  });

  it('saves a goal with both values and clears it', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit finished games goal' }));
    fireEvent.change(screen.getByLabelText('Goal for the year'), { target: { value: '20' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(puts).toEqual([{ goal_finished_per_year: 20, goal_platinums_per_year: null }]));
    expect(await screen.findByText('7 / 20')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Edit finished games goal' }));
    fireEvent.click(screen.getByRole('button', { name: 'Clear goal' }));
    await waitFor(() => expect(puts[1]).toEqual({ goal_finished_per_year: null, goal_platinums_per_year: null }));
  });

  it('rejects a goal that is not a whole number without calling the server', async () => {
    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: 'Set platinums goal' }));
    fireEvent.change(screen.getByLabelText('Goal for the year'), { target: { value: '0' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Enter a whole number from 1 to 1000.')).toBeTruthy();
    expect(puts).toEqual([]);
  });

  it('explains what unlocks each empty section', async () => {
    bodies = { completion: emptyCompletion, goals: noGoals, badges: { badges: badges.badges.slice(1), milestones: [] } };
    render(<App />);
    expect(await screen.findByText(/Sync Steam or PlayStation to see achievements/)).toBeTruthy();
    expect(screen.getByText(/Games with a known time to beat/)).toBeTruthy();
    expect(screen.getByText(/Open a game and choose Beat it or 100% it/)).toBeTruthy();
    expect(screen.getByText(/Games you started and have not touched for a month/)).toBeTruthy();
    expect(screen.getByText(/Earn a platinum, or every achievement/)).toBeTruthy();
    expect(screen.getByText(/Finish a game or unlock an achievement to earn your first badge/)).toBeTruthy();
    expect(screen.getByText('Your backlog is clear. Nothing left to catch up on.')).toBeTruthy();
    expect(await screen.findAllByText(/No (game|platinum) goal yet/)).toHaveLength(2);
  });

  it('handles a pace without finished games', () => {
    expect(paceText({ finished_last_12_months: 0, per_month: 0, backlog: 12, months_to_clear: null })).toMatch(/no pace to go on yet.*12 games backlog/);
  });

  it('shows a date-only event on its own day in UTC, not a day early west of UTC', () => {
    const midnight = '2026-03-20T00:00:00+00:00';
    expect(dateText(midnight, 'UTC')).toContain('20');
    expect(dateText(midnight, 'America/Los_Angeles')).toContain('19');
  });

  it('names tiers by how many a badge has', () => {
    expect([1, 2, 3].map(tier => tierName(tier, 3))).toEqual(['bronze', 'silver', 'gold']);
    expect(tierName(5, 5)).toBe('diamond');
    expect(tierName(1, 1)).toBe('gold');
  });
});

// The badges request was made and its answer handled.
async function settled() {
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url]) => url === '/api/v1/badges')).toBe(true));
  await new Promise(resolve => setTimeout(resolve, 30));
}

describe('Milestone toast', () => {
  beforeEach(() => window.history.replaceState({}, '', '/'));

  it('stays quiet on the first load, then announces only new milestones', async () => {
    const { unmount } = render(<App />);
    await waitFor(() => expect(window.localStorage.getItem('gamestack.milestones')).toBe('["finisher:3"]'));
    expect(screen.queryByText(/New badges?:/)).toBeNull();
    unmount();

    render(<App />);
    await settled();
    expect(screen.queryByText(/New badges?:/)).toBeNull();
    cleanup();

    bodies.badges = { ...badges, milestones: [{ badge_id: 'finisher', name: 'Finisher', tier: 4, threshold: 50, earned_at: null }, ...badges.milestones] };
    render(<App />);
    expect((await screen.findByText(/New badges?:/)).textContent).toContain('New badge: Finisher — Platinum');
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss new badge notice' }));
    expect(screen.queryByText(/New badges?:/)).toBeNull();
    cleanup();

    render(<App />);
    await settled();
    expect(window.localStorage.getItem('gamestack.milestones')).toBe('["finisher:4","finisher:3"]');
    expect(screen.queryByText(/New badges?:/)).toBeNull();
  });
});
