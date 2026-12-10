import type { EngineReview, GameDetail, Position } from './types';
import { matchingReview } from './engineReview.ts';

export type PositionSearchSource = {
  gameId: string; decisionPly: number; position: Position; concepts: string[]; flipped: boolean;
};

/** The selected recorded move owns the search, regardless of any board preview. */
export function positionSearchSource(game: Pick<GameDetail, 'id' | 'positions' | 'moves'>,
  selectedPly: number, review: EngineReview | undefined, flipped: boolean, concealed = false): PositionSearchSource | null {
  const decisionPly = selectedPly - 1;
  const position = game.positions[decisionPly];
  if (concealed || !Number.isInteger(decisionPly) || !position || position.phase !== 'middlegame') return null;
  if (!game.moves[decisionPly]) return null;
  const concepts = matchingReview(game.moves[decisionPly], position, review)?.position_concepts ?? position.position_concepts;
  if (!concepts?.length) return null;
  return {gameId: game.id, decisionPly, position: {...position}, concepts: [...concepts], flipped};
}

export function positionSearchUrl(source: PositionSearchSource): string | null {
  if (!source.gameId || !Number.isInteger(source.decisionPly) || source.decisionPly < 0
    || source.position.phase !== 'middlegame' || !source.concepts.length) return null;
  const params = new URLSearchParams({game_id: source.gameId, decision_ply: String(source.decisionPly), fen: source.position.fen});
  return `/api/positions/similar?${params}`;
}
