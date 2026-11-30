import asyncio
from contextlib import asynccontextmanager
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import chess
import httpx2
from fastapi.testclient import TestClient
from langsmith import Client, tracing_context
from openai import AsyncOpenAI
import pytest

from backend.chess_games import normalize_game, replay
from backend.coach.move_review import MoveReview
from backend.coach.responses import CoachResponseError
from backend.concepts.classifier import ResponsesClassifier, build_request
from backend.concepts.service import ConceptClassificationService
from backend.database import Database
from backend.game_analysis import GameAnalysisService, pgn_fingerprint
from backend.game_statistics import position_evaluation
from backend.main import create_app
from backend.tests.position_fixtures import position_evidence
from backend.tests.test_app import raw_game
from backend.tests.test_coach import completed_response
from backend.tests.test_game_analysis import evidence, fake_coach, FakeCoach

PGN = ('[White "alice"]\n[Black "bob"]\n[Result "1-0"]\n\n'
       '1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6 8. c3 O-O '
       '9. h3 Nb8 10. d4 Nbd7 11. Nbd2 Bb7 12. Bc2 Re8 13. Nf1 Bf8 14. Ng3 g6 15. a4 Bg7 '
       '16. Bd3 c6 17. Bd2 Qc7 18. Qc2 d5 19. exd5 cxd5 1-0')


@pytest.fixture(autouse=True)
def enable_classifier_for_tests(monkeypatch):
    monkeypatch.setenv("CONCEPT_CLASSIFICATION_ENABLED", "true")


def response(text='{"concepts":["pawn_break","bishop_play"]}', **overrides):
    data = completed_response(**overrides)
    data["output"][1]["content"][0]["text"] = text
    return data


def test_request_uses_astra_low_and_position_evidence_only():
    board = chess.Board()
    board.push_uci("e2e4")
    stockfish = {**position_evidence(board.fen()), "played_move": "must-not-be-sent", "coach_text": "must-not-be-sent"}
    request = build_request(board.fen(), stockfish)
    assert request["model"] == "gpt-6-astra" and request["reasoning"] == {"effort": "low"}
    assert request["store"] is False
    assert request["text"]["format"]["strict"] is True
    assert request["text"]["format"]["schema"]["additionalProperties"] is False
    assert "must-not-be-sent" not in json.dumps(request)
    payload = json.loads(request["input"][1]["content"].split("\n\n", 1)[1])
    assert payload["side_to_move"] == "Black" and payload["fen"] == board.fen()
    assert payload["candidates"][0]["score"] == stockfish["top_moves"][0]["score"]
    assert payload["candidates"][0]["pv_uci"] == stockfish["top_moves"][0]["pv_uci"]
    with pytest.raises(ValueError):
        build_request(board.fen(), position_evidence(chess.STARTING_FEN))


@pytest.mark.parametrize("text,status,valid", [
    ('{"concepts":[]}', "completed", True),
    ('{"concepts":["pawn_break","bishop_play"]}', "completed", True),
    ('{"concepts":["pawn_break","pawn_break"]}', "completed", False),
    ('{"concepts":["invented"]}', "completed", False),
    ('{"concepts":[],"confidence":1}', "completed", False),
    ('{"concepts":null}', "completed", False),
    ('{"concepts":[]}', "incomplete", False),
    ('', "completed", False),
])
def test_strict_response_validation(text, status, valid):
    async def run():
        async with AsyncOpenAI(api_key="test-key", max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(
                lambda _: httpx2.Response(200, json=response(text, status=status))))) as client:
            classifier = ResponsesClassifier(client)
            kwargs = dict(game_id="game", move_id=42, decision_ply=10)
            if valid:
                result = await classifier.classify(chess.STARTING_FEN, position_evidence(chess.STARTING_FEN), **kwargs)
                assert result["concepts"] == json.loads(text)["concepts"]
                assert result["metadata"]["version"] == 1
                assert result["metadata"]["output_raw"] == text
            else:
                with pytest.raises(CoachResponseError):
                    await classifier.classify(chess.STARTING_FEN, position_evidence(chess.STARTING_FEN), **kwargs)
    asyncio.run(run())


