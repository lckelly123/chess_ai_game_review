from copy import deepcopy

import chess
from psycopg.types.json import Jsonb
import pytest

# Request parity needs the full app runtime. Run this file in the `tests`
# service; the lightweight ingestion worker intentionally lacks these modules.
classifier = pytest.importorskip("backend.concepts.classifier")

from backend.position_search.concept_labels import CONCEPT_ORDER_V1
from backend.position_search.labeling import LabelingConflict, get_labeling_input, submit_concept_labels
from backend.tests.position_fixtures import position_evidence


FEN = "r2q1rk1/ppp2ppp/2np1n2/4p3/4P3/2NP1N2/PPP2PPP/R2Q1RK1 w - - 0 1"


def prepare(store):
    evidence = position_evidence(FEN)
    store.insert_fens([FEN])
    store.save_engine_analysis(FEN, evidence)
    return evidence


def test_input_is_exact_classifier_request_and_fetch_does_not_write(store):
    evidence = prepare(store)
    packet = get_labeling_input(store)
    assert packet["request"] == classifier.build_request(FEN, evidence)
    assert packet["concept_order"] == list(CONCEPT_ORDER_V1)
    assert packet == get_labeling_input(store, FEN)
    assert store.stats()["concept_labeled"] == 0


def test_input_selection_skips_opening_terminal_missing_engine_and_labeled_rows(store):
    store.insert_fens([chess.STARTING_FEN, "7k/6Q1/5K2/8/8/8/8/8 b - - 0 1", FEN])
    store.save_engine_analysis(chess.STARTING_FEN, position_evidence(chess.STARTING_FEN))
    assert get_labeling_input(store) is None
    store.save_engine_analysis(FEN, position_evidence(FEN))
    packet = get_labeling_input(store)
    submit_concept_labels(store, FEN, [], input_sha256=packet["input_sha256"], source="test")
    assert get_labeling_input(store) is None
    with pytest.raises(LabelingConflict, match="already"):
        get_labeling_input(store, FEN)
    with pytest.raises(ValueError, match="middlegame"):
        get_labeling_input(store, chess.STARTING_FEN)


def test_submission_preserves_data_records_provenance_and_is_idempotent(store):
    prepare(store)
    packet = get_labeling_input(store)
    with store.connect() as db:
        before = db.execute("SELECT fen,features,phase,engine_analysis FROM similarity_positions").fetchall()
    args = dict(input_sha256=packet["input_sha256"], source="codex", model=None)
    saved = submit_concept_labels(store, FEN, ["pawn_break", "piece_coordination"], **args)
    assert saved["status"] == "saved"
    labels = saved["concept_labels"]
    assert {i for i, bit in enumerate(labels["multi_hot"]) if bit} == {2, 10}
    assert labels["metadata"]["model"] is None
    assert labels["metadata"]["source"] == "codex"
    assert labels["metadata"]["prompt_sha256"] == packet["prompt_sha256"]
    retry = submit_concept_labels(store, FEN, ["pawn_break", "piece_coordination"], **args)
    assert retry["status"] == "already_saved" and retry["concept_labels"] == labels
    with pytest.raises(LabelingConflict):
        submit_concept_labels(store, FEN, ["rook_play"], **args)
    with store.connect() as db:
        assert db.execute("SELECT fen,features,phase,engine_analysis FROM similarity_positions").fetchall() == before


@pytest.mark.parametrize("change", ["wrong_fingerprint", "engine", "prompt"])
def test_stale_or_wrong_input_is_rejected_without_writing(store, monkeypatch, tmp_path, change):
    evidence = prepare(store)
    packet = get_labeling_input(store)
    fingerprint = packet["input_sha256"]
    if change == "wrong_fingerprint":
        fingerprint = "0" * 64
    elif change == "engine":
        evidence = deepcopy(evidence)
        evidence["top_moves"][0]["score"]["cp"] = 321
        with store.connect() as db:
            db.execute("UPDATE similarity_positions SET engine_analysis=%s WHERE fen=%s", (Jsonb(evidence), FEN))
    else:
        prompt = tmp_path / "prompt.md"
        prompt.write_text(classifier.PROMPT_PATH.read_text(encoding="utf-8") + "\nChanged rubric.\n", encoding="utf-8")
        monkeypatch.setattr(classifier, "PROMPT_PATH", prompt)
    with pytest.raises(LabelingConflict, match="input changed"):
        submit_concept_labels(store, FEN, ["pawn_break"], input_sha256=fingerprint, source="test")
    assert store.stats()["concept_labeled"] == 0


def test_unknown_labels_and_foreign_position_cannot_be_saved(store):
    prepare(store)
    packet = get_labeling_input(store)
    with pytest.raises(ValueError, match="known and unique"):
        submit_concept_labels(store, FEN, ["invented"], input_sha256=packet["input_sha256"], source="test")
    with pytest.raises(ValueError, match="not in"):
        submit_concept_labels(store, chess.STARTING_FEN, [], input_sha256=packet["input_sha256"], source="test")
    assert store.stats()["concept_labeled"] == 0
