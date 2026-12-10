import { useEffect, useRef } from 'react';
import { ChevronLeft, ChevronRight, LoaderCircle } from 'lucide-react';
import Board from './Board';
import type { PositionSearchSession } from './usePositionSearch';
import './practice.css';

export default function Practice({session, onSelect, onRetry}: {
  session: PositionSearchSession | null; onSelect: (index: number) => void; onRetry: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus({preventScroll: true}); }, []);
  const match = session && session.index > 0 ? session.matches[session.index - 1] : undefined;
  const position = match ? {fen: match.fen, last_move: null, check_square: match.check_square} : session?.source.position;
  const turn = position?.fen.split(' ')[1] === 'b' ? 'Black' : 'White';

  return <section className="similarity-practice" aria-labelledby="practice-title">
    <div className="library-heading"><div><h1 id="practice-title" ref={heading} tabIndex={-1}>Practice</h1>
      <p>Explore up to 30 middlegame positions, ranked by concepts (70%) and board structure (30%).</p></div></div>
    {!session || !position ? <div className="library-empty">
      <h2>Choose a position to explore</h2>
      <p>Open a game review and select Find similar positions beneath Position concepts.</p>
      <a className="primary-button" href="#games">Open your game library</a>
    </div> : <div className="similarity-board-column">
      <div className="similarity-position-heading" aria-live="polite" aria-atomic="true">
        <h2>{match ? `Match ${match.rank} of ${session.matches.length}` : 'Original position'}</h2>
        <span>{turn} to move{position.check_square ? ' · Check' : ''}</span>
      </div>
      <Board position={position} flipped={session.source.flipped} showLastMove={false} reducedMotion/>
      <div className="similarity-controls" role="group" aria-label="Browse similar positions">
        <button type="button" className="icon-button" aria-label="Previous position" disabled={session.index === 0}
          onClick={() => onSelect(session.index - 1)}><ChevronLeft size={24} aria-hidden="true"/></button>
        <div className="similarity-score" role="status" aria-atomic="true">
          {match ? <><span>Similarity score</span><strong>{match.score.toLocaleString(undefined, {minimumFractionDigits: 3, maximumFractionDigits: 3})} / 1</strong></>
            : <span>Search reference</span>}
        </div>
        <button type="button" className="icon-button" aria-label="Next position"
          disabled={session.status !== 'ready' || session.index >= session.matches.length}
          onClick={() => onSelect(session.index + 1)}><ChevronRight size={24} aria-hidden="true"/></button>
      </div>
      <div className="similarity-footer">
        <button type="button" className="text-button" disabled={session.index === 0} onClick={() => onSelect(0)}>Original position</button>
        <span>{match ? `Concepts ${match.concept_score.toFixed(3)} · Structure ${match.structure_score.toFixed(3)}` : session.status === 'ready' && session.matches.length > 0
          ? `${session.matches.length} similar ${session.matches.length === 1 ? 'position' : 'positions'}` : ''}</span>
      </div>
      {session.status === 'loading' && <p className="similarity-status" role="status"><LoaderCircle className="spin" size={16} aria-hidden="true"/>Finding similar positions…</p>}
      {session.status === 'error' && <div className="similarity-error" role="alert"><p>{session.error}</p>
        <button type="button" className="text-button" onClick={onRetry}>Try again</button></div>}
      {session.status === 'ready' && session.matches.length === 0 && <p className="similarity-status" role="status">No similar positions found. Try another position from your review.</p>}
    </div>}
  </section>;
}
