import json

import chess

from backend.position_search.encoding import canonical_fen, encode
from backend.position_search.engine_analysis import analyze_engine


def fens():
    board = chess.Board()
    result = [canonical_fen(board.fen())]
    for move in ("e2e4", "e7e5", "g1f3"):
        board.push_uci(move)
        result.append(canonical_fen(board.fen()))
    return result


def fake_engine(fen, settings):
    board = chess.Board(fen)
    return {"fen": fen, "perspective": "White" if board.turn else "Black",
            "top_moves": [{"uci": move.uci()} for move in list(board.legal_moves)[:5]]}


def test_engine_column_upgrade_preserves_corpus(store):
    source = fens()[0]
    store.insert_fens([source])
    store.save_features([(source, encode(source))])
    with store.connect() as db:
        before = db.execute("SELECT fen,features,phase FROM similarity_positions").fetchall()
        db.execute("ALTER TABLE similarity_positions DROP COLUMN engine_analysis")
    store.initialize()
    store.initialize()
    with store.connect() as db:
        assert db.execute("SELECT fen,features,phase FROM similarity_positions").fetchall() == before
        assert db.execute("SELECT engine_analysis FROM similarity_positions").fetchone()["engine_analysis"] is None


def test_engine_job_commits_resumes_and_preserves_existing_data(store, tmp_path):
    source = fens()
    store.insert_fens(source)
    store.save_features([(source[0], encode(source[0]))])
    with store.connect() as db:
        before = db.execute("SELECT fen,features,phase FROM similarity_positions ORDER BY fen").fetchall()
    first = analyze_engine(store, tmp_path, workers=2, limit=2, analyzer=fake_engine)
    assert first["analyzed"] == 2 and first["failed"] == 0
    with store.connect() as db:
        saved = db.execute("SELECT fen,engine_analysis FROM similarity_positions WHERE engine_analysis IS NOT NULL ORDER BY fen").fetchall()
    remaining = analyze_engine(store, tmp_path, workers=2, analyzer=fake_engine)
    assert remaining["analyzed"] == 2
    assert analyze_engine(store, tmp_path, analyzer=fake_engine)["processed"] == 0
    with store.connect() as db:
        assert db.execute("SELECT fen,features,phase FROM similarity_positions ORDER BY fen").fetchall() == before
        for row in saved:
            assert db.execute("SELECT engine_analysis FROM similarity_positions WHERE fen=%s", (row["fen"],)).fetchone()["engine_analysis"] == row["engine_analysis"]
    assert store.stats()["engine_pending"] == 0


def test_failed_evidence_is_not_saved_and_can_be_retried(store, tmp_path):
    source = fens()
    store.insert_fens(source)

    def wrong_position(fen, settings):
        evidence = fake_engine(fen, settings)
        if fen == source[0]:
            evidence["fen"] = source[1]
        return evidence

    first = analyze_engine(store, tmp_path, workers=2, analyzer=wrong_position)
    assert first["processed"] == 4 and first["failed"] == 1 and first["analyzed"] == 3
    report = json.loads(open(first["error_report"], encoding="utf-8").read())
    assert report["fen"] == source[0]
    assert store.stats()["engine_pending"] == 1
    retry = analyze_engine(store, tmp_path, analyzer=fake_engine)
    assert retry["processed"] == retry["analyzed"] == 1


def test_terminal_positions_are_saved_as_completed_without_candidates(store, tmp_path):
    fen = "7k/6Q1/5K2/8/8/8/8/8 b - - 0 1"
    store.insert_fens([fen])
    result = analyze_engine(store, tmp_path, analyzer=fake_engine)
    assert result["terminal"] == result["analyzed"] == 1
    with store.connect() as db:
        saved = db.execute("SELECT engine_analysis FROM similarity_positions").fetchone()["engine_analysis"]
    assert saved["top_moves"] == [] and saved["analysis_metadata"]["terminal"] is True
