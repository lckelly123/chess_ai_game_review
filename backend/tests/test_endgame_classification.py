import chess
import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.chess_games import normalize_game, replay
from backend.database import Database
from backend.endgame_classification import ENDGAME_MIGRATION, classify_endgame
from backend.ingestion import import_records
from backend.main import create_app
from backend.tests.test_analytics_storage import save_engine
from backend.tests.test_app import raw_game


ROOK_EXCHANGE = ('[SetUp "1"]\n[FEN "8/7p/4k3/3r4/3R4/4K3/P7/8 w - - 0 1"]\n\n'
                 '1. Rxd5 Kxd5 2. a4 Ke5 3. a5 1/2-1/2')
PROMOTION = ('[SetUp "1"]\n[FEN "8/P6k/8/8/8/8/8/7K w - - 0 1"]\n\n'
             '1. a8=Q Kg6 2. Qg2+ 1-0')
PHASE_TRANSITION = ('[SetUp "1"]\n[FEN "1b2k3/8/8/8/3r4/2B2N2/8/R3K1NR w - - 0 1"]\n\n'
                    '1. Bxd4 Ba7 2. Bxa7 1-0')


@pytest.mark.parametrize(("placement", "expected"), [
    ("8/7k/8/8/8/8/P7/7K", "pawn"),
    ("8/7k/8/8/8/8/P7/Q6K", "queen"),
    ("8/7k/8/8/8/8/8/Q6K", "queen"),
    ("8/7k/8/8/8/8/P7/R6K", "rook"),
    ("r7/7k/8/8/8/8/8/R6K", "rook"),
    ("8/7k/8/8/8/8/P7/B6K", "bishop"),
    ("1b6/7k/8/8/8/8/P7/B6K", "bishop"),
    ("2b5/7k/8/8/8/8/P7/B6K", "bishop"),
    ("8/7k/8/8/8/8/P7/N6K", "knight"),
    ("r7/7k/8/8/8/8/P7/Q6K", "queen_rook"),
    ("8/7k/8/8/8/8/P7/QR5K", "queen_rook"),
    ("r7/7k/8/8/8/6q1/P7/Q6K", "other"),
    ("8/7k/8/8/8/8/P7/QN5K", "other"),
    ("8/7k/8/8/8/8/P7/R1B4K", "other"),
    ("n7/7k/8/8/8/8/P7/B6K", "other"),
    ("8/7k/8/8/8/8/8/7K", "other"),
])
def test_material_types_for_either_color(placement, expected):
    board = chess.Board(f"{placement} w - - 0 1")
    assert board.is_valid()
    assert classify_endgame(board, "endgame") == expected
    assert classify_endgame(board.mirror(), "endgame") == expected


@pytest.mark.parametrize("phase", ["opening", "middlegame"])
def test_classification_respects_existing_phase(phase):
    board = chess.Board("8/7k/8/8/8/8/P7/R6K w - - 0 1")
    assert classify_endgame(board, phase) is None


@pytest.mark.parametrize(("pgn", "phases", "types"), [
    ("1. e4 e5 1-0", ["opening"] * 2, [None] * 2),
    (ROOK_EXCHANGE, ["endgame"] * 5, ["rook", "rook", "pawn", "pawn", "pawn"]),
    (PROMOTION, ["endgame"] * 3, ["pawn", "queen", "queen"]),
    (PHASE_TRANSITION, ["middlegame", "endgame", "endgame"], [None, "other", "other"]),
    ('[SetUp "1"]\n[FEN "8/P6k/8/8/8/8/8/7K w - - 0 1"]\n\n'
     '1. a8=N Kg6 2. Nb6 1/2-1/2', ["endgame"] * 3, ["pawn", "knight", "knight"]),
])
def test_import_classifies_before_each_move(pgn, phases, types):
    record = normalize_game(raw_game(pgn=pgn), "alice")
    _, moves = import_records(record, 100)
    assert [move["phase_before"] for move in moves] == phases
    assert [move["endgame_type"] for move in moves] == types


def stored_moves(db):
    with db.connection() as conn:
        return conn.execute("SELECT * FROM game_moves ORDER BY move_id").fetchall()


def test_reimport_reset_and_changed_pgn_preserve_phase_ownership(test_db_url):
    db = Database(test_db_url)
    record = normalize_game(raw_game(pgn=ROOK_EXCHANGE), "alice")
    db.save_import("alice", [record], 100)
    save_engine(db, record)
    before = stored_moves(db)
    assert [row["endgame_type"] for row in before] == ["rook", "rook", "pawn", "pawn", "pawn"]
    assert db.save_import("alice", [record], 101) == 0
    assert db.save_import("bob", [record], 102) == 1
    assert stored_moves(db) == before

    db.reset_analysis(record["id"])
    after = stored_moves(db)
    source_fields = ("move_id", "game_id", "fen_before", "phase_before", "endgame_type")
    assert [tuple(row[key] for key in source_fields) for row in after] == [
        tuple(row[key] for key in source_fields) for row in before]
    assert all(row["engine_status"] == "not_run" for row in after)
    assert stored_moves(Database(test_db_url)) == after

    changed = normalize_game(raw_game(pgn=PROMOTION), "alice")
    db.save_import("alice", [changed], 103)
    replaced = stored_moves(db)
    assert [row["endgame_type"] for row in replaced] == ["pawn", "queen", "queen"]
    assert not {row["move_id"] for row in before} & {row["move_id"] for row in replaced}


