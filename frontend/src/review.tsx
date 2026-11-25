import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { Gamepad2, LoaderCircle } from 'lucide-react';
import { api, ReviewGame, YearReview } from './api';
import { formatHours } from './activity';
import './review.css';
import { coverUrl, errorText } from './format';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function Cover({ game, size = 'cover_big' }: { game: ReviewGame; size?: string }) {
  return <Link className="review-cover" to={`/games/${game.igdb_id}`} title={game.title}>
    {game.cover_url
      ? <img src={coverUrl(game.cover_url, size)} alt={game.title} loading="lazy" />
      : <span className="review-cover-fallback"><Gamepad2 size={22} aria-hidden="true" /><span>{game.title}</span></span>}
  </Link>;
}

function Big({ label, value, note }: { label: string; value: string; note?: string }) {
  return <div className="review-big"><strong>{value}</strong><span>{label}</span>{note && <small>{note}</small>}</div>;
}

export function ReviewView({ review }: { review: YearReview }) {
  const { finished, perfect, achievements, playtime, added, genres, by_month } = review;
  const max = Math.max(1, ...by_month.map(m => m.finished));
  const hours = playtime.available && playtime.total_minutes != null ? formatHours(playtime.total_minutes) : '—';
  const playNote = !playtime.available ? 'History starts when you first sync' : playtime.partial ? 'From when history began' : 'Played this year';
  return <>
    <div className="review-bigs" aria-label="Year totals">
      <Big label="Finished" value={String(finished.count)} note={finished.count === 1 ? 'game' : 'games'} />
      <Big label="Platinum / 100%" value={String(perfect.count)} note={perfect.platinums > 0 ? `${perfect.platinums} platinum${perfect.platinums === 1 ? '' : 's'}` : undefined} />
      <Big label="Unlocks" value={achievements.unlocked.toLocaleString()} note="achievements and trophies" />
      <Big label="Playtime" value={hours} note={playNote} />
      <Big label="Added" value={String(added.count)} note={added.count === 1 ? 'new game' : 'new games'} />
    </div>
    {finished.count > 0 && <section className="review-block" aria-label="Finished games">
      <h2>Finished in {review.year}</h2>
      <ul className="review-mosaic">{finished.games.map(g => <li key={g.igdb_id}><Cover game={g} /></li>)}</ul>
    </section>}
    <section className="review-block" aria-label="Month by month">
      <h2>Month by month</h2>
      <ul className="review-months">
        {by_month.map((m, i) => <li key={m.month} title={`${MONTHS[i]}: ${m.finished} finished, ${m.unlocks} unlocks`}>
          <span className="review-month-count">{m.finished}</span>
          <span className="review-month-plot"><span className="review-month-bar" style={{ height: `${(m.finished / max) * 100}%` }} /></span>
          <span className="review-month-label">{MONTHS[i]}</span>
        </li>)}
      </ul>
    </section>
    <div className="review-columns">
      {playtime.top_games.length > 0 && <section className="review-block" aria-label="Most played">
        <h2>Most played</h2>
        <ol className="review-ranked">{playtime.top_games.slice(0, 5).map(g => <li key={g.igdb_id}>
          <Cover game={g} size="thumb" /><Link to={`/games/${g.igdb_id}`} className="review-name">{g.title}</Link><span>{formatHours(g.minutes)}</span>
        </li>)}</ol>
      </section>}
      {achievements.rarest && <section className="review-block" aria-label="Rarest unlock">
        <h2>Rarest unlock</h2>
        <p className="review-rare"><strong>{achievements.rarest.name}</strong>
          <span>{achievements.rarest.rarity}% of players · <Link to={`/games/${achievements.rarest.igdb_id}`}>{achievements.rarest.game_name}</Link></span></p>
      </section>}
      {genres.length > 0 && <section className="review-block" aria-label="Top genres">
        <h2>Top genres</h2>
        <ul className="review-genres">{genres.map(g => <li key={g.name}>{g.name}<b>{g.count}</b></li>)}</ul>
      </section>}
      {perfect.count > 0 && <section className="review-block" aria-label="Platinum and 100%">
        <h2>Platinum / 100%</h2>
        <ul className="review-mosaic review-mosaic-small">{perfect.games.map(g => <li key={`${g.store}${g.igdb_id}${g.earned_at}`}><Cover game={g} /></li>)}</ul>
      </section>}
    </div>
    {added.count > 0 && <section className="review-block" aria-label="Added games">
      <h2>{added.count} new game{added.count === 1 ? '' : 's'} in your library</h2>
      <ul className="review-mosaic review-mosaic-small">{added.games.map(g => <li key={g.igdb_id}><Cover game={g} /></li>)}</ul>
    </section>}
  </>;
}

export default function ReviewPage() {
  const params = useParams();
  const navigate = useNavigate();
  const thisYear = new Date().getFullYear();
  const year = Number(params.year ?? thisYear);
  const [review, setReview] = useState<YearReview | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    setReview(null); setError('');
    if (!Number.isInteger(year) || year < 1970 || year > 2100) { setError('That is not a year we can show.'); return; }
    let live = true;
    api.review(year).then(r => { if (live) setReview(r); }).catch(e => { if (live) setError(errorText(e, 'Could not load your year')); });
    return () => { live = false; };
  }, [year]);
  const years = Array.from(new Set([thisYear, year, ...(review?.years ?? [])])).sort((a, b) => b - a);
  return <main className="page review-page">
    <Link className="review-back" to="/stats">← Stats</Link>
    <header className="review-hero">
      <div className="eyebrow">YEAR IN REVIEW</div>
      <h1>{year}</h1>
      <label className="review-select">Year
        <select value={year} onChange={e => navigate(`/stats/review/${e.target.value}`)}>
          {years.map(y => <option key={y} value={y}>{y}</option>)}
        </select>
      </label>
    </header>
    {error && <div className="notice notice-error">{error}</div>}
    {!error && !review && <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>}
    {review && (review.empty
      ? <div className="library-empty review-empty"><Gamepad2 size={34} aria-hidden="true" /><h2>Nothing to show for {year}</h2><p>No finished games, unlocks, new games or recorded playtime in {year}. Give a game a finish date and it will show up here.</p></div>
      : <ReviewView review={review} />)}
  </main>;
}
