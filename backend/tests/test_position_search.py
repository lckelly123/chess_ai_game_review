from contextlib import nullcontext
import json
import random
from types import SimpleNamespace

import chess
import psycopg
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.position_search import routes, search
from backend.position_search.encoding import canonical_fen, encode
from backend.position_search.search import build_index


@pytest.fixture
def position_search(tmp_path, monkeypatch):
    board = chess.Board()
    rng = random.Random(41)
    fens = {canonical_fen(board.fen())}
    for _ in range(60):
        if board.is_game_over():
            break
        board.push(rng.choice(list(board.legal_moves)))
        fens.add(canonical_fen(board.fen()))

    class MemoryStore:
        def writer_lock(self):
            return nullcontext()

        def stats(self):
            return {"incompatible": 0}

        def identity(self):
            return {"database": "test-corpus"}

        def encoded_rows(self):
            return ({"fen": fen, "features": encode(fen)} for fen in sorted(fens))

    store = MemoryStore()
    build_index(store, tmp_path, heap_mb=16, threads=1)
    monkeypatch.setenv("POSITIONS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(routes, "PositionStore", lambda conninfo: store)
    app = create_app()
    app.state.db = SimpleNamespace(conninfo="")
    # No app lifespan: this read-only route needs neither migrations nor background workers.
    client = TestClient(app)
    try:
        yield client, tmp_path, store
    finally:
        client.close()


def test_search_returns_top_30_in_score_order_and_excludes_normalized_self(position_search):
    client, _, _ = position_search
    source = chess.Board()
    source.halfmove_clock = 7
    source.fullmove_number = 12
    response = client.get("/api/positions/similar", params={"fen": source.fen(), "limit": 999})
    assert response.status_code == 200
    result = response.json()
    assert result["query_fen"] == chess.STARTING_FEN
    assert result["score_normalization"] == {"method": "linear", "ceiling": 210.0}
    matches = result["results"]
    assert len(matches) == 30
    assert [match["rank"] for match in matches] == list(range(1, 31))
    assert [match["score"] for match in matches] == sorted((match["score"] for match in matches), reverse=True)
    assert [match["raw_score"] for match in matches] == sorted((match["raw_score"] for match in matches), reverse=True)
    assert len({match["fen"] for match in matches}) == 30
    assert all(match["fen"] != chess.STARTING_FEN for match in matches)
    for match in matches:
        assert 0 <= match["score"] <= 1
        assert match["score"] == pytest.approx(min(match["raw_score"] / 210, 1))
        board = chess.Board(match["fen"])
        expected = chess.square_name(board.king(board.turn)) if board.is_check() else None
        assert match["check_square"] == expected


def test_capped_scores_keep_the_original_retrieval_order(position_search, monkeypatch):
    client, _, _ = position_search
    before = client.get("/api/positions/similar", params={"fen": chess.STARTING_FEN}).json()["results"]
    original_encode = search.encode

    def boosted_query(fen):
        features = original_encode(fen)
        return {**features, "tokens": features["tokens"] * 100}

    # Boosting every query token equally preserves raw ranking while exercising
    # a real Tantivy result set whose normalized scores all hit the ceiling.
    monkeypatch.setattr(search, "encode", boosted_query)
    response = client.get("/api/positions/similar", params={"fen": chess.STARTING_FEN})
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
    assert client.get("/api/positions/similar", params={"fen": fen}).status_code == 422


def test_missing_and_stale_indexes_are_recoverable(position_search):
    client, state, _ = position_search
    pointer = state / "index" / "current.json"
    manifest = json.loads(pointer.read_text())
    for change in ({"database": {"database": "other"}}, {"feature_revision": "changed"}, {"encoder": "old"}):
        pointer.write_text(json.dumps({**manifest, **change}))
        response = client.get("/api/positions/similar", params={"fen": chess.STARTING_FEN})
        assert response.status_code == 503
        assert "rebuild" in response.json()["detail"]
    pointer.unlink()
    response = client.get("/api/positions/similar", params={"fen": chess.STARTING_FEN})
    assert response.status_code == 503


def test_empty_index_and_database_failure(position_search, monkeypatch):
    client, state, store = position_search
    monkeypatch.setattr(store, "encoded_rows", lambda: iter(()))
    build_index(store, state, heap_mb=16, threads=1)
    response = client.get("/api/positions/similar", params={"fen": chess.STARTING_FEN})
    assert response.status_code == 200
    assert response.json()["results"] == []

    def unavailable():
        raise psycopg.OperationalError("private connection diagnostics")

    monkeypatch.setattr(store, "identity", unavailable)
    response = client.get("/api/positions/similar", params={"fen": chess.STARTING_FEN})
    assert response.status_code == 503
    assert "private" not in response.text
