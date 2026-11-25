import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2 } from 'lucide-react';
import { Activity, api, PlaytimePoint } from './api';
import './activity.css';
import { coverUrl } from './format';

export const CHART_WEEKS = 26;

export function formatHours(minutes: number): string {
  if (minutes <= 0) return '0 h';
  const hours = minutes / 60;
  return hours < 10 ? `${hours.toFixed(1)} h` : `${Math.round(hours).toLocaleString()} h`;
}

// Minutes in the last `n` days of the window (today included).
export function lastDays(byDay: { minutes: number }[], n: number): number {
  return byDay.slice(-n).reduce((sum, day) => sum + day.minutes, 0);
}

// Consecutive 7-day buckets ending today, oldest first; a partial week at the start of the data is left out.
export function weeklyBuckets(byDay: { date: string; minutes: number }[], weeks = CHART_WEEKS): { start: string; minutes: number }[] {
  const count = Math.min(weeks, Math.floor(byDay.length / 7));
  const buckets: { start: string; minutes: number }[] = [];
  for (let i = count; i >= 1; i--) {
    const week = byDay.slice(byDay.length - i * 7, byDay.length - (i - 1) * 7);
    buckets.push({ start: week[0].date, minutes: week.reduce((sum, day) => sum + day.minutes, 0) });
  }
  return buckets;
}

function ActivityTile({ label, value, note }: { label: string; value: string; note: string }) {
  return <div className="stats-tile"><span>{label}</span><strong>{value}</strong><small>{note}</small></div>;
}

// `long` covers the chart and the totals (26 weeks), `recent` the "most played lately" list (30 days).
export function ActivitySections({ long, recent }: { long: Activity; recent: Activity }) {
  const weeks = weeklyBuckets(long.by_day);
  const max = Math.max(1, ...weeks.map(week => week.minutes));
  const week = lastDays(long.by_day, 7);
  const month = lastDays(long.by_day, 30);
  const games = recent.games.slice(0, 10);
  return <>
    <section className="stats-panel" aria-label="Recent activity"><h2>Recent activity</h2>
      {long.total_minutes > 0 || recent.total_minutes > 0
        ? <>
          <div className="activity-tiles" aria-label="Recent playtime">
            <ActivityTile label="Last 7 days" value={formatHours(week)} note="Played" />
            <ActivityTile label="Last 30 days" value={formatHours(month)} note="Played" />
          </div>
          <ul className="week-bars" aria-label="Playtime per week">
            {weeks.map(w => <li key={w.start} title={`Week of ${w.start}: ${formatHours(w.minutes)}`} aria-label={`Week of ${w.start}: ${formatHours(w.minutes)}`}>
              <span className="week-plot"><span className="week-bar" style={{ height: `${(w.minutes / max) * 100}%` }} /></span>
            </li>)}
          </ul>
          <p className="stats-note">Last {weeks.length} weeks. Playtime is recorded at each sync, so a day shows what the stores reported that day.</p>
        </>
        : <p className="stats-empty">No activity yet. Gamestack records playtime at every Steam and PlayStation sync, so it shows up after a game gains playtime between two syncs.</p>}
    </section>
    <section className="stats-panel stats-top" aria-label="Most played lately"><h2>Most played lately</h2>
      {games.length > 0
        ? <ol className="top-list">
          {games.map(game => <li key={game.igdb_id}>
            <Link to={`/games/${game.igdb_id}`}>
              {game.cover_url ? <img src={coverUrl(game.cover_url)} alt="" loading="lazy" /> : <span className="top-fallback"><Gamepad2 size={18} aria-hidden="true" /></span>}
              <span className="top-name">{game.title}</span>
              <span className="top-hours">{formatHours(game.minutes)}</span>
            </Link>
          </li>)}
        </ol>
        : <p className="stats-empty">Nothing played in the last 30 days.</p>}
    </section>
  </>;
}

export function Sparkline({ points }: { points: PlaytimePoint[] }) {
  const width = 240, height = 48, pad = 3;
  const times = points.map(p => Date.parse(p.date));
  const t0 = Math.min(...times), t1 = Math.max(...times);
  const lo = Math.min(...points.map(p => p.minutes)), hi = Math.max(...points.map(p => p.minutes));
  const x = (t: number) => pad + (t1 === t0 ? 0 : ((t - t0) / (t1 - t0)) * (width - 2 * pad));
  const y = (m: number) => height - pad - (hi === lo ? 0 : ((m - lo) / (hi - lo)) * (height - 2 * pad));
  const path = points.map((p, i) => `${i ? 'L' : 'M'}${x(times[i]).toFixed(1)} ${y(p.minutes).toFixed(1)}`).join(' ');
  const last = points[points.length - 1];
  return <svg className="sparkline" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Playtime history: ${formatHours(points[0].minutes)} to ${formatHours(last.minutes)} over ${points.length} syncs`} preserveAspectRatio="none">
    <path d={path} fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    <path d={`M${x(times[times.length - 1]).toFixed(1)} ${y(last.minutes).toFixed(1)}h0`} stroke="currentColor" strokeWidth="7" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
  </svg>;
}

export function PlaytimeHistory({ igdbId }: { igdbId: number }) {
  const [points, setPoints] = useState<PlaytimePoint[]>([]);
  useEffect(() => {
    let stale = false;
    setPoints([]);
    api.gameActivity(igdbId).then(d => { if (!stale) setPoints(d.playtime_history); }).catch(() => { /* a chart is optional */ });
    return () => { stale = true; };
  }, [igdbId]);
  if (points.length < 2) return null;
  const day = (iso: string) => iso.slice(0, 10);
  return <div className="detail-section"><h3>Playtime history</h3>
    <Sparkline points={points} />
    <p className="spark-caption">{day(points[0].date)} to {day(points[points.length - 1].date)} · {formatHours(points[0].minutes)} to {formatHours(points[points.length - 1].minutes)}</p>
  </div>;
}
