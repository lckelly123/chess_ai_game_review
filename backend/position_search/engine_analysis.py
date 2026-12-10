"""Resumable corpus analysis using the app's exact Stockfish evidence routine."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
import json
from time import monotonic

import chess

from .jobs import error_log, progress

ENGINE_ANALYSIS_VERSION = 1


def analyze_engine(store, state_dir, *, workers=1, limit=None, analyzer=None, settings=None):
    if workers < 1 or (limit is not None and limit < 1):
        raise ValueError("Workers and limit must be positive")
    if analyzer is None:
        # The lightweight import/index worker intentionally has no coach runtime
        # or Stockfish. Run this command in the app image or full local backend.
        from ..coach.position_classification import analyze_position
        from ..coach.stockfish import StockfishSettings
        analyzer = analyze_position
        settings = settings or StockfishSettings.from_env()
        settings.executable()

    result = {"processed": 0, "analyzed": 0, "failed": 0, "terminal": 0}
    errors = error_log(state_dir, "engine")
    started = monotonic()
    configuration = asdict(settings) if settings is not None else None

    def evaluate(fen):
        begin = monotonic()
        evidence = analyzer(fen, settings)
        board = chess.Board(fen)
        terminal = board.is_game_over()
        expected_count = 0 if terminal else min(5, board.legal_moves.count())
        if (evidence.get("fen") != fen
                or evidence.get("perspective") != ("White" if board.turn else "Black")
                or len(evidence.get("top_moves", [])) != expected_count):
            raise ValueError("Engine evidence does not match the FEN, perspective, or candidate count")
        evidence = {**evidence, "analysis_metadata": {
            "version": ENGINE_ANALYSIS_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "settings": configuration, "elapsed_seconds": round(monotonic() - begin, 3),
            "history_mode": "fen_only", "root_scope": "all_legal_moves", "terminal": terminal,
        }}
        # Fail before persistence if an analyzer ever emits non-JSON or NaN data.
        json.dumps(evidence, allow_nan=False)
        return evidence

    with store.writer_lock(), errors.open("a", encoding="utf-8") as log, ThreadPoolExecutor(max_workers=workers) as pool:
        progress(job="engine", event="started", workers=workers, settings=configuration, **result)
        after = ""
        while limit is None or result["processed"] < limit:
            count = workers * 4
            if limit is not None:
                count = min(count, limit - result["processed"])
            rows = store.pending_engine(after, count)
            if not rows:
                break
            # Failed positions remain NULL, but are attempted only once per run.
            after = rows[-1]["fen"]
            futures = {pool.submit(evaluate, row["fen"]): row["fen"] for row in rows}
            for future in as_completed(futures):
                fen = futures[future]
                result["processed"] += 1
                try:
                    evidence = future.result()
                except Exception as exc:
                    result["failed"] += 1
                    log.write(json.dumps({"fen": fen, "error": f"{type(exc).__name__}: {exc}"}) + "\n")
                    log.flush()
                else:
                    # Commit each result immediately. Do not overwrite completed
                    # evidence or invalidate the independent feature search index.
                    saved = store.save_engine_analysis(fen, evidence)
                    result["analyzed"] += saved
                    result["terminal"] += saved * evidence["analysis_metadata"]["terminal"]
                if result["processed"] == 1 or result["processed"] % 10 == 0:
                    progress(job="engine", elapsed_seconds=round(monotonic() - started, 1), **result)

    result["elapsed_seconds"] = round(monotonic() - started, 1)
    result["error_report"] = str(errors) if result["failed"] else None
    return result
