from contextlib import nullcontext
import json
import random
from types import SimpleNamespace

import chess
import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.position_search import relevance, routes, search
from backend.position_search.concept_labels import CONCEPT_ORDER_V1, make_concept_labels
from backend.position_search.encoding import canonical_fen, encode
from backend.position_search.search import build_index

SOURCE_FEN = "r2q1rk1/ppp2ppp/2np1n2/4p3/4P3/2NP1N2/PPP2PPP/R2Q1RK1 w - - 0 1"
TARGETS = ["pawn_piece_relationship", "bishop_play"]
QUERY = {"game_id": "game", "decision_ply": 20, "fen": SOURCE_FEN}


def labels(concepts):
    return make_concept_labels(concepts, prompt_version=1, model=None, source="test")


@pytest.fixture
def position_search(tmp_path, monkeypatch):
    board = chess.Board(SOURCE_FEN)
    rng = random.Random(41)
    fens = {canonical_fen(board.fen())}
    for _ in range(60):
        if board.is_game_over():
            break
        board.push(rng.choice(list(board.legal_moves)))
        fens.add(canonical_fen(board.fen()))

    class MemoryStore:
        def __init__(self):
            self.labels = {fen: labels(TARGETS) for fen in fens}

        def writer_lock(self):
            return nullcontext()

        def stats(self):
            return {"incompatible": 0}

        def identity(self):
            return {"database": "test-corpus"}

        def encoded_rows(self):
            return ({"fen": fen, "features": encode(fen)} for fen in sorted(fens))

        def labeled_middlegame_rows(self):
            return ({"fen": fen, "concept_labels": value} for fen, value in self.labels.items() if value is not None)

    store = MemoryStore()
    build_index(store, tmp_path, heap_mb=16, threads=1)
    monkeypatch.setenv("POSITIONS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(routes, "PositionStore", lambda conninfo: store)
    app = create_app()
    app.state.db = SimpleNamespace(conninfo="", position_search_source=lambda game_id, ply:
        {"fen_before": SOURCE_FEN, "phase_before": "middlegame", "position_concepts": TARGETS}
        if (game_id, ply) == ("game", 20) else None)
    # No app lifespan: this read-only route needs neither migrations nor background workers.
    client = TestClient(app)
    try:
        yield client, tmp_path, store
    finally:
        client.close()


def test_search_returns_top_30_in_score_order_and_excludes_normalized_self(position_search):
    client, _, _ = position_search
    source = chess.Board(SOURCE_FEN)
    source.halfmove_clock = 7
    source.fullmove_number = 12
    response = client.get("/api/positions/similar", params={**QUERY, "fen": source.fen(), "limit": 999})
    assert response.status_code == 200
    result = response.json()
    assert result["query_fen"] == SOURCE_FEN
    assert result["target_concepts"] == TARGETS
    assert result["weights"] == {"concept": 0.7, "structure": 0.3, "pillar_match": 0.25}
    assert result["score_normalization"] == {"method": "linear", "ceiling": 210.0}
    matches = result["results"]
    assert len(matches) == 30
    assert [match["rank"] for match in matches] == list(range(1, 31))
    assert [match["score"] for match in matches] == sorted((match["score"] for match in matches), reverse=True)
    assert [match["raw_score"] for match in matches] == sorted((match["raw_score"] for match in matches), reverse=True)
    assert len({match["fen"] for match in matches}) == 30
    assert all(match["fen"] != SOURCE_FEN for match in matches)
    for match in matches:
        assert 0 <= match["score"] <= 1
        assert match["concept_score"] == 1
        assert match["structure_score"] == pytest.approx(min(match["raw_score"] / 210, 1))
        assert match["score"] == pytest.approx(0.7 + 0.3 * match["structure_score"])
        board = chess.Board(match["fen"])
        expected = chess.square_name(board.king(board.turn)) if board.is_check() else None
        assert match["check_square"] == expected


def test_capped_scores_keep_the_original_retrieval_order(position_search, monkeypatch):
    client, _, _ = position_search
    before = client.get("/api/positions/similar", params=QUERY).json()["results"]
    original_encode = search.encode

    def boosted_query(fen):
        features = original_encode(fen)
        return {**features, "tokens": features["tokens"] * 100}

    # Boosting every query token equally preserves raw ranking while exercising
    # a real Tantivy result set whose normalized scores all hit the ceiling.
    monkeypatch.setattr(search, "encode", boosted_query)
    response = client.get("/api/positions/similar", params=QUERY)
    assert response.status_code == 200
    matches = response.json()["results"]
    assert len(matches) == 30
    assert all(match["raw_score"] > 210 and match["score"] == 1 for match in matches)
    assert len({match["raw_score"] for match in matches}) > 1
    assert [match["fen"] for match in matches] == [match["fen"] for match in before]
    assert [match["raw_score"] for match in matches] == sorted((match["raw_score"] for match in matches), reverse=True)


@pytest.mark.parametrize("fen", ["not a fen", "8/8/8/8/8/8/8/8 w - - 0 1", "x" * 201])
def test_invalid_positions_are_rejected_before_search(position_search, monkeypatch, fen):
    client, _, store = position_search
    monkeypatch.setattr(store, "identity", lambda: pytest.fail("Invalid input must not access the corpus"))
    assert client.get("/api/positions/similar", params={**QUERY, "fen": fen}).status_code == 422


def test_missing_and_stale_indexes_are_recoverable(position_search):
    client, state, _ = position_search
    pointer = state / "index" / "current.json"
    manifest = json.loads(pointer.read_text())
    for change in ({"database": {"database": "other"}}, {"feature_revision": "changed"}, {"encoder": "old"}):
        pointer.write_text(json.dumps({**manifest, **change}))
        response = client.get("/api/positions/similar", params=QUERY)
        assert response.status_code == 503
        assert "rebuild" in response.json()["detail"]
    pointer.unlink()
    response = client.get("/api/positions/similar", params=QUERY)
    assert response.status_code == 503


def test_empty_index_and_database_failure(position_search, monkeypatch):
    client, state, store = position_search
    monkeypatch.setattr(store, "encoded_rows", lambda: iter(()))
    store.labels.clear()
    build_index(store, state, heap_mb=16, threads=1)
    response = client.get("/api/positions/similar", params=QUERY)
    assert response.status_code == 200
    assert response.json()["results"] == []

    def unavailable():
        raise psycopg.OperationalError("private connection diagnostics")

    monkeypatch.setattr(store, "identity", unavailable)
    response = client.get("/api/positions/similar", params=QUERY)
    assert response.status_code == 503
    assert "private" not in response.text


@pytest.mark.parametrize("candidates,expected", [
    (["pawn_piece_relationship", "bishop_play"], 1),
    (["pawn_piece_relationship", "rook_play"], 0.625),
    (["pawn_structure", "bishop_play"], 0.625),
    (["bishop_play"], 0.5),
    (["pawn_tension", "knight_play"], 0.25),
    (["king_defense", "tactical_threat"], 0),
    ([], 0),
    (["pawn_piece_relationship", "bishop_play", "pawn_break", "king_defense"], 1),
])
def test_directional_concept_coverage(candidates, expected):
    assert relevance.concept_score(TARGETS, candidates) == expected


def test_fixed_vector_order_matches_existing_pillars():
    assert set(CONCEPT_ORDER_V1) == set(relevance.CONCEPT_PILLARS)
    assert relevance.concept_score(["bishop_play", "rook_play"], ["knight_play"]) == 0.25
    with pytest.raises(ValueError):
        relevance.concept_score([], ["bishop_play"])


def test_concepts_rank_the_entire_labeled_corpus_before_limiting(position_search):
    client, state, store = position_search
    structural = search.search_index(SOURCE_FEN, state, limit=None)["results"]
    assert len(structural) > 30
    outside_old_top_30 = structural[-1]["fen"]
    for fen in store.labels:
        store.labels[fen] = labels(["king_defense"])
    store.labels[outside_old_top_30] = labels(TARGETS)
    # A high-scoring structural match without labels must never be returned.
    unlabeled = structural[0]["fen"]
    store.labels[unlabeled] = None
    response = client.get("/api/positions/similar", params={**QUERY, "concepts": "king_defense"})
    assert response.status_code == 200
    result = response.json()
    assert result["target_concepts"] == TARGETS  # The server owns source classification.
    assert result["scored"] == len(store.labels) - 2  # self and unlabeled
    assert len(result["results"]) == 30
    assert result["results"][0]["fen"] == outside_old_top_30
    assert unlabeled not in {row["fen"] for row in result["results"]}


def test_zero_structural_hits_still_receive_concept_credit(position_search, monkeypatch):
    client, _, store = position_search
    monkeypatch.setattr(relevance, "search_index", lambda *args, **kwargs: {"query_fen": SOURCE_FEN, "results": [
        {"fen": fen, "score": 0.0, "raw_score": 0.0} for fen in store.labels]})
    result = client.get("/api/positions/similar", params=QUERY).json()
    assert result["scored"] == len(store.labels) - 1
    assert len(result["results"]) == 30
    assert all(row["score"] == 0.7 and row["structure_score"] == 0 for row in result["results"])
    assert [row["fen"] for row in result["results"]] == sorted(set(store.labels) - {SOURCE_FEN})[:30]
    for fen in store.labels:
        store.labels[fen] = labels([])
    result = client.get("/api/positions/similar", params=QUERY).json()
    assert len(result["results"]) == 30
    assert all(row["concept_score"] == row["score"] == 0 for row in result["results"])


def test_incomplete_index_cannot_silently_drop_labeled_candidates(position_search, monkeypatch):
    client, state, store = position_search
    encoded = list(store.encoded_rows())
    omitted = next(row for row in encoded if row["fen"] != SOURCE_FEN)
    monkeypatch.setattr(store, "encoded_rows", lambda: iter(row for row in encoded if row != omitted))
    build_index(store, state, heap_mb=16, threads=1)
    response = client.get("/api/positions/similar", params=QUERY)
    assert response.status_code == 503
    assert "rebuild" in response.json()["detail"]


def test_scoring_all_documents_preserves_existing_bm25_scores(position_search):
    _, state, _ = position_search
    top = search.search_index(SOURCE_FEN, state, limit=30)["results"]
    all_scores = search.search_index(SOURCE_FEN, state, limit=None)["results"]
    assert len(all_scores) > len(top)
    lookup = {row["fen"]: row for row in all_scores}
    for row in top:
        assert lookup[row["fen"]]["raw_score"] == pytest.approx(row["raw_score"])
        assert lookup[row["fen"]]["score"] == pytest.approx(row["score"])


@pytest.mark.parametrize("concepts,phase", [(None, "middlegame"), ([], "middlegame"),
    (["unknown"], "middlegame"), (["bishop_play", "bishop_play"], "middlegame"),
    (TARGETS, "opening"), (TARGETS, "endgame")])
def test_unusable_source_cannot_trigger_search(position_search, monkeypatch, concepts, phase):
    client, _, store = position_search
    client.app.state.db.position_search_source = lambda *_: {
        "fen_before": SOURCE_FEN, "phase_before": phase, "position_concepts": concepts}
    monkeypatch.setattr(store, "identity", lambda: pytest.fail("Ineligible sources must not search the corpus"))
    assert client.get("/api/positions/similar", params=QUERY).status_code == 409


def test_variations_and_missing_source_are_rejected_before_search(position_search, monkeypatch):
    client, _, store = position_search
    monkeypatch.setattr(store, "identity", lambda: pytest.fail("Invalid sources must not search the corpus"))
    board = chess.Board(SOURCE_FEN)
    board.push(next(iter(board.legal_moves)))
    assert client.get("/api/positions/similar", params={**QUERY, "fen": board.fen()}).status_code == 409
    assert client.get("/api/positions/similar", params={**QUERY, "decision_ply": 21}).status_code == 409
    assert client.get("/api/positions/similar", params={"fen": SOURCE_FEN}).status_code == 422


def test_saved_source_requires_current_completed_classification(test_db_url):
    from psycopg.types.json import Jsonb
    from backend.tests.test_concepts import reviewed_database

    db, game = reviewed_database(test_db_url)
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM game_moves WHERE phase_before='middlegame' ORDER BY decision_ply LIMIT 1").fetchone()
        ply = row["decision_ply"]
        conn.execute("UPDATE game_moves SET concept_status='completed',position_concepts=%s WHERE move_id=%s",
                     (Jsonb(TARGETS), row["move_id"]))
    assert db.position_search_source(game["id"], ply) == {
        "fen_before": row["fen_before"], "phase_before": "middlegame", "position_concepts": TARGETS}
    # Labels belong to the recorded move, even without an analysis job or coach response.
    with db.connection() as conn:
        conn.execute("DELETE FROM analysis_jobs WHERE game_id=%s", (game["id"],))
    assert db.game_replay(game["id"])["positions"][ply]["position_concepts"] == TARGETS
    assert db.position_search_source("missing-game", ply) is None
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET concept_status='running' WHERE move_id=%s", (row["move_id"],))
    assert db.position_search_source(game["id"], ply) is None
    assert db.game_replay(game["id"])["positions"][ply]["position_concepts"] is None
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET concept_status='completed',engine_pgn_hash='stale' WHERE move_id=%s", (row["move_id"],))
    assert db.position_search_source(game["id"], ply) is None
    assert db.game_replay(game["id"])["positions"][ply]["position_concepts"] is None
