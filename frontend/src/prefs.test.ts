import { beforeEach, describe, expect, it } from 'vitest';
import { remember, remembered } from './cards';
import { milestoneKey, takeNewMilestones } from './completion';
import { userKey } from './format';
import type { Milestone } from './api';

const milestone = (tier: number): Milestone => ({ badge_id: 'finisher', name: 'Finisher', tier, threshold: tier * 10, earned_at: null });

beforeEach(() => window.localStorage.clear());

describe('per-account browser prefs', () => {
  it('keys by user id, and keeps the plain key without accounts', () => {
    expect(userKey('wishlist', 7)).toBe('wishlist.u7');
    expect(userKey('wishlist', null)).toBe('wishlist');
    expect(userKey('wishlist')).toBe('wishlist');
  });

  it('gives two users separate remembered values, and none mode the plain key', () => {
    remember(userKey('wishlist', 1), 'hidden');
    expect(remembered(userKey('wishlist', 1))).toBe('hidden');
    expect(remembered(userKey('wishlist', 2))).toBeNull();
    remember(userKey('wishlist', undefined), 'hidden');
    expect(window.localStorage.getItem('gamestack.wishlist')).toBe('hidden');
    expect(window.localStorage.getItem('gamestack.wishlist.u1')).toBe('hidden');
  });

  it('remembers seen milestones per user', () => {
    expect(takeNewMilestones([milestone(1)], 1)).toEqual([]); // first load for user 1 records only
    expect(takeNewMilestones([milestone(1)], 2)).toEqual([]); // user 2 has their own first load
    expect(takeNewMilestones([milestone(1), milestone(2)], 1).map(milestoneKey)).toEqual(['finisher:2']);
    expect(window.localStorage.getItem('gamestack.milestones.u1')).toBe('["finisher:1","finisher:2"]');
    expect(window.localStorage.getItem('gamestack.milestones.u2')).toBe('["finisher:1"]');
    expect(takeNewMilestones([milestone(1)], null)).toEqual([]);
    expect(window.localStorage.getItem('gamestack.milestones')).toBe('["finisher:1"]');
  });
});
