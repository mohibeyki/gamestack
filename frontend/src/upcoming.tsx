import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CalendarClock, Gamepad2, LoaderCircle } from 'lucide-react';
import { api, Upcoming, UpcomingGame } from './api';
import './upcoming.css';
import { coverUrl, errorText } from './format';

function UpcomingRow({ game }: { game: UpcomingGame }) {
  const cover = coverUrl(game.cover_url);
  return <li className="upcoming-item">
    <Link to={`/games/${game.igdb_id}`} className="upcoming-cover" aria-label={game.title}>
      {cover ? <img src={cover} alt="" loading="lazy" /> : <span className="upcoming-cover-fallback"><Gamepad2 size={20} aria-hidden="true" /></span>}
    </Link>
    <div className="upcoming-body">
      <Link to={`/games/${game.igdb_id}`} className="upcoming-title">{game.title}</Link>
      <span className="upcoming-meta">{game.platforms.length > 0 ? game.platforms.join(', ') : 'Platforms unknown'}</span>
    </div>
    <div className="upcoming-side">
      <time dateTime={game.release_date} className={game.released ? 'upcoming-date is-released' : 'upcoming-date'}>{game.date_label}</time>
      <span className="upcoming-status">{game.released ? 'Out now · ' : ''}{game.status}</span>
    </div>
  </li>;
}

export function UpcomingView({ upcoming }: { upcoming: Upcoming }) {
  if (upcoming.count === 0) {
    return <div className="library-empty" aria-label="No upcoming releases"><CalendarClock size={34} aria-hidden="true" /><h2>Nothing upcoming</h2><p>None of the games in your library has a release date in the future or in the last 30 days. Add unreleased games to your Wishlist and they show up here, or sync your Steam wishlist.</p><Link className="button button-primary" to="/">Back to library</Link></div>;
  }
  return <>{upcoming.groups.map(group => <section key={group.key} className="upcoming-group" aria-label={group.label}>
    <h2>{group.label}<small>{group.games.length}</small></h2>
    <ul className="upcoming-list">{group.games.map(game => <UpcomingRow key={game.igdb_id} game={game} />)}</ul>
  </section>)}</>;
}

export default function UpcomingPage() {
  const [upcoming, setUpcoming] = useState<Upcoming | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    api.upcoming().then(u => { if (live) setUpcoming(u); }).catch(e => { if (live) setError(errorText(e, 'Could not load upcoming releases')); });
    return () => { live = false; };
  }, []);
  return <main className="page upcoming-page">
    <div className="page-title-row"><div><div className="eyebrow">COMING SOON</div><h1>Upcoming</h1><p className="subheading">Games in your library that release soon, or did in the last 30 days.</p></div></div>
    {error && <div className="notice notice-error">{error}</div>}
    {!error && !upcoming && <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>}
    {upcoming && <UpcomingView upcoming={upcoming} />}
  </main>;
}
