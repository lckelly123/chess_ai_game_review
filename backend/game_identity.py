"""Analysis identity follows the chess game, not its provider's PGN formatting."""

import hashlib
import json
from functools import lru_cache

from .chess_games import parse_game


def parsed_game_fingerprint(game, revision: int = 0) -> str:
    # Result affects claimed-draw evaluation of the final board. Full FEN keeps
    # turn, castling, en passant and counters; ordered moves keep repetition.
    identity = ["chess-game-v1", game.board().fen(),
                [move.uci() for move in game.mainline_moves()],
                game.headers.get("Result", "*"), revision]
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


@lru_cache(maxsize=256)
def pgn_fingerprint(pgn: str, revision: int = 0) -> str:
    return parsed_game_fingerprint(parse_game(pgn), revision)


def legacy_pgn_fingerprint(pgn: str, revision: int = 0) -> str:
    """Only for upgrading existing identities without invalidating saved work."""
    source = pgn if not revision else f"{pgn}\nanalysis-reset:{revision}"
    return hashlib.sha256(source.encode()).hexdigest()
