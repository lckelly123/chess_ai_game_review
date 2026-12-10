"""Docker/terminal entry point. No HTTP routes or application startup jobs."""
import argparse
import json
import os
from pathlib import Path
import sys

from dotenv import load_dotenv

from .download import download_chessbench
from .jobs import import_fens, encode_features
from .search import build_index, current_manifest, feature_revision, search_index, search_reference
from .storage import PositionStore


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("Must be at least 1")
    return number


def parser():
    cli = argparse.ArgumentParser(description="Offline, two-phase chess-position corpus")
    cli.add_argument("--state-dir", type=Path, default=Path(os.getenv("POSITIONS_STATE_DIR", "data/position-search")))
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Initialize the corpus table and backfill missing phases")
    commands.add_parser("status", help="Report corpus and search snapshot counts")
    ingest = commands.add_parser("import-fens", help="Phase one: import unique FENs with NULL features")
    ingest.add_argument("source", type=Path)
    ingest.add_argument("--batch-size", type=positive, default=2000)
    ingest.add_argument("--limit", type=positive, help="Maximum source records to process in this invocation")
    ingest.add_argument("--restart", action="store_true", help="Reread files; existing rows/features are preserved")
    encode = commands.add_parser("encode-features", help="Phase two: populate missing features")
    encode.add_argument("--batch-size", type=positive, default=500)
    encode.add_argument("--limit", type=positive)
    encode.add_argument("--regenerate", action="store_true", help="Explicitly replace existing features too")
    engine = commands.add_parser("analyze-engine", help="Save missing Stockfish evidence; requires the app image or full backend")
    engine.add_argument("--workers", type=positive, default=1, help="Concurrent engines, each using STOCKFISH_THREADS")
    engine.add_argument("--limit", type=positive, help="Maximum positions to attempt; completed evidence is reused")
    labeling = commands.add_parser("labeling-input", help="Read one exact classifier request; requires the full backend")
    labeling.add_argument("--fen", help="Corpus FEN; omit for the next eligible unlabeled middlegame")
    save = commands.add_parser("save-labels", help="Validate and save one annotation supplied as JSON")
    save.add_argument("--input", type=Path, help="JSON submission file; omit to read standard input")
    index = commands.add_parser("build-index", help="Publish a fresh search snapshot from populated features")
    index.add_argument("--heap-mb", type=positive, default=128)
    index.add_argument("--threads", type=positive, default=2)
    search = commands.add_parser("search", help="Retrieve similar FENs")
    search.add_argument("--fen", required=True)
    search.add_argument("--top", type=positive, default=10)
    search.add_argument("--include-self", action="store_true")
    search.add_argument("--engine", choices=["tantivy", "reference"], default="tantivy")
    download = commands.add_parser("download-chessbench", help="Download official data; defaults to the small test set")
    download.add_argument("--split", choices=["test", "train"], default="test")
    download.add_argument("--dataset", choices=["state_value", "behavioral_cloning", "action_value"], default="state_value")
    download.add_argument("--shard", type=int, default=0)
    download.add_argument("--destination", type=Path)
    return cli


def run(args):
    state = args.state_dir.resolve()
    state.mkdir(parents=True, exist_ok=True)
    if args.command == "download-chessbench":
        return download_chessbench(args.destination or state / "downloads", split=args.split,
                                   dataset=args.dataset, shard=args.shard)
    store = PositionStore(os.getenv("DATABASE_URL", ""))
    if args.command in {"init", "import-fens", "encode-features", "build-index", "analyze-engine"}:
        store.initialize()
    if args.command == "init":
        return {"table": "similarity_positions", "columns": ["fen", "features", "phase", "engine_analysis", "concept_labels"]}
    if args.command == "import-fens":
        return import_fens(store, args.source, state, batch_size=args.batch_size, limit=args.limit, restart=args.restart)
    if args.command == "encode-features":
        return encode_features(store, state, batch_size=args.batch_size, limit=args.limit, regenerate=args.regenerate)
    if args.command == "analyze-engine":
        from .engine_analysis import analyze_engine
        return analyze_engine(store, state, workers=args.workers, limit=args.limit)
    if args.command == "labeling-input":
        from .labeling import get_labeling_input
        return {"position": get_labeling_input(store, args.fen)}
    if args.command == "save-labels":
        from .labeling import submit_concept_labels
        submission = json.loads(args.input.read_text(encoding="utf-8-sig") if args.input else sys.stdin.read())
        required = {"fen", "concepts", "input_sha256", "source"}
        if not isinstance(submission, dict) or not required <= submission.keys() or submission.keys() - required - {"model"}:
            raise ValueError("Submission requires fen, concepts, input_sha256, source, and optional model")
        return submit_concept_labels(store, **submission)
    if args.command == "build-index":
        return build_index(store, state, heap_mb=args.heap_mb, threads=args.threads)
    if args.command == "search":
        if args.engine == "reference":
            return search_reference(store, args.fen, limit=args.top, include_self=args.include_self)
        return search_index(args.fen, state, limit=args.top, include_self=args.include_self, identity=store.identity())
    if args.command == "status":
        stats = store.stats()
        manifest = current_manifest(state)
        identity = store.identity()
        return {**stats, "index": manifest, "index_needs_rebuild": manifest is None or
                manifest.get("database") != identity or manifest.get("documents") != stats["encoded"] or
                manifest.get("feature_revision") != feature_revision(state) or stats["incompatible"] > 0}
    raise ValueError("Unknown command")


def main():
    load_dotenv()
    args = parser().parse_args()
    try:
        result = run(args)
    except KeyboardInterrupt:
        print("Interrupted; committed batches are preserved.", file=sys.stderr)
        return 130
    except Exception as exc:
        # Connection exception messages may contain user credentials. Do not
        # print raw libpq diagnostics from a command intended for saved logs.
        import psycopg
        message = "Database operation failed; check connection settings and database logs" if isinstance(exc, psycopg.Error) else str(exc)
        print(json.dumps({"error": message, "type": type(exc).__name__}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 2 if result.get("invalid", 0) or result.get("failed", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
