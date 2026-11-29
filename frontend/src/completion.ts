import { userKey } from './format';
import { Badge, CardTarget, GoalProgress, Milestone } from './api';

// Tier names climb bronze to diamond; the number of tiers a badge has decides how far up it goes (a single tier is gold).
export type TierName = 'bronze' | 'silver' | 'gold' | 'platinum' | 'diamond';
const LADDER: TierName[] = ['bronze', 'silver', 'gold', 'platinum', 'diamond'];

export function tierName(tier: number, tierCount: number): TierName {
  if (tierCount === 1) return 'gold';
  return LADDER[Math.min(Math.max(tier, 1), tierCount, LADDER.length) - 1];
}

export function tierLabel(tier: number, tierCount: number): string {
  const name = tierName(tier, tierCount);
  return name[0].toUpperCase() + name.slice(1);
}

// How the badge looks: the tier it has reached, or null while it is locked.
export function badgeTier(badge: Badge): TierName | null {
  return badge.tier > 0 ? tierName(badge.tier, badge.tiers.length) : null;
}

// Share of the way from the last threshold reached to the next one, 0 to 100 (100 once every tier is reached).
export function badgeProgress(badge: Badge): number {
  if (badge.next == null) return 100;
  const from = badge.tier > 0 ? badge.tiers[badge.tier - 1] : 0;
  return Math.max(0, Math.min(100, Math.round(((badge.value - from) / (badge.next - from)) * 100)));
}

export function goalLabel(goal: GoalProgress): string {
  if (goal.goal == null || goal.on_track == null || goal.expected_by_now == null) return '';
  return goal.on_track ? 'On track' : `Behind by ${Math.max(1, Math.floor(goal.expected_by_now) - goal.done)}`;
}

export function goalPercent(done: number, goal: number): number {
  return Math.min(100, Math.round((done / goal) * 100));
}

const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

export function paceText(pace: { finished_last_12_months: number; per_month: number; backlog: number; months_to_clear: number | null }): string {
  if (pace.backlog === 0) return 'Your backlog is clear. Nothing left to catch up on.';
  if (pace.months_to_clear == null) return `You have not finished a game in the last 12 months, so there is no pace to go on yet. Finish one to see how long your ${plural(pace.backlog, 'game')} backlog will take.`;
  return `You finish about ${pace.per_month === 1 ? '1 game' : `${pace.per_month} games`} a month. At this pace your ${pace.backlog}-game backlog clears in about ${plural(pace.months_to_clear, 'month')}.`;
}

// Compares the first and last month of the burndown.
export function burndownVerdict(rows: { backlog: number }[]): string {
  if (rows.length < 2) return 'Backlog flat this year';
  const change = rows[rows.length - 1].backlog - rows[0].backlog;
  return change < 0 ? `Backlog down ${-change} this year` : change > 0 ? `Backlog up ${change} this year` : 'Backlog flat this year';
}

export function hoursText(hours: number): string {
  return `${Number(hours.toFixed(1))} h`;
}

// Milestones are remembered in this browser, as the keys of the ones already seen.
export const milestoneKey = (m: Milestone) => `${m.badge_id}:${m.tier}`;
const milestonesKey = (userId?: number | null) => `gamestack.${userKey('milestones', userId)}`;

function seenMilestones(userId?: number | null): string[] | null {
  try {
    const raw = window.localStorage.getItem(milestonesKey(userId));
    const value = raw ? JSON.parse(raw) : null;
    return Array.isArray(value) ? value : null;
  } catch { return null; }
}

// Milestones not seen before. The first ever load (nothing stored) reports none and just records what exists.
export function takeNewMilestones(milestones: Milestone[], userId?: number | null): Milestone[] {
  const seen = seenMilestones(userId);
  try { window.localStorage.setItem(milestonesKey(userId), JSON.stringify(milestones.map(milestoneKey))); } catch { /* storage blocked */ }
  if (seen == null) return [];
  return milestones.filter(m => !seen.includes(milestoneKey(m)));
}

// How many tiers a milestone's badge has (a badge missing from the list is assumed to have the full ladder).
export function milestoneTierLabel(m: Milestone, badges: Badge[]): string {
  return tierLabel(m.tier, badges.find(b => b.id === m.badge_id)?.tiers.length ?? 5);
}

export function milestoneText(milestones: Milestone[], badges: Badge[]): string {
  const name = (m: Milestone) => `${m.name} — ${milestoneTierLabel(m, badges)}`;
  const shown = milestones.slice(0, 3).map(name).join(', ');
  const more = milestones.length > 3 ? ` and ${milestones.length - 3} more` : '';
  return `${milestones.length === 1 ? 'New badge' : 'New badges'}: ${shown}${more}`;
}

export const TARGET_LABEL: Record<CardTarget, string> = { beat: 'Beat it', complete: '100% it', endless: 'Endless' };

export function coldText(daysAgo: number, playedHours: number): string {
  return `Last played ${daysAgo === 1 ? '1 day' : `${daysAgo} days`} ago · ${hoursText(playedHours)} played`;
}
