import { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Gamepad2, LoaderCircle, X } from 'lucide-react';
import { coverUrl } from './format';

export function Loading() {
  return <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
}

// A message box; with onDismiss it gets a close button.
export function Notice({ kind, onDismiss, dismissLabel = 'Dismiss', role, children }: {
  kind: 'error' | 'success' | 'warning' | 'info'; onDismiss?: () => void; dismissLabel?: string; role?: 'status'; children: ReactNode;
}) {
  return <div className={`notice notice-${kind}`} role={role}>{children}{onDismiss && <button onClick={onDismiss} aria-label={dismissLabel}><X size={16} /></button>}</div>;
}

export function StatTile({ label, value, note }: { label: string; value: string; note: string }) {
  return <div className="stats-tile"><span>{label}</span><strong>{value}</strong><small>{note}</small></div>;
}

// A ranked list of games with their cover and playing time, or `empty` when there are none.
export function TopList({ games, empty }: { games: { igdb_id: number; title: string; cover_url: string | null; time: string }[]; empty: string }) {
  if (games.length === 0) return <p className="stats-empty">{empty}</p>;
  return <ol className="top-list">
    {games.map(game => <li key={game.igdb_id}>
      <Link to={`/games/${game.igdb_id}`}>
        {game.cover_url ? <img src={coverUrl(game.cover_url)} alt="" loading="lazy" /> : <span className="top-fallback"><Gamepad2 size={18} aria-hidden="true" /></span>}
        <span className="top-name">{game.title}</span>
        <span className="top-hours">{game.time}</span>
      </Link>
    </li>)}
  </ol>;
}
