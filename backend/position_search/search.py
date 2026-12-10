"""Disk-backed BM25 index, published as immutable generations."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid

import tantivy

from .encoding import ENCODER_VERSION, canonical_fen, encode, feature_tokens
from .jobs import atomic_json, progress

INDEX_VERSION = "tantivy-bm25-v1"
# Rounded p99 of top-30 results for the 1,000-query calibration sample.
SIMILARITY_SCORE_CEILING = 210.0


def feature_revision(state_dir: Path):
    path = state_dir / "feature-revision.json"
    return json.loads(path.read_text())["revision"] if path.exists() else None


def current_manifest(state_dir: Path):
    pointer = state_dir / "index" / "current.json"
    return json.loads(pointer.read_text()) if pointer.exists() else None


def build_index(store, state_dir: Path, *, heap_mb=128, threads=2):
    if threads < 1 or heap_mb * 1024 * 1024 < threads * 3_000_000:
        raise ValueError("Index heap must provide at least 3 MB per indexing thread")
    with store.writer_lock():
        if store.stats()["incompatible"]:
            raise ValueError("Incompatible features found; run encode-features --regenerate first")
        generation = uuid.uuid4().hex
        directory = state_dir / "index" / generation
        directory.mkdir(parents=True)
        builder = tantivy.SchemaBuilder()
        builder.add_text_field("fen", stored=True, tokenizer_name="raw", index_option="basic")
        builder.add_text_field("features", tokenizer_name="raw", index_option="freq")
        index = tantivy.Index(builder.build(), path=str(directory))
        writer = index.writer(heap_size=heap_mb * 1024 * 1024, num_threads=threads)
        count = 0
        try:
            for row in store.encoded_rows():
                writer.add_document(tantivy.Document(fen=row["fen"], features=feature_tokens(row["features"])))
                count += 1
                if count % 10000 == 0:
                    progress(job="index", indexed=count)
            writer.commit()
            writer.wait_merging_threads()
        except BaseException:
            # Never change current.json on an unsuccessful build.
            del writer
            raise
        manifest = {"generation": generation, "documents": count, "encoder": ENCODER_VERSION,
                    "index_version": INDEX_VERSION, "database": store.identity(),
                    "feature_revision": feature_revision(state_dir),
                    "built_at": datetime.now(timezone.utc).isoformat()}
        atomic_json(directory / "manifest.json", manifest)
        atomic_json(state_dir / "index" / "current.json", manifest)
        return manifest


def search_index(fen: str, state_dir: Path, *, limit=10, include_self=False, identity=None):
    """Return structural scores; limit=None includes every document, even zero hits."""
    fen = canonical_fen(fen)
    manifest = current_manifest(state_dir)
    if not manifest:
        raise ValueError("No index exists; run build-index first")
    if manifest.get("encoder") != ENCODER_VERSION or manifest.get("index_version") != INDEX_VERSION:
        raise ValueError("Incompatible index; run build-index")
    if identity is not None and manifest.get("database") != identity:
        raise ValueError("Index belongs to a different database; run build-index")
    if manifest.get("feature_revision") != feature_revision(state_dir):
        raise ValueError("Features changed since the index was built; run build-index")
    generation = manifest["generation"]
    if not isinstance(generation, str) or len(generation) != 32 or any(c not in "0123456789abcdef" for c in generation):
        raise ValueError("Invalid index generation")
    index = tantivy.Index.open(str(state_dir / "index" / generation))
    clauses = []
    for token, count in Counter(feature_tokens(encode(fen))).items():
        term = tantivy.Query.term_query(index.schema, "features", token, index_option="freq")
        clauses.append((tantivy.Occur.Should, tantivy.Query.boost_query(term, float(count))))
    query = tantivy.Query.boolean_query(clauses)
    if limit is None:
        # Include zero-token matches without changing existing BM25 scores. This
        # also lets concept retrieval verify that every candidate is indexed.
        query = tantivy.Query.boolean_query([
            (tantivy.Occur.Should, query),
            (tantivy.Occur.Should, tantivy.Query.boost_query(tantivy.Query.all_query(), 0.0)),
        ])
    if not include_self:
        query = tantivy.Query.boolean_query([
            (tantivy.Occur.Must, query),
            (tantivy.Occur.MustNot, tantivy.Query.term_query(index.schema, "fen", fen, index_option="basic")),
        ])
    searcher = index.searcher()
    hit_limit = manifest["documents"] if limit is None else limit
    hits = searcher.search(query, limit=hit_limit, count=False).hits if hit_limit else []
    # Normalize only after ranking: capped scores must not reorder the hits.
    results = [{"rank": rank, "fen": searcher.doc(address)["fen"][0],
                "score": min(1.0, max(0.0, score / SIMILARITY_SCORE_CEILING)), "raw_score": score}
               for rank, (score, address) in enumerate(hits, 1)]
    return {"query_fen": fen, "engine": INDEX_VERSION, "indexed": manifest["documents"],
            "score_normalization": {"method": "linear", "ceiling": SIMILARITY_SCORE_CEILING},
            "built_at": manifest["built_at"], "results": results}


def search_reference(store, fen, *, limit=10, include_self=False):
    """Raw diagnostic baseline; its BM25 convention has no calibrated 0-1 scale."""
    from rank_bm25 import BM25Okapi
    if store.stats()["encoded"] > 10000:
        raise ValueError("Reference search is limited to 10,000 positions; use the Tantivy index for large corpora")
    fen = canonical_fen(fen)
    rows = list(store.encoded_rows())
    if not rows:
        return {"query_fen": fen, "engine": "rank-bm25", "results": []}
    corpus = [feature_tokens(row["features"]) for row in rows]
    scores = BM25Okapi(corpus).get_scores(feature_tokens(encode(fen)))
    ranked = sorted(((float(score), row["fen"]) for score, row in zip(scores, rows)
                     if include_self or row["fen"] != fen), key=lambda item: (-item[0], item[1]))
    return {"query_fen": fen, "engine": "rank-bm25", "results": [
        {"rank": rank, "fen": candidate, "score": score}
        for rank, (score, candidate) in enumerate(ranked[:limit], 1)]}
