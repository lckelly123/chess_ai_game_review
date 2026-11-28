"""Deterministic snapshot projection and read-only search. No engine/model calls."""

import json

import chess
from langsmith import traceable

from ..analytics import ERRORS, GRADED, aggregate_moves, position_outlook, preferred_piece
from ..coach.classification import CLASSIFICATION_VERSION
from .contracts import SearchFilters

DEFINITIONS = {
    "tactical": "Counts of classified errors by missed/allowed tactic and motif.",
    "decision_context": "Counts of positional errors by Attack, Defend, Improve, Convert; not all decision opportunities.",
    "piece_comparison": "Positional-error counts: rows are played pieces; columns are pieces in the engine's top-ranked move.",
    "context_outlook": "Positional-error counts by objective and pre-move outlook. The UI groups Worse with Losing, Better with Winning.",
    "phase": "Errors / reliably graded player moves in each phase. Opening, middlegame, endgame are stored board-derived phases.",
    "sharpness": "Errors / graded moves with known sharpness. Sensitivity to gaps among the top five engine evaluations, not human difficulty. Forgiving <=20, Flexible <=40, Selective <=60, Demanding <=80, Critical >80 on the 0–100 scale.",
    "outlook": "Errors / graded moves with reliable pre-move outlook. Player-relative CP: Losing <-300, Worse -300 to <-50, Equal -50 to 50, Better >50 to 300, Winning >300. Forced mates map to Losing/Winning.",
    "eligibility": "Errors pool Inaccuracy, Mistake, Blunder; other reliably graded moves supply rate denominators. Uncertain, incomplete, and stale-PGN evidence is excluded. Missing sharpness/outlook is excluded only from its corresponding rate.",
    "scores": "All search-result evaluations are from the analyzed player's perspective. cp and signed mate distances are distinct; positive favors the player. Unreliable/bounded scores are null. Top moves retain engine rank order. Coaching candidates are a separate saved list.",
}


def eligible(row):
    return (row["engine_status"] == "completed" and row["engine_pgn_hash"] == row["pgn_hash"]
            and row["move_quality"] in GRADED)


def reviewed(record):
    review = record["review"]
    return bool(review["understand_the_position"] and review["played_move_explanation"])


def classification(row):
    if row.get("classification_version") in (2, 3, CLASSIFICATION_VERSION):
        category, subcategory = row.get("coach_error_category"), row.get("coach_error_subcategory")
        if category in ("tactical_miss", "tactical_allowed") and subcategory in (
                "hanging_piece", "fork", "pin_skewer", "discovered_attack"):
            return {"kind": "tactical", "direction": "missed" if category == "tactical_miss" else "allowed", "motif": subcategory}
        if category == "positional":
            return {"kind": "positional", "objective": subcategory if subcategory in ("Attack", "Defend", "Improve", "Convert") else None}
    return {"kind": "unclassified"}


def decision(row):
    # Board data is used only by the serializer. Never put it in the tool output.
    board = chess.Board(row["fen_before"])

    def san(uci):
        try:
            move = chess.Move.from_uci(uci)
            return board.san(move) if move in board.legal_moves else None
        except (ValueError, TypeError):
            return None

    def engine_move(prefix, uci, played=False):
        name = row["san"] if played else san(uci)
        score = {"cp": None, "mate": None}
        if row.get(f"{prefix}_bound") == "exact" and (row.get(f"{prefix}_depth") or 0) > 0:
            sign = 1 if row["color"] == "white" else -1
            score = {key: row.get(f"{prefix}_{key}") * sign if row.get(f"{prefix}_{key}") is not None else None
                     for key in ("cp", "mate")}
        return {"san": name, "score": score}

    candidates = []
    for candidate in row.get("coach_candidate_moves") or []:
        candidates.append({"san": san(candidate.get("uci")), "explanation": candidate.get("reason")})
    return {
        "game_id": row["game_id"], "move_number": row["move_number"],
        "player_color": row["color"], "time_class": row["time_class"],
        "classifications": {"piece_moved": row["piece_moved"], "preferred_piece": preferred_piece(row),
            "phase": row["phase_before"], "sharpness": row["sharpness_classification"],
            "outlook": position_outlook(row), "error_classification": classification(row)},
        "review": {"position_overview": row.get("coach_position_overview"),
            "understand_the_position": row.get("coach_position_explanation"),
            "played_move_explanation": row.get("coach_move_explanation"), "candidate_moves": candidates},
        "engine_summary": {"played_move": engine_move("played", row["uci"], True),
            "top_moves": [engine_move(f"top_{i}", row[f"top_{i}_uci"])
                          for i in range(1, 6) if row.get(f"top_{i}_uci")]},
    }


def make_snapshot(scope, rows, games, prompt):
    groups = aggregate_moves(rows)
    records = [decision(row) for row in rows if eligible(row) and row["move_quality"] in ERRORS]
    return {"scope": scope, "definitions": DEFINITIONS, "prompt": prompt,
            "analytics": [{"time_class": speed, "time_control_raw": control, **data}
                          for (speed, control), data in sorted(groups.items())],
            "records": records, "source_games": games,
            # Display-only labels stay outside model inputs and search results.
            "game_labels": {game["game_id"]: {"opponent": game["black_username"] if game["white_username"].lower() == scope["username"] else game["white_username"],
                "ended_at": game["ended_at"]} for game in games},
            "coverage": {"games": len(games), "graded_moves": sum(eligible(row) for row in rows),
                         "errors": len(records), "reviewed_errors": sum(reviewed(record) for record in records)}}


def matches(record, filters):
    tags = record["classifications"]
    for name, field in (("pieces_moved", "piece_moved"), ("preferred_pieces", "preferred_piece"),
                        ("phases", "phase"), ("sharpness", "sharpness"), ("outlooks", "outlook")):
        values = getattr(filters, name)
        if values and tags[field] not in values:
            return False
    if not filters.classifications:
        return True
    label = tags["error_classification"]
    for branch in filters.classifications:
        if label["kind"] != branch.kind:
            continue
        if branch.kind == "unclassified":
            return True
        if branch.kind == "positional" and (not branch.objectives or label["objective"] in branch.objectives):
            return True
        if branch.kind == "tactical" and (not branch.directions or label["direction"] in branch.directions) and (
                not branch.motifs or label["motif"] in branch.motifs):
            return True
    return False


def search_tool(records, max_chars):
    # Only filters/results are traced, not the whole frozen corpus on every call.
    @traceable(name="search_mistakes", run_type="tool")
    def search_mistakes(**arguments):
        filters = SearchFilters.model_validate(arguments)
        results = [record for record in records if matches(record, filters)]
        result = {"total_matches": len(results), "results": results}
        if len(json.dumps(result, ensure_ascii=False)) > max_chars:
            return {"error": "query_too_broad", "total_matches": len(results),
                    "message": "The complete reviews exceed the response budget. Narrow the filters. No matching records were returned."}
        return result
    return search_mistakes
