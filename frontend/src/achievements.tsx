import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Award, Trophy } from 'lucide-react';
import { Achievement, AchievementGroup, AchievementList, api, TrophyType, Unlock } from './api';
import './achievements.css';
import { coverUrl, STORE_NAME } from './format';
import { useLoad } from './hooks';
import { Loading, Notice } from './ui';

export const TROPHY_LABEL: Record<TrophyType, string> = { platinum: 'Platinum', gold: 'Gold', silver: 'Silver', bronze: 'Bronze' };

export function TrophyGlyph({ type, size = 13 }: { type: TrophyType | null; size?: number }) {
  if (!type) return null;
  return <Trophy size={size} className={`trophy-${type}`} aria-label={`${TROPHY_LABEL[type]} trophy`} role="img" />;
}

const COMPLETION_LABEL = { platinum: 'Platinum', mastered: '100%', complete: 'Complete' };

export function rarityText(rarity: number | null): string {
  if (rarity == null) return '';
  return `${rarity < 10 ? rarity.toFixed(1) : Math.round(rarity)}%`;
}

// Date-only events (a finish date, a streak month) arrive as midnight UTC: pass timeZone 'UTC' so they do not show a day early.
export function dateText(value: string | null, timeZone?: string): string {
  return value ? new Date(value).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric', timeZone }) : '';
}

// The API serves Steam icons on the CDN's current path; the legacy URL (what the Steam Web API returns) is tried once when it fails.
const STEAM_ICON_PATH = /^https:\/\/[^/]+\/community_assets\/images\/apps\//;
export function legacyIconUrl(src: string): string | null {
  return STEAM_ICON_PATH.test(src) ? src.replace(STEAM_ICON_PATH, 'https://steamcdn-a.akamaihd.net/steamcommunity/public/images/apps/') : null;
}

function IconImage({ src }: { src: string }) {
  const [shown, setShown] = useState<string | null>(src);
  const fail = () => setShown(current => current === src ? legacyIconUrl(src) : null);
  return shown ? <img className="ach-icon" src={shown} alt="" loading="lazy" referrerPolicy="no-referrer" onError={fail} /> : <span className="ach-icon" aria-hidden="true" />;
}

export function AchievementIcon({ item }: { item: Pick<Achievement, 'icon_url' | 'icon_locked_url' | 'earned'> }) {
  const src = item.earned ? item.icon_url : item.icon_locked_url ?? item.icon_url;
  return src ? <IconImage key={src} src={src} /> : <span className="ach-icon" aria-hidden="true" />;
}

export function UnlockRow({ unlock, showGame = true }: { unlock: Unlock; showGame?: boolean }) {
  return <li className="ach-item">
    <AchievementIcon item={{ icon_url: unlock.icon_url, icon_locked_url: null, earned: true }} />
    <div className="ach-text">
      <strong>{unlock.trophy_type && <><TrophyGlyph type={unlock.trophy_type} />{' '}</>}{unlock.name}</strong>
      {unlock.description && <small>{unlock.description}</small>}
      {showGame && <Link className="ach-game" to={`/games/${unlock.igdb_id}`}><small>{unlock.game_name} · {STORE_NAME[unlock.store]}</small></Link>}
    </div>
    <div className="ach-meta">{unlock.rarity != null && <span title="Share of players who earned it">{rarityText(unlock.rarity)}</span>}<small>{dateText(unlock.earned_at)}</small></div>
  </li>;
}

export function RarestList({ unlocks }: { unlocks: Unlock[] }) {
  return <ol className="ach-list" aria-label="Rarest unlocks">{unlocks.map(u => <UnlockRow key={`${u.store}:${u.game_key}:${u.id}`} unlock={u} />)}</ol>;
}

export type UnlockGame = { key: string; igdb_id: number; game_name: string; cover_url: string | null; store: Unlock['store']; unlocks: Unlock[] };
export type UnlockDay = { key: string; label: string; games: UnlockGame[] };

export function dayLabel(value: string | null, now = new Date()): string {
  if (!value) return 'Earlier';
  const date = new Date(value);
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() - new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()) / 86400000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  return date.toLocaleDateString(undefined, { weekday: days < 7 ? 'long' : undefined, year: date.getFullYear() === now.getFullYear() ? undefined : 'numeric', month: 'short', day: 'numeric' });
}

// Newest-first unlocks become days, and each day becomes one block per game (consecutive unlocks of the same game).
export function groupUnlocks(unlocks: Unlock[], now = new Date()): UnlockDay[] {
  const days: UnlockDay[] = [];
  for (const unlock of unlocks) {
    const label = dayLabel(unlock.earned_at, now);
    let day = days[days.length - 1];
    if (!day || day.label !== label) { day = { key: `${label}:${days.length}`, label, games: [] }; days.push(day); }
    let game = day.games[day.games.length - 1];
    if (!game || game.igdb_id !== unlock.igdb_id || game.store !== unlock.store) {
      game = { key: `${unlock.store}:${unlock.igdb_id}:${day.games.length}`, igdb_id: unlock.igdb_id, game_name: unlock.game_name, cover_url: unlock.cover_url, store: unlock.store, unlocks: [] };
      day.games.push(game);
    }
    game.unlocks.push(unlock);
  }
  return days;
}

