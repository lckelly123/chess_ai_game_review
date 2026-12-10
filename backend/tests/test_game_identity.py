"""Regression coverage for provider metadata changes erasing saved reviews."""
import json
from copy import deepcopy

import chess
import pytest
from psycopg.types.json import Jsonb

from backend.chess_games import normalize_game
from backend.coach.context import COACH_CONTRACT_VERSION
from backend.coach.move_review import MoveReview
from backend.coach.responses import CoachAnalysis
from backend.database import Database
from backend.game_identity import legacy_pgn_fingerprint, pgn_fingerprint
from backend.tests.test_analytics_storage import imported, move_row, save_engine
from backend.tests.test_app import PGN, raw_game
from backend.tests.test_coach import teaching_output


def saved_work(url):
    db, game = imported(url)
    save_engine(db, game)
    fp = pgn_fingerprint(game['pgn'])
    db.begin_game_analysis(game['id'], 'white', fp, 4, 3)
    review = MoveReview.from_game(game['pgn'], 0)
    teaching = teaching_output()
    db.save_coach_feedback(CoachAnalysis('Saved explanation', 'response-one', 'test', review.position,
        None, played_move=review.played_move_uci, output_raw=json.dumps(teaching),
        position_analysis={'structured': teaching, 'coach_contract_version': COACH_CONTRACT_VERSION}),
        game_id=game['id'], decision_ply=0)
    db.start_review(game['id'], 0, 0)
    with db.connection() as conn:
        conn.execute("""UPDATE game_moves SET position_concepts='["pawn_break"]',
            concept_status='completed',concept_metadata='{"saved":true}' WHERE decision_ply=0""")
        conn.execute("""INSERT INTO multi_game_analysis
            (id,username,status,input_snapshot,report,model,reasoning_effort)
            VALUES ('saved-report','alice','completed','{}','{"saved":true}','test','low')""")
    return db, game


@pytest.mark.parametrize('pgn', [
    '[Link "https://www.chess.com/game/live/new-uuid"]\n' + PGN,
    PGN.replace('[White "alice"]', '[White "ALICE"]\n[Event "Changed title"]'),
    PGN.replace('e4', 'e4 {A new annotation}'),
    PGN.replace('e4', 'e4 {[%clk 0:09:59]}'),
    PGN.replace('e4 e5', 'e4 (1. d4 d5) e5'),
    PGN.replace(' ', '  ').replace('\n', '\r\n'),
])
def test_metadata_sync_preserves_every_saved_phase_and_inflight_writes(test_db_url, pgn):
    db, game = saved_work(test_db_url)
    before = move_row(db, game)
    sessions = db.review_sessions(game['id'], 0)
    with db.connection() as conn:
        jobs = conn.execute('SELECT * FROM analysis_jobs').fetchall()
        reports = conn.execute('SELECT * FROM multi_game_analysis').fetchall()
    changed = normalize_game(raw_game(uuid='provider-one', pgn=pgn), 'alice')
    db.save_import('alice', [changed], 200)
    after = move_row(db, game)
    derived = [key for key in before if key.startswith(('engine_', 'coach_', 'top_', 'played_', 'concept_'))
               or key in ('move_id','position_concepts','move_quality','sharpness_score','sharpness_classification')]
    assert {k: after[k] for k in derived} == {k: before[k] for k in derived}
    assert db.game(game['id'])['pgn'] == pgn
    assert db.game(game['id'])['analysis_revision'] == 0
    assert db.review_sessions(game['id'], 0) == sessions
    with db.connection() as conn:
        assert conn.execute('SELECT * FROM analysis_jobs').fetchall() == jobs
        assert conn.execute('SELECT * FROM multi_game_analysis').fetchall() == reports
    # An engine task started before sync can still save for the identical game.
    save_engine(db, game, 1)
    assert move_row(db, game, 1)['engine_status'] == 'completed'
    assert Database(test_db_url).game_analysis(game['id'], 'white', pgn_fingerprint(game['pgn']))


@pytest.mark.parametrize('pgn', [
    PGN.replace('1-0', '0-1'),
    '[White "alice"]\n[Black "bob"]\n[Result "1-0"]\n\n1. d4 d5 1-0',
    '[SetUp "1"]\n[FEN "' + chess.STARTING_FEN.replace(' 0 1', ' 8 5') + '"]\n' + PGN,
])
def test_changed_chess_game_still_invalidates_evidence(test_db_url, pgn):
    db, game = saved_work(test_db_url)
    old_id = move_row(db, game)['move_id']
    db.save_import('alice', [normalize_game(raw_game(uuid='provider-one',pgn=pgn), 'alice')], 200)
    assert db.game(game['id'])['analysis_revision'] == 1
    assert move_row(db, game)['move_id'] != old_id
    assert move_row(db, game)['engine_status'] == 'not_run'
    assert db.review_sessions(game['id'], 0) == []
    assert not db.save_game_analysis_move(game['id'], 'white', pgn_fingerprint(game['pgn']), 0, {})


def test_identity_upgrade_preserves_valid_work_and_leaves_stale_evidence_stale(test_db_url):
    db, game = saved_work(test_db_url)
    old_hash = legacy_pgn_fingerprint(game['pgn'])
    old_job = legacy_pgn_fingerprint(game['pgn'], 3)
    new_job = pgn_fingerprint(game['pgn'], 3)
    before = move_row(db, game)
    metadata = deepcopy(before['coach_metadata'])
    metadata['engine_evidence_identity'].update(pgn_hash=old_hash, revision=3)
    engine = deepcopy(before['engine_search_metadata'])
    engine['analysis_fingerprint'] = old_job
    with db.connection() as conn:
        conn.execute('UPDATE games SET pgn_hash=%s,analysis_revision=3', (old_hash,))
        conn.execute('UPDATE analysis_jobs SET pgn_hash=%s', (old_job,))
        conn.execute('UPDATE game_moves SET engine_pgn_hash=%s,engine_search_metadata=%s,coach_metadata=%s WHERE decision_ply=0',
                     (old_hash,Jsonb(engine),Jsonb(metadata)))
        conn.execute("UPDATE game_moves SET engine_pgn_hash='stale' WHERE decision_ply=1")
        conn.execute("DELETE FROM schema_migrations WHERE name='analysis_game_identity_v1'")
        sessions = conn.execute('SELECT * FROM review_attempts').fetchall()
        reports = conn.execute('SELECT * FROM multi_game_analysis').fetchall()
    upgraded = Database(test_db_url)
    after = move_row(upgraded, game)
    assert after['move_id'] == before['move_id']
    assert after['coach_output_raw'] == before['coach_output_raw']
    assert after['engine_pgn_hash'] == pgn_fingerprint(game['pgn'])
    assert after['engine_search_metadata']['analysis_fingerprint'] == new_job
    assert after['coach_metadata']['engine_evidence_identity']['pgn_hash'] == pgn_fingerprint(game['pgn'])
    assert after['coach_metadata']['engine_evidence_identity']['revision'] == 3
    assert move_row(upgraded, game, 1)['engine_pgn_hash'] == 'stale'
    assert upgraded.game_analysis(game['id'], 'white', new_job)
    with upgraded.connection() as conn:
        assert conn.execute('SELECT * FROM review_attempts').fetchall() == sessions
        assert conn.execute('SELECT * FROM multi_game_analysis').fetchall() == reports
        versions = conn.execute('SELECT xmin::text FROM game_moves ORDER BY move_id').fetchall()
    Database(test_db_url)
    with upgraded.connection() as conn:
        assert conn.execute('SELECT xmin::text FROM game_moves ORDER BY move_id').fetchall() == versions
