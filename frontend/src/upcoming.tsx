import { useState } from 'react';
import { Link } from 'react-router-dom';
import { CalendarClock, Check, Gamepad2, Plus } from 'lucide-react';
import { api, Upcoming, UpcomingGame } from './api';
import './upcoming.css';
import { coverUrl } from './format';
import { useAction, useLoad } from './hooks';
import { Loading, Notice } from './ui';

function LibraryBadge({ status }: { status: string }) {
  return <span className="upcoming-badge"><Check size={12} aria-hidden="true" /> In library · {status}</span>;
}

function AddToWishlist({ game, onAdded }: { game: UpcomingGame; onAdded: (status: string | null) => void }) {
  const { busy, error, run } = useAction();
  return <>
    <button className="button button-secondary upcoming-add" disabled={busy} aria-label={`Add ${game.title} to Wishlist`}
      onClick={() => void run(async () => { onAdded((await api.addGame(game.igdb_id)).column?.name ?? null); }, 'Could not add game')}>
      <Plus size={14} aria-hidden="true" /> {busy ? 'Adding…' : 'Add to Wishlist'}</button>
    {error && <span className="upcoming-error" role="alert">{error}</span>}
  </>;
}

function UpcomingRow({ game }: { game: UpcomingGame }) {
  const [addedStatus, setAddedStatus] = useState<string | null>(null);
  const cover = coverUrl(game.cover_url);
  const status = game.library?.status ?? addedStatus;
  return <li className="upcoming-item">
    <Link to={`/games/${game.igdb_id}`} className="upcoming-cover" aria-label={game.title}>
      {cover ? <img src={cover} alt="" loading="lazy" /> : <span className="upcoming-cover-fallback"><Gamepad2 size={20} aria-hidden="true" /></span>}
    </Link>
    <div className="upcoming-body">
      <Link to={`/games/${game.igdb_id}`} className="upcoming-title">{game.title}</Link>
      <span className="upcoming-meta">
        <time dateTime={game.release_date ?? undefined} className={game.released ? 'is-released' : undefined}>{game.date_label}</time>
        {game.platforms.length > 0 && <span>{game.platforms.join(', ')}</span>}
      </span>
      {status ? <LibraryBadge status={status} /> : <AddToWishlist game={game} onAdded={setAddedStatus} />}
    </div>
  </li>;
}

function PlatformFilter({ platforms, selected, updating, customized, onToggle, onReset }: { platforms: Upcoming['platforms']; selected: string[]; updating: boolean; customized: boolean; onToggle: (key: string) => void; onReset: () => void }) {
  return <div className="chips upcoming-platforms" role="group" aria-label="Platforms">
    {platforms.available.map(p => <button key={p.key} className={selected.includes(p.key) ? 'chip on' : 'chip'}
      aria-pressed={selected.includes(p.key)} onClick={() => onToggle(p.key)}>{p.label}</button>)}
    {customized && <button className="chip-clear" onClick={onReset}>Reset</button>}
    {updating && <span className="upcoming-updating" role="status">Updating…</span>}
  </div>;
}

export function UpcomingView({ upcoming }: { upcoming: Upcoming }) {
  if (upcoming.count === 0) {
    return <div className="library-empty" aria-label="No upcoming releases"><CalendarClock size={34} aria-hidden="true" /><h2>Nothing upcoming</h2>
      <p>No notable releases on these platforms right now. Pick more platforms above.</p></div>;
  }
  return <>{upcoming.groups.map(group => <section key={group.key} className="upcoming-group" aria-label={group.label}>
    <h2>{group.label}<small>{group.games.length}</small></h2>
    <ul className="upcoming-list">{group.games.map(game => <UpcomingRow key={game.igdb_id} game={game} />)}</ul>
  </section>)}</>;
}

export default function UpcomingPage() {
  const [chosen, setChosen] = useState<string[] | undefined>();
  const { data: upcoming, error } = useLoad(() => api.upcoming(chosen), [chosen?.join(',') ?? ''], 'Could not load upcoming releases');
  const selected = (error ? undefined : chosen) ?? upcoming?.platforms.selected;
  const updating = !error && !!upcoming && !!selected && selected.join(',') !== upcoming.platforms.selected.join(',');
  const toggle = (key: string) => {
    if (!upcoming || !selected) return;
    const next = selected.includes(key) ? selected.filter(k => k !== key) : [...selected, key];
    if (next.length > 0) setChosen(upcoming.platforms.available.map(p => p.key).filter(k => next.includes(k)));
  };
  return <main className="page upcoming-page">
    <div className="page-title-row"><div><div className="eyebrow">COMING SOON</div><h1>Upcoming</h1>
      <p className="subheading">Notable games that came out in the last 2 weeks or are on the way.</p></div></div>
    {error && <Notice kind="error">{error}</Notice>}
    {!error && !upcoming && <Loading />}
    {upcoming && selected && <PlatformFilter platforms={upcoming.platforms} selected={selected} updating={updating} customized={chosen !== undefined} onToggle={toggle} onReset={() => setChosen(undefined)} />}
    {upcoming && <UpcomingView upcoming={upcoming} />}
  </main>;
}