def test_classifier_traces_in_the_existing_project_with_move_metadata():
    recorder = Mock(spec=Client)
    async def run():
        async with AsyncOpenAI(api_key="test-key", max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(
                lambda _: httpx2.Response(200, json=response())))) as client:
            classifier = ResponsesClassifier(client)
            wrapped = client.responses.create
            ResponsesClassifier(client)
            assert client.responses.create is wrapped
            with tracing_context(enabled=True, client=recorder, project_name="existing-coach-project"):
                await classifier.classify(chess.STARTING_FEN, position_evidence(chess.STARTING_FEN),
                    game_id="game", move_id=42, decision_ply=10,
                    langsmith_extra={"metadata": {"game_id": "game", "move_id": 42, "decision_ply": 10}})
    asyncio.run(run())
    starts = [call.kwargs for call in recorder.create_run.call_args_list]
    root = next(run for run in starts if run["name"] == "classify_position_concepts")
    llm = next(run for run in starts if run["run_type"] == "llm")
    assert root["session_name"] == llm["session_name"] == "existing-coach-project"
    assert root["extra"]["metadata"]["move_id"] == 42
    assert llm["parent_run_id"] == root["id"]
    assert llm["inputs"]["reasoning"] == {"effort": "low"}


def final_evidence(pgn):
    detail = replay(pgn)
    fen = detail["positions"][-1]["fen"]
    return position_evaluation(position_evidence(fen), len(detail["moves"]), fen)


def reviewed_database(url, number=1, username="alice"):
    db = Database(url)
    game = normalize_game(raw_game(number, pgn=PGN), username)
    db.save_import(username, [game], 100)
    async def run():
        service = GameAnalysisService(db, set(), evidence, coach_factory=fake_coach, final_analyzer=final_evidence)
        await service.start(game["id"], username)
        await asyncio.gather(*list(service.tasks))
    asyncio.run(run())
    color = "white" if username == "alice" else "black"
    assert db.game_analysis(game["id"], color, pgn_fingerprint(game["pgn"]))["status"] == "completed"
    return db, game


def rows(db):
    with db.connection() as conn:
        return conn.execute("SELECT * FROM game_moves ORDER BY game_id, decision_ply").fetchall()


class FakeClassifier:
    def __init__(self, calls, fail_on=None):
        self.calls = calls
        self.fail_on = fail_on

    async def classify(self, fen, engine, **context):
        self.calls.append(context["decision_ply"])
        assert engine["fen"] == fen
        assert engine["perspective"] == ("White" if chess.Board(fen).turn else "Black")
        if len(self.calls) == self.fail_on:
            raise RuntimeError("model failure")
        return {"concepts": [] if len(self.calls) == 1 else ["pawn_break", "bishop_play"],
                "metadata": {"version": 1, "model": "gpt-6-astra", "reasoning_effort": "low", "response_id": "fake"}}


def classifier_factory(calls, fail_on=None):
    @asynccontextmanager
    async def factory():
        yield FakeClassifier(calls, fail_on)
    return factory


@pytest.mark.parametrize("setting", [None, "false"])
def test_analyze_requests_only_selected_game_with_backfill_disabled(test_db_url, monkeypatch, setting):
    db, game = reviewed_database(test_db_url)
    claimed = db.claim_concept_position()
    assert claimed["game_id"] == game["id"]
    assert db.save_concept_classification(claimed, {"concepts": ["pawn_break"], "metadata": {}})
    _, other = reviewed_database(test_db_url, number=2)
    if setting is None:
        monkeypatch.delenv("CONCEPT_CLASSIFICATION_ENABLED")
    else:
        monkeypatch.setenv("CONCEPT_CLASSIFICATION_ENABLED", setting)
    before = rows(db)
    calls = []
    def forbidden(*args, **kwargs):
        raise AssertionError("Completed engine and coach results must be reused")
    options = dict(coach_factory=forbidden, game_engine=forbidden, classifier_factory=classifier_factory(calls))
    for _ in range(2):
        with TestClient(create_app(test_db_url, **options)) as client:
            saved = client.get(f'/api/games/{game["id"]}/analysis?username=alice').json()
            assert saved["concept_status"] == "paused" and saved["concept_completed"] == 1
            assert client.get("/api/health").json() == {"status": "ok"}
    assert not calls and not db.has_pending_concepts()
    assert rows(db) == before
    with TestClient(create_app(test_db_url, **options)) as client:
        result = client.post(f'/api/games/{game["id"]}/analysis', json={"username": "alice"})
        assert result.status_code == 202 and result.json()["concept_status"] == "queued"
        saved = wait_analysis(client, game, lambda row: row["concept_status"] == "completed")
        assert saved["concept_completed"] == saved["concept_total"]
        assert client.post(f'/api/games/{game["id"]}/analysis', json={"username": "alice"}).status_code == 202
        assert calls == [row["decision_ply"] for row in before if row["game_id"] == game["id"]
                         and row["color"] == "white" and row["phase_before"] == "middlegame" and row["position_concepts"] is None]
    after = rows(db)
    assert [row for row in after if row["game_id"] == other["id"]] == [row for row in before if row["game_id"] == other["id"]]
    for original, updated in zip(before, after):
        assert original["coach_metadata"] == updated["coach_metadata"]
        assert original["engine_analyzed_at"] == updated["engine_analyzed_at"]
    assert next(row for row in after if row["move_id"] == claimed["move_id"])["position_concepts"] == ["pawn_break"]


