import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2, LoaderCircle, Sparkles } from 'lucide-react';
import { Activity, api, Stats } from './api';
import { ActivitySections, CHART_WEEKS } from './activity';
import { RarestList } from './achievements';
import './stats.css';

export function formatPlaytime(minutes: number): string {
  const hours = minutes / 60;
  return hours < 10 ? `${hours.toFixed(1)} h` : `${Math.round(hours).toLocaleString()} h`;
}

// Backlog = games outside Wishlist, Finished, Completed, Gave up and Not gonna bother (and without a finish date).
export function backlogNote(backlog: { games: number; unknown: number }): string {
  const known = `To beat ${backlog.games} game${backlog.games === 1 ? '' : 's'} not finished`;
  return backlog.unknown > 0 ? `${known}; ${backlog.unknown} without an estimate` : known;
}

function Tile({ label, value, note }: { label: string; value: string; note: string }) {
  return <div className="stats-tile"><span>{label}</span><strong>{value}</strong><small>{note}</small></div>;
}

// One horizontal bar per row, scaled to the largest value.
function BarRows({ rows, label }: { rows: { key: string; label: string; value: number; text: string }[]; label: string }) {
  const max = Math.max(1, ...rows.map(row => row.value));
  return <ul className="bar-rows" aria-label={label}>
    {rows.map(row => <li key={row.key}>
      <span className="bar-label" title={row.label}>{row.label}</span>
      <span className="bar-track"><span className="bar-fill" style={{ width: `${(row.value / max) * 100}%` }} /></span>
      <span className="bar-value">{row.text}</span>
    </li>)}
  </ul>;
}

