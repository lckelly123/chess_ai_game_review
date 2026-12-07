"""Versioned batch adapter of CSSLab's encoder; see PROVENANCE.md.

Keep distance suffixes as literal tokens for this repository-compatible baseline.
This is NOT an implementation of the paper's numeric payload weighting.
"""
import chess

ENCODER_VERSION = "csslab-safe-v1"
UPSTREAM_REVISION = "4f1794a03207641e11f100e06794a350d2c53e4c"


def canonical_fen(fen: str) -> str:
    if not isinstance(fen, str) or len(fen.split()) != 6:
        raise ValueError("Expected a full six-field standard-chess FEN")
    board = chess.Board(fen)
    if not board.is_valid():
        raise ValueError(f"Invalid standard-chess position (status {board.status()})")
    board.halfmove_clock = 0
    board.fullmove_number = 1
    return board.fen(en_passant="legal")


def encode(fen: str) -> dict:
    board = chess.Board(canonical_fen(fen))
    pieces = board.piece_map()
    base = [piece.symbol() + chess.square_name(square) for square, piece in pieces.items()]
    reachable, attacking, defending, rays = [], [], [], []

    for color in (chess.WHITE, chess.BLACK):
        side = board.copy(stack=False)
        side.turn = color
        # EP is available only to the actual side to move.
        if color != board.turn:
            side.ep_square = None
        for move in side.legal_moves:
            source, target = move.from_square, move.to_square
            piece = pieces[source].symbol()
            square = chess.square_name(target)
            if side.is_en_passant(move):
                victim = chess.Piece(chess.PAWN, not color).symbol()
                attacking.append(piece + ">" + victim + square)
            elif target in pieces:
                attacking.append(piece + ">" + pieces[target].symbol() + square)
            else:
                weight = 1 - (7.0 / 64.0) * chess.square_distance(source, target)
                reachable.append(piece + square + "|" + str(weight))

    # Preserve CSSLab's counterfactual-pawn defense and empty-board ray rules.
    # Copies prevent one piece's temporary substitution affecting another.
    for target, target_piece in pieces.items():
        square = chess.square_name(target)
        defense_board = board.copy(stack=False)
        defense_board.turn = target_piece.color
        defense_board.ep_square = None
        defense_board.set_piece_at(target, chess.Piece(chess.PAWN, not target_piece.color))
        for move in defense_board.legal_moves:
            if move.to_square == target:
                defending.append(pieces[move.from_square].symbol() + "<" + target_piece.symbol() + square)

        ray_board = chess.Board(None)
        ray_board.turn = target_piece.color
        ray_board.set_piece_at(target, target_piece)
        for move in ray_board.legal_moves:
            victim = pieces.get(move.to_square)
            if victim and victim.color != target_piece.color:
                rays.append(target_piece.symbol() + "=" + victim.symbol() + chess.square_name(move.to_square))

    return {"version": ENCODER_VERSION, "tokens": base + reachable + attacking + defending + rays}


def feature_tokens(features: dict) -> list[str]:
    if not isinstance(features, dict) or features.get("version") != ENCODER_VERSION:
        raise ValueError("Feature version mismatch; regenerate features before building the index")
    tokens = features.get("tokens")
    if not isinstance(tokens, list) or not tokens or any(not isinstance(t, str) or not t for t in tokens):
        raise ValueError("Malformed feature tokens")
    return tokens
