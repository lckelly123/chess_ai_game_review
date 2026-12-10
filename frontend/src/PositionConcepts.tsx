import { useId } from 'react';
import type { EndgameType, GameAnalysisSummary, Move, Position } from './types';

const conceptLabels: Record<string, string> = {
  pawn_structure: 'Pawn structure', pawn_weakness: 'Pawn weaknesses', pawn_break: 'Pawn break',
  pawn_tension: 'Pawn tension', pawn_piece_relationship: 'Pawn–piece relationship', passed_pawn: 'Passed pawn',
  knight_play: 'Knight play', bishop_play: 'Bishop play', rook_play: 'Rook play', queen_play: 'Queen play',
  piece_coordination: 'Piece coordination', immediate_tactic: 'Immediate tactic',
  tactical_combination: 'Tactical combination', underlying_tactic: 'Underlying tactic', tactical_threat: 'Tactical threat',
  attack_preparation: 'Attack preparation', attack_execution: 'Attack execution', king_defense: 'King defense',
  positional_defense: 'Positional defense', counterplay: 'Counterplay', conversion_attack: 'Conversion through attack',
  conversion_simplification: 'Conversion through simplification', conversion_positional: 'Positional conversion',
};

const endgameLabels: Record<EndgameType, string> = {
  pawn: 'Pawn endgame', queen: 'Queen endgame', rook: 'Rook endgame',
  bishop: 'Bishop endgame', knight: 'Knight endgame', queen_rook: 'Queen and rook endgame', other: 'Other endgame',
};

export default function PositionConcepts({concepts, move, phase, endgameType, concealed, status, canFindSimilar, onFindSimilar}: {
  concepts?: string[] | null; move?: Move; phase?: Position['phase']; concealed: boolean;
  endgameType?: EndgameType | null;
  status?: GameAnalysisSummary['concept_status'];
  canFindSimilar: boolean;
  onFindSimilar: () => void;
}) {
  const id = useId();
  const endgame = phase === 'endgame';
  const eligible = !!move && (phase === 'middlegame' || endgame);
  const visible = eligible && !concealed;
  const endgameLabel = endgame && endgameType ? endgameLabels[endgameType] : undefined;
  const message = !move ? endgame ? 'Select a move to view its endgame type.' : 'Select a move to view its concepts.'
    : !eligible ? 'Concepts are classified for middlegame positions.'
    : concealed ? endgame ? 'Finish this practice to reveal the endgame type.' : 'Finish this practice to reveal the concepts.'
    : endgame ? 'Endgame type unavailable.'
    : concepts?.length === 0 ? 'No priority concepts identified.'
    : status === 'paused' ? 'Start classification from the game library.'
    : status === 'failed' ? 'Classification paused. Resume it from the game library.'
    : status === 'queued' || status === 'running' ? 'Waiting for classification…'
    : 'Not classified yet.';

  return <section className="position-concepts" aria-labelledby={`${id}-title`}>
    <h3 id={`${id}-title`}>{endgame ? 'Endgame type' : 'Position concepts'}</h3>
    {move && <p className="concept-position">Before {move.number}{move.color === 'white' ? '.' : '…'} {move.san}</p>}
    {visible && endgameLabel ? <p className="endgame-type">{endgameLabel}</p>
    : visible && !endgame && concepts && concepts.length > 0 ? <ol className="concept-list" aria-label="Concepts in order of relevance">
      {concepts.map(concept => <li key={concept}>{conceptLabels[concept] ?? concept.replaceAll('_', ' ')}</li>)}
    </ol> : <p className="concept-placeholder">{message}</p>}
    <button type="button" className="find-similar-button" disabled={!canFindSimilar}
      title={canFindSimilar ? 'Find matches for this original game position' : 'Requires saved concepts for the original middlegame position'}
      onClick={onFindSimilar}>Find similar positions</button>
  </section>;
}
