import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Award, LoaderCircle, Trophy } from 'lucide-react';
import { Achievement, AchievementList, api, GameAchievements, TrophyType, Unlock } from './api';
import './achievements.css';

export const TROPHY_LABEL: Record<TrophyType, string> = { platinum: 'Platinum', gold: 'Gold', silver: 'Silver', bronze: 'Bronze' };

export function TrophyGlyph({ type, size = 13 }: { type: TrophyType | null; size?: number }) {
  if (!type) return null;
  return <Trophy size={size} className={`trophy-${type}`} aria-label={`${TROPHY_LABEL[type]} trophy`} role="img" />;
}

export function rarityText(rarity: number | null): string {
  if (rarity == null) return '';
  return `${rarity < 10 ? rarity.toFixed(1) : Math.round(rarity)}%`;
}

export function dateText(value: string | null): string {
  return value ? new Date(value).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : '';
}

export function AchievementIcon({ item }: { item: Pick<Achievement, 'icon_url' | 'icon_locked_url' | 'earned'> }) {
  const src = item.earned ? item.icon_url : item.icon_locked_url ?? item.icon_url;
  return src ? <img className="ach-icon" src={src} alt="" loading="lazy" referrerPolicy="no-referrer" /> : <span className="ach-icon" aria-hidden="true" />;
}

export function UnlockRow({ unlock, showGame = true }: { unlock: Unlock; showGame?: boolean }) {
  return <li className="ach-item">
    <AchievementIcon item={{ icon_url: unlock.icon_url, icon_locked_url: null, earned: true }} />
    <div className="ach-text">
      <strong>{unlock.trophy_type && <><TrophyGlyph type={unlock.trophy_type} />{' '}</>}{unlock.name}</strong>
      {unlock.description && <small>{unlock.description}</small>}
      {showGame && <Link className="ach-game" to={`/games/${unlock.igdb_id}`}><small>{unlock.game_name} · {unlock.store === 'psn' ? 'PlayStation' : 'Steam'}</small></Link>}
    </div>
    <div className="ach-meta">{unlock.rarity != null && <span title="Share of players who earned it">{rarityText(unlock.rarity)}</span>}<small>{dateText(unlock.earned_at)}</small></div>
  </li>;
}

export function RarestList({ unlocks }: { unlocks: Unlock[] }) {
  return <ol className="ach-list" aria-label="Rarest unlocks">{unlocks.map(u => <UnlockRow key={`${u.store}:${u.igdb_id}:${u.id}`} unlock={u} />)}</ol>;
}

type Filter = 'all' | 'earned' | 'locked';
type Sort = 'default' | 'rarest' | 'name';
const PAGE = 50;

