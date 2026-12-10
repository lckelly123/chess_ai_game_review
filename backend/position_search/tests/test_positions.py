from collections import Counter
import base64
from email.message import Message
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct

import chess
import psycopg
import pytest
import tantivy

from backend.position_search import jobs
from backend.position_search.download import chessbench_url, download_chessbench
from backend.position_search.encoding import canonical_fen, encode, ENCODER_VERSION
from backend.position_search.search import build_index, search_index, search_reference, current_manifest
from backend.position_search.sources import bag_records, records


MIDD_FEN = "r2q1rk1/ppp2ppp/2np1n2/4p3/4P3/2NP1N2/PPP2PPP/R2Q1RK1 w - - 0 1"
END_FEN = "8/5pk1/6p1/8/8/6P1/5PK1/8 w - - 0 1"


def opening_fens():
    board = chess.Board()
    fens = [canonical_fen(board.fen())]
    for move in ("e2e4", "e7e5", "g1f3", "b8c6", "f1b5"):
        board.push_uci(move)
        fens.append(canonical_fen(board.fen()))
    return fens


def test_normalization_collapses_only_counter_and_unusable_ep_differences():
    initial = chess.STARTING_FEN
    assert canonical_fen(initial) == canonical_fen(initial.rsplit(" ", 2)[0] + " 14 37")
    assert canonical_fen(initial) != canonical_fen(initial.replace(" w ", " b "))
    assert canonical_fen(initial) != canonical_fen(initial.replace("KQkq", "-"))
    board = chess.Board()
    board.push_uci("e2e4")
    assert canonical_fen(board.fen(en_passant="fen")) == canonical_fen(board.fen())
    for move in ("a7a6", "e4e5", "d7d5"):
        board.push_uci(move)
    assert " d6 " in canonical_fen(board.fen())
    assert canonical_fen(board.fen()) != canonical_fen(board.fen().replace(" d6 ", " - "))


@pytest.mark.parametrize("fen", ["not a fen", "8/8/8/8/8/8/8/8 w - - 0 1", "8/8/8/8/8/8/8/K6k w - -"])
def test_invalid_positions_rejected(fen):
    with pytest.raises(ValueError):
        canonical_fen(fen)


def test_adapter_matches_upstream_on_ordinary_positions():
    path = Path(__file__).parents[1] / "upstream" / "encoding.py"
    spec = importlib.util.spec_from_file_location("csslab_reference", path)
    upstream = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(upstream)
    for fen in opening_fens():
        assert Counter(encode(fen)["tokens"]) == Counter(upstream.get_encoding(fen).split())


def test_promotion_no_longer_crashes_and_ep_is_an_attack():
    # The upstream mv[2:] parser raises for moves such as a7a8q.
    promotion = "7k/P7/8/8/8/8/8/7K w - - 0 1"
    assert any(t.startswith("Pa8|") for t in encode(promotion)["tokens"])
    board = chess.Board()
    for move in ("e2e4", "a7a6", "e4e5", "d7d5"):
        board.push_uci(move)
    assert "P>pd6" in encode(board.fen())["tokens"]
    assert not any(t.startswith("Pd6|") for t in encode(board.fen())["tokens"])


@pytest.mark.parametrize("fen", [
    "r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1",
    "7k/6Q1/5K2/8/8/8/8/8 b - - 0 1",
    "7k/5K2/6Q1/8/8/8/8/8 b - - 0 1",
    "4k3/8/8/8/8/8/4r3/4K3 w - - 0 1",
])
def test_special_positions_are_deterministic(fen):
    first = encode(fen)
    assert first == encode(fen)
    assert first["version"] == ENCODER_VERSION
    assert first["tokens"] and all(first["tokens"])


def write_bag(path, fens):
    # Beam's nested UTF-8 encoding; these short test FENs have one-byte lengths.
    payloads = [bytes([len(fen)]) + fen.encode() + struct.pack(">d", .5) for fen in fens]
    offsets, end = [], 0
    for item in payloads:
        end += len(item)
        offsets.append(end)
    path.write_bytes(b"".join(payloads) + b"".join(struct.pack("<Q", n) for n in offsets))


def test_bag_resume_and_corrupt_index(tmp_path):
    path = tmp_path / "state_value_data.bag"
    fens = opening_fens()
    write_bag(path, fens)
    assert [fen for _, fen, error in bag_records(path, 2) if error is None] == fens[2:]
    path.write_bytes(b"broken")
    with pytest.raises(ValueError, match="Truncated"):
        list(bag_records(path))


def test_csv_json_and_pgn_readers(tmp_path):
    fen = chess.STARTING_FEN
    csv = tmp_path / "positions.csv"
    csv.write_text("FEN,value\n" + fen + ",0.5\n", encoding="utf-8")
    assert list(records(csv))[0][1] == fen
    jsonl = tmp_path / "positions.jsonl"
    jsonl.write_text(json.dumps({"fen": fen}) + "\ninvalid\n", encoding="utf-8")
    assert list(records(jsonl))[1][2]
    pgn = tmp_path / "games.pgn"
    pgn.write_text('[Result "*"]\n\n1. e4 e5 2. Nf3 *\n', encoding="utf-8")
    assert len(list(records(pgn))) == 4


