import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2, Users } from 'lucide-react';
import { api, Person, TogetherGame } from './api';
import './together.css';
import { coverUrl } from './format';
import { useLoad } from './hooks';
import { Loading, Notice } from './ui';

const DEBOUNCE_MS = 200;

function Avatar({ person, status }: { person: Person; status?: string }) {
  const label = status ? `${person.name} ${status}` : person.name;
  return person.avatar_url
    ? <img className="together-avatar" src={person.avatar_url} alt="" title={label} referrerPolicy="no-referrer" />
    : <span className="together-avatar together-initial" title={label} aria-hidden="true">{person.name[0]?.toUpperCase()}</span>;
}

function PeopleChips({ people, selected, onToggle }: { people: Person[]; selected: number[]; onToggle: (id: number) => void }) {
  return <div className="chips together-people" role="group" aria-label="People">
    {people.map(person => <button key={person.id} className={selected.includes(person.id) ? 'chip on together-chip' : 'chip together-chip'}
      aria-pressed={selected.includes(person.id)} onClick={() => onToggle(person.id)}>
      <Avatar person={person} />{person.me ? `${person.name} (you)` : person.name}</button>)}
  </div>;
}

function GameRow({ game, people, meOwnsIt }: { game: TogetherGame; people: Map<number, Person>; meOwnsIt: boolean }) {
  const cover = coverUrl(game.cover_url);
  const art = cover ? <img src={cover} alt="" loading="lazy" /> : <span className="together-cover-fallback"><Gamepad2 size={20} aria-hidden="true" /></span>;
  return <li className="together-item">
    {meOwnsIt ? <Link to={`/games/${game.igdb_id}`} className="together-cover" aria-label={game.title}>{art}</Link> : <span className="together-cover">{art}</span>}
    <div className="together-body">
      {meOwnsIt ? <Link to={`/games/${game.igdb_id}`} className="together-title">{game.title}</Link> : <span className="together-title">{game.title}</span>}
      <span className="together-reason">{game.reason}</span>
      <span className="together-owners" aria-label="Who has it">
        {game.people.map(p => people.get(p.id) && <span key={p.id} className={`together-owner is-${p.status}`}><Avatar person={people.get(p.id)!} status={p.status} /></span>)}
        {game.platforms.length > 0 && <span className="together-platforms">{game.platforms.join(', ')}</span>}
      </span>
    </div>
  </li>;
}

export default function TogetherPage() {
  const { data: everyone, error: peopleError } = useLoad(() => api.people(), [], 'Could not load people');
  const [selected, setSelected] = useState<number[] | null>(null);
  const [requested, setRequested] = useState<number[] | null>(null);
  const [multiplayer, setMultiplayer] = useState(false);
  const people = everyone?.people ?? [];
  const chosen = selected ?? people.filter(p => p.me).map(p => p.id);
  const key = chosen.join(',');

  useEffect(() => {
    if (!everyone) return;
    const timer = setTimeout(() => setRequested(chosen), DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [everyone, key]);

  const { data: result, error } = useLoad(
    () => requested ? api.together(requested, multiplayer) : Promise.resolve(null),
    [requested?.join(',') ?? '', multiplayer], 'Could not load games');
  const toggle = (id: number) => {
    const next = chosen.includes(id) ? chosen.filter(i => i !== id) : [...chosen, id];
    if (next.length > 0) setSelected(people.map(p => p.id).filter(i => next.includes(i)));
  };
  const byId = new Map(people.map(p => [p.id, p]));
  const me = people.find(p => p.me);
  const updating = !!result && !!requested && key !== result.people.join(',');

  return <main className="page together-page">
    <div className="page-title-row"><div><div className="eyebrow">WITH FRIENDS</div><h1>Play together</h1>
      <p className="subheading">Pick who plays. Games the group owns or wishlisted, best first.</p></div></div>
    {(peopleError || error) && <Notice kind="error">{peopleError || error}</Notice>}
    {!peopleError && !everyone && <Loading />}
    {everyone && <div className="together-controls">
      <PeopleChips people={people} selected={chosen} onToggle={toggle} />
      <label className="together-switch"><input type="checkbox" checked={multiplayer} onChange={e => setMultiplayer(e.target.checked)} /> Multiplayer only</label>
      {updating && <span className="together-updating" role="status">Updating…</span>}
    </div>}
    {everyone && !result && !error && <Loading />}
    {result && result.games.length === 0 && <div className="library-empty" aria-label="No games"><Users size={34} aria-hidden="true" /><h2>Nothing to play yet</h2>
      <p>{multiplayer ? 'No known multiplayer games for this group. Turn off Multiplayer only to see everything.' : 'These people have no games in their libraries yet.'}</p></div>}
    {result && result.games.length > 0 && <>
      {result.total > result.games.length && <p className="together-count">Top {result.games.length} of {result.total}</p>}
      <ul className="together-list" aria-label="Games to play together">
        {result.games.map(game => <GameRow key={game.igdb_id} game={game} people={byId} meOwnsIt={!!me && game.people.some(p => p.id === me.id)} />)}
      </ul></>}
  </main>;
}
