import { useId } from 'react';
import type { GameAnalysisSummary, Move, Position } from './types';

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

export default function PositionConcepts({concepts, move, phase, concealed, status}: {
  concepts?: string[] | null; move?: Move; phase?: Position['phase']; concealed: boolean;
  status?: GameAnalysisSummary['concept_status'];
}) {
  const id = useId();
  const eligible = !!move && phase === 'middlegame';
  const visible = eligible && !concealed && concepts != null;
  const message = !move ? 'Select a move to view its concepts.'
    : !eligible ? 'Concepts are classified for middlegame positions.'
    : concealed ? 'Finish this practice to reveal the concepts.'
    : concepts?.length === 0 ? 'No priority concepts identified.'
    : status === 'paused' ? 'Automatic classification is paused.'
    : status === 'failed' ? 'Classification paused. Resume it from the game library.'
    : status === 'queued' || status === 'running' ? 'Waiting for classification…'
    : 'Not classified yet.';

  return <section className="position-concepts" aria-labelledby={`${id}-title`}>
    <h3 id={`${id}-title`}>Position concepts</h3>
    {move && <p className="concept-position">Before {move.number}{move.color === 'white' ? '.' : '…'} {move.san}</p>}
    {visible && concepts.length > 0 ? <ol className="concept-list" aria-label="Concepts in order of relevance">
      {concepts.map(concept => <li key={concept}>{conceptLabels[concept] ?? concept.replaceAll('_', ' ')}</li>)}
    </ol> : <p className="concept-placeholder">{message}</p>}
  </section>;
}
