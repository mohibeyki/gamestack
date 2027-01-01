import { Link } from 'react-router-dom';
import { Card } from './api';
import { discountLabel, livePrice, shortDay } from './format';
import { Cover } from './game';
import './upnext.css';

const HOME_ON_SALE = 3;

export function OnSaleSection({ cards, onOpen }: { cards: Card[]; onOpen: (card: Card) => void }) {
  const picks = cards.flatMap(card => {
    const price = card.price && livePrice(card.price);
    return price?.on_sale ? [{ card, price }] : [];
  }).slice(0, HOME_ON_SALE);
  if (picks.length === 0) return null;
  return <section className="home-section up-next" aria-label="On sale">
    <div className="home-section-head"><h2>On sale</h2><p className="subheading">Wishlist games with a good price on Steam</p></div>
    <ul className="up-next-list">{picks.map(({ card, price }) => <li key={card.id} className="up-next-row">
      <button className="up-next-open" onClick={() => onOpen(card)}><Cover game={card.game} small />
        <span className="on-sale-pick"><span>{card.game.name}</span>
          <small>{price.discount_pct > 0 && <b>{discountLabel(price.discount_pct)}</b>}<span>{price.final}</span>
            {price.ends_at && <span>Ends {shortDay(price.ends_at)}</span>}</small></span></button>
    </li>)}</ul>
    <Link className="section-link" to="/library?show=on-sale">See all</Link>
  </section>;
}
