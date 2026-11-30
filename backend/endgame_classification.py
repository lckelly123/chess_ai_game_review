"""Phase 1 material types for a single pre-move endgame position.

Adapted from piece_endgame and queen_rook_endgame in Lichess puzzler at
8e24b6d5e2b9618e41581a327926e4ac67c610a2 (AGPL-3.0).
See tactics/lichess/cook.py and tactics/lichess/LICENSE for the bundled source.
Unlike the puzzle tagger, this checks one board, gated by its saved game phase.
"""

import chess

ENDGAME_MIGRATION = "lichess_endgame_types_v1"


def classify_endgame(board: chess.Board, phase: str) -> str | None:
    """Return a material type, 'other' for unmatched endgames, or None otherwise."""
    if phase != "endgame":
        return None
    pieces = {piece.piece_type for piece in board.piece_map().values()}
    for piece_type in (chess.PAWN, chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT):
        if piece_type in pieces and pieces <= {chess.KING, chess.PAWN, piece_type}:
            return chess.piece_name(piece_type)
    # Preserve Lichess's exactly-one-queen rule, including asymmetric material.
    if (board.queens.bit_count() == 1 and board.rooks
            and pieces <= {chess.KING, chess.PAWN, chess.QUEEN, chess.ROOK}):
        return "queen_rook"
    return "other"
