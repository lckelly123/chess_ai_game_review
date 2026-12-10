"""Corpus-only persistence: does not initialize the application's other tables."""
from contextlib import contextmanager
from pathlib import Path

import chess
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .concept_labels import validate_concept_labels
from .encoding import ENCODER_VERSION
from ..game_phase import next_phase

LOCK_KEY = 7420918012


def phase_for_fen(fen: str) -> str:
    """Classify a standalone board; the corpus does not retain game history."""
    return {"opening": "opening", "middlegame": "midd", "endgame": "end"}[next_phase(chess.Board(fen))]


class PositionStore:
    def __init__(self, conninfo: str = ""):
        self.conninfo = conninfo

    def connect(self, **kwargs):
        return psycopg.connect(self.conninfo, row_factory=dict_row, connect_timeout=10, **kwargs)

    def initialize(self):
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            nullable = db.execute("""SELECT is_nullable FROM information_schema.columns
                WHERE table_schema=current_schema() AND table_name='similarity_positions'
                AND column_name='phase'""").fetchone()["is_nullable"]
            if nullable == "YES":
                with db.cursor(name="position_phase_backfill") as positions, db.cursor() as updates:
                    positions.execute("SELECT fen FROM similarity_positions WHERE phase IS NULL")
                    while rows := positions.fetchmany(1000):
                        updates.executemany("UPDATE similarity_positions SET phase=%s WHERE fen=%s",
                                            [(phase_for_fen(row["fen"]), row["fen"]) for row in rows])
                db.execute("ALTER TABLE similarity_positions ALTER COLUMN phase SET NOT NULL")

    @contextmanager
    def writer_lock(self):
        """One mutating job per corpus; process death releases the session lock."""
        with self.connect(autocommit=True) as db:
            if not db.execute("SELECT pg_try_advisory_lock(%s) AS locked", (LOCK_KEY,)).fetchone()["locked"]:
                raise RuntimeError("Another corpus import, encoding, engine analysis, or index build is running")
            try:
                yield db
            finally:
                db.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))

    def identity(self):
        with self.connect() as db:
            identity = db.execute("""SELECT current_database() AS database, current_schema() AS schema,
                'similarity_positions'::regclass::oid AS table_oid""").fetchone()
            identity.update(host=db.info.host, port=db.info.port)
            return identity

    def insert_fens(self, fens: list[str]) -> int:
        if not fens:
            return 0
        # COPY avoids one network round trip per position. The temporary staging
        # table is session-local and is never a third persistent corpus table.
        with self.connect() as db:
            db.execute("CREATE TEMP TABLE position_import (fen TEXT, phase TEXT) ON COMMIT DROP")
            with db.cursor().copy("COPY position_import (fen, phase) FROM STDIN") as copy:
                for fen in fens:
                    copy.write_row((fen, phase_for_fen(fen)))
            return db.execute("""INSERT INTO similarity_positions(fen, phase)
                SELECT DISTINCT fen, phase FROM position_import ON CONFLICT (fen) DO NOTHING""").rowcount

    def pending(self, after: str, limit: int, *, regenerate=False):
        with self.connect() as db:
            predicate = "TRUE" if regenerate else "features IS NULL"
            return db.execute(f"""SELECT fen FROM similarity_positions
                WHERE fen > %s AND {predicate} ORDER BY fen LIMIT %s""", (after, limit)).fetchall()

    def save_features(self, rows: list[tuple[str, dict]]):
        if not rows:
            return
        with self.connect() as db, db.cursor() as cursor:
            cursor.executemany("UPDATE similarity_positions SET features=%s WHERE fen=%s",
                               [(Jsonb(features), fen) for fen, features in rows])

    def pending_engine(self, after: str, limit: int):
        with self.connect() as db:
            return db.execute("""SELECT fen FROM similarity_positions
                WHERE fen > %s AND engine_analysis IS NULL ORDER BY fen LIMIT %s""", (after, limit)).fetchall()

    def save_engine_analysis(self, fen: str, evidence: dict):
        with self.connect() as db:
            return db.execute("""UPDATE similarity_positions SET engine_analysis=%s
                WHERE fen=%s AND engine_analysis IS NULL""", (Jsonb(evidence), fen)).rowcount

    def save_concept_labels(self, fen: str, labels: dict):
        """Save a validated annotation without replacing an existing one."""
        validate_concept_labels(labels)
        with self.connect() as db:
            return db.execute("""UPDATE similarity_positions SET concept_labels=%s
                WHERE fen=%s AND concept_labels IS NULL""", (Jsonb(labels), fen)).rowcount

    def stats(self):
        with self.connect() as db:
            return db.execute("""SELECT count(*) AS total,
                count(*) FILTER (WHERE features IS NULL) AS pending,
                count(*) FILTER (WHERE features IS NOT NULL) AS encoded,
                count(*) FILTER (WHERE engine_analysis IS NOT NULL) AS engine_analyzed,
                count(*) FILTER (WHERE engine_analysis IS NULL) AS engine_pending,
                count(*) FILTER (WHERE concept_labels IS NOT NULL) AS concept_labeled,
                count(*) FILTER (WHERE features IS NOT NULL AND
                    features->>'version' IS DISTINCT FROM %s) AS incompatible
                FROM similarity_positions""", (ENCODER_VERSION,)).fetchone()

    def encoded_rows(self, batch_size=1000):
        with self.connect() as db, db.cursor(name="position_features") as cursor:
            cursor.itersize = batch_size
            cursor.execute("SELECT fen,features FROM similarity_positions WHERE features IS NOT NULL ORDER BY fen")
            yield from cursor

    def labeled_middlegame_rows(self, batch_size=1000):
        with self.connect() as db, db.cursor(name="position_concepts") as cursor:
            cursor.itersize = batch_size
            cursor.execute("""SELECT fen,concept_labels FROM similarity_positions
                WHERE phase='midd' AND concept_labels IS NOT NULL ORDER BY fen""")
            yield from cursor