def test_corpus_columns_and_import_populates_phase_and_preserves_features(store, tmp_path):
    with store.connect() as db:
        columns = db.execute("""SELECT column_name FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name='similarity_positions'
            ORDER BY ordinal_position""").fetchall()
    assert [r["column_name"] for r in columns] == ["fen", "features", "phase", "engine_analysis", "concept_labels"]
    source = tmp_path / "data.fen"
    fens = opening_fens() + [MIDD_FEN, END_FEN]
    source.write_text("\n".join(fens + [fens[0], "invalid"]) + "\n")
    result = jobs.import_fens(store, source, tmp_path / "state", batch_size=2)
    assert result["inserted"] == len(fens)
    assert result["duplicates"] == 1 and result["invalid"] == 1
    assert store.stats()["pending"] == len(fens)
    with store.connect() as db:
        phases = {r["fen"]: r["phase"] for r in db.execute("SELECT fen,phase FROM similarity_positions")}
    assert phases == {**dict.fromkeys(opening_fens(), "opening"), MIDD_FEN: "midd", END_FEN: "end"}
    jobs.encode_features(store, tmp_path / "state", limit=2)
    assert store.stats()["encoded"] == 2
    before = list(store.encoded_rows())
    rerun = jobs.import_fens(store, source, tmp_path / "state", restart=True)
    assert rerun["inserted"] == 0
    assert list(store.encoded_rows()) == before
    jobs.encode_features(store, tmp_path / "state")
    assert store.stats()["pending"] == 0


def test_initialize_backfills_legacy_corpus_and_preserves_rows(store):
    fens = [canonical_fen(chess.STARTING_FEN), MIDD_FEN, END_FEN]
    store.insert_fens(fens)
    store.save_features([(fens[0], encode(fens[0]))])
    with store.connect() as db:
        before = db.execute("SELECT fen,features FROM similarity_positions ORDER BY fen").fetchall()
        db.execute("ALTER TABLE similarity_positions DROP COLUMN phase")
    store.initialize()
    store.initialize()
    with store.connect() as db:
        assert db.execute("SELECT fen,features FROM similarity_positions ORDER BY fen").fetchall() == before
        phases = {r["fen"]: r["phase"] for r in db.execute("SELECT fen,phase FROM similarity_positions")}
        assert phases == dict(zip(fens, ["opening", "midd", "end"]))
        column = db.execute("""SELECT is_nullable FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name='similarity_positions'
            AND column_name='phase'""").fetchone()
        assert column["is_nullable"] == "NO"


@pytest.mark.parametrize("phase,error", [
    (None, psycopg.errors.NotNullViolation),
    ("middlegame", psycopg.errors.CheckViolation),
    ("unknown", psycopg.errors.CheckViolation),
])
def test_phase_is_required_and_restricted(store, phase, error):
    with pytest.raises(error), store.connect() as db:
        db.execute("INSERT INTO similarity_positions(fen,phase) VALUES (%s,%s)",
                   (canonical_fen(chess.STARTING_FEN), phase))


def test_import_restart_after_commit_before_checkpoint(store, tmp_path, monkeypatch):
    source = tmp_path / "data.bag"
    fens = opening_fens()
    write_bag(source, fens)
    original = jobs.atomic_json
    monkeypatch.setattr(jobs, "atomic_json", lambda *a, **k: (_ for _ in ()).throw(OSError("simulated interruption")))
    with pytest.raises(OSError):
        jobs.import_fens(store, source, tmp_path / "state", batch_size=2)
    assert store.stats()["total"] == 2
    monkeypatch.setattr(jobs, "atomic_json", original)
    result = jobs.import_fens(store, source, tmp_path / "state", batch_size=2)
    assert result["duplicates"] == 2 and store.stats()["total"] == len(fens)


def test_bounded_import_resumes_at_next_record(store, tmp_path):
    source = tmp_path / "data.bag"
    fens = opening_fens()
    write_bag(source, fens)
    first = jobs.import_fens(store, source, tmp_path / "state", limit=2)
    second = jobs.import_fens(store, source, tmp_path / "state")
    assert first["inserted"] == 2
    assert second["read"] == len(fens) - 2
    assert second["duplicates"] == 0


def test_failed_encoding_does_not_loop_or_erase_completed_rows(store, tmp_path):
    fens = opening_fens()
    store.insert_fens(fens)
    def fail_one(fen):
        if fen == fens[0]:
            raise ValueError("simulated bad position")
        return encode(fen)
    result = jobs.encode_features(store, tmp_path, batch_size=2, encoder=fail_one)
    assert result["failed"] == 1 and result["processed"] == len(fens)
    assert store.stats()["pending"] == 1
    retry = jobs.encode_features(store, tmp_path)
    assert retry["encoded"] == 1 and store.stats()["pending"] == 0


