import { useState } from 'react';
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { Award, BarChart3, Medal, Cable, CalendarClock, Gamepad2, House, Library, Users } from 'lucide-react';
import { api } from './api';
import { AccountBadge, AuthGate } from './auth';
import './style.css';
import { useLoad } from './hooks';
import { Loading, Notice } from './ui';
import { GameDetail } from './game';
import AchievementsPage from './achievements';
import HomePage from './home';
import LibraryPage from './library';
import StatsPage from './stats';
import ReviewPage from './review';
import UpcomingPage from './upcoming';
import TogetherPage from './together';
import SyncPage from './sync';
import AccountPage from './account';
import ProgressPage from './progress';
import { MilestoneToast } from './milestones';
import { SyncActivityProvider, SyncStatus, useSyncActivity } from './syncactivity';

function Navigation() {
  const location = useLocation().pathname;
  const { running } = useSyncActivity();
  return <header className="app-header">
    <Link to="/" className="brand"><span className="brand-mark"><Gamepad2 size={20} /></span><span className="brand-name">gamestack</span></Link>
    <nav aria-label="Main navigation">
      <Link className={location === '/' ? 'active' : ''} aria-current={location === '/' ? 'page' : undefined} to="/"><House size={18} /><span className="nav-label">Home</span></Link>
      <Link className={location.startsWith('/library') ? 'active' : ''} aria-current={location.startsWith('/library') ? 'page' : undefined} to="/library"><Library size={18} /><span className="nav-label">Library</span></Link>
      <Link className={location.startsWith('/upcoming') ? 'active' : ''} aria-current={location.startsWith('/upcoming') ? 'page' : undefined} to="/upcoming">
        <CalendarClock size={18} /><span className="nav-label">Upcoming</span></Link>
      <Link className={location.startsWith('/together') ? 'active' : ''} aria-current={location.startsWith('/together') ? 'page' : undefined} to="/together">
        <Users size={18} /><span className="nav-label">Play together</span></Link>
      <Link className={location.startsWith('/stats') ? 'active' : ''} aria-current={location.startsWith('/stats') ? 'page' : undefined} to="/stats">
        <BarChart3 size={18} /><span className="nav-label">Stats</span></Link>
      <Link className={location.startsWith('/achievements') ? 'active' : ''} aria-current={location.startsWith('/achievements') ? 'page' : undefined} to="/achievements">
        <Award size={18} /><span className="nav-label">Achievements</span></Link>
      <Link className={location.startsWith('/progress') ? 'active' : ''} aria-current={location.startsWith('/progress') ? 'page' : undefined} to="/progress">
        <Medal size={18} /><span className="nav-label">Progress</span></Link>
      <Link className={location.startsWith('/sync') ? 'active' : ''} aria-current={location.startsWith('/sync') ? 'page' : undefined} to="/sync"><Cable size={18} />
        <span className="nav-label">Sync</span></Link>
    </nav>
    <SyncStatus running={running} />
    <AccountBadge />
  </header>;
}

function NotFound() { return <main className="page"><div className="library-empty"><Gamepad2 size={34} aria-hidden="true" /><h2>Page not found</h2>
  <p>This page doesn't exist. Your games are all still in the library.</p><Link className="button button-primary" to="/library">Back to library</Link></div></main>; }

export default function App() {
  return <AuthGate><Workspace /></AuthGate>;
}

function Workspace() {
  return <BrowserRouter><SyncActivityProvider><Navigation /><MilestoneToast /><Routes><Route path="/" element={<HomePage />} /><Route path="/library" element={<LibraryPage />} /><Route path="/upcoming" element={<UpcomingPage />} /><Route path="/together" element={<TogetherPage />} />
    <Route path="/stats" element={<StatsPage />} /><Route path="/stats/review" element={<ReviewPage />} /><Route path="/stats/review/:year" element={<ReviewPage />} />
    <Route path="/achievements" element={<AchievementsPage />} /><Route path="/progress" element={<ProgressPage />} /><Route path="/sync" element={<SyncPage />} /><Route path="/account" element={<AccountPage />} /><Route path="/invite/:token" element={<Navigate to="/" replace />} /><Route path="/games/:id" element={<DetailRoute />} />
    <Route path="*" element={<NotFound />} /></Routes></SyncActivityProvider></BrowserRouter>;
}

function DetailRoute() {
  const { id } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const goBack = () => (location.key === 'default' ? navigate('/library', { replace: true }) : navigate(-1)); // opened by link: nothing to go back to
  const [saves, setSaves] = useState(0); // a save reloads the game
  const { data, error } = useLoad(() => api.gameDetail(Number(id)), [id, saves], 'Could not load the game');
  if (error) return <main className="page"><Notice kind="error">{error}</Notice></main>;
  if (!data) return <Loading />;
  const card = data.card && { ...data.card, igdb_id: data.game.igdb_id, position: 0, game: data.game, stores: data.stores, dlc: data.dlc };
  return <main className="page"><button className="button button-secondary" onClick={goBack}>← Back</button><h1>{data.game.name}</h1>
    {card ? <GameDetail card={card} onClose={goBack} onSaved={async () => setSaves(count => count + 1)} onMatched={id => navigate(`/games/${id}`, { replace: true })} /> : <p>This game is not in your library.</p>}</main>;
}
