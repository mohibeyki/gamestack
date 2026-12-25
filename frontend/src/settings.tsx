import { Link } from 'react-router-dom';
import { Cable, ChevronRight, BarChart3, ListChecks, Plug } from 'lucide-react';
import { ReactNode } from 'react';
import { useAuth } from './auth';
import './settings.css';

export function SettingsRow({ to, icon, label }: { to: string; icon: ReactNode; label: string }) {
  return <Link className="settings-row" to={to}><span className="settings-icon" aria-hidden="true">{icon}</span><span className="settings-label">{label}</span><ChevronRight size={16} aria-hidden="true" /></Link>;
}

export default function SettingsPage() {
  const user = useAuth().session?.user;
  return <main className="page settings-page">
    <div className="page-title-row"><div><div className="eyebrow">GAMESTACK</div><h1>Settings</h1></div></div>
    <section className="settings-group">
      <Link className="settings-row settings-account" to="/account">
        {user?.avatar_url ? <img className="account-avatar" src={user.avatar_url} alt="" referrerPolicy="no-referrer" /> : <span className="account-avatar account-initial" aria-hidden="true">{(user?.display_name ?? 'G').slice(0, 1).toUpperCase()}</span>}
        <span className="settings-label">{user?.display_name ?? 'Gamestack'}</span><ChevronRight size={16} aria-hidden="true" />
      </Link>
    </section>
    <section className="settings-group"><SettingsRow to="/stats" icon={<BarChart3 size={16} />} label="Stats" /></section>
    <section className="settings-group">
      <SettingsRow to="/sync" icon={<Cable size={16} />} label="Stores & Sync" />
      <SettingsRow to="/library?manage=statuses" icon={<ListChecks size={16} />} label="Statuses" />
      <SettingsRow to="/connected-apps" icon={<Plug size={16} />} label="Connected apps" />
    </section>
  </main>;
}
