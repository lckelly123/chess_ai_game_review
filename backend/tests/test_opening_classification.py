import pytest

from backend import opening_classification as openings
from backend.chess_games import normalize_game, parse_game
from backend.database import Database
from backend.ingestion import import_records
from backend.tests.test_app import raw_game


@pytest.mark.parametrize(("pgn", "expected"), [
    ("1. e4", "King's Pawn Game"),
    ("1. e4 c5", "Sicilian Defense"),
    ("1. e4 c5 2. Nf3 d6 3. d4 cxd4 4. Nxd4 Nf6 5. Nc3 a6",
     "Sicilian Defense: Najdorf Variation"),
    ("1. e4 e5 2. Nf3 Nc6 3. Bc4 Nf6 4. O-O", "Italian Game: Two Knights Defense"),
    # Later unnamed positions retain the most recent opening, not the first one.
    ("1. e4 c5 2. a3 h5 3. h3", "Sicilian Defense: Mengarini Variation"),
    ("1. d4 d5 2. c4 e6 3. Nc3 Nf6", "Queen's Gambit Declined: Normal Defense"),
    # An English move order transposes into the same QGD position.
    ("1. c4 e6 2. Nc3 d5 3. d4 Nf6", "Queen's Gambit Declined: Normal Defense"),
    # Only mainline moves classify the game, regardless of headers/variations.
    ('[Opening "Incorrect header"]\n\n1. e4 (1. d4 d5) c5', "Sicilian Defense"),
])
def test_real_opening_names(pgn, expected):
    assert openings.classify_opening(parse_game(pgn)) == expected


def test_move_counters_and_irrelevant_en_passant_do_not_prevent_matching():
    game = parse_game("1. Nf3 Nf6 2. Ng1 Ng8 3. e4")
    assert game.end().board().fen(en_passant="fen").endswith("e3 0 3")
    assert openings.classify_opening(game) == "King's Pawn Game"


def test_position_keys_preserve_turn_castling_and_legal_en_passant(monkeypatch):
    game = parse_game("1. e4 a6 2. e5 d5")
    board = game.end().board()
    assert board.has_legal_en_passant()
    correct = board.epd(en_passant="legal")
    assert correct.endswith("d6")
    wrong_turn = board.copy()
    wrong_turn.turn = not board.turn
    no_castling = board.copy()
    no_castling.castling_rights = 0
    no_en_passant = board.copy()
    no_en_passant.ep_square = None
    names = {b.epd(en_passant="legal"): "Wrong position"
             for b in (wrong_turn, no_castling, no_en_passant)}
    monkeypatch.setattr(openings, "_opening_names", lambda: names)
    assert openings.classify_opening(game) is None
    names[correct] = "Exact position"
    assert openings.classify_opening(game) == "Exact position"


def test_search_includes_ply_40_but_not_ply_41(monkeypatch):
    game = parse_game(" ".join(["Nf3 Nf6 Ng1 Ng8"] * 9) + " e4 c5 Nf3 d6 d4")
    nodes = list(game.mainline())
    names = {nodes[ply - 1].board().epd(): f"Ply {ply}" for ply in (39, 40, 41)}
    monkeypatch.setattr(openings, "_opening_names", lambda: names)
    assert openings.classify_opening(game) == "Ply 40"


def test_search_includes_20_pieces_but_not_19(monkeypatch):
    game = parse_game("h4 g5 hxg5 e6 Rxh7 Qxg5 Rxf7 Qxg2 Rxd7 Qxg1 Rxc7 Qxf2+ "
                      "Kxf2 Rh3 Rxc8+ Kd7 Rxb8 Rxb8")
    nodes = list(game.mainline())
    assert nodes[-2].board().occupied.bit_count() == 20
    assert nodes[-1].board().occupied.bit_count() == 19
    names = {nodes[-2].board().epd(): "Last eligible position",
             nodes[-1].board().epd(): "Too few pieces"}
    monkeypatch.setattr(openings, "_opening_names", lambda: names)
    assert openings.classify_opening(game) == "Last eligible position"


@pytest.mark.parametrize("pgn", [
    "*",
    '[SetUp "1"]\n[FEN "8/8/8/8/8/8/4K3/7k w - - 0 1"]\n\n1. Kf3 *',
    "1. e4 -- *",
])
def test_missing_opening_history_is_unclassified(pgn):
    assert openings.classify_opening(parse_game(pgn)) is None