export function StatsView({ stats, activity }: { stats: Stats; activity?: { long: Activity; recent: Activity } | null }) {
  const { playtime, ratings } = stats;
  const stores = [
    { key: 'steam', label: 'Steam', value: playtime.steam_minutes, text: formatPlaytime(playtime.steam_minutes) },
    { key: 'psn', label: 'PlayStation', value: playtime.playstation_minutes, text: formatPlaytime(playtime.playstation_minutes) },
  ];
  const storeGames = [
    { key: 'steam', label: 'Steam', value: stats.store_counts.steam, text: String(stats.store_counts.steam) },
    { key: 'psn', label: 'PlayStation', value: stats.store_counts.playstation, text: String(stats.store_counts.playstation) },
    { key: 'gog', label: 'GOG', value: stats.store_counts.gog, text: String(stats.store_counts.gog) },
  ];
  const statuses = stats.column_counts.map(c => ({ key: String(c.id), label: c.name, value: c.count, text: String(c.count) }));
  const stars = [...ratings.distribution].reverse().map(r => ({ key: String(r.stars), label: `${r.stars} ★`, value: r.count, text: String(r.count) }));
  const monthMax = Math.max(1, ...stats.achievements.by_month.map(m => m.count));
  const yearMax = Math.max(1, ...stats.finished_by_year.map(y => y.count));
  return <>
    <div className="stats-tiles" aria-label="Library totals">
      <Tile label="Games" value={String(stats.game_count)} note="In your library" />
      <Tile label="Playtime" value={formatPlaytime(playtime.total_minutes)} note={`Across ${playtime.played_games} played game${playtime.played_games === 1 ? '' : 's'}`} />
      <Tile label="Finished" value={String(stats.finished_count)} note="Finished or completed" />
      {stats.backlog && <Tile label="Backlog hours" value={formatPlaytime(stats.backlog.hours * 60)} note={backlogNote(stats.backlog)} />}
      <Tile label="Platinum / 100%" value={String(stats.perfect_count)} note="Every trophy or achievement" />
      <Tile label="Average rating" value={ratings.average == null ? '—' : `${ratings.average.toFixed(1)} / 5`} note={`${ratings.rated} rated`} />
    </div>
    <div className="stats-grid">
      <section className="stats-panel"><h2>Games per status</h2><BarRows label="Games per status" rows={statuses} /></section>
      <section className="stats-panel"><h2>Games per store</h2><BarRows label="Games per store" rows={storeGames} /></section>
      <section className="stats-panel"><h2>Playtime by store</h2>
        {playtime.total_minutes > 0 ? <BarRows label="Playtime by store" rows={stores} /> : <p className="stats-empty">No playtime yet. Sync Steam or PlayStation to see it here.</p>}
      </section>
      <section className="stats-panel"><h2>Your ratings</h2>
        {ratings.rated > 0 ? <BarRows label="Rating distribution" rows={stars} /> : <p className="stats-empty">You have not rated any games yet.</p>}
        {ratings.rated > 0 && <p className="stats-note">{ratings.unrated} unrated</p>}
      </section>
      <section className="stats-panel"><h2>Finished per year</h2>
        {stats.finished_by_year.length > 0
          ? <ul className="year-bars" aria-label="Finished per year">
            {stats.finished_by_year.map(y => <li key={y.year} title={`${y.year}: ${y.count}`}>
              <span className="year-plot"><span className="year-bar" style={{ height: `${(y.count / yearMax) * 100}%` }} /></span>
              <span className="year-count">{y.count}</span>
              <span className="year-label">{y.year}</span>
            </li>)}
          </ul>
          : <p className="stats-empty">Add a finish date to a game to see your years.</p>}
      </section>
    </div>
    {activity && <ActivitySections long={activity.long} recent={activity.recent} />}
    <section className="stats-panel" aria-label="Achievements"><h2>Achievements</h2>
      {stats.achievements.total > 0
        ? <>
          <p className="stats-note">{stats.achievements.unlocked.toLocaleString()} of {stats.achievements.total.toLocaleString()} unlocked across your library</p>
          <ul className="month-bars" aria-label="Unlocks per month">
            {stats.achievements.by_month.map(m => <li key={m.month} title={`${m.month}: ${m.count}`}>
              <span className="month-plot"><span className="month-bar" style={{ height: `${(m.count / monthMax) * 100}%` }} /></span>
              <span className="month-count">{m.count}</span>
              <span className="month-label">{m.month.slice(5)}</span>
            </li>)}
          </ul>
          {stats.achievements.rarest.length > 0 && <><h2 className="stats-subhead">Rarest unlocks</h2><RarestList unlocks={stats.achievements.rarest} /></>}
        </>
        : <p className="stats-empty">Sync Steam or PlayStation to see your achievements and trophies here.</p>}
    </section>
    <section className="stats-panel stats-top"><h2>Most played</h2>
      {stats.top_played.length > 0
        ? <ol className="top-list">
          {stats.top_played.map(game => <li key={game.igdb_id}>
            <Link to={`/games/${game.igdb_id}`}>
              {game.cover_url ? <img src={game.cover_url.replace(/t_thumb/, 't_cover_big')} alt="" loading="lazy" /> : <span className="top-fallback"><Gamepad2 size={18} aria-hidden="true" /></span>}
              <span className="top-name">{game.name}</span>
              <span className="top-hours">{formatPlaytime(game.minutes)}</span>
            </Link>
          </li>)}
        </ol>
        : <p className="stats-empty">Games you have played will be ranked here.</p>}
    </section>
  </>;
}

export default function StatsPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [activity, setActivity] = useState<{ long: Activity; recent: Activity } | null>(null);
  const [error, setError] = useState('');
  // Activity is optional: if it cannot be loaded the rest of the page still works.
  useEffect(() => { Promise.all([api.activity(CHART_WEEKS * 7), api.activity(30)]).then(([long, recent]) => setActivity({ long, recent })).catch(() => setActivity(null)); }, []);
  useEffect(() => { api.stats().then(setStats).catch(e => setError(e instanceof Error ? e.message : 'Could not load stats')); }, []);
  if (error) return <main className="page"><div className="notice notice-error">{error}</div></main>;
  if (!stats) return <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
  return <main className="page stats-page">
    <div className="page-title-row"><div><div className="eyebrow">YOUR LIBRARY</div><h1>Stats</h1><p className="subheading">{stats.game_count === 0 ? 'Add or sync some games and your numbers will show up here.' : 'A look at your library from what is already stored locally.'}</p></div><Link className="button button-secondary review-link" to="/stats/review"><Sparkles size={16} aria-hidden="true" />Year in review</Link></div>
    <StatsView stats={stats} activity={activity} />
  </main>;
}
