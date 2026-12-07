"""Deterministic snapshot projection and read-only search. No engine/model calls."""

import chess
from langsmith import traceable

from ..analytics import ERRORS, GRADED, position_outlook
from ..game_statistics import accuracy_from_totals
from ..performance import (DIMENSIONS, PERFORMANCE_TABLES, PILLARS, aggregate_decisions,
                           performance_categories, performance_decisions)
from .contracts import SearchFilters

CONTRACT_VERSION = 2

DEFINITIONS = {
    "opening": "Accuracy by opening family, using opening decisions only. Unclassified opening means no known family.",
    "middlegame": "Accuracy by pillar and concept, using labeled middlegame decisions. Labels describe positional demands, not error causes. Categories overlap; never sum concept rows to calculate a pillar or overall coverage.",
    "endgame": "Accuracy by pre-move material and player-relative outlook. Single/double rook uses the largest rook count on either side; other combinations are mixed_material. These are dashboard material categories, not replay endgame labels.",
    "accuracy": "0–100 game-accuracy metric, not percent correct. Uses original full-game volatility weights and a harmonic component. Selected time controls merge accumulators before calculating accuracy. Missing rows mean no data, not zero accuracy.",
    "counts": "move_count counts contributing decisions; error_count counts Inaccuracy/Mistake/Blunder among them; game_count counts distinct contributing games. Counts across overlapping categories are not independent evidence.",
    "outlook": "Pre-move player-relative CP: Losing <-300, Worse -300 to <-50, Equal -50 to 50, Better >50 to 300, Winning >300. Forced mates map to Losing/Winning. Available in statistics and records, not as a search filter.",
    "eligibility": "Performance requires complete, exact, current-PGN timelines including both players and the final board. Search uses only reliably graded player decisions from those timelines. Accuracy may include uncertain/ungraded decisions; coverage reports that gap. Middlegames without concept labels have no category row but graded decisions remain searchable without a category filter.",
    "error": "yes selects Inaccuracy/Mistake/Blunder; no selects Best/Excellent/Good; either includes both. Uncertain/ungraded decisions are never search results. A successful grade establishes move quality, not why the move worked.",
    "scores": "All search-result evaluations are from the analyzed player's perspective. cp and signed mate distances are distinct; positive favors the player. Unreliable/bounded scores are null. Top moves retain engine rank order. Coaching candidates are a separate saved list.",
}


def eligible(row):
    return (row["engine_status"] == "completed" and row["engine_pgn_hash"] == row["pgn_hash"]
            and row["move_quality"] in GRADED)


def reviewed(record):
    review = record["review"]
    return has_explanations(review["understand_the_position"], review["played_move_explanation"])


def takeaway_evidence(record):
    return record["categories"]["phase"] == "middlegame" and record["is_error"] and reviewed(record)


def has_explanations(position, move):
    return bool((position or "").strip() and (move or "").strip())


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
    phase = row["phase_before"]
    categories = performance_categories(row, position_outlook)
    return {
        "game_id": row["game_id"], "move_number": row["move_number"],
        "player_color": row["color"], "time_class": row["time_class"],
        "is_error": row["move_quality"] in ERRORS,
        "categories": {"phase": phase,
            "opening_family": categories[0][0] if phase == "opening" and categories else None,
            "middlegame_categories": [key[1] for key in categories] if phase == "middlegame" else [],
            "endgame_material": categories[0][0] if phase == "endgame" and categories else None,
            "outlook": position_outlook(row)},
        "review": {"position_overview": row.get("coach_position_overview"),
            "understand_the_position": row.get("coach_position_explanation"),
            "played_move_explanation": row.get("coach_move_explanation"), "candidate_moves": candidates},
        "engine_summary": {"played_move": engine_move("played", row["uci"], True),
            "top_moves": [engine_move(f"top_{i}", row[f"top_{i}_uci"])
                          for i in range(1, 6) if row.get(f"top_{i}_uci")]},
    }


def scoped_statistics(groups):
    """Merge disjoint controls before calculating accuracy, as the dashboard does."""
    result = {}
    totals = ("weighted_accuracy_sum", "weight_sum", "inverse_accuracy_sum",
              "move_count", "error_count", "game_count")
    for table in PERFORMANCE_TABLES:
        merged = {}
        for _, group in sorted(groups.items()):
            for row in group[table]:
                key = tuple(row[name] for name in DIMENSIONS[table])
                bucket = merged.setdefault(key, dict.fromkeys(totals, 0))
                for field in totals:
                    bucket[field] += row[field]
        result[table] = [dict(zip(DIMENSIONS[table], key), accuracy=accuracy_from_totals(row),
                             **{field: row[field] for field in ("move_count", "error_count", "game_count")})
                         for key, row in sorted(merged.items())]
    return result


def make_snapshot(scope, rows, games, prompt):
    decisions = list(performance_decisions(rows, scope["username"]))
    records = [decision(row) for row, _, _ in decisions if eligible(row)]
    selected = [row for row in rows if row[f'{row["color"]}_username'].lower() == scope["username"]]
    return {"contract_version": CONTRACT_VERSION, "scope": scope, "definitions": DEFINITIONS, "prompt": prompt,
            "pillars": PILLARS,
            "analytics": scoped_statistics(aggregate_decisions(decisions, position_outlook)),
            "records": records, "source_games": games,
            # Display-only labels stay outside model inputs and search results.
            "game_labels": {game["game_id"]: {"opponent": game["black_username"] if game["white_username"].lower() == scope["username"] else game["white_username"],
                "ended_at": game["ended_at"]} for game in games},
            "coverage": {"games": len(games), "graded_moves": sum(eligible(row) for row in selected),
                "performance_games": len({row["game_id"] for row, _, _ in decisions}),
                "performance_moves": len(decisions), "searchable_moves": len(records),
                "ungraded_performance_moves": len(decisions) - len(records),
                "middlegame_moves": sum(row["phase_before"] == "middlegame" for row, _, _ in decisions),
                "classified_middlegame_moves": sum(row["phase_before"] == "middlegame" and row.get("position_concepts") is not None
                                                   for row, _, _ in decisions),
                "errors": sum(record["is_error"] for record in records),
                "reviewed_errors": sum(record["is_error"] and reviewed(record) for record in records),
                "reviewed_middlegame_errors": sum(takeaway_evidence(record) for record in records)}}


def matches(record, filters):
    if filters.error != "either" and record["is_error"] != (filters.error == "yes"):
        return False
    tags = record["categories"]
    if filters.opening_families:
        return tags["phase"] == "opening" and tags["opening_family"] in filters.opening_families
    if filters.middlegame_categories:
        return tags["phase"] == "middlegame" and bool(set(tags["middlegame_categories"]) & set(filters.middlegame_categories))
    if filters.endgame_materials:
        return tags["phase"] == "endgame" and tags["endgame_material"] in filters.endgame_materials
    return True


def search_tool(records):
    # Only filters/results are traced, not the whole frozen corpus on every call.
    @traceable(name="search_decisions", run_type="tool")
    def search_decisions(**arguments):
        filters = SearchFilters.model_validate(arguments)
        results = [record for record in records if matches(record, filters)]
        return {"total_matches": len(results), "results": results}
    return search_decisions