def test_import_classifies_without_trusting_source_opening_header():
    record = normalize_game(raw_game(pgn='[Opening "Wrong"]\n[ECO "B20"]\n\n1. e4 c5 1-0'), "alice")
    fields, _ = import_records(record, 100)
    assert fields["opening_name"] == "Sicilian Defense"
    assert fields["raw_pgn"] == record["pgn"]
    assert fields["raw_metadata"] == record["raw_metadata"]
    assert fields["eco_code"] == "B20"  # Existing source metadata is untouched.


def test_reimport_reclassifies_changed_pgn_and_exposes_name_to_both_players(test_db_url):
    db = Database(test_db_url)
    record = normalize_game(raw_game(pgn="1. e4 c5 1-0"), "alice")
    assert db.save_import("alice", [record], 100) == 1
    assert db.save_import("bob", [record], 101) == 1
    for username in ("alice", "bob"):
        assert db.games(username)[0]["opening"] == "Sicilian Defense"
    changed = normalize_game(raw_game(pgn="1. d4 d5 2. c4 e6 1-0"), "alice")
    assert db.save_import("alice", [changed], 102) == 0
    assert db.game(record["id"])["opening"] == "Queen's Gambit Declined"
    assert Database(test_db_url).games("bob")[0]["opening"] == "Queen's Gambit Declined"


def test_backfill_preserves_saved_evidence_and_runs_once(test_db_url, monkeypatch):
    from backend.tests.test_analytics_storage import imported, save_engine

    db, record = imported(test_db_url)
    save_engine(db, record)
    review = db.start_review(record["id"], 0, 0)
    custom = normalize_game(raw_game(2, pgn=(
        '[SetUp "1"]\n[FEN "8/8/8/8/8/8/4K3/7k w - - 0 1"]\n\n1. Kf3 1-0')), "alice")
    db.save_import("alice", [custom], 101)
    with db.connection() as conn:
        conn.execute("UPDATE games SET opening_name='Old source label'")
        conn.execute("UPDATE game_moves SET coach_output_raw='Saved coaching', coach_position_explanation='Keep this' "
                     "WHERE game_id=%s AND decision_ply=0", (record["id"],))
        before_games = conn.execute("SELECT * FROM games ORDER BY game_id").fetchall()
        before_moves = conn.execute("SELECT * FROM game_moves ORDER BY move_id").fetchall()
        conn.execute("DELETE FROM schema_migrations WHERE name=%s", (openings.OPENING_MIGRATION,))
    restarted = Database(test_db_url)
    with restarted.connection() as conn:
        after_games = conn.execute("SELECT * FROM games ORDER BY game_id").fetchall()
        assert [{k: v for k, v in g.items() if k != "opening_name"} for g in after_games] == [
            {k: v for k, v in g.items() if k != "opening_name"} for g in before_games]
        assert conn.execute("SELECT * FROM game_moves ORDER BY move_id").fetchall() == before_moves
        marker = conn.execute("SELECT * FROM schema_migrations WHERE name=%s", (openings.OPENING_MIGRATION,)).fetchone()
        assert conn.execute("SELECT opening_name FROM games WHERE game_id=%s", (custom["id"],)).fetchone()["opening_name"] is None
    assert restarted.game(record["id"])["opening"] == "Italian Game: Two Knights Defense"
    assert restarted.game(custom["id"])["opening"] == ""
    assert restarted.review_sessions(record["id"], 0) == [review]

    def forbidden(_):
        pytest.fail("The completed opening migration must not run again.")

    monkeypatch.setattr("backend.database.classify_opening", forbidden)
    restarted = Database(test_db_url)
    with restarted.connection() as conn:
        assert conn.execute("SELECT * FROM schema_migrations WHERE name=%s", (openings.OPENING_MIGRATION,)).fetchone() == marker


def test_failed_backfill_rolls_back_names_and_migration_marker(test_db_url, monkeypatch):
    db = Database(test_db_url)
    for number in (1, 2):
        db.save_import("alice", [normalize_game(raw_game(number), "alice")], 100)
    with db.connection() as conn:
        conn.execute("UPDATE games SET opening_name='Original'")
        conn.execute("DELETE FROM schema_migrations WHERE name=%s", (openings.OPENING_MIGRATION,))
    calls = 0

    def fail_second(game):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("Simulated classifier failure")
        return openings.classify_opening(game)

    monkeypatch.setattr("backend.database.classify_opening", fail_second)
    with pytest.raises(RuntimeError, match="Simulated classifier failure"):
        Database(test_db_url)
    with db.connection() as conn:
        assert all(row["opening_name"] == "Original" for row in conn.execute("SELECT opening_name FROM games"))
        assert not conn.execute("SELECT 1 FROM schema_migrations WHERE name=%s", (openings.OPENING_MIGRATION,)).fetchone()
