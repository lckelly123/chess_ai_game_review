"""In-memory datasets for coach investigations, independent of dashboard tables."""

import chess

from ..analytics import ERRORS, GRADED, position_outlook
from ..coach.classification import CLASSIFICATION_VERSION

MOTIFS = ("hanging_piece", "fork", "pin_skewer", "discovered_attack")
CONTEXTS = ("Attack", "Defend", "Improve", "Convert")
PIECES = ("pawn", "knight", "bishop", "rook", "queen", "king")
OUTLOOKS = ("Losing", "Worse", "Equal", "Better", "Winning")
PHASES = ("opening", "middlegame", "endgame")
SHARPNESS = ("Forgiving", "Flexible", "Selective", "Demanding", "Critical")


def rate_counts(categories):
    return {f"{category.lower()}_{suffix}": 0 for category in categories for suffix in ("errors", "moves")}


def empty_summary():
    return {
        "tactical": {f"{motif}_{kind}": 0 for motif in MOTIFS for kind in ("missed", "allowed")},
        "decision_context": {f"{context.lower()}_count": 0 for context in CONTEXTS},
        "piece_comparison": {"counts": {piece: dict.fromkeys(PIECES, 0) for piece in PIECES}},
        "context_outlook": {"counts": {outlook: dict.fromkeys(CONTEXTS, 0) for outlook in OUTLOOKS}},
        "phase": rate_counts(PHASES),
        "sharpness": rate_counts(SHARPNESS),
        "outlook": rate_counts(OUTLOOKS),
    }


def preferred_piece(move):
    if move.get("top_1_bound") != "exact" or (move.get("top_1_depth") or 0) < 1:
        return None
    try:
        board = chess.Board(move["fen_before"])
        best = chess.Move.from_uci(move["top_1_uci"])
        if best not in board.legal_moves:
            return None
        return chess.piece_name(board.piece_type_at(best.from_square))
    except (ValueError, TypeError, KeyError):
        return None


def aggregate_moves(moves):
    """Legacy seven-dataset projection, retained unchanged for coach investigations."""
    groups = {}
    for move in moves:
        key = (move["time_class"], move["time_control_raw"])
        if key not in groups:
            groups[key] = empty_summary()
        summary = groups[key]
        if (move["engine_status"] != "completed" or move["engine_pgn_hash"] != move["pgn_hash"]
                or move["move_quality"] not in GRADED):
            continue
        error = move["move_quality"] in ERRORS
        outlook = position_outlook(move)
        for table, category, supported in (("phase", move["phase_before"], PHASES),
                ("sharpness", move["sharpness_classification"], SHARPNESS), ("outlook", outlook, OUTLOOKS)):
            if category in supported:
                summary[table][f"{category.lower()}_moves"] += 1
                summary[table][f"{category.lower()}_errors"] += int(error)
        # A grade alone never supplies a tactical motif or positional objective.
        if not error or move.get("classification_version") not in (2, 3, CLASSIFICATION_VERSION):
            continue
        category, subcategory = move["coach_error_category"], move["coach_error_subcategory"]
        if category in ("tactical_miss", "tactical_allowed") and subcategory in MOTIFS:
            kind = "missed" if category == "tactical_miss" else "allowed"
            summary["tactical"][f"{subcategory}_{kind}"] += 1
        elif category == "positional":
            # Older positional reviews may lack an objective; their known piece
            # pair still belongs in the heatmap, but no context is invented.
            if subcategory in CONTEXTS:
                summary["decision_context"][f"{subcategory.lower()}_count"] += 1
                if outlook:
                    summary["context_outlook"]["counts"][outlook][subcategory] += 1
            best = preferred_piece(move)
            played = move["piece_moved"]
            if played in PIECES and best in PIECES:
                summary["piece_comparison"]["counts"][played][best] += 1
    return groups
