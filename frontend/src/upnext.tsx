import { ArrowDown, ArrowUp, X } from 'lucide-react';
import { Card } from './api';
import { Cover } from './game';
import './upnext.css';

export function UpNextSection({ cards, onOpen, onChange, saving }: { cards: Card[]; onOpen: (card: Card) => void; onChange: (cardIds: number[]) => void; saving: boolean }) {
  if (cards.length === 0) return null;
  const ids = cards.map(card => card.id);
  const moved = (from: number, to: number) => { const next = [...ids]; next.splice(to, 0, ...next.splice(from, 1)); return next; };
  return <section className="home-section up-next" aria-label="Up Next">
    <div className="home-section-head"><h2>Up Next</h2></div>
    <ol className="up-next-list">{cards.map((card, index) => <li key={card.id} className="up-next-row">
      <button className="up-next-open" onClick={() => onOpen(card)}><Cover game={card.game} small /><span>{card.game.name}</span></button>
      <button className="icon-button" aria-label={`Move ${card.game.name} up`} disabled={saving || index === 0} onClick={() => onChange(moved(index, index - 1))}><ArrowUp size={16} /></button>
      <button className="icon-button" aria-label={`Move ${card.game.name} down`} disabled={saving || index === cards.length - 1} onClick={() => onChange(moved(index, index + 1))}><ArrowDown size={16} /></button>
      <button className="icon-button" disabled={saving} aria-label={`Remove ${card.game.name} from Up Next`} onClick={() => onChange(ids.filter(id => id !== card.id))}><X size={16} /></button>
    </li>)}</ol>
  </section>;
}
