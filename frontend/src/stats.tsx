import { Link } from 'react-router-dom';
import { Award, Medal, Sparkles } from 'lucide-react';
import { Activity, api, Stats } from './api';
import { ActivitySections, CHART_WEEKS, formatHours } from './activity';
import { RarestList } from './achievements';
import './stats.css';
import { useLoad } from './hooks';
import { SettingsRow } from './settings';
import { Loading, Notice, StatTile, TopList } from './ui';

export function backlogNote(backlog: { games: number; unknown: number }): string {
  const known = `To beat ${backlog.games} game${backlog.games === 1 ? '' : 's'} not finished`;
  return backlog.unknown > 0 ? `${known}; ${backlog.unknown} without an estimate` : known;
}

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
    { key: 'steam', label: 'Steam', value: playtime.steam_minutes, text: formatHours(playtime.steam_minutes) },
    { key: 'psn', label: 'PlayStation', value: playtime.playstation_minutes, text: formatHours(playtime.playstation_minutes) },
    ...(playtime.nintendo_minutes ? [{ key: 'nintendo', label: 'Nintendo', value: playtime.nintendo_minutes, text: formatHours(playtime.nintendo_minutes) }] : []),
    ...(playtime.xbox_minutes ? [{ key: 'xbox', label: 'Xbox', value: playtime.xbox_minutes, text: formatHours(playtime.xbox_minutes) }] : []),
  ];
  const storeGames = [
    { key: 'steam', label: 'Steam', value: stats.store_counts.steam, text: String(stats.store_counts.steam) },
    { key: 'psn', label: 'PlayStation', value: stats.store_counts.playstation, text: String(stats.store_counts.playstation) },
    { key: 'gog', label: 'GOG', value: stats.store_counts.gog, text: String(stats.store_counts.gog) },
    ...(stats.store_counts.nintendo ? [{ key: 'nintendo', label: 'Nintendo', value: stats.store_counts.nintendo, text: String(stats.store_counts.nintendo) }] : []),
    ...(stats.store_counts.xbox ? [{ key: 'xbox', label: 'Xbox', value: stats.store_counts.xbox, text: String(stats.store_counts.xbox) }] : []),
  ];
  const statuses = stats.column_counts.map(c => ({ key: String(c.id), label: c.name, value: c.count, text: String(c.count) }));
  const stars = [...ratings.distribution].reverse().map(r => ({ key: String(r.stars), label: `${r.stars} ★`, value: r.count, text: String(r.count) }));
  const monthMax = Math.max(1, ...stats.achievements.by_month.map(m => m.count));
  const yearMax = Math.max(1, ...stats.finished_by_year.map(y => y.count));
  return <>
    <div className="stats-tiles" aria-label="Library totals">
      <StatTile label="Games" value={String(stats.game_count)} note="In your library" />
      <StatTile label="Playtime" value={formatHours(playtime.total_minutes)} note={`Across ${playtime.played_games} played game${playtime.played_games === 1 ? '' : 's'}`} />
      <StatTile label="Finished" value={String(stats.finished_count)} note="Finished or completed" />
      {stats.backlog && <StatTile label="Backlog hours" value={formatHours(stats.backlog.hours * 60)} note={backlogNote(stats.backlog)} />}
      <StatTile label="Platinum / 100%" value={String(stats.perfect_count)} note="Every trophy or achievement" />
      <StatTile label="Average rating" value={ratings.average == null ? '—' : `${ratings.average.toFixed(1)} / 5`} note={`${ratings.rated} rated`} />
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
      <TopList games={stats.top_played.map(game => ({ ...game, title: game.name, time: formatHours(game.minutes) }))} empty="Games you have played will be ranked here." />
    </section>
  </>;
}

export default function StatsPage() {
  const { data: stats, error } = useLoad(() => api.stats(), [], 'Could not load stats');
  const { data: windows } = useLoad(() => Promise.all([api.activity(CHART_WEEKS * 7), api.activity(30)]), [], '');
  const activity = windows && { long: windows[0], recent: windows[1] };
  if (error) return <main className="page"><Notice kind="error">{error}</Notice></main>;
  if (!stats) return <Loading />;
  return <main className="page stats-page">
    <div className="page-title-row"><div><div className="eyebrow">YOUR LIBRARY</div><h1>Stats</h1><p className="subheading">
      {stats.game_count === 0 ? 'Add or sync some games and your numbers will show up here.' : 'A look at your library from what is already stored locally.'}</p></div>
      <Link className="button button-secondary review-link" to="/stats/review"><Sparkles size={16} aria-hidden="true" />Year in review</Link></div>
    <div className="stats-links" aria-label="More">
      <section className="settings-group"><SettingsRow to="/achievements" icon={<Award size={16} />} label="Achievements" /></section>
      <section className="settings-group"><SettingsRow to="/progress" icon={<Medal size={16} />} label="Progress" /></section>
    </div>
    <StatsView stats={stats} activity={activity} />
  </main>;
}
