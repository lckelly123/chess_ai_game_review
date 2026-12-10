"""Read-only access to the explicitly built position-similarity index."""
import logging
import os
from pathlib import Path

import chess
import psycopg
from fastapi import APIRouter, HTTPException, Query, Request

from .encoding import canonical_fen
from .relevance import search_relevant_positions, valid_target_concepts
from .storage import PositionStore

MAX_SIMILAR_POSITIONS = 30
logger = logging.getLogger(__name__)


def create_position_search_router():
    router = APIRouter()

    @router.get("/api/positions/similar")
    def similar_positions(request: Request, fen: str = Query(min_length=1, max_length=200),
                          game_id: str = Query(min_length=1, max_length=256), decision_ply: int = Query(ge=0)):
        try:
            query_fen = canonical_fen(fen)
        except ValueError as exc:
            raise HTTPException(422, "Choose a valid standard-chess position to find similar positions.") from exc

        state_dir = Path(os.getenv("POSITIONS_STATE_DIR", "data/position-search"))
        try:
            source = request.app.state.db.position_search_source(game_id, decision_ply)
            if (not source or source["phase_before"] != "middlegame"
                    or not valid_target_concepts(source["position_concepts"])):
                raise HTTPException(409, "Select an original middlegame position with saved concepts to find similar positions.")
            if canonical_fen(source["fen_before"]) != query_fen:
                raise HTTPException(409, "The original game position has changed. Reload the game and try again.")
            store = PositionStore(request.app.state.db.conninfo)
            result = search_relevant_positions(store, query_fen, source["position_concepts"], state_dir,
                                               limit=MAX_SIMILAR_POSITIONS)
        except psycopg.Error as exc:
            raise HTTPException(503, "The position database is unavailable. Please try again shortly.") from exc
        except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
            # Index diagnostics can include local paths; keep them out of responses.
            logger.warning("Position similarity index unavailable (%s)", type(exc).__name__)
            raise HTTPException(503, "Position search is unavailable. Build or rebuild the similarity index, then try again.") from exc

        matches = []
        for match in result["results"][:MAX_SIMILAR_POSITIONS]:
            board = chess.Board(match["fen"])
            king = board.king(board.turn) if board.is_check() else None
            matches.append({**match, "check_square": chess.square_name(king) if king is not None else None})
        return {**result, "results": matches}

    return router
