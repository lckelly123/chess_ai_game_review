"""Split a saved corpus snapshot into raw FEN/target pairs, without tensor encoding."""

import argparse
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sys

import numpy as np
from iterstrat.ml_stratifiers import MultilabelStratifiedShuffleSplit

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from backend.position_search.concept_labels import (
    CONCEPT_LABEL_SCHEMA_VERSION, CONCEPT_ORDER_V1, validate_concept_labels,
)
from backend.position_search.encoding import canonical_fen


DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def read_examples(positions: list[dict]) -> tuple[list[dict], dict]:
    """Validate labels and collapse equivalent FENs without combining conflicting targets."""
    examples = {}
    excluded_unlabeled = duplicates = 0
    for row in positions:
        labels = row["concept_labels"]
        if labels is None:
            excluded_unlabeled += 1
            continue
        validate_concept_labels(labels)
        fen = canonical_fen(row["fen"])
        target = labels["multi_hot"]
        if fen in examples:
            if examples[fen]["target"] != target:
                raise ValueError(f"Conflicting labels for equivalent position: {fen}")
            duplicates += 1
        else:
            examples[fen] = {"fen": fen, "target": target.copy()}
    return [examples[fen] for fen in sorted(examples)], {
        "excluded_unlabeled": excluded_unlabeled,
        "equivalent_duplicates_removed": duplicates,
    }


def split_examples(examples: list[dict], train_size: int, seed: int) -> tuple[list[dict], list[dict]]:
    """Stratify all concepts and empty targets, then match the requested split size."""
    if not 0 < train_size < len(examples):
        raise ValueError("Training size must leave at least one example in each split.")
    targets = np.array([row["target"] for row in examples], dtype=int)
    # Treat completed all-zero annotations as another category for balancing.
    labels = np.column_stack([targets, ~targets.any(axis=1)])
    splitter = MultilabelStratifiedShuffleSplit(
        n_splits=1, train_size=train_size, test_size=len(examples) - train_size,
        random_state=seed,
    )
    train_indices, _ = next(splitter.split(np.zeros(len(examples)), labels))
    in_train = np.zeros(len(examples), dtype=bool)
    in_train[train_indices] = True

    # Iterative stratification may differ from the requested size by a few rows.
    # Move the rows with the smallest weighted label-count error, preserving
    # coverage for categories already represented in both sets.
    totals = labels.sum(axis=0)
    desired = totals * train_size / len(examples)
    while in_train.sum() != train_size:
        removing = in_train.sum() > train_size
        candidates = np.flatnonzero(in_train if removing else ~in_train)
        counts = labels[in_train].sum(axis=0)
        next_counts = counts + (-1 if removing else 1) * labels[candidates]
        shared = (counts > 0) & (counts < totals)
        preserves_coverage = ((next_counts[:, shared] > 0)
                              & (next_counts[:, shared] < totals[shared])).all(axis=1)
        costs = ((next_counts - desired) ** 2 / np.maximum(totals, 1)).sum(axis=1)
        costs[~preserves_coverage] = np.inf
        if not np.isfinite(costs).any():
            raise ValueError("Exact split size would remove existing label coverage.")
        selected = candidates[np.argmin(costs)]
        in_train[selected] = not removing

    return ([row for row, selected in zip(examples, in_train) if selected],
            [row for row, selected in zip(examples, in_train) if not selected])


def split_summary(rows: list[dict]) -> dict:
    return {
        "examples": len(rows),
        "all_zero_targets": sum(not any(row["target"]) for row in rows),
        "positive_counts": {
            concept: sum(row["target"][i] for row in rows)
            for i, concept in enumerate(CONCEPT_ORDER_V1)
        },
    }


def prepare_dataset(source: Path, output_dir: Path, train_size: int = 3250,
                    seed: int = 42, overwrite: bool = False) -> dict:
    source = source.resolve()
    output_dir = output_dir.resolve()
    paths = [output_dir / name for name in ("train.jsonl", "validation.jsonl", "metadata.json")]
    if source in paths:
        raise ValueError("The source snapshot must be separate from the output files.")
    if not overwrite and any(path.exists() for path in paths):
        raise FileExistsError("Dataset already exists. Use --overwrite to explicitly replace the split.")

    source_bytes = source.read_bytes()
    snapshot = json.loads(source_bytes)
    examples, filtering = read_examples(snapshot["positions"])
    train, validation = split_examples(examples, train_size, seed)
    splits = {"train": train, "validation": validation}
    encoded = {
        f"{name}.jsonl": "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows).encode("utf-8")
        for name, rows in splits.items()
    }
    metadata = {
        "dataset_schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "record_fields": {"fen": "input: full canonical FEN", "target": "23 integer multi-hot labels"},
        "label_schema_version": CONCEPT_LABEL_SCHEMA_VERSION,
        "concept_order": list(CONCEPT_ORDER_V1),
        "source": {
            "file": source.name,
            "sha256": hashlib.sha256(source_bytes).hexdigest(),
            **snapshot["metadata"],
        },
        "selection": "Completed middlegame classifications; all-zero targets retained.",
        "filtering": filtering,
        "split": {
            "method": "iterative multilabel stratification with exact-size adjustment",
            "seed": seed,
            "requested_train_size": train_size,
            "grouping": "Equivalent canonical FENs are deduplicated; source game IDs are unavailable.",
        },
        "preprocessing": "Raw FENs only. Lc0 tensor encoding is deferred.",
        "preparation_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "environment": {
            "python": platform.python_version(),
            **{name: version(name) for name in ("chess", "numpy", "scipy", "scikit-learn", "iterative-stratification")},
        },
        "splits": {name: split_summary(rows) for name, rows in splits.items()},
        "file_sha256": {name: hashlib.sha256(content).hexdigest() for name, content in encoded.items()},
    }
    # Publish the manifest last so its hashes can be used to verify the files.
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in encoded.items():
        (output_dir / name).write_bytes(content)
    paths[-1].write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DATA_DIR / "source.json")
    parser.add_argument("--output-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--train-size", type=int, default=3250)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    metadata = prepare_dataset(args.source, args.output_dir, args.train_size, args.seed, args.overwrite)
    print(json.dumps({name: info["examples"] for name, info in metadata["splits"].items()}))


if __name__ == "__main__":
    main()