function AchievementStore({ list, reveal }: { list: AchievementList; reveal: boolean }) {
  const [filter, setFilter] = useState<Filter>('all');
  const [sort, setSort] = useState<Sort>('default');
  const [limit, setLimit] = useState(PAGE);
  const { summary } = list;
  const shown = list.achievements
    .filter(a => filter === 'all' || (filter === 'earned') === a.earned)
    .sort((a, b) => sort === 'name' ? a.name.localeCompare(b.name) : sort === 'rarest' ? (a.rarity ?? 101) - (b.rarity ?? 101) : 0);
  const label = `${list.store === 'psn' ? 'PlayStation' : 'Steam'} ${list.title}`;
  return <div className="ach-section" role="group" aria-label={`${label} achievements`}>
    <div>
      <div className="ach-head">
        <h4>{list.store === 'psn' ? 'PlayStation trophies' : 'Steam achievements'}</h4>
        <small>{summary.earned} / {summary.total} · {summary.percent}%</small>
        <div className="ach-bar" role="progressbar" aria-label={`${label} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={summary.percent}><span style={{ width: `${summary.percent}%` }} /></div>
      </div>
      {summary.by_type && <ul className="ach-types" aria-label="Trophies by type">{(['platinum', 'gold', 'silver', 'bronze'] as TrophyType[]).map(type => <li key={type}><TrophyGlyph type={type} />{summary.by_type![type].earned} / {summary.by_type![type].total}</li>)}</ul>}
      <div className="ach-controls">
        <label>Show <select aria-label="Filter" value={filter} onChange={e => { setFilter(e.target.value as Filter); setLimit(PAGE); }}><option value="all">All</option><option value="earned">Earned</option><option value="locked">Locked</option></select></label>
        <label>Sort <select aria-label="Sort" value={sort} onChange={e => setSort(e.target.value as Sort)}><option value="default">Recent, then common</option><option value="rarest">Rarest first</option><option value="name">Name</option></select></label>
      </div>
      {shown.length === 0 ? <p className="stats-empty">Nothing here.</p> : <ul className="ach-list">
        {shown.slice(0, limit).map(a => <li key={a.id} className={`ach-item ${a.earned ? 'earned' : 'locked'}`}>
          <AchievementIcon item={a} />
          <div className="ach-text">
            <strong>{a.trophy_type && <><TrophyGlyph type={a.trophy_type} />{' '}</>}{a.name}</strong>
            {a.description && <small>{a.description}</small>}
            {a.hidden && !a.earned && !reveal && <small>Hidden</small>}
          </div>
          <div className="ach-meta">{a.rarity != null && <span title="Share of players who earned it">{rarityText(a.rarity)}</span>}{a.earned ? <small>{a.earned_at ? dateText(a.earned_at) : 'Earned'}</small> : <small>Locked</small>}</div>
        </li>)}
      </ul>}
      {shown.length > limit && <button type="button" className="button button-secondary ach-more" onClick={() => setLimit(shown.length)}>Show all {shown.length}</button>}
    </div>
  </div>;
}

// The achievements and trophies of one game, per store. Renders nothing for a game without any.
export function AchievementsSection({ igdbId }: { igdbId: number }) {
  const [data, setData] = useState<GameAchievements | null>(null);
  const [reveal, setReveal] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let stale = false;
    api.gameAchievements(igdbId, reveal).then(d => { if (!stale) setData(d); }).catch(e => { if (!stale) setError(e instanceof Error ? e.message : 'Could not load achievements'); });
    return () => { stale = true; };
  }, [igdbId, reveal]);
  if (error) return <div className="detail-section"><h3>Achievements</h3><div className="notice notice-error">{error}</div></div>;
  const stores = data?.stores ?? [];
  if (!stores.length) return null;
  const anyHidden = stores.some(s => s.achievements.some(a => a.hidden && !a.earned));
  return <div className="detail-section"><h3>Achievements</h3>
    {anyHidden && <label className="ach-controls"><input type="checkbox" checked={reveal} onChange={e => setReveal(e.target.checked)} /> Reveal hidden achievements</label>}
    {stores.map(list => <AchievementStore key={`${list.store}:${list.game_key}`} list={list} reveal={reveal} />)}
  </div>;
}

export default function AchievementsPage() {
  const [recent, setRecent] = useState<Unlock[] | null>(null);
  const [rarest, setRarest] = useState<Unlock[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    Promise.all([api.recentAchievements(50), api.stats()])
      .then(([feed, stats]) => { setRecent(feed.unlocks); setRarest(stats.achievements?.rarest ?? []); })
      .catch(e => setError(e instanceof Error ? e.message : 'Could not load achievements'));
  }, []);
  if (error) return <main className="page"><div className="notice notice-error">{error}</div></main>;
  if (!recent) return <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
  return <main className="page stats-page">
    <div className="page-title-row"><div><div className="eyebrow">YOUR LIBRARY</div><h1>Achievements</h1>
      <p className="subheading">{recent.length === 0 ? 'Sync Steam or PlayStation and your unlocked achievements and trophies will show up here.' : 'Your latest unlocks across Steam and PlayStation.'}</p></div></div>
    {recent.length === 0 ? <section className="stats-panel"><p className="stats-empty"><Award size={16} aria-hidden="true" /> No unlocks yet.</p></section>
      : <div className="ach-feed">
        <section className="stats-panel"><h2>Recent unlocks</h2>
          <ol className="ach-list" aria-label="Recent unlocks">{recent.map(u => <UnlockRow key={`${u.store}:${u.igdb_id}:${u.id}`} unlock={u} />)}</ol>
        </section>
        <section className="stats-panel"><h2>Rarest unlocks</h2>
          {rarest.length > 0 ? <RarestList unlocks={rarest} /> : <p className="stats-empty">Unlocks with a known rarity will be ranked here.</p>}
        </section>
      </div>}
  </main>;
}
