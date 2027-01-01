import { Card } from './api';
import { discountLabel, shortDay } from './format';
import { Cover } from './game';
import './upnext.css';

export function OnSaleSection({ cards, onOpen }: { cards: Card[]; onOpen: (card: Card) => void }) {
  if (cards.length === 0) return null;
  return <section className="home-section up-next" aria-label="On sale">
    <div className="home-section-head"><h2>On sale</h2><p className="subheading">Wishlist games with a good price on Steam</p></div>
    <ul className="up-next-list">{cards.map(card => <li key={card.id} className="up-next-row">
      <button className="up-next-open" onClick={() => onOpen(card)}><Cover game={card.game} small />
        <span className="on-sale-pick"><span>{card.game.name}</span>
          {card.price && <small>{card.price.discount_pct > 0 && <b>{discountLabel(card.price.discount_pct)}</b>}<span>{card.price.final}</span>
            {card.price.ends_at && <span>Ends {shortDay(card.price.ends_at)}</span>}</small>}</span></button>
    </li>)}</ul>
  </section>;
}
