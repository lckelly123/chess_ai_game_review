"""Read-only access to the explicitly built position-similarity index."""
import logging
import os
from pathlib import Path

import chess
import psycopg
from fastapi import APIRouter, HTTPException, Query, Request

from .encoding import canonical_fen
from .search import search_index
from .storage import PositionStore

MAX_SIMILAR_POSITIONS = 30
logger = logging.getLogger(__name__)


def create_position_search_router():
    router = APIRouter()

    @router.get("/api/positions/similar")
    def similar_positions(request: Request, fen: str = Query(min_length=1, max_length=200)):
        try:
            query_fen = canonical_fen(fen)
        except ValueError as exc:
            raise HTTPException(422, "Choose a valid standard-chess position to find similar positions.") from exc

        state_dir = Path(os.getenv("POSITIONS_STATE_DIR", "data/position-search"))
        store = PositionStore(request.app.state.db.conninfo)
        try:
            result = search_index(query_fen, state_dir, limit=MAX_SIMILAR_POSITIONS,
                                  include_self=False, identity=store.identity())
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