def wait_analysis(client, game, predicate, username="alice"):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        saved = client.get(f'/api/games/{game["id"]}/analysis?username={username}').json()
        if predicate(saved):
            return saved
        time.sleep(0.02)
    pytest.fail(f"Analysis did not finish: {saved}")


@pytest.mark.parametrize("coach_fails", [False, True])
@pytest.mark.parametrize("automatic_backfill", ["false", "true"])
@pytest.mark.parametrize("username,color", [("alice", "white"), ("bob", "black")])
def test_analyze_classifies_after_successful_coaching(test_db_url, monkeypatch, coach_fails, automatic_backfill, username, color):
    monkeypatch.setenv("CONCEPT_CLASSIFICATION_ENABLED", automatic_backfill)
    monkeypatch.setattr("backend.game_analysis.analyze_final_position", final_evidence)
    db = Database(test_db_url)
    game = normalize_game(raw_game(pgn=PGN), username)
    db.save_import(username, [game], 100)
    events, calls = [], []

    class Coach(FakeCoach):
        async def analyze(self, *args, **kwargs):
            assert not calls
            events.append("coach")
            if coach_fails and len(events) == 2:
                raise RuntimeError("coach failed")
            return await super().analyze(*args, **kwargs)

    class Classifier(FakeClassifier):
        async def classify(self, *args, **kwargs):
            saved = db.game_analysis(game["id"], color, pgn_fingerprint(game["pgn"]))
            assert saved["status"] == "completed"
            assert saved["coach_completed"] > 0
            events.append("classify")
            return await super().classify(*args, **kwargs)

    @asynccontextmanager
    async def coach_factory(*args, **kwargs):
        yield Coach()

    @asynccontextmanager
    async def classifier():
        yield Classifier(calls)

    with TestClient(create_app(test_db_url, game_engine=evidence, coach_factory=coach_factory,
                               classifier_factory=classifier)) as client:
        assert client.post(f'/api/games/{game["id"]}/analysis', json={"username": username}).status_code == 202
        if coach_fails:
            saved = wait_analysis(client, game, lambda row: row["status"] == "failed", username)
            assert saved["coach_completed"] == 1
            assert not calls and not db.has_pending_concepts() and db.claim_concept_position() is None
            assert client.post(f'/api/games/{game["id"]}/analysis', json={"username": username}).status_code == 202
        saved = wait_analysis(client, game, lambda row: row["concept_status"] == "completed", username)
        assert saved["coach_completed"] == saved["coach_total"]
        assert calls and events.index("classify") > max(i for i, event in enumerate(events) if event == "coach")
        expected = [row["decision_ply"] for row in rows(db) if row["phase_before"] == "middlegame" and row["color"] == color]
        assert calls == expected
        assert saved["concept_total"] == saved["concept_completed"] == len(expected)
        summary = client.get(f'/api/games?username={username}').json()[0]["analysis"]
        assert summary["concept_total"] == summary["concept_completed"] == len(expected)
    assert all(row["position_concepts"] is None for row in rows(db) if row["color"] != color)


