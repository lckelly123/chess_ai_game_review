"""Bounded batches, commit-before-checkpoint ordering, and restartable jobs."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import uuid

from .encoding import canonical_fen, encode, ENCODER_VERSION
from .sources import records, source_files


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def progress(**fields):
    print(json.dumps(fields), file=sys.stderr, flush=True)


def fingerprint(path: Path):
    stat = path.stat()
    with path.open("rb") as stream:
        digest = hashlib.sha256(stream.read(65536))
        stream.seek(max(0, stat.st_size - 65536))
        digest.update(stream.read(65536))
    return {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
            "sample_sha256": digest.hexdigest(), "normalization": 1}


def error_log(state_dir: Path, job: str):
    directory = state_dir / "errors"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return directory / f"{job}-{stamp}-{uuid.uuid4().hex[:8]}.jsonl"


def import_fens(store, source: Path, state_dir: Path, *, batch_size=2000, limit=None, restart=False):
    result = {"read": 0, "inserted": 0, "duplicates": 0, "invalid": 0, "files_complete": 0}
    errors = error_log(state_dir, "import")
    identity = store.identity()
    with store.writer_lock(), errors.open("a", encoding="utf-8") as log:
        for path in source_files(source):
            source_id = fingerprint(path)
            key = hashlib.sha256(json.dumps([identity, source_id], sort_keys=True).encode()).hexdigest()
            checkpoint_path = state_dir / "imports" / f"{key}.json"
            saved = json.loads(checkpoint_path.read_text()) if checkpoint_path.exists() and not restart else {}
            start = saved.get("next_record", 0)
            batch, last, batch_read = [], start, 0

            def flush(complete=False):
                nonlocal batch, batch_read
                inserted = store.insert_fens(batch)
                result["inserted"] += inserted
                result["duplicates"] += len(batch) - inserted
                # A crash after commit and before this write only replays an
                # idempotent insert. Never checkpoint uncommitted records.
                atomic_json(checkpoint_path, {"source": source_id, "database": identity,
                                             "next_record": last, "complete": complete})
                progress(job="import", source=path.name, next_record=last, **result)
                batch, batch_read = [], 0

            if saved.get("complete"):
                result["files_complete"] += 1
                continue
            stopped = False
            for number, raw_fen, error in records(path, start):
                if limit is not None and result["read"] >= limit:
                    stopped = True
                    break
                last = number
                result["read"] += 1
                batch_read += 1
                try:
                    if error:
                        raise ValueError(error)
                    batch.append(canonical_fen(raw_fen))
                except (ValueError, TypeError) as exc:
                    result["invalid"] += 1
                    log.write(json.dumps({"source": str(path), "record": number - 1, "error": str(exc)}) + "\n")
                    log.flush()
                if batch_read >= batch_size:
                    flush()
            flush(complete=not stopped)
            if not stopped:
                result["files_complete"] += 1
            if limit is not None and result["read"] >= limit:
                break
    result["error_report"] = str(errors) if result["invalid"] else None
    return result


def encode_features(store, state_dir: Path, *, batch_size=500, limit=None, regenerate=False, encoder=encode):
    result = {"processed": 0, "encoded": 0, "failed": 0, "version": ENCODER_VERSION}
    errors = error_log(state_dir, "encode")
    after = ""
    with store.writer_lock(), errors.open("a", encoding="utf-8") as log:
        invalidated = False
        while limit is None or result["processed"] < limit:
            count = min(batch_size, limit - result["processed"]) if limit is not None else batch_size
            pending = store.pending(after, count, regenerate=regenerate)
            if not pending:
                break
            if not invalidated:
                # Invalidate before writing any feature. An interrupted job
                # must not leave an old index claiming to represent new data.
                atomic_json(state_dir / "feature-revision.json", {"revision": uuid.uuid4().hex})
                invalidated = True
            updates = []
            for row in pending:
                fen = row["fen"]
                after = fen  # Keyset pagination: a failed row cannot loop forever.
                result["processed"] += 1
                try:
                    updates.append((fen, encoder(fen)))
                except Exception as exc:
                    result["failed"] += 1
                    log.write(json.dumps({"fen": fen, "error": f"{type(exc).__name__}: {exc}"}) + "\n")
                    log.flush()
            store.save_features(updates)
            result["encoded"] += len(updates)
            progress(job="encode", **result)
    result["error_report"] = str(errors) if result["failed"] else None
    return result
