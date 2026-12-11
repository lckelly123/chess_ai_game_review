"""Dataset integrity, leakage prevention, and reproducible splitting."""

import hashlib
import json
from pathlib import Path
import random
import sys

import chess
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prepare_data import prepare_dataset, read_examples, split_examples
from backend.position_search.concept_labels import CONCEPT_ORDER_V1, make_concept_labels


@pytest.fixture
def snapshot():
    board = chess.Board()
    generator = random.Random(1729)
    positions = []
    for i in range(120):
        if board.is_game_over():
            board.reset()
        board.push(generator.choice(list(board.legal_moves)))
        concepts = [] if i % 8 == 0 else [CONCEPT_ORDER_V1[i % 23], CONCEPT_ORDER_V1[(i + 7) % 23]]
        positions.append({
            "fen": board.fen(),
            "concept_labels": make_concept_labels(
                concepts, prompt_version=1, source="test", model=None,
                labeled_at="2026-12-10T00:00:00Z",
            ),
        })
    return {"metadata": {"table": "similarity_positions"}, "positions": positions}


def test_saved_split_is_complete_disjoint_and_reproducible(snapshot, tmp_path):
    source = tmp_path / "source.json"
    source.write_text(json.dumps(snapshot), encoding="utf-8")
    before = source.read_bytes()
    first = prepare_dataset(source, tmp_path / "first", train_size=90)
    second = prepare_dataset(source, tmp_path / "second", train_size=90)
    assert source.read_bytes() == before
    assert first["file_sha256"] == second["file_sha256"]
    splits = {}
    for name in ("train", "validation"):
        contents = (tmp_path / "first" / f"{name}.jsonl").read_bytes()
        assert hashlib.sha256(contents).hexdigest() == first["file_sha256"][f"{name}.jsonl"]
        splits[name] = [json.loads(line) for line in contents.splitlines()]
        assert all(set(row) == {"fen", "target"} for row in splits[name])
    examples, _ = read_examples(snapshot["positions"])
    assert len(splits["train"]) == 90
    assert len(splits["validation"]) == len(examples) - 90
    train_fens = {row["fen"] for row in splits["train"]}
    validation_fens = {row["fen"] for row in splits["validation"]}
    assert train_fens.isdisjoint(validation_fens)
    assert train_fens | validation_fens == {row["fen"] for row in examples}
    assert first["concept_order"] == list(CONCEPT_ORDER_V1)
    assert all(count > 0 for info in first["splits"].values() for count in info["positive_counts"].values())
    assert sum(info["all_zero_targets"] for info in first["splits"].values()) == sum(not any(row["target"]) for row in examples)
    with pytest.raises(FileExistsError):
        prepare_dataset(source, tmp_path / "first", train_size=90)


def test_equivalent_positions_are_deduplicated_and_conflicts_rejected(snapshot):
    row = snapshot["positions"][1]
    equivalent = {**row, "fen": " ".join(row["fen"].split()[:4]) + " 42 100"}
    examples, filtering = read_examples([row, equivalent, {"fen": row["fen"], "concept_labels": None}])
    assert len(examples) == 1
    assert filtering == {"excluded_unlabeled": 1, "equivalent_duplicates_removed": 1}
    conflicting = {**equivalent, "concept_labels": snapshot["positions"][0]["concept_labels"]}
    with pytest.raises(ValueError, match="Conflicting"):
        read_examples([row, conflicting])


def test_empty_targets_survive_and_invalid_labels_are_rejected(snapshot):
    row = snapshot["positions"][0]
    examples, _ = read_examples([row])
    assert examples[0]["target"] == [0] * 23
    row["concept_labels"]["multi_hot"][0] = 2
    with pytest.raises(ValueError, match="0/1"):
        read_examples([row])


@pytest.mark.parametrize("train_size", [0, -1, 1000])
def test_invalid_split_size_fails(snapshot, train_size):
    examples, _ = read_examples(snapshot["positions"])
    with pytest.raises(ValueError, match="Training size"):
        split_examples(examples, train_size, seed=42)
