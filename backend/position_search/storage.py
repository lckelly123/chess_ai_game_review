"""Corpus-only persistence: does not initialize the application's other tables."""
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .encoding import ENCODER_VERSION

LOCK_KEY = 7420918012


class PositionStore:
    def __init__(self, conninfo: str = ""):
        self.conninfo = conninfo

    def connect(self, **kwargs):
        return psycopg.connect(self.conninfo, row_factory=dict_row, connect_timeout=10, **kwargs)

    def initialize(self):
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))

    @contextmanager
    def writer_lock(self):
        """One mutating job per corpus; process death releases the session lock."""
        with self.connect(autocommit=True) as db:
            if not db.execute("SELECT pg_try_advisory_lock(%s) AS locked", (LOCK_KEY,)).fetchone()["locked"]:
                raise RuntimeError("Another corpus import, encoding, or index build is running")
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
            db.execute("CREATE TEMP TABLE position_import (fen TEXT) ON COMMIT DROP")
            with db.cursor().copy("COPY position_import (fen) FROM STDIN") as copy:
                for fen in fens:
                    copy.write_row((fen,))
            return db.execute("""INSERT INTO similarity_positions(fen)
                SELECT DISTINCT fen FROM position_import ON CONFLICT (fen) DO NOTHING""").rowcount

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

    def stats(self):
        with self.connect() as db:
            return db.execute("""SELECT count(*) AS total,
                count(*) FILTER (WHERE features IS NULL) AS pending,
                count(*) FILTER (WHERE features IS NOT NULL) AS encoded,
                count(*) FILTER (WHERE features IS NOT NULL AND
                    features->>'version' IS DISTINCT FROM %s) AS incompatible
                FROM similarity_positions""", (ENCODER_VERSION,)).fetchone()

    def encoded_rows(self, batch_size=1000):
        with self.connect() as db, db.cursor(name="position_features") as cursor:
            cursor.itersize = batch_size
            cursor.execute("SELECT fen,features FROM similarity_positions WHERE features IS NOT NULL ORDER BY fen")
            yield from cursor
