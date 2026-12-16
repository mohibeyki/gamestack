import { Card } from './api';
import { Cover } from './game';
import './upnext.css';

export function OutNowSection({ cards, onOpen }: { cards: Card[]; onOpen: (card: Card) => void }) {
  if (cards.length === 0) return null;
  return <section className="home-section up-next" aria-label="Out now">
    <div className="home-section-head"><h2>Out now</h2><p className="subheading">Wishlist games released in the last 2 weeks</p></div>
    <ul className="up-next-list">{cards.map(card => <li key={card.id} className="up-next-row">
      <button className="up-next-open" onClick={() => onOpen(card)}><Cover game={card.game} small /><span>{card.game.name}</span></button>
    </li>)}</ul>
  </section>;
}
