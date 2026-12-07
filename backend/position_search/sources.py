"""Streaming readers for local ChessBench .bag files and common chess exports.

The .bag layout and nested UTF-8 tuple element are decoded without importing
ChessBench's JAX/Beam training stack. See PROVENANCE.md for the format sources.
"""
from contextlib import contextmanager
import csv
import gzip
import json
from pathlib import Path
import struct

import chess.pgn

MAX_RECORD_BYTES = 1024 * 1024
SUPPORTED = {".bag", ".bagz", ".fen", ".txt", ".csv", ".jsonl", ".pgn"}


def source_files(source: Path) -> list[Path]:
    source = source.resolve()
    if source.is_file():
        files = [source]
    elif source.is_dir():
        files = sorted(p for p in source.rglob("*") if p.is_file() and supported(p)
                       and not p.name.startswith("limits."))
    else:
        raise ValueError(f"Source does not exist: {source}")
    if not files:
        raise ValueError("No supported data files found")
    for path in files:
        if not supported(path):
            raise ValueError(f"Unsupported source format: {path.name}")
    return files


def supported(path: Path) -> bool:
    suffix = path.with_suffix("").suffix if path.suffix == ".gz" else path.suffix
    return suffix.lower() in SUPPORTED and not (path.suffix == ".gz" and suffix in {".bag", ".bagz"})


def decode_bag_fen(record: bytes) -> str:
    # Beam TupleCoder nests the first StrUtf8Coder as varint length + UTF-8.
    size = 0
    for index, byte in enumerate(record[:5]):
        size |= (byte & 127) << (index * 7)
        if byte < 128:
            start = index + 1
            if not 0 < size <= 4096 or start + size > len(record):
                raise ValueError("Invalid ChessBench FEN length")
            return record[start:start + size].decode("utf-8")
    raise ValueError("Invalid ChessBench string-length prefix")


def bag_records(path: Path, start: int = 0):
    """Yield (next record offset, fen, error); keep bounded memory on huge bags."""
    with path.open("rb") as data:
        size = path.stat().st_size
        if size == 0:
            return
        if size < 8:
            raise ValueError("Truncated .bag file")
        data.seek(-8, 2)
        index_start = struct.unpack("<Q", data.read(8))[0]
        if index_start > size - 8 or (size - index_start) % 8:
            raise ValueError("Invalid .bag offset table")
        count = (size - index_start) // 8
        if start > count:
            raise ValueError("Checkpoint is beyond the end of the .bag file")
        # Separate handles avoid alternating data/index seeks for each record.
        with path.open("rb") as offsets:
            offsets.seek(index_start + max(0, start - 1) * 8)
            previous = struct.unpack("<Q", offsets.read(8))[0] if start else 0
            decompressor = None
            if path.suffix.lower() == ".bagz":
                import zstandard
                decompressor = zstandard.ZstdDecompressor()
            data.seek(previous)
            for number in range(start, count):
                end = struct.unpack("<Q", offsets.read(8))[0]
                if end < previous or end > index_start:
                    raise ValueError(f"Invalid .bag offsets at record {number}")
                length = end - previous
                previous = end
                if length > MAX_RECORD_BYTES:
                    data.seek(end)
                    yield number + 1, None, "Oversized .bag record"
                    continue
                record = data.read(length)
                try:
                    if decompressor:
                        record = decompressor.decompress(record, max_output_size=MAX_RECORD_BYTES)
                    fen = decode_bag_fen(record)
                except Exception as exc:
                    yield number + 1, None, str(exc)
                else:
                    yield number + 1, fen, None


@contextmanager
def text_source(path: Path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
        yield stream


def records(path: Path, start: int = 0):
    suffix = (path.with_suffix("").suffix if path.suffix == ".gz" else path.suffix).lower()
    if suffix in {".bag", ".bagz"}:
        yield from bag_records(path, start)
        return
    with text_source(path) as stream:
        if suffix == ".pgn":
            iterator = pgn_fens(stream)
        elif suffix == ".csv":
            reader = csv.DictReader(stream)
            names = {n.lower(): n for n in reader.fieldnames or []}
            if "fen" not in names:
                raise ValueError("CSV must contain a FEN column")
            iterator = ((row.get(names["fen"]), None) for row in reader)
        elif suffix == ".jsonl":
            iterator = json_fens(stream)
        else:
            iterator = ((line.strip(), None) for line in stream if line.strip())
        for number, (fen, error) in enumerate(iterator, 1):
            if number > start:
                yield number, fen, error


def json_fens(stream):
    for line in stream:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            fen = row if isinstance(row, str) else row["fen"]
            if not isinstance(fen, str):
                raise ValueError("FEN must be a string")
            yield fen, None
        except (ValueError, KeyError, TypeError) as exc:
            yield None, str(exc)


def pgn_fens(stream):
    while True:
        try:
            game = chess.pgn.read_game(stream)
        except (ValueError, UnicodeError) as exc:
            raise ValueError(f"Cannot parse PGN: {exc}") from exc
        if game is None:
            return
        if game.errors or game.headers.get("Variant", "Standard") not in {"Standard", "Chess"}:
            yield None, "Invalid or non-standard PGN game"
            continue
        board = game.board()
        positions = [board.fen()]
        for move in game.mainline_moves():
            if not move or not board.is_legal(move):
                yield None, "Illegal or null move in PGN"
                break
            board.push(move)
            positions.append(board.fen())
        else:
            yield from ((fen, None) for fen in positions)
