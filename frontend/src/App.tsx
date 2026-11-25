import { useEffect, useState } from 'react';
import { BrowserRouter, Link, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { Award, BarChart3, Cable, CalendarClock, Gamepad2, Library, LoaderCircle, Repeat2 } from 'lucide-react';
import { api, GameDetailResponse } from './api';
import { ProfileGate, useProfile } from './profiles';
import './style.css';
import { errorText } from './format';
import { GameDetail } from './game';
import AchievementsPage from './achievements';
import LibraryPage from './library';
import StatsPage from './stats';
import ReviewPage from './review';
import UpcomingPage from './upcoming';
import SyncPage from './sync';

function Navigation() {
  const location = useLocation().pathname;
  const { profile, switchProfile } = useProfile();
  return <header className="app-header">
    <Link to="/" className="brand"><span className="brand-mark"><Gamepad2 size={20} /></span><span className="brand-name">gamestack</span></Link>
    <nav aria-label="Main navigation">
      <Link className={location === '/' ? 'active' : ''} aria-current={location === '/' ? 'page' : undefined} to="/"><Library size={18} /><span className="nav-label">Library</span></Link>
      <Link className={location.startsWith('/upcoming') ? 'active' : ''} aria-current={location.startsWith('/upcoming') ? 'page' : undefined} to="/upcoming"><CalendarClock size={18} /><span className="nav-label">Upcoming</span></Link>
      <Link className={location.startsWith('/stats') ? 'active' : ''} aria-current={location.startsWith('/stats') ? 'page' : undefined} to="/stats"><BarChart3 size={18} /><span className="nav-label">Stats</span></Link>
      <Link className={location.startsWith('/achievements') ? 'active' : ''} aria-current={location.startsWith('/achievements') ? 'page' : undefined} to="/achievements"><Award size={18} /><span className="nav-label">Achievements</span></Link>
      <Link className={location.startsWith('/sync') ? 'active' : ''} aria-current={location.startsWith('/sync') ? 'page' : undefined} to="/sync"><Cable size={18} /><span className="nav-label">Sync</span></Link>
    </nav>
    <button className="profile-switch" onClick={switchProfile} title="Switch profile" aria-label={`Playing as ${profile.name}. Switch profile`}><span className="profile-dot" aria-hidden="true">{profile.name.slice(0, 1).toUpperCase()}</span><b className="badge-name">{profile.name}</b><Repeat2 size={14} aria-hidden="true" /></button>
  </header>;
}

function NotFound() { return <main className="page"><div className="library-empty"><Gamepad2 size={34} aria-hidden="true" /><h2>Page not found</h2><p>This page doesn't exist. Your games are all still in the library.</p><Link className="button button-primary" to="/">Back to library</Link></div></main>; }

export default function App() {
  return <ProfileGate><Workspace /></ProfileGate>;
}

function Workspace() {
  return <BrowserRouter><Navigation /><Routes><Route path="/" element={<LibraryPage />} /><Route path="/upcoming" element={<UpcomingPage />} /><Route path="/stats" element={<StatsPage />} /><Route path="/stats/review" element={<ReviewPage />} /><Route path="/stats/review/:year" element={<ReviewPage />} /><Route path="/achievements" element={<AchievementsPage />} /><Route path="/sync" element={<SyncPage />} /><Route path="/games/:id" element={<DetailRoute />} /><Route path="*" element={<NotFound />} /></Routes></BrowserRouter>;
}

function DetailRoute() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [data, setData] = useState<GameDetailResponse | null>(null);
  const [error, setError] = useState('');
  useEffect(() => { if (id) api.gameDetail(Number(id)).then(setData).catch(e => setError(errorText(e, 'Could not load the game'))); }, [id]);
  if (error) return <main className="page"><div className="notice notice-error">{error}</div></main>;
  if (!data) return <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
  const card = data.card && { ...data.card, igdb_id: data.game.igdb_id, position: 0, game: data.game, stores: data.stores, dlc: data.dlc };
  return <main className="page"><button className="button button-secondary" onClick={() => navigate(-1)}>← Back</button><h1>{data.game.name}</h1>{card ? <GameDetail card={card} onClose={() => navigate(-1)} onSaved={async () => { setData(await api.gameDetail(Number(id))); }} /> : <p>This game is not in your library.</p>}</main>;
}
