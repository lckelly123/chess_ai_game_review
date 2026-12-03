"""Player/time-control summaries built only from persisted move evidence."""

from datetime import datetime, timezone

from psycopg import sql

from .performance import PERFORMANCE_TABLES, PILLARS, aggregate_performance

VERSION = 3
ERRORS = {"Inaccuracy", "Mistake", "Blunder"}
GRADED = ERRORS | {"Best", "Excellent", "Good"}
TABLES = PERFORMANCE_TABLES


def position_outlook(move):
    """Rank-one scores are stored White-relative; classify the mover's outlook."""
    if move.get("top_1_bound") != "exact" or (move.get("top_1_depth") or 0) < 1:
        return None
    cp, mate = move.get("top_1_cp"), move.get("top_1_mate")
    sign = 1 if move["color"] == "white" else -1
    if type(mate) is int and cp is None:
        # A recorded decision cannot start at mate-in-zero.
        return ("Winning" if mate * sign > 0 else "Losing") if mate else None
    if type(cp) is not int or mate is not None:
        return None
    cp *= sign
    if cp < -300:
        return "Losing"
    if cp < -50:
        return "Worse"
    if cp <= 50:
        return "Equal"
    return "Better" if cp <= 300 else "Winning"


def refresh_games(db, game_ids, usernames=()):
    affected = set(usernames)
    affected.update(row["username"] for row in db.execute(
        "SELECT DISTINCT username FROM profile_games WHERE game_id=ANY(%s)", (list(game_ids),)))
    for username in sorted(affected):
        refresh_player(db, username)


def refresh_player(db, username):
    # Serialize rebuilds for this player before taking the single source snapshot.
    # Rebuilds read source rows without row locks; multi-player updates acquire
    # these advisory locks in sorted username order via refresh_games.
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("analytics:" + username,))
    moves = db.execute("""SELECT g.time_class,g.time_control_raw,g.pgn_hash,
        g.white_username,g.black_username,g.opening_family,
        m.game_id,m.decision_ply,m.color,m.phase_before,m.fen_before,m.fen_after,m.piece_counts_before,
        m.engine_status,m.engine_pgn_hash,m.engine_final_position,m.move_quality,m.position_concepts,
        m.top_1_cp,m.top_1_mate,m.top_1_depth,m.top_1_bound
        FROM profile_games p JOIN games g USING(game_id) JOIN game_moves m USING(game_id)
        WHERE p.username=%s ORDER BY g.game_id,m.decision_ply""", (username,)).fetchall()
    groups = aggregate_performance(moves, username, position_outlook)
    now = datetime.now(timezone.utc)
    for name in TABLES:
        table = sql.Identifier("analytics_" + name)
        db.execute(sql.SQL("DELETE FROM {} WHERE username=%s").format(table), (username,))
        for (time_class, control), summary in sorted(groups.items()):
            for values_row in summary[name]:
                row = {"username": username, "time_class": time_class, "time_control_raw": control,
                       **values_row, "calculation_version": VERSION, "updated_at": now}
                db.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(table,
                    sql.SQL(",").join(map(sql.Identifier, row)), sql.SQL(",").join(sql.Placeholder() for _ in row)),
                    list(row.values()))
    return read_player(db, username)


def read_player(db, username):
    groups, timestamps = {}, []
    for name in TABLES:
        rows = db.execute(sql.SQL("SELECT * FROM {} WHERE username=%s").format(
            sql.Identifier("analytics_" + name)), (username,)).fetchall()
        for row in rows:
            key = (row["time_class"], row["time_control_raw"])
            group = groups.setdefault(key, {"time_class": key[0], "time_control_raw": key[1],
                                            **{table: [] for table in PERFORMANCE_TABLES}})
            values = {k: v for k, v in row.items() if k not in
                ("username", "time_class", "time_control_raw", "updated_at", "calculation_version")}
            group[name].append(values)
            timestamps.append(row["updated_at"])
    # Coverage is counted on source decisions, never by summing overlapping concepts.
    coverage = db.execute("""SELECT g.time_class,g.time_control_raw,COUNT(*) AS move_count,
        COUNT(DISTINCT g.game_id) AS game_count,
        COUNT(*) FILTER (WHERE m.engine_status='completed' AND m.engine_pgn_hash=g.pgn_hash
            AND m.move_quality=ANY(%s)) AS graded_move_count,
        COUNT(*) FILTER (WHERE m.phase_before='middlegame') AS middlegame_move_count,
        COUNT(*) FILTER (WHERE m.phase_before='middlegame' AND m.position_concepts IS NOT NULL
            AND m.engine_status='completed' AND m.engine_pgn_hash=g.pgn_hash) AS classified_middlegame_count
        FROM profile_games p JOIN games g USING(game_id) JOIN game_moves m USING(game_id)
        WHERE p.username=%s AND ((m.color='white' AND lower(g.white_username)=p.username)
            OR (m.color='black' AND lower(g.black_username)=p.username))
        GROUP BY g.time_class,g.time_control_raw""", (sorted(GRADED), username)).fetchall()
    for row in coverage:
        key = (row.pop("time_class"), row.pop("time_control_raw"))
        group = groups.setdefault(key, {"time_class": key[0], "time_control_raw": key[1],
                                        **{table: [] for table in TABLES}})
        group["coverage"] = row
    return {"username": username, "calculation_version": VERSION,
            "pillars": PILLARS,
            "updated_at": max(timestamps) if timestamps else None,
            "time_controls": [groups[key] for key in sorted(groups)]}
