from copy import deepcopy
from typing import get_args

import pytest

from backend.analytics import position_outlook
from backend.insights.aggregation import aggregate_moves
from backend.chess_games import normalize_game
from backend.concepts.classifier import Concept
from backend.database import Database
from backend.game_analysis import pgn_fingerprint
from backend.game_statistics import accuracy_from_totals, game_accuracy
from backend.ingestion import import_records
from backend.opening_classification import opening_family
from backend.performance import CONCEPT_PILLARS, PILLARS, aggregate_performance, endgame_material, stored_contributions
from backend.tests.test_app import PGN, raw_game
from backend.tests.test_concepts import reviewed_database


def saved_rows(pgn=PGN, scores=None):
    game, moves = import_records(normalize_game(raw_game(pgn=pgn), "alice"), 100)
    scores = scores or [15, -300, -245, -210, -175, -140, 450, -70]
    assert len(scores) == len(moves) + 1
    rows = [{**game, **move, "engine_status": "completed", "engine_pgn_hash": game["pgn_hash"],
             "top_1_cp": cp, "top_1_mate": None, "top_1_depth": 18, "top_1_bound": "exact",
             "move_quality": "Good", "position_concepts": None, "engine_final_position": None}
            for move, cp in zip(moves, scores)]
    rows[-1]["engine_final_position"] = {"status": "evaluated", "cp": scores[-1], "mate": None,
        "fen": moves[-1]["fen_after"], "ply": len(moves)}
    return rows


@pytest.mark.parametrize("username,color", [("alice", "white"), ("bob", "black")])
def test_all_decisions_reproduce_existing_game_accuracy_without_mutation(username, color):
    scores = [15, -300, -245, -210, -175, -140, 450, -70]
    rows = saved_rows(scores=scores)
    before = deepcopy(rows)
    summary = aggregate_performance(rows, username, position_outlook)[("rapid", "600")]["opening"][0]
    assert accuracy_from_totals(summary) == pytest.approx(game_accuracy(scores, "white")[color], abs=1e-12)
    assert summary["move_count"] == (4 if color == "white" else 3)
    assert summary["game_count"] == 1
    assert rows == before


def test_category_filter_keeps_full_game_weights_and_deduplicates_pillars():
    # A longer timeline makes the volatility window depend on the full game's length.
    pgn = ' '.join(f'{i}. Nf3 Nf6 {i+1}. Ng1 Ng8' for i in range(1, 21, 2)) + ' 1/2-1/2'
    scores = [((i * 137) % 900) - 450 for i in range(41)]
    rows = saved_rows(pgn, scores)
    for ply, row in enumerate(rows):
        row.update(phase_before="middlegame", position_concepts=[])
        if ply in (2, 14, 32):
            row.update(position_concepts=["immediate_tactic", "tactical_combination", "pawn_break"], move_quality="Mistake")
    summary = aggregate_performance(rows, "alice", position_outlook)[("rapid", "600")]["middlegame"]
    by_key = {(row["category_type"], row["category_id"]): row for row in summary}
    pillar = by_key[("pillar", "tactical_play")]
    expected = [stored_contributions(rows)[ply] for ply in (2, 14, 32)]
    assert pillar["weighted_accuracy_sum"] == pytest.approx(sum(a * w for _, a, w in expected))
    assert pillar["weight_sum"] == pytest.approx(sum(w for _, _, w in expected))
    assert pillar["move_count"] == pillar["error_count"] == 3
    assert pillar["game_count"] == 1
    assert by_key[("subconcept", "immediate_tactic")]["move_count"] == 3
    assert by_key[("subconcept", "tactical_combination")]["move_count"] == 3
    assert by_key[("pillar", "pawn_structures")]["move_count"] == 3
    assert len(PILLARS) == 6 and len(CONCEPT_PILLARS) == 23
    assert set(CONCEPT_PILLARS) == set(get_args(Concept))


@pytest.mark.parametrize("failure", ["missing", "stale", "bound", "final", "order", "continuity"])
def test_partial_or_stale_timelines_do_not_become_performance_samples(failure):
    rows = saved_rows()
    if failure == "missing": rows[1]["engine_status"] = "not_run"
    if failure == "stale": rows[1]["engine_pgn_hash"] = "old"
    if failure == "bound": rows[1]["top_1_bound"] = "lower"
    if failure == "final": rows[-1]["engine_final_position"] = None
    if failure == "order": rows.pop(1)
    if failure == "continuity": rows[1]["fen_before"] = rows[0]["fen_before"]
    assert aggregate_performance(rows, "alice", position_outlook) == {}


def test_black_start_and_terminal_mate_use_original_timeline_policy():
    pgn = '[SetUp "1"]\n[FEN "8/7k/8/8/8/8/P7/K7 b - - 0 23"]\n\n23... Kg6 24. a4 Kf6 25. a5 1/2-1/2'
    scores = [15, 100, -400, 400, 1000]
    rows = saved_rows(pgn, scores)
    rows[-1]["engine_final_position"].update(status="terminal", cp=None, mate=0, mate_winner="white")
    # Native mate scores are mapped identically to game accuracy, not mate distance.
    rows[2].update(top_1_cp=None, top_1_mate=-3)
    scores[2] = -1000
    expected = game_accuracy(scores, "black")
    for username, color in (("alice", "white"), ("bob", "black")):
        cells = aggregate_performance(rows, username, position_outlook)[("rapid", "600")]["endgame"]
        totals = {key: sum(cell[key] for cell in cells) for key in (
            "weighted_accuracy_sum", "weight_sum", "inverse_accuracy_sum", "move_count")}
        assert accuracy_from_totals(totals) == pytest.approx(expected[color])


