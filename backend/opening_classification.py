"""Local opening names using Lichess's position-based OpeningDb search.

Ported from scalachess (MIT); see openings/lichess/scalachess-LICENSE.
The pinned CC0 opening tables and source revisions are documented alongside it.
"""

import csv
import io
from functools import cache
from itertools import islice
from pathlib import Path

import chess
import chess.pgn

SEARCH_MAX_PLIES = 40
SEARCH_MIN_PIECES = 20
OPENING_MIGRATION = "lichess_opening_names_v1"
DATA_DIRECTORY = Path(__file__).with_name("openings") / "lichess"


def opening_family(name: str | None) -> str | None:
    """The pinned dataset separates a family from its variations with a colon."""
    return name.partition(":")[0].strip() or None if name else None


@cache
def _opening_names() -> dict[str, str]:
    """Build the shared position index once per process, without network access."""
    names = {}
    for volume in "abcde":
        with (DATA_DIRECTORY / f"{volume}.tsv").open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source, delimiter="\t"):
                game = chess.pgn.read_game(io.StringIO(row["pgn"]))
                if game is None or game.errors:
                    raise ValueError(f"Invalid bundled opening: {row['name']}")
                position = game.end().board().epd(en_passant="legal")
                if position in names:
                    raise ValueError(f"Duplicate bundled opening position: {row['name']}")
                names[position] = row["name"]
    return names


def classify_opening(game: chess.pgn.Game) -> str | None:
    """Return the last named position in a standard-start game's first 40 plies.

    Position keys preserve turn, castling and legal en passant, but omit clocks.
    As in OpeningDb.search, positions with fewer than 20 pieces end the search.
    Custom starting positions cannot establish the game's opening history.
    """
    board = game.board()
    if (game.errors or game.headers.get("Variant", "Standard") not in ("Standard", "Chess")
            or board.fen() != chess.STARTING_FEN):
        return None
    names = _opening_names()
    opening = None
    for move in islice(game.mainline_moves(), SEARCH_MAX_PLIES):
        # Null moves in analysis PGNs are not legal recorded game moves.
        if not move or not board.is_legal(move):
            return None
        board.push(move)
        if board.occupied.bit_count() < SEARCH_MIN_PIECES:
            break
        opening = names.get(board.epd(en_passant="legal"), opening)
    return opening