function RarestStrip({ unlocks }: { unlocks: Unlock[] }) {
  return <section className="stats-panel ach-rarest"><h2>Rarest unlocks</h2>
    <ol className="ach-strip" aria-label="Rarest unlocks">{unlocks.map(u => <li key={`${u.store}:${u.game_key}:${u.id}`}>
      <AchievementIcon item={{ icon_url: u.icon_url, icon_locked_url: null, earned: true }} />
      <div className="ach-text"><strong>{u.trophy_type && <><TrophyGlyph type={u.trophy_type} />{' '}</>}{u.name}</strong>
        <Link className="ach-game" to={`/games/${u.igdb_id}`}><small>{u.game_name}</small></Link></div>
      <span className="ach-rarity" title="Share of players who earned it">{rarityText(u.rarity)}</span>
    </li>)}</ol>
  </section>;
}

const FEED_PAGE = 40;

function RecentFeed({ unlocks }: { unlocks: Unlock[] }) {
  const [shown, setShown] = useState(FEED_PAGE);
  const days = groupUnlocks(unlocks.slice(0, shown));
  return <section className="stats-panel"><h2>Recent unlocks</h2>
    <div aria-label="Recent unlocks" className="ach-days">{days.map(day => <section className="ach-day" key={day.key} aria-label={day.label}>
      <h3>{day.label}</h3>
      {day.games.map(game => game.unlocks.length === 1
        ? <div className="ach-group" key={game.key}><ol className="ach-list"><UnlockRow unlock={game.unlocks[0]} /></ol></div>
        : <div className="ach-group" key={game.key}>
          <Link className="ach-group-head" to={`/games/${game.igdb_id}`}>
            {game.cover_url ? <img src={coverUrl(game.cover_url)} alt="" loading="lazy" /> : <span className="ach-group-art" aria-hidden="true" />}
            <span>{game.game_name}<small> · {STORE_NAME[game.store]}</small></span>
            <em>{game.unlocks.length}</em>
          </Link>
          <ol className="ach-list">{game.unlocks.map(u => <UnlockRow key={`${u.store}:${u.game_key}:${u.id}`} unlock={u} showGame={false} />)}</ol>
        </div>)}
    </section>)}</div>
    {unlocks.length > shown && <button type="button" className="button button-secondary ach-more" onClick={() => setShown(count => count + FEED_PAGE)}>Show {Math.min(FEED_PAGE, unlocks.length - shown)} more</button>}
  </section>;
}

type Filter = 'all' | 'earned' | 'locked';
type Sort = 'default' | 'rarest' | 'name';
const PAGE = 50;