def test_writer_lock_prevents_concurrent_jobs(store):
    with store.writer_lock():
        with pytest.raises(RuntimeError, match="Another corpus"):
            with store.writer_lock():
                pass


def test_index_search_restart_and_stale_detection(store, tmp_path):
    fens = opening_fens()
    store.insert_fens(fens)
    jobs.encode_features(store, tmp_path)
    manifest = build_index(store, tmp_path)
    assert manifest["documents"] == len(fens)
    result = search_index(fens[0], tmp_path, include_self=True, identity=store.identity())
    assert result["results"][0]["fen"] == fens[0]
    excluded = search_index(fens[0], tmp_path)
    assert all(row["fen"] != fens[0] for row in excluded["results"])
    # Reopening in another call reads the same persisted generation.
    assert search_index(fens[0], tmp_path) == excluded
    reference = search_reference(store, fens[0], include_self=True)
    assert reference["results"][0]["fen"] == fens[0]
    jobs.encode_features(store, tmp_path, regenerate=True, limit=1)
    with pytest.raises(ValueError, match="Features changed"):
        search_index(fens[0], tmp_path)


def test_failed_rebuild_does_not_publish_partial_index(store, tmp_path, monkeypatch):
    store.insert_fens(opening_fens())
    jobs.encode_features(store, tmp_path)
    manifest = build_index(store, tmp_path)
    def interrupted():
        yield next(iter(store_rows))
        raise OSError("simulated interrupted index build")
    store_rows = list(store.encoded_rows())
    monkeypatch.setattr(store, "encoded_rows", interrupted)
    with pytest.raises(OSError):
        build_index(store, tmp_path)
    assert current_manifest(tmp_path) == manifest
    assert search_index(chess.STARTING_FEN, tmp_path)["results"]


def test_index_preserves_case_and_relation_punctuation(store, tmp_path):
    fens = opening_fens()[:2]
    store.insert_fens(fens)
    store.save_features([(fens[0], {"version": ENCODER_VERSION, "tokens": ["Nf3", "B>nf6"]}),
                         (fens[1], {"version": ENCODER_VERSION, "tokens": ["nf3", "B<nf6"]})])
    manifest = build_index(store, tmp_path)
    index = tantivy.Index.open(str(tmp_path / "index" / manifest["generation"]))
    for token, expected in [("Nf3", fens[0]), ("nf3", fens[1]), ("B>nf6", fens[0])]:
        query = tantivy.Query.term_query(index.schema, "features", token, index_option="freq")
        searcher = index.searcher()
        hits = searcher.search(query).hits
        assert len(hits) == 1 and searcher.doc(hits[0][1])["fen"][0] == expected


def test_download_targets_small_test_dataset_by_default():
    assert chessbench_url().endswith("/test/state_value_data.bag")
    assert "action_value-00002-of-02148" in chessbench_url("train", "action_value", 2)


def test_download_handles_repeated_hash_headers_and_resumes(tmp_path, monkeypatch):
    payload = b"an example ChessBench file"
    checksum = base64.b64encode(hashlib.md5(payload).digest()).decode()
    headers = Message()
    headers["Content-Length"] = str(len(payload))
    headers["ETag"] = '"revision"'
    headers["x-goog-hash"] = "crc32c=unused"
    headers["x-goog-hash"] = "md5=" + checksum
    class Response(io.BytesIO):
        def __init__(self, body, status=200):
            super().__init__(body)
            self.headers, self.status = headers, status
    requested = []
    def urlopen(request, timeout):
        if request.get_method() == "HEAD":
            return Response(b"")
        requested.append(request.get_header("Range"))
        headers["Content-Range"] = f"bytes 4-{len(payload)-1}/{len(payload)}"
        return Response(payload[4:], 206)
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    target = tmp_path / "test" / "state_value_data.bag"
    target.parent.mkdir()
    target.with_suffix(".bag.part").write_bytes(payload[:4])
    target.with_suffix(".bag.part.json").write_text(json.dumps({
        "url": chessbench_url(), "bytes": len(payload), "etag": '"revision"', "md5": checksum}))
    result = download_chessbench(tmp_path)
    assert target.read_bytes() == payload and requested == ["bytes=4-"]
    assert result["cached"] is False
    assert download_chessbench(tmp_path)["cached"] is True


def test_failed_download_checksum_never_publishes_file(tmp_path, monkeypatch):
    headers = Message()
    headers["Content-Length"] = "3"
    headers["ETag"] = '"rev"'
    headers["x-goog-hash"] = "md5=wrong"
    class Response(io.BytesIO):
        status = 200
        def __init__(self):
            super().__init__(b"bad")
            self.headers = headers
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: Response())
    with pytest.raises(ValueError, match="checksum"):
        download_chessbench(tmp_path)
    assert not (tmp_path / "test" / "state_value_data.bag").exists()