def test_requested_classification_resumes_after_restart_and_reset_clears_request(test_db_url, monkeypatch):
    monkeypatch.setenv("CONCEPT_CLASSIFICATION_ENABLED", "false")
    db, game = reviewed_database(test_db_url)
    fingerprint = pgn_fingerprint(game["pgn"])
    # A failed job for the other player must not make this completed review ineligible.
    db.begin_game_analysis(game["id"], "black", fingerprint, 19, 19)
    db.set_game_analysis_status(game["id"], "black", fingerprint, "failed", "old failure")
    db.retry_concept_classification(game["id"], "black", fingerprint)
    assert not db.has_pending_concepts()
    assert db.game_analysis(game["id"], "white", fingerprint)["concept_status"] == "paused"
    db.retry_concept_classification(game["id"], "white", fingerprint)
    claimed = db.claim_concept_position()  # Simulate shutdown during the model call.
    assert claimed is not None
    calls = []
    with TestClient(create_app(test_db_url, classifier_factory=classifier_factory(calls))) as client:
        saved = wait_analysis(client, game, lambda row: row["concept_status"] == "completed")
        assert len(calls) == saved["concept_total"]
    db.reset_analysis(game["id"])
    assert not db.has_pending_concepts()
    with db.connection() as conn:
        assert not conn.execute("SELECT 1 FROM analysis_jobs WHERE concept_requested").fetchall()


@pytest.mark.parametrize("username,color", [("alice", "white"), ("bob", "black")])
def test_startup_backfills_only_reviewed_player_without_rerunning_coach(test_db_url, username, color):
    db, game = reviewed_database(test_db_url, username=username)
    before = rows(db)
    middles = [row for row in before if row["phase_before"] == "middlegame" and row["color"] == color]
    assert middles
    calls = []
    def forbidden(*args, **kwargs):
        raise AssertionError("Backfill must reuse the completed engine/coach run")
    with TestClient(create_app(test_db_url, coach_factory=forbidden, game_engine=forbidden,
                               classifier_factory=classifier_factory(calls))) as client:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            saved = client.get(f'/api/games/{game["id"]}/analysis?username={username}').json()
            if saved["concept_status"] == "completed":
                break
            time.sleep(0.02)
        assert saved["concept_completed"] == saved["concept_total"] == len(middles)
        # Re-requesting a completed review must not generate additional calls.
        assert client.post(f'/api/games/{game["id"]}/analysis', json={"username": username}).status_code == 202
        assert calls == [row["decision_ply"] for row in middles]
    after = rows(db)
    for original, updated in zip(before, after):
        assert original["coach_metadata"] == updated["coach_metadata"]
        assert original["engine_analyzed_at"] == updated["engine_analyzed_at"]
        assert (updated["position_concepts"] is not None) == (updated["phase_before"] == "middlegame" and updated["color"] == color)
    assert next(row for row in after if row["phase_before"] == "middlegame" and row["color"] == color)["position_concepts"] == []
    with db.connection() as conn:
        matches = conn.execute("SELECT move_id FROM game_moves WHERE position_concepts @> '[\"pawn_break\"]'::jsonb").fetchall()
        assert len(matches) == len(middles) - 1
        assert "gin" in conn.execute("SELECT indexdef FROM pg_indexes WHERE schemaname=current_schema() AND indexname='game_moves_position_concepts'").fetchone()["indexdef"]
    Database(test_db_url)  # Additive schema migration is idempotent and preserves results.
    assert rows(db) == after


def test_failed_classification_resumes_only_missing_positions_and_reset_rejects_late_results(test_db_url):
    db, game = reviewed_database(test_db_url)
    calls = []
    async def run():
        reviews = SimpleNamespace(active={}, coach_lock=asyncio.Lock(), start_lock=asyncio.Lock())
        service = ConceptClassificationService(db, set(), reviews, classifier_factory=classifier_factory(calls, fail_on=2))
        await service._drain()
        assert len(calls) == 2
        saved = db.game_analysis(game["id"], "white", pgn_fingerprint(game["pgn"]))
        assert saved["concept_status"] == "failed" and saved["concept_completed"] == 1
        await service._drain()
        assert len(calls) == 2
        await service.retry(game["id"], "white", pgn_fingerprint(game["pgn"]))
        await service._drain()
        assert calls.count(calls[0]) == 1 and calls.count(calls[1]) == 2
        assert db.game_analysis(game["id"], "white", pgn_fingerprint(game["pgn"]))["concept_status"] == "completed"
    asyncio.run(run())
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET position_concepts=NULL,concept_status='not_run' WHERE phase_before='middlegame'")
    claimed = db.claim_concept_position()
    db.reset_analysis(game["id"])
    assert db.save_concept_classification(claimed, {"concepts": ["pawn_break"], "metadata": {}}) is False
    assert all(row["position_concepts"] is None and row["concept_status"] == "not_run" for row in rows(db))


