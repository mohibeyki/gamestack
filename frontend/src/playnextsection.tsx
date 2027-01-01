import { Link } from 'react-router-dom';
import { Card, PlayNextOption } from './api';
import { Cover } from './game';
import { keepHours } from './playnext';
import './upnext.css';

export function PlayNextSection({ picks, onOpen }: { picks: { option: PlayNextOption; card: Card }[]; onOpen: (card: Card) => void }) {
  if (picks.length === 0) return null;
  return <section className="home-section up-next" aria-label="What to play next">
    <div className="home-section-head"><h2>What to play next</h2><p className="subheading">From your library, each for a different reason</p></div>
    <ul className="up-next-list">{picks.map(({ option, card }) => <li key={card.id} className="up-next-row">
      <button className="up-next-open" onClick={() => onOpen(card)}><Cover game={card.game} small />
        <span className="playnext-pick"><span>{option.name}</span><small>{keepHours(option.reason)}</small></span></button>
    </li>)}</ul>
    <Link className="playnext-link" to="/play-next">More options</Link>
  </section>;
}
