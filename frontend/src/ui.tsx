import { ReactNode, useState } from 'react';
import { Link } from 'react-router-dom';
import { Copy, Gamepad2, LoaderCircle, X } from 'lucide-react';
import { coverUrl } from './format';

export function Loading() {
  return <div className="page-loading"><LoaderCircle className="spin" /> Loading…</div>;
}

export function Notice({ kind, onDismiss, dismissLabel = 'Dismiss', role, children }: {
  kind: 'error' | 'success' | 'warning' | 'info'; onDismiss?: () => void; dismissLabel?: string; role?: 'status'; children: ReactNode;
}) {
  return <div className={`notice notice-${kind}`} role={role}>{children}{onDismiss && <button onClick={onDismiss} aria-label={dismissLabel}><X size={16} /></button>}</div>;
}

export function CopyField({ label, value, action = 'Copy' }: { label: string; value: string; action?: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(value); setCopied(true); } catch { setCopied(false); }
  }
  return <div className="copy-field"><input readOnly aria-label={label} value={value} onFocus={e => e.target.select()} />
    <button className="button button-secondary" onClick={() => void copy()}><Copy size={15} aria-hidden="true" /> {copied ? 'Copied' : action}</button></div>;
}

export function StatTile({ label, value, note }: { label: string; value: string; note: string }) {
  return <div className="stats-tile"><span>{label}</span><strong>{value}</strong><small>{note}</small></div>;
}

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