def test_player_requests_progress_and_failures_are_independent(test_db_url, monkeypatch):
    monkeypatch.setenv("CONCEPT_CLASSIFICATION_ENABLED", "false")
    db, game = reviewed_database(test_db_url)
    fingerprint = pgn_fingerprint(game["pgn"])
    db.begin_game_analysis(game["id"], "black", fingerprint, 19, 19)
    db.set_game_analysis_status(game["id"], "black", fingerprint, "completed", None)
    db.retry_concept_classification(game["id"], "black", fingerprint)
    cached = db.claim_concept_position()
    assert cached["color"] == "black"
    assert db.save_concept_classification(cached, {"concepts": ["queen_play"], "metadata": {}})
    failed = db.claim_concept_position()
    assert db.fail_concept_classification(failed, "Black classification failed")
    db.retry_concept_classification(game["id"], "white", fingerprint)
    calls = []

    async def run():
        reviews = SimpleNamespace(active={}, coach_lock=asyncio.Lock(), start_lock=asyncio.Lock())
        service = ConceptClassificationService(db, set(), reviews, classifier_factory=classifier_factory(calls))
        await service._drain()
        white = db.game_analysis(game["id"], "white", fingerprint)
        black = db.game_analysis(game["id"], "black", fingerprint)
        assert white["concept_status"] == "completed" and white["concept_error"] is None
        assert black["concept_status"] == "failed" and black["concept_completed"] == 1
        assert black["concept_error"] == "Black classification failed"
        assert calls == [row["decision_ply"] for row in rows(db) if row["color"] == "white" and row["phase_before"] == "middlegame"]
        before = list(calls)
        await service.retry(game["id"], "black", fingerprint)
        await service._drain()
        assert calls[len(before):] == [row["decision_ply"] for row in rows(db)
                                      if row["color"] == "black" and row["phase_before"] == "middlegame"
                                      and row["move_id"] != cached["move_id"]]
        assert db.game_analysis(game["id"], "black", fingerprint)["concept_status"] == "completed"
        assert next(row for row in rows(db) if row["move_id"] == cached["move_id"])["position_concepts"] == ["queen_play"]
    asyncio.run(run())


@pytest.mark.parametrize("username,color", [("alice", "white"), ("bob", "black")])
def test_manual_backfill_excludes_coached_opponent_positions(test_db_url, username, color):
    db, game = reviewed_database(test_db_url, username=username)
    with db.connection() as conn:
        conn.execute("DELETE FROM analysis_jobs")
        conn.execute("UPDATE game_moves SET coach_metadata='{}'::jsonb WHERE phase_before='middlegame'")
    calls = []
    async def run():
        reviews = SimpleNamespace(active={}, coach_lock=asyncio.Lock(), start_lock=asyncio.Lock())
        await ConceptClassificationService(db, set(), reviews, classifier_factory=classifier_factory(calls))._drain()
    asyncio.run(run())
    assert calls == [row["decision_ply"] for row in rows(db) if row["color"] == color and row["phase_before"] == "middlegame"]
    assert all(row["position_concepts"] is None for row in rows(db) if row["color"] != color)


def test_individually_coached_positions_are_eligible_without_a_game_job(test_db_url):
    db, game = reviewed_database(test_db_url)
    with db.connection() as conn:
        conn.execute("DELETE FROM analysis_jobs")
    expected = [row["decision_ply"] for row in rows(db)
                if row["phase_before"] == "middlegame" and row["coach_metadata"] is not None]
    assert expected
    calls = []
    async def run():
        reviews = SimpleNamespace(active={}, coach_lock=asyncio.Lock(), start_lock=asyncio.Lock())
        service = ConceptClassificationService(db, set(), reviews, classifier_factory=classifier_factory(calls))
        await service._drain()
    asyncio.run(run())
    assert calls == expected
    # The review UI also restores concepts when there is no analysis_jobs row.
    with TestClient(create_app(test_db_url, classifier_factory=classifier_factory(calls))) as client:
        detail = client.get(f'/api/games/{game["id"]}').json()
        assert detail["engine_analyses"] == {}
        for ply in expected:
            assert detail["coach_responses"][str(ply)]["position_concepts"] is not None


