"""Versioned insight runs reuse the application's existing run history table."""

import hashlib
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .data import make_snapshot

COLUMNS = """id, username, status, input_snapshot->'scope' AS scope,
    input_snapshot->'coverage' AS coverage, input_snapshot->'game_labels' AS game_labels, report, model, reasoning_effort,
    response_id, usage, progress, trace_id, trace_url, error, prompt_version,
    workflow_version, created_at, updated_at"""


class InsightConflict(ValueError):
    pass


class InsightStore:
    def __init__(self, conninfo=""):
        self.conninfo = conninfo

    @contextmanager
    def connection(self):
        with psycopg.connect(self.conninfo, row_factory=dict_row, connect_timeout=5) as db:
            yield db

    @staticmethod
    def capture(db, scope, prompt):
        # Lock selected source games until snapshot insertion commits so resets
        # cannot miss a newly created dependent run. Read moves under one MVCC snapshot.
        games = db.execute("""SELECT g.game_id,g.pgn_hash,g.analysis_revision,g.white_username,g.black_username,
                extract(epoch FROM g.ended_at)::bigint AS ended_at
            FROM games g JOIN profile_games p USING(game_id)
            WHERE p.username=%s AND (lower(g.white_username)=p.username OR lower(g.black_username)=p.username)
                AND (%s::text IS NULL OR g.time_class=%s)
                AND (%s::text IS NULL OR g.time_control_raw=%s)
            ORDER BY g.game_id FOR SHARE OF g""", (scope["username"], scope["time_class"], scope["time_class"],
                scope["time_control"], scope["time_control"])).fetchall()
        rows = db.execute("""SELECT m.*,g.time_class,g.time_control_raw,g.pgn_hash,
                m.coach_metadata->'classification_version' AS classification_version
            FROM games g JOIN game_moves m USING(game_id)
            WHERE g.game_id=ANY(%s) AND ((m.color='white' AND lower(g.white_username)=%s)
                OR (m.color='black' AND lower(g.black_username)=%s))
            ORDER BY g.ended_at,g.game_id,m.decision_ply""",
            ([game["game_id"] for game in games], scope["username"], scope["username"])).fetchall()
        return make_snapshot(scope, rows, games, prompt)

    def prepare(self, scope, prompt):
        """Studio can investigate a fresh snapshot without writing an app report."""
        with self.connection() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            return self.capture(db, scope, prompt)

    def start(self, scope, request_id, prompt, settings):
        with self.connection() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            existing = db.execute(f"SELECT {COLUMNS} FROM multi_game_analysis WHERE username=%s AND request_id=%s",
                                  (scope["username"], request_id)).fetchone()
            if existing:
                if existing["scope"] != scope:
                    raise InsightConflict("This request ID was already used for a different analysis scope.")
                return existing, False
            active = db.execute(f"SELECT {COLUMNS} FROM multi_game_analysis WHERE username=%s AND status IN ('queued','running')",
                                (scope["username"],)).fetchone()
            if active:
                if active["workflow_version"] == 2 and active["scope"] == scope:
                    return active, False
                raise InsightConflict("An analysis is already running for this player. Open it or wait for it to finish.")
            snapshot = self.capture(db, scope, prompt)
            if not snapshot["coverage"]["reviewed_errors"]:
                raise ValueError("No saved error reviews are available for this selection. Review or analyze games first.")
            row = db.execute(f"""INSERT INTO multi_game_analysis
                (id,username,status,input_snapshot,model,reasoning_effort,workflow_version,request_id,prompt_version)
                VALUES (%s,%s,'queued',%s,%s,%s,2,%s,%s) RETURNING {COLUMNS}""",
                (str(uuid4()), scope["username"], Jsonb(snapshot), settings.model, settings.reasoning_effort,
                 request_id, hashlib.sha256(prompt.encode()).hexdigest())).fetchone()
            return row, True

    def get(self, run_id, username=None):
        with self.connection() as db:
            return db.execute(f"""SELECT {COLUMNS} FROM multi_game_analysis WHERE id=%s AND workflow_version=2
                AND (%s::text IS NULL OR username=%s)""", (run_id, username, username)).fetchone()

    def history(self, username):
        with self.connection() as db:
            return db.execute(f"SELECT {COLUMNS} FROM multi_game_analysis WHERE username=%s AND workflow_version=2 ORDER BY created_at DESC,id DESC",
                              (username,)).fetchall()

    def snapshot(self, run_id):
        with self.connection() as db:
            row = db.execute("SELECT input_snapshot FROM multi_game_analysis WHERE id=%s AND workflow_version=2", (run_id,)).fetchone()
            if not row:
                raise ValueError("The saved investigation no longer exists. It may have been cleared with its analysis.")
            return row["input_snapshot"]

    def availability(self, scope):
        with self.connection() as db:
            return db.execute("""SELECT COUNT(*) AS reviewed_errors FROM profile_games p
                JOIN games g USING(game_id) JOIN game_moves m USING(game_id)
                WHERE p.username=%s AND ((m.color='white' AND lower(g.white_username)=p.username)
                    OR (m.color='black' AND lower(g.black_username)=p.username))
                    AND (%s::text IS NULL OR g.time_class=%s) AND (%s::text IS NULL OR g.time_control_raw=%s)
                    AND m.engine_status='completed' AND m.engine_pgn_hash=g.pgn_hash
                    AND m.move_quality IN ('Inaccuracy','Mistake','Blunder')
                    AND length(btrim(m.coach_position_explanation))>0 AND length(btrim(m.coach_move_explanation))>0""",
                    (scope["username"], scope["time_class"], scope["time_class"], scope["time_control"], scope["time_control"])).fetchone()

    def status(self, run_id, status, error=None):
        with self.connection() as db:
            db.execute("""UPDATE multi_game_analysis SET status=%s,error=%s,updated_at=clock_timestamp()
                WHERE id=%s AND workflow_version=2 AND status IN ('queued','running')""", (status, error, run_id))

    def progress(self, run_id, state):
        progress = {"model_calls": state.get("model_calls", 0), "search_calls": state.get("search_calls", 0)}
        with self.connection() as db:
            changed = db.execute("""UPDATE multi_game_analysis SET progress=%s,usage=%s,investigation=%s,
                trace_id=%s,trace_url=%s,updated_at=clock_timestamp()
                WHERE id=%s AND workflow_version=2 AND status IN ('queued','running')""",
                (Jsonb(progress), Jsonb(state.get("usage", {})), Jsonb(state.get("audit", [])),
                 state.get("trace_id"), state.get("trace_url"), run_id)).rowcount
            if not changed:
                raise ValueError("The investigation was cleared or is no longer active.")

    def complete(self, run_id, state):
        with self.connection() as db:
            # The row is removed by resets; late writes can never recreate it.
            db.execute("""UPDATE multi_game_analysis SET status='completed',report=%s,response_id=%s,
                usage=%s,investigation=%s,trace_id=%s,trace_url=%s,error=NULL,updated_at=clock_timestamp()
                WHERE id=%s AND workflow_version=2 AND status IN ('queued','running')""",
                (Jsonb(state["report"]), state.get("response_id"), Jsonb(state["usage"]), Jsonb(state["audit"]),
                 state.get("trace_id"), state.get("trace_url"), run_id))
