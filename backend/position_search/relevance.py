"""Position-concept relevance combined with the existing structural score."""
from ..performance import CONCEPT_PILLARS
from .concept_labels import CONCEPT_ORDER_V1, validate_concept_labels
from .encoding import canonical_fen
from .search import search_index

PILLAR_MATCH_CREDIT = 0.25
CONCEPT_WEIGHT = 0.70
STRUCTURE_WEIGHT = 0.30


def valid_target_concepts(concepts):
    return (isinstance(concepts, list) and bool(concepts)
            and all(isinstance(c, str) and c in CONCEPT_PILLARS for c in concepts)
            and len(concepts) == len(set(concepts)))


def concept_score(targets, candidates):
    """Directional coverage: unrelated extra labels never penalize a candidate."""
    if not valid_target_concepts(targets):
        raise ValueError("Search requires at least one classified position concept")
    candidates = set(candidates)
    pillars = {CONCEPT_PILLARS[c] for c in candidates}
    return sum(1.0 if c in candidates else PILLAR_MATCH_CREDIT if CONCEPT_PILLARS[c] in pillars else 0.0
               for c in targets) / len(targets)


def search_relevant_positions(store, fen, concepts, state_dir, *, limit=30):
    if not valid_target_concepts(concepts):
        raise ValueError("Search requires at least one classified position concept")
    fen = canonical_fen(fen)
    # Keep BM25's existing corpus statistics and calibration. Never shortlist by
    # structure before scoring concepts: a weak structural match can rank first.
    structural = search_index(fen, state_dir, limit=None, include_self=False, identity=store.identity())
    scores = {row["fen"]: row for row in structural["results"]}
    ranked = []
    for row in store.labeled_middlegame_rows():
        candidate_fen = row["fen"]
        if candidate_fen == fen:
            continue
        labels = row["concept_labels"]
        validate_concept_labels(labels)
        candidate_concepts = [c for c, bit in zip(CONCEPT_ORDER_V1, labels["multi_hot"]) if bit]
        classification = concept_score(concepts, candidate_concepts)
        # A zero-token match is explicitly present with score zero. A missing
        # document means the index cannot score the full labeled corpus yet.
        if candidate_fen not in scores:
            raise ValueError("Labeled position is missing from the index; encode features and rebuild-index")
        match = scores[candidate_fen]
        structure = match["score"]
        ranked.append({"fen": candidate_fen, "concept_score": classification, "structure_score": structure,
                       "raw_score": match["raw_score"],
                       "score": CONCEPT_WEIGHT * classification + STRUCTURE_WEIGHT * structure})
    ranked.sort(key=lambda row: (-row["score"], -row["raw_score"], row["fen"]))
    return {**structural, "engine": "concept-bm25-v1", "target_concepts": concepts, "scored": len(ranked),
            "weights": {"concept": CONCEPT_WEIGHT, "structure": STRUCTURE_WEIGHT,
                        "pillar_match": PILLAR_MATCH_CREDIT},
            "results": [{**row, "rank": rank} for rank, row in enumerate(ranked[:limit], 1)]}
