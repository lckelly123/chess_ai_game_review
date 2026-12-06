"""Phase performance from complete saved timelines; no engine or model requests.

Each move keeps its original game's volatility weight before category filtering.
"""

from collections import defaultdict

from .game_statistics import accuracy_contributions, accuracy_totals, evaluation_cp, position_evaluation

PERFORMANCE_TABLES = ("opening", "middlegame", "endgame")
ENDGAME_TYPES = ("pawn", "single_rook", "double_rook", "bishop", "knight", "queen", "mixed_material")
PILLARS = [
    {"id": "pawn_structures", "label": "Pawn Structures", "concepts": [
        {"id": key, "label": label} for key, label in (
            ("pawn_structure", "Pawn structure"), ("pawn_weakness", "Pawn weaknesses"),
            ("pawn_break", "Pawn breaks"), ("pawn_tension", "Pawn tension"),
            ("pawn_piece_relationship", "Pawn–piece relationships"), ("passed_pawn", "Passed pawns"))]},
    {"id": "piece_play", "label": "Effective Piece Play", "concepts": [
        {"id": key, "label": label} for key, label in (
            ("knight_play", "Knight play"), ("bishop_play", "Bishop play"), ("rook_play", "Rook play"),
            ("queen_play", "Queen play"), ("piece_coordination", "Piece coordination"))]},
    {"id": "tactical_play", "label": "Tactical Play", "concepts": [
        {"id": key, "label": label} for key, label in (
            ("immediate_tactic", "Immediate tactics"), ("tactical_combination", "Tactical combinations"),
            ("underlying_tactic", "Underlying tactical ideas"), ("tactical_threat", "Tactical threats"))]},
    {"id": "attacking", "label": "Attacking", "concepts": [
        {"id": key, "label": label} for key, label in (
            ("attack_preparation", "Attack preparation"), ("attack_execution", "Attack execution"))]},
    {"id": "defending", "label": "Defending", "concepts": [
        {"id": key, "label": label} for key, label in (
            ("king_defense", "King defense"), ("positional_defense", "Positional defense"),
            ("counterplay", "Counterplay"))]},
    {"id": "converting", "label": "Converting Winning Positions", "concepts": [
        {"id": key, "label": label} for key, label in (
            ("conversion_attack", "Conversion through attack"),
            ("conversion_simplification", "Conversion through simplification"),
            ("conversion_positional", "Positional conversion"))]},
]
CONCEPT_PILLARS = {concept["id"]: pillar["id"] for pillar in PILLARS for concept in pillar["concepts"]}
DIMENSIONS = {"opening": ("opening_family",), "middlegame": ("category_type", "category_id"),
              "endgame": ("endgame_type", "position_outlook")}


def endgame_material(move):
    """Classify each pre-move board; asymmetric material uses the larger rook count."""
    if move["phase_before"] != "endgame":
        return None
    counts = move["piece_counts_before"]
    pieces = {piece for side in counts.values() for piece, count in side.items() if count}
    for piece in ("pawn", "bishop", "knight", "queen"):
        if piece in pieces and pieces <= {"king", "pawn", piece}:
            return piece
    if "rook" in pieces and pieces <= {"king", "pawn", "rook"}:
        rooks = max(side.get("rook", 0) for side in counts.values())
        if rooks in (1, 2):
            return "single_rook" if rooks == 1 else "double_rook"
    return "mixed_material"


def stored_contributions(moves):
    """Same inputs as game accuracy: exact root scores and the saved final board.

    Missing, stale or partial timelines contribute nothing. A separately searched
    played-move score cannot replace the next board's root evaluation.
    """
    if len(moves) < 2:
        return []
    timeline = []
    for ply, move in enumerate(moves):
        if (move["decision_ply"] != ply or move["engine_status"] != "completed"
                or move["engine_pgn_hash"] != move["pgn_hash"]
                or (ply and moves[ply - 1]["fen_after"] != move["fen_before"])):
            return []
        sign = 1 if move["color"] == "white" else -1
        point = position_evaluation({"perspective": move["color"].title(), "top_moves": [{
            "depth": move["top_1_depth"], "score": {
                "bound": move["top_1_bound"],
                "cp": move["top_1_cp"] * sign if move["top_1_cp"] is not None else None,
                "mate": move["top_1_mate"] * sign if move["top_1_mate"] is not None else None,
            }}]}, ply, move["fen_before"])
        if point is None:
            return []
        timeline.append(point)
    final = moves[-1].get("engine_final_position") or {}
    if (final.get("status") not in ("evaluated", "terminal") or final.get("ply") != len(moves)
            or final.get("fen") != moves[-1]["fen_after"]
            or (final.get("cp") is None and final.get("mate_winner") not in ("white", "black"))):
        return []
    timeline.append(final)
    return accuracy_contributions([evaluation_cp(point) for point in timeline], moves[0]["color"])


def performance_decisions(moves, username):
    """Yield player decisions and original weights from complete saved timelines."""
    games = defaultdict(list)
    for move in moves:
        games[move["game_id"]].append(move)
    for game_moves in games.values():
        game_moves.sort(key=lambda move: move["decision_ply"])
        for move, (color, accuracy, weight) in zip(game_moves, stored_contributions(game_moves)):
            if move[f"{color}_username"].lower() == username:
                yield move, accuracy, weight


def performance_categories(move, outlook):
    """The dashboard and coach share phase gates and overlapping memberships."""
    phase = move["phase_before"]
    if phase == "opening":
        return [(move["opening_family"] or "Unclassified opening",)]
    if phase == "middlegame":
        concepts = set(move.get("position_concepts") or ()) & CONCEPT_PILLARS.keys()
        return ([("subconcept", concept) for concept in sorted(concepts)]
                + [("pillar", pillar) for pillar in sorted({CONCEPT_PILLARS[c] for c in concepts})])
    if phase == "endgame":
        band = outlook(move)
        if band:
            return [(endgame_material(move), band)]
    return []


def aggregate_decisions(decisions, outlook):
    """Return per-control category rows; count a move at most once per category."""
    groups = {}
    for move, accuracy, weight in decisions:
        scope = (move["time_class"], move["time_control_raw"])
        group = groups.setdefault(scope, {table: {} for table in PERFORMANCE_TABLES})
        for key in performance_categories(move, outlook):
            bucket = group[move["phase_before"]].setdefault(key, {"values": [], "errors": 0, "games": set()})
            bucket["values"].append((accuracy, weight))
            bucket["errors"] += move["move_quality"] in ("Inaccuracy", "Mistake", "Blunder")
            bucket["games"].add(move["game_id"])
    return {scope: {table: [dict(zip(DIMENSIONS[table], key), **accuracy_totals(bucket["values"]),
                        error_count=bucket["errors"], game_count=len(bucket["games"]))
                    for key, bucket in sorted(group[table].items())]
                for table in PERFORMANCE_TABLES} for scope, group in groups.items()}


def aggregate_performance(moves, username, outlook):
    return aggregate_decisions(performance_decisions(moves, username), outlook)
