from copy import deepcopy

import chess
import psycopg
from psycopg.types.json import Jsonb
import pytest

from backend.position_search.concept_labels import make_concept_labels, validate_concept_labels
from backend.position_search.encoding import canonical_fen, encode


def labels(concepts=None):
    return make_concept_labels(concepts or [], prompt_version=1, model=None, source="test",
                               labeled_at="2026-12-10T00:00:00Z")


def test_search_candidates_include_only_labeled_middlegames(store):
    board = chess.Board("r2q1rk1/ppp2ppp/2np1n2/4p3/4P3/2NP1N2/PPP2PPP/R2Q1RK1 w - - 0 1")
    midd = [canonical_fen(board.fen())]
    for _ in range(2):
        board.push(next(iter(board.legal_moves)))
        midd.append(canonical_fen(board.fen()))
    other = [chess.STARTING_FEN, "8/5pk1/6p1/8/8/6P1/5PK1/8 w - - 0 1"]
    store.insert_fens(midd + other)
    for fen in [midd[0], *other]:
        store.save_concept_labels(fen, labels(["bishop_play"]))
    store.save_concept_labels(midd[1], labels([]))
    candidates = list(store.labeled_middlegame_rows(batch_size=1))
    assert {row["fen"] for row in candidates} == set(midd[:2])


def test_known_concepts_have_stable_bit_positions():
    value = labels(["pawn_break", "bishop_play", "conversion_positional"])
    expected = [0] * 23
    expected[2] = expected[7] = expected[22] = 1
    assert value["schema_version"] == 1 and value["multi_hot"] == expected
    assert value["metadata"]["model"] is None


@pytest.mark.parametrize("concepts", [["unknown_concept"], ["pawn_break", "pawn_break"]])
def test_unknown_and_duplicate_concepts_are_rejected(concepts):
    with pytest.raises(ValueError):
        labels(concepts)


def malformed_payload(case):
    value = labels()
    if case == "version":
        value["schema_version"] = 2
    elif case == "short":
        value["multi_hot"].pop()
    elif case in {"nonbinary", "boolean", "null_bit", "nested"}:
        value["multi_hot"][0] = {"nonbinary": 2, "boolean": True, "null_bit": None, "nested": [0]}[case]
    elif case == "missing_metadata":
        del value["metadata"]
    elif case == "missing_model":
        del value["metadata"]["model"]
    elif case == "source":
        value["metadata"]["source"] = ""
    elif case == "prompt_version":
        value["metadata"]["prompt_version"] = 1.5
    return value


@pytest.mark.parametrize("case", [
    "version", "short", "nonbinary", "boolean", "null_bit", "nested",
    "missing_metadata", "missing_model", "source", "prompt_version",
])
def test_invalid_labels_are_rejected_in_python_and_sql(store, case):
    value = malformed_payload(case)
    with pytest.raises(ValueError):
        validate_concept_labels(value)
    fen = canonical_fen(chess.STARTING_FEN)
    store.insert_fens([fen])
    with pytest.raises(psycopg.errors.CheckViolation), store.connect() as db:
        db.execute("UPDATE similarity_positions SET concept_labels=%s WHERE fen=%s", (Jsonb(value), fen))


@pytest.mark.parametrize("timestamp", ["not-a-date", "2026-12-10T00:00:00", None])
def test_timestamps_must_be_valid_and_timezone_aware(timestamp):
    value = labels()
    value["metadata"]["labeled_at"] = timestamp
    with pytest.raises(ValueError):
        validate_concept_labels(value)


def test_column_upgrade_preserves_existing_data_and_leaves_labels_null(store):
    fen = canonical_fen(chess.STARTING_FEN)
    store.insert_fens([fen])
    store.save_features([(fen, encode(fen))])
    store.save_engine_analysis(fen, {"fen": fen, "test_evidence": True})
    with store.connect() as db:
        before = db.execute("SELECT fen,features,phase,engine_analysis FROM similarity_positions").fetchall()
        db.execute("ALTER TABLE similarity_positions DROP COLUMN concept_labels")
    store.initialize()
    store.initialize()
    with store.connect() as db:
        assert db.execute("SELECT fen,features,phase,engine_analysis FROM similarity_positions").fetchall() == before
        assert db.execute("SELECT concept_labels FROM similarity_positions").fetchone()["concept_labels"] is None
    assert store.stats()["concept_labeled"] == 0


def test_zero_vector_is_completed_and_saves_do_not_replace_labels(store):
    fen = canonical_fen(chess.STARTING_FEN)
    store.insert_fens([fen])
    value = labels()
    assert store.save_concept_labels(fen, value) == 1
    replacement = deepcopy(value)
    replacement["multi_hot"][2] = 1
    assert store.save_concept_labels(fen, replacement) == 0
    store.initialize()
    with store.connect() as db:
        assert db.execute("SELECT concept_labels FROM similarity_positions").fetchone()["concept_labels"] == value
    assert store.stats()["concept_labeled"] == 1