// One trophy group (the base game or a DLC pack) of a PlayStation list: its name, its own progress and its trophies.
export function TrophyGroupBlock({ group, label, children }: { group: AchievementGroup; label: string; children: React.ReactNode }) {
  const percent = group.total ? Math.floor(group.earned * 100 / group.total) : 0;
  return <section className="ach-group-block" aria-label={`${group.name} trophies`}>
    <div className="ach-head ach-group-title">
      <h5>{group.name}</h5>
      {group.complete && <span className="pill pill-platinum"><Trophy size={11} aria-hidden="true" />Complete</span>}
      <small>{group.earned} / {group.total}</small>
      <div className="ach-bar ach-bar-small" role="progressbar" aria-label={`${label} ${group.name} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}><span style={{ width: `${percent}%` }} /></div>
    </div>
    <ul className="ach-list">{children}</ul>
  </section>;
}

function AchievementStore({ list, reveal }: { list: AchievementList; reveal: boolean }) {
  const [filter, setFilter] = useState<Filter>('all');
  const [sort, setSort] = useState<Sort>('default');
  const [limit, setLimit] = useState(PAGE);
  const { summary } = list;
  const shown = list.achievements
    .filter(a => filter === 'all' || (filter === 'earned') === a.earned)
    .sort((a, b) => sort === 'name' ? a.name.localeCompare(b.name) : sort === 'rarest' ? (a.rarity ?? 101) - (b.rarity ?? 101) : 0);
  const label = `${STORE_NAME[list.store]} ${list.title}`;
  const groups = list.store === 'psn' ? list.groups ?? [] : [];
  const rows = (items: Achievement[]) => items.slice(0, limit).map(a => <li key={a.id} className={`ach-item ${a.earned ? 'earned' : 'locked'}`}>
          <AchievementIcon item={a} />
          <div className="ach-text">
            <strong>{a.trophy_type && <><TrophyGlyph type={a.trophy_type} />{' '}</>}{a.name}</strong>
            {a.description && <small>{a.description}</small>}
            {a.hidden && !a.earned && !reveal && <small>Hidden</small>}
          </div>
          <div className="ach-meta">{a.rarity != null && <span title="Share of players who earned it">{rarityText(a.rarity)}</span>}{a.earned ? <small>
            {a.earned_at ? dateText(a.earned_at) : 'Earned'}</small> : <small>Locked</small>}</div>
        </li>);
  return <div className="ach-section" role="group" aria-label={`${label} achievements`}>
    <div>
      <div className="ach-head">
        <h4>{STORE_NAME[list.store]} {list.store === 'psn' ? 'trophies' : 'achievements'}</h4>
        {list.completion && <span className="pill pill-platinum"><Trophy size={11} aria-hidden="true" />{COMPLETION_LABEL[list.completion]}</span>}
        <small>{summary.earned} / {summary.total} · {summary.percent}%</small>
        <div className="ach-bar" role="progressbar" aria-label={`${label} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={summary.percent}>
          <span style={{ width: `${summary.percent}%` }} /></div>
      </div>
      {summary.by_type && <ul className="ach-types" aria-label="Trophies by type">{(['platinum', 'gold', 'silver', 'bronze'] as TrophyType[]).map(type => <li key={type}>
        <span className={`ach-pip pip-${type}`} aria-hidden="true" /><span>{TROPHY_LABEL[type]} {summary.by_type![type].earned} / {summary.by_type![type].total}</span></li>)}</ul>}
      <div className="ach-controls">
        <label>Show <select aria-label="Filter" value={filter} onChange={e => { setFilter(e.target.value as Filter); setLimit(PAGE); }}><option value="all">All</option>
          <option value="earned">Earned</option><option value="locked">Locked</option></select></label>
        <label>Sort <select aria-label="Sort" value={sort} onChange={e => setSort(e.target.value as Sort)}><option value="default">Recent, then common</option>
          <option value="rarest">Rarest first</option><option value="name">Name</option></select></label>
      </div>
      {shown.length === 0 ? <p className="stats-empty">Nothing here.</p> : groups.length > 1
        ? groups.map(group => <TrophyGroupBlock key={group.id} group={group} label={label}>{rows(shown.filter(a => (a.group ?? 'default') === group.id))}</TrophyGroupBlock>)
        : <ul className="ach-list">{rows(shown)}</ul>}
      {shown.length > limit && <button type="button" className="button button-secondary ach-more" onClick={() => setLimit(shown.length)}>Show all {shown.length}</button>}
    </div>
  </div>;
}

// The achievements and trophies of one game, per store. Renders nothing for a game without any.
export function AchievementsSection({ igdbId }: { igdbId: number }) {
  const [reveal, setReveal] = useState(false);
  const { data, error } = useLoad(() => api.gameAchievements(igdbId, reveal), [igdbId, reveal], 'Could not load achievements');
  if (error) return <div className="detail-section"><h3>Achievements</h3><Notice kind="error">{error}</Notice></div>;
  const stores = data?.stores ?? [];
  if (!stores.length && data?.no_achievements) return <div className="detail-section"><h3>Achievements</h3>
    <p className="ach-none"><Trophy size={14} aria-hidden="true" />This game has no achievements; it counts as platinumed.</p></div>;
  if (!stores.length) return null;
  const anyHidden = stores.some(s => s.achievements.some(a => a.hidden && !a.earned));
  return <div className="detail-section"><h3>Achievements</h3>
    {anyHidden && <label className="ach-controls"><input type="checkbox" checked={reveal} onChange={e => setReveal(e.target.checked)} /> Reveal hidden achievements</label>}
    {stores.map(list => <AchievementStore key={`${list.store}:${list.game_key}`} list={list} reveal={reveal} />)}
  </div>;
}

export default function AchievementsPage() {
  const { data, error } = useLoad(() => Promise.all([api.recentAchievements(200), api.stats()]), [], 'Could not load achievements');
  if (error) return <main className="page"><Notice kind="error">{error}</Notice></main>;
  if (!data) return <Loading />;
  const recent = data[0].unlocks;
  const rarest = data[1].achievements?.rarest ?? [];
  return <main className="page stats-page">
    <div className="page-title-row"><div><div className="eyebrow">YOUR LIBRARY</div><h1>Achievements</h1>
      <p className="subheading">{recent.length === 0 ? 'Sync Steam or PlayStation and your unlocked achievements and trophies will show up here.' : 'Your latest unlocks across Steam and PlayStation.'}
        </p></div></div>
    {recent.length === 0 ? <section className="stats-panel"><p className="stats-empty"><Award size={16} aria-hidden="true" /> No unlocks yet.</p></section>
      : <>
        {rarest.length > 0 && <RarestStrip unlocks={rarest} />}
        <RecentFeed unlocks={recent} />
      </>}
  </main>;
}
