"""Fetch the existing classifier request and save a separately supplied annotation.

No engine search or model request is made here. These functions require the full
backend runtime because the request is built by the existing concept classifier.
"""
import hashlib
import json
from typing import get_args

import chess
from psycopg.types.json import Jsonb

from .concept_labels import CONCEPT_LABEL_SCHEMA_VERSION, CONCEPT_ORDER_V1, make_concept_labels
from .encoding import canonical_fen


class LabelingConflict(ValueError):
    pass


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def _assemble(row):
    # Import lazily so ingestion/search still work in the lightweight image.
    from ..concepts.classifier import CONCEPT_VERSION, Concept, build_request

    if get_args(Concept) != CONCEPT_ORDER_V1:
        raise ValueError("Classifier vocabulary has changed; define a new label schema before annotating")
    if row["phase"] != "midd":
        raise ValueError("Concept labeling requires a middlegame row")
    if chess.Board(row["fen"]).is_game_over():
        raise ValueError("Terminal positions cannot be concept-labeled")
    evidence = row["engine_analysis"]
    if not isinstance(evidence, dict) or not isinstance(evidence.get("top_moves"), list) or not evidence["top_moves"]:
        raise ValueError("Position has no saved engine candidates")
    request = build_request(row["fen"], evidence)
    packet = {"fen": row["fen"], "schema_version": CONCEPT_LABEL_SCHEMA_VERSION,
              "concept_order": list(CONCEPT_ORDER_V1), "prompt_version": CONCEPT_VERSION,
              "request": request}
    packet["input_sha256"] = _digest(packet)
    packet["prompt_sha256"] = hashlib.sha256(request["input"][0]["content"].encode("utf-8")).hexdigest()
    return packet


def get_labeling_input(store, fen: str | None = None):
    """Return one exact request, or None when no eligible unlabeled rows remain.

    An omitted FEN selects the next row in deterministic FEN order. This is a
    read-only fetch, not a claim; submission detects concurrent/stale changes.
    """
    with store.connect() as db:
        db.execute("SET TRANSACTION READ ONLY")
        if fen is None:
            row = db.execute("""SELECT fen,phase,engine_analysis,concept_labels FROM similarity_positions
                WHERE phase='midd' AND concept_labels IS NULL
                    AND CASE WHEN jsonb_typeof(engine_analysis->'top_moves')='array'
                        THEN jsonb_array_length(engine_analysis->'top_moves')>0 ELSE FALSE END
                ORDER BY fen LIMIT 1""").fetchone()
            if row is None:
                return None
        else:
            row = db.execute("""SELECT fen,phase,engine_analysis,concept_labels
                FROM similarity_positions WHERE fen=%s""", (canonical_fen(fen),)).fetchone()
            if row is None:
                raise ValueError("Position is not in the FEN corpus")
        if row["concept_labels"] is not None:
            raise LabelingConflict("Position already has concept labels")
        return _assemble(row)


def submit_concept_labels(store, fen: str, concepts: list[str], *, input_sha256: str,
                          source: str, model: str | None = None):
    """Bind an annotation to the input that was read, then atomically save it.

    Concept IDs are converted to the fixed multi-hot ordering. Provenance names
    the actual labeler; the reference request's model is never used as a default.
    An identical retry returns the original save; different labels cannot replace it.
    """
    fen = canonical_fen(fen)
    with store.connect() as db:
        row = db.execute("""SELECT fen,phase,engine_analysis,concept_labels FROM similarity_positions
            WHERE fen=%s FOR UPDATE""", (fen,)).fetchone()
        if row is None:
            raise ValueError("Position is not in the FEN corpus")
        packet = _assemble(row)
        if input_sha256 != packet["input_sha256"]:
            raise LabelingConflict("Classifier input changed or the fingerprint is wrong; fetch the position again")
        labels = make_concept_labels(concepts, prompt_version=packet["prompt_version"], source=source, model=model)
        labels["metadata"].update(input_sha256=input_sha256, prompt_sha256=packet["prompt_sha256"],
                                  selected_concepts=list(concepts))
        existing = row["concept_labels"]
        if existing is not None:
            if (existing["schema_version"] == labels["schema_version"] and existing["multi_hot"] == labels["multi_hot"]
                    and all(existing["metadata"].get(key) == labels["metadata"].get(key)
                            for key in ("input_sha256", "source", "model", "selected_concepts"))):
                return {"status": "already_saved", "fen": fen, "concept_labels": existing}
            raise LabelingConflict("Position already has different concept labels; no data was replaced")
        db.execute("UPDATE similarity_positions SET concept_labels=%s WHERE fen=%s", (Jsonb(labels), fen))
        return {"status": "saved", "fen": fen, "concept_labels": labels}
