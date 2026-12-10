"""Versioned corpus labels, independent of the model API and coach runtime."""
from datetime import datetime, timezone
import json


CONCEPT_LABEL_SCHEMA_VERSION = 1
# Version 1 is a permanent index-to-concept mapping. A vocabulary or ordering
# change requires a new schema version; never reinterpret existing vectors.
CONCEPT_ORDER_V1 = (
    "pawn_structure", "pawn_weakness", "pawn_break", "pawn_tension", "pawn_piece_relationship", "passed_pawn",
    "knight_play", "bishop_play", "rook_play", "queen_play", "piece_coordination",
    "immediate_tactic", "tactical_combination", "underlying_tactic", "tactical_threat",
    "attack_preparation", "attack_execution", "king_defense", "positional_defense", "counterplay",
    "conversion_attack", "conversion_simplification", "conversion_positional",
)


def validate_concept_labels(value: dict) -> None:
    if not isinstance(value, dict):
        raise ValueError("Concept labels must be an object")
    version = value.get("schema_version")
    if type(version) is not int or version != CONCEPT_LABEL_SCHEMA_VERSION:
        raise ValueError("Unsupported concept-label schema version")
    vector = value.get("multi_hot")
    if (not isinstance(vector, list) or len(vector) != len(CONCEPT_ORDER_V1)
            or any(type(bit) is not int or bit not in (0, 1) for bit in vector)):
        raise ValueError("Concept labels require exactly 23 integer 0/1 entries")
    metadata = value.get("metadata")
    if not isinstance(metadata, dict) or not {"prompt_version", "model", "source", "labeled_at"} <= metadata.keys():
        raise ValueError("Concept labels require prompt_version, model, source, and labeled_at metadata")
    if type(metadata["prompt_version"]) is not int or metadata["prompt_version"] < 1:
        raise ValueError("Prompt version must be a positive integer")
    if not isinstance(metadata["source"], str) or not metadata["source"].strip():
        raise ValueError("Label source must be a nonempty string")
    if metadata["model"] is not None and (not isinstance(metadata["model"], str) or not metadata["model"].strip()):
        raise ValueError("Model must be a nonempty string or null when unknown/not applicable")
    try:
        timestamp = datetime.fromisoformat(metadata["labeled_at"])
    except (TypeError, ValueError) as exc:
        raise ValueError("Label timestamp must be an ISO 8601 string with a timezone") from exc
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("Label timestamp must include a timezone")
    json.dumps(value, allow_nan=False)


def make_concept_labels(concepts: list[str], *, prompt_version: int, model: str | None,
                        source: str, labeled_at: str | None = None) -> dict:
    if (not isinstance(concepts, list) or any(concept not in CONCEPT_ORDER_V1 for concept in concepts)
            or len(concepts) != len(set(concepts))):
        raise ValueError("Concept identifiers must be known and unique")
    value = {
        "schema_version": CONCEPT_LABEL_SCHEMA_VERSION,
        "multi_hot": [int(concept in concepts) for concept in CONCEPT_ORDER_V1],
        "metadata": {"prompt_version": prompt_version, "model": model, "source": source,
                     "labeled_at": labeled_at if labeled_at is not None else datetime.now(timezone.utc).isoformat()},
    }
    validate_concept_labels(value)
    return value