def test_endgames_are_excluded_and_replaced_engine_evidence_rejects_late_classification(test_db_url):
    db, game = reviewed_database(test_db_url)
    with db.connection() as conn:
        # Exercise stored-phase eligibility independently of the phase detector.
        conn.execute("UPDATE game_moves SET phase_before='endgame' WHERE decision_ply=(SELECT MAX(decision_ply) FROM game_moves WHERE color='white')")
    claimed = db.claim_concept_position()
    assert claimed is not None and claimed["phase_before"] == "middlegame"
    review = MoveReview.from_game(game["pgn"], claimed["decision_ply"])
    db.save_game_analysis_move(game["id"], "white", pgn_fingerprint(game["pgn"]), claimed["decision_ply"],
        {"fen": review.position.fen, "played_move": review.played_move_uci, "stockfish": evidence(review)})
    assert not db.save_concept_classification(claimed, {"concepts": ["pawn_break"], "metadata": {}})
    calls = []
    async def run():
        reviews = SimpleNamespace(active={}, coach_lock=asyncio.Lock(), start_lock=asyncio.Lock())
        await ConceptClassificationService(db, set(), reviews, classifier_factory=classifier_factory(calls))._drain()
    asyncio.run(run())
    assert all((row["position_concepts"] is not None) == (row["phase_before"] == "middlegame" and row["color"] == "white") for row in rows(db))


def test_classifier_waits_for_entire_queue_and_yields_to_new_review_work():
    async def run():
        events = []
        first_done, second_done, new_done = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def review(done, name):
            await done.wait()
            events.append(name)
        reviews = SimpleNamespace(active={}, coach_lock=asyncio.Lock(), start_lock=asyncio.Lock())
        reviews.active = {1: asyncio.create_task(review(first_done, "coach-one")),
                          2: asyncio.create_task(review(second_done, "coach-two"))}
        pending = [{"fen_before": chess.STARTING_FEN, "position_evidence": position_evidence(chess.STARTING_FEN),
                    "game_id": "game", "move_id": i, "decision_ply": i} for i in range(2)]
        db = SimpleNamespace(claim_concept_position=lambda: pending.pop(0) if pending else None,
                             has_pending_concepts=lambda: bool(pending),
                             save_concept_classification=lambda *_: True)
        first_classified = asyncio.Event()
        class Classifier:
            async def classify(self, *args, **kwargs):
                events.append(f'classify-{kwargs["decision_ply"]}')
                if kwargs["decision_ply"] == 0:
                    reviews.active[3] = asyncio.create_task(review(new_done, "new-coach"))
                    first_classified.set()
                return {"concepts": [], "metadata": {}}
        @asynccontextmanager
        async def factory():
            yield Classifier()
        service = ConceptClassificationService(db, set(), reviews, classifier_factory=factory)
        task = asyncio.create_task(service._drain())
        first_done.set()
        await reviews.active[1]
        assert events == ["coach-one"]
        second_done.set()
        await asyncio.wait_for(first_classified.wait(), 2)
        assert events == ["coach-one", "coach-two", "classify-0"]
        new_done.set()
        await asyncio.wait_for(task, 2)
        assert events == ["coach-one", "coach-two", "classify-0", "new-coach", "classify-1"]
    asyncio.run(run())


def test_shutdown_releases_an_inflight_position_and_the_coach_lock():
    async def run():
        started = asyncio.Event()
        move = {"fen_before": chess.STARTING_FEN, "position_evidence": position_evidence(chess.STARTING_FEN),
                "game_id": "game", "move_id": 1, "decision_ply": 0}
        released = []
        db = SimpleNamespace(has_pending_concepts=lambda: True, claim_concept_position=lambda: move,
                             release_concept_position=lambda row: released.append(row))
        reviews = SimpleNamespace(active={}, coach_lock=asyncio.Lock(), start_lock=asyncio.Lock())
        class Classifier:
            async def classify(self, *args, **kwargs):
                started.set()
                await asyncio.Event().wait()
        @asynccontextmanager
        async def factory():
            yield Classifier()
        service = ConceptClassificationService(db, set(), reviews, classifier_factory=factory)
        task = asyncio.create_task(service._drain())
        await asyncio.wait_for(started.wait(), 2)
        assert reviews.coach_lock.locked()
        assert not reviews.start_lock.locked()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert released == [move] and not reviews.coach_lock.locked()
    asyncio.run(run())