@pytest.mark.parametrize("white,black,expected", [(1, 1, "single_rook"), (1, 0, "single_rook"),
    (2, 2, "double_rook"), (2, 1, "double_rook"), (0, 2, "double_rook"), (3, 1, "mixed_material")])
def test_rook_counts_are_per_side_and_asymmetric(white, black, expected):
    row = {"phase_before": "endgame", "piece_counts_before": {
        "white": {"king": 1, "pawn": 2, "rook": white}, "black": {"king": 1, "rook": black}}}
    assert endgame_material(row) == expected
    row["piece_counts_before"]["white"]["bishop"] = 1
    assert endgame_material(row) == "mixed_material"


def test_phase_gate_and_family_mapping():
    assert opening_family("Sicilian Defense: Najdorf Variation, English Attack") == "Sicilian Defense"
    assert opening_family("Scotch Game") == "Scotch Game"
    assert opening_family(None) is None
    rows = saved_rows()
    rows[0]["phase_before"] = "middlegame"
    result = aggregate_performance(rows, "alice", position_outlook)[("rapid", "600")]
    assert result["opening"][0]["move_count"] == 3
    assert result["middlegame"] == []  # No concept is invented for unclassified positions.
    assert endgame_material(rows[0]) is None


def test_same_category_merges_games_but_keeps_time_controls_separate():
    rows = saved_rows()
    other = [{**row, "game_id": "other"} for row in saved_rows()]
    rapid = aggregate_performance(rows + other, "alice", position_outlook)[("rapid", "600")]["opening"][0]
    single = aggregate_performance(rows, "alice", position_outlook)[("rapid", "600")]["opening"][0]
    assert rapid["game_count"] == 2 and rapid["move_count"] == 8
    assert accuracy_from_totals(rapid) == pytest.approx(accuracy_from_totals(single))
    for row in other: row.update(time_class="blitz", time_control_raw="180+2")
    assert len(aggregate_performance(rows + other, "alice", position_outlook)) == 2


def test_backfill_and_concept_refresh_preserve_coach_projection_and_source_evidence(test_db_url):
    db, game = reviewed_database(test_db_url)
    with db.connection() as conn:
        original = conn.execute("SELECT * FROM game_moves ORDER BY move_id").fetchall()
    initial = db.analytics("alice")
    assert initial["time_controls"][0]["opening"]
    assert initial["time_controls"][0]["middlegame"] == []
    db.retry_concept_classification(game["id"], "white", pgn_fingerprint(game["pgn"]))
    claimed = db.claim_concept_position()
    assert claimed
    assert db.save_concept_classification(claimed, {"concepts": ["pawn_break", "pawn_tension"], "metadata": {}})
    middle = db.analytics("alice")["time_controls"][0]["middlegame"]
    assert len(middle) == 3
    assert all(row["move_count"] == row["game_count"] == 1 for row in middle)
    retired = ("tactical", "decision_context", "piece_comparison", "context_outlook", "phase", "sharpness", "outlook")
    with db.connection() as conn:
        before = conn.execute("""SELECT m.*,g.pgn_hash,g.time_class,g.time_control_raw,
            m.coach_metadata->'classification_version' AS classification_version
            FROM game_moves m JOIN games g USING(game_id) ORDER BY m.move_id""").fetchall()
        # Simulate an installed dashboard with retired summaries at the migration boundary.
        for table in retired:
            conn.execute(f"CREATE TABLE analytics_{table} (old_value INTEGER)")
            conn.execute(f"INSERT INTO analytics_{table} VALUES (42)")
        for table in ("opening", "middlegame", "endgame"):
            conn.execute(f"DELETE FROM analytics_{table}")
        conn.execute("UPDATE games SET opening_family=NULL")
        conn.execute("DELETE FROM schema_migrations WHERE name='dashboard_performance_v3'")
    migrated = Database(test_db_url)
    after_snapshot = migrated.analytics("alice")
    assert after_snapshot["time_controls"][0]["middlegame"] == middle
    assert after_snapshot["time_controls"][0]["opening"] == initial["time_controls"][0]["opening"]
    with migrated.connection() as conn:
        after = conn.execute("""SELECT m.*,g.pgn_hash,g.time_class,g.time_control_raw,
            m.coach_metadata->'classification_version' AS classification_version
            FROM game_moves m JOIN games g USING(game_id) ORDER BY m.move_id""").fetchall()
        assert all(conn.execute("SELECT to_regclass(%s) AS name", (f"analytics_{table}",)).fetchone()["name"] is None
                   for table in retired)
    assert Database(test_db_url).analytics("alice") == after_snapshot
    assert before == after
    assert aggregate_moves(before) == aggregate_moves(after)
    assert [row["coach_metadata"] for row in original] == [row["coach_metadata"] for row in after]
    migrated.reset_analysis(game["id"])
    reset = migrated.analytics("alice")["time_controls"][0]
    assert reset["opening"] == reset["middlegame"] == reset["endgame"] == []