def test_backfill_restores_old_schema_without_changing_saved_history(test_db_url, monkeypatch):
    db = Database(test_db_url)
    record = normalize_game(raw_game(pgn=ROOK_EXCHANGE), "alice")
    db.save_import("alice", [record], 100)
    db.save_import("alice", [normalize_game(raw_game(2), "alice")], 101)
    db.save_import("alice", [normalize_game(raw_game(3, pgn=PHASE_TRANSITION), "alice")], 102)
    save_engine(db, record)
    review = db.start_review(record["id"], 0, 0)
    with db.connection() as conn:
        conn.execute("""UPDATE game_moves SET coach_output_raw='Saved coaching',
            coach_position_explanation='Keep this', position_concepts='["pawn_break"]',
            concept_status='completed', concept_metadata='{"version":1}'
            WHERE phase_before='middlegame'""")
        before_moves = conn.execute("SELECT * FROM game_moves ORDER BY move_id").fetchall()
        before_games = conn.execute("SELECT * FROM games ORDER BY game_id").fetchall()
        conn.execute("ALTER TABLE game_moves DROP COLUMN endgame_type")
        conn.execute("DELETE FROM schema_migrations WHERE name=%s", (ENDGAME_MIGRATION,))

    restarted = Database(test_db_url)
    assert stored_moves(restarted) == before_moves
    assert restarted.review_sessions(record["id"], 0) == [review]
    with restarted.connection() as conn:
        assert conn.execute("SELECT * FROM games ORDER BY game_id").fetchall() == before_games
        marker = conn.execute("SELECT * FROM schema_migrations WHERE name=%s", (ENDGAME_MIGRATION,)).fetchone()
        assert marker is not None

    def forbidden(*args):
        pytest.fail("A completed endgame backfill must not run again.")

    monkeypatch.setattr("backend.database.classify_endgame", forbidden)
    restarted = Database(test_db_url)
    assert stored_moves(restarted) == before_moves
    with restarted.connection() as conn:
        assert conn.execute("SELECT * FROM schema_migrations WHERE name=%s", (ENDGAME_MIGRATION,)).fetchone() == marker


def test_failed_backfill_rolls_back_schema_and_marker(test_db_url, monkeypatch):
    db = Database(test_db_url)
    db.save_import("alice", [normalize_game(raw_game(pgn=ROOK_EXCHANGE), "alice")], 100)
    with db.connection() as conn:
        conn.execute("ALTER TABLE game_moves DROP COLUMN endgame_type")
        conn.execute("DELETE FROM schema_migrations WHERE name=%s", (ENDGAME_MIGRATION,))
    before = stored_moves(db)
    calls = 0

    def fail_second(board, phase):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("Simulated endgame backfill failure")
        return classify_endgame(board, phase)

    monkeypatch.setattr("backend.database.classify_endgame", fail_second)
    with pytest.raises(RuntimeError, match="Simulated endgame backfill failure"):
        Database(test_db_url)
    assert stored_moves(db) == before
    with db.connection() as conn:
        assert not conn.execute("SELECT 1 FROM schema_migrations WHERE name=%s", (ENDGAME_MIGRATION,)).fetchone()


def test_database_rejects_unknown_types_and_types_outside_endgame(test_db_url):
    db = Database(test_db_url)
    db.save_import("alice", [normalize_game(raw_game(pgn=PHASE_TRANSITION), "alice")], 100)
    for ply, invalid_type in [(0, "rook"), (1, "unknown")]:
        with pytest.raises(psycopg.errors.CheckViolation), db.connection() as conn:
            conn.execute("UPDATE game_moves SET endgame_type=%s WHERE decision_ply=%s", (invalid_type, ply))


@pytest.mark.parametrize("pgn", [ROOK_EXCHANGE, PROMOTION, PHASE_TRANSITION])
def test_game_detail_exposes_saved_types_before_any_analysis(test_db_url, pgn):
    db = Database(test_db_url)
    record = normalize_game(raw_game(pgn=pgn), "alice")
    db.save_import("alice", [record], 100)
    before = stored_moves(db)
    assert all(row["engine_status"] == "not_run" and row["coach_metadata"] is None for row in before)
    with TestClient(create_app(test_db_url)) as client:
        response = client.get(f'/api/games/{record["id"]}')
        assert response.status_code == 200
        positions = response.json()["positions"]
        assert positions == [{**position, "position_concepts": None} for position in replay(pgn)["positions"]]
        assert [position["endgame_type"] for position in positions[:-1]] == [row["endgame_type"] for row in before]
        # The API must read persisted classifications, not silently recompute them.
        target = next(row for row in before if row["phase_before"] == "endgame")
        with db.connection() as conn:
            conn.execute("UPDATE game_moves SET endgame_type='knight' WHERE move_id=%s", (target["move_id"],))
        assert client.get(f'/api/games/{record["id"]}').json()["positions"][target["decision_ply"]]["endgame_type"] == "knight"
    after = stored_moves(db)
    assert all(row["engine_status"] == "not_run" and row["coach_metadata"] is None for row in after)
