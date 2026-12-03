import asyncio
import json
import threading
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from unittest.mock import Mock
from uuid import uuid4

import chess
import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langsmith import Client, tracing_context
from openai import AsyncOpenAI
from pydantic import ValidationError

from backend.chess_games import normalize_game
from backend.database import Database
from backend.insights.contracts import InsightReport, SEARCH_TOOL, Scope, SearchFilters, reference_key
from backend.insights.data import decision, search_tool
from backend.insights.graph import GRAPH_RECURSION_LIMIT, InsightSettings, PROMPT, build_insight_graph
from backend.insights.storage import InsightStore
from backend.main import create_app
from backend.tests.test_app import raw_game
from backend.tests.test_coach import completed_response
from backend.tests.test_dashboard_analytics import save_coach, save_move


def filters(**changes):
    return {**dict.fromkeys(('pieces_moved', 'preferred_pieces', 'phases', 'sharpness', 'outlooks', 'classifications'), []), **changes}


def record(game='g1', kind='positional', **tags):
    label = {'kind': kind}
    if kind == 'positional':
        label['objective'] = 'Improve'
    elif kind == 'tactical':
        label.update(direction='allowed', motif='fork')
    return {'game_id': game, 'move_number': 14, 'player_color': 'white', 'time_class': 'rapid',
            'classifications': {'piece_moved': 'pawn', 'preferred_piece': 'knight', 'phase': 'middlegame',
                'sharpness': 'Flexible', 'outlook': 'Better', 'error_classification': label, **tags},
            'review': {'position_overview': 'Activate a piece.', 'understand_the_position': 'Saved full position explanation.',
                       'played_move_explanation': 'Saved full move explanation.', 'candidate_moves': []},
            'engine_summary': {'played_move': {'san': 'h3', 'score': {'cp': 40, 'mate': None}}, 'top_moves': []}}


def snapshot(records=None):
    return {'scope': {'username': 'alice', 'time_class': None, 'time_control': None},
            'analytics': [], 'definitions': {}, 'prompt': PROMPT.read_text(encoding='utf-8'),
            'coverage': {'games': 2, 'graded_moves': 8, 'errors': 2, 'reviewed_errors': 2},
            'source_games': [], 'records': records if records is not None else [record(), record('g2')]}


class MemoryStore:
    def snapshot(self, run_id):
        return snapshot([record(run_id + '1'), record(run_id + '2')])

    def prepare(self, scope, prompt):
        return {**snapshot([record(scope['username'] + '1'), record(scope['username'] + '2')]), 'scope': scope}


def report(records):
    return {'tactical_insights': [], 'positional_insights': [{'title': 'Activity before precautions',
        'finding': 'The inspected reviews describe delaying development for pawn moves.',
        'recommendation': 'Compare improving the least active piece with the need for a precaution.',
        'evidence': [{key: item[key] for key in ('game_id', 'move_number', 'player_color')} |
                     {'relevance': 'The saved explanation describes this priority.'} for item in records]}]}


def response(*, arguments=None, body=None, call_id='call_search', reasoning=False):
    output = []
    if reasoning:
        output.append({'type': 'reasoning', 'id': 'rs_test', 'summary': [], 'encrypted_content': 'opaque-state'})
    if arguments is not None:
        output.append({'type': 'function_call', 'id': 'fc_' + call_id, 'call_id': call_id, 'name': 'search_mistakes',
                       'arguments': json.dumps(arguments), 'status': 'completed'})
    else:
        output.append({'type': 'message', 'id': 'msg_test', 'role': 'assistant', 'status': 'completed',
                       'content': [{'type': 'output_text', 'text': json.dumps(body), 'annotations': []}]})
    return completed_response(output=output)


def test_filter_union_empty_arrays_missing_labels_and_full_text():
    records = [record(), record('g2', 'tactical'), record('g3', 'unclassified', sharpness=None),
               record('g4', 'tactical', piece_moved='queen', outlook='Losing')]
    search = search_tool(records)
    assert search(**filters())['total_matches'] == 4
    result = search(**filters(pieces_moved=['pawn', 'queen'], outlooks=['Better'], classifications=[
        {'kind': 'tactical', 'directions': [], 'motifs': ['fork', 'pin_skewer']},
        {'kind': 'positional', 'objectives': []}]))
    assert [item['game_id'] for item in result['results']] == ['g1', 'g2']
    assert result['results'][0]['review'] == records[0]['review']
    assert search(**filters(classifications=[{'kind': 'unclassified'}]))['results'] == [records[2]]
    assert search(**filters(sharpness=['Flexible']))['total_matches'] == 3
    with pytest.raises(ValidationError):
        search(**filters(classifications=[{'kind': 'tactical', 'directions': [], 'motifs': [], 'objectives': ['Defend']}]))
    with pytest.raises(ValidationError):
        search(**filters(phases=['Opening']))
    with pytest.raises(ValidationError):
        search(**filters(limit=5))
    assert 'error_status' not in SEARCH_TOOL['parameters']['properties']
    assert set(SEARCH_TOOL['parameters']['required']) == set(filters())


def test_large_search_returns_all_matches_and_complete_reviews():
    records = [record(), record('g2')]
    for item in records:
        item['review']['understand_the_position'] = 'Full saved review. ' * 4000
    result = search_tool(records)(**filters())
    assert len(json.dumps(result)) > 60000
    assert result == {'total_matches': 2, 'results': records}


def test_black_score_orientation_mate_and_board_data_never_escape():
    board = chess.Board()
    board.push_san('e4')
    row = {'game_id': 'black', 'move_number': 1, 'color': 'black', 'time_class': 'blitz',
           'fen_before': board.fen(), 'san': 'e5', 'uci': 'e7e5', 'piece_moved': 'pawn', 'phase_before': 'opening',
           'sharpness_classification': None, 'top_1_uci': 'c7c5', 'top_1_cp': -150, 'top_1_mate': None,
           'top_1_bound': 'exact', 'top_1_depth': 12, 'played_cp': None, 'played_mate': 3,
           'played_depth': 12, 'played_bound': 'exact'}
    result = decision(row)
    assert result['engine_summary']['top_moves'][0] == {'san': 'c5', 'score': {'cp': 150, 'mate': None}}
    assert result['engine_summary']['played_move']['score'] == {'cp': None, 'mate': -3}
    assert result['classifications']['outlook'] == 'Better'
    assert not {'fen', 'fen_before', 'ascii_board', 'decision_ply', 'severity'} & result.keys()
    row['top_1_bound'] = 'lower'
    assert decision(row)['engine_summary']['top_moves'][0]['score'] == {'cp': None, 'mate': None}


def test_loop_executes_multiple_searches_preserves_reasoning_and_accumulates_usage():
    requests = []
    async def model(request):
        requests.append(deepcopy(request))
        if len(requests) == 1:
            assert 'Saved full position explanation' not in json.dumps(request['input'])
            return response(arguments=filters(), reasoning=True)
        if len(requests) == 2:
            assert any(item.get('encrypted_content') == 'opaque-state' for item in request['input'])
            assert json.loads(request['input'][-1]['output'])['total_matches'] == 2
            return response(arguments=filters(outlooks=['Better']), call_id='second')
        return response(body=report(MemoryStore().snapshot('run')['records']))
    result = asyncio.run(build_insight_graph(store=MemoryStore(), model_call=model).ainvoke({'snapshot_id': 'run'}))
    assert result['model_calls'] == 3 and result['search_calls'] == 2
    assert result['usage']['total_tokens'] == 480
    assert result['usage']['output_tokens_details']['reasoning_tokens'] == 60
    assert len(result['inspected']) == 2 and len(result['audit']) == 2
    assert result['report']['positional_insights'][0]['evidence'][0]['game_id'] == 'run1'


def test_invalid_search_can_be_corrected_and_unseen_evidence_cannot_complete():
    seen = []
    async def model(request):
        seen.append(request)
        if len(seen) == 1:
            return response(arguments=filters(classifications=[{'kind': 'positional', 'objectives': ['attack']}]))
        if len(seen) == 2:
            assert json.loads(request['input'][-1]['output'])['error'] == 'invalid_search'
            return response(arguments=filters())
        return response(body=report([record('invented'), record('also-invented')]))
    with pytest.raises(Exception, match='invalid report'):
        asyncio.run(build_insight_graph(store=MemoryStore(), model_call=model).ainvoke({'snapshot_id': 'run'}))
    assert len(seen) == 3


@pytest.mark.parametrize('checkpointed', [False, True])
def test_long_investigation_exceeds_old_search_and_context_limits(checkpointed):
    class LargeStore(MemoryStore):
        def snapshot(self, run_id):
            value = super().snapshot(run_id)
            for item in value['records']:
                item['review']['understand_the_position'] = 'Full saved review. ' * 4000
            return value
    calls = 0
    largest_history = 0
    async def model(request):
        nonlocal calls, largest_history
        calls += 1
        largest_history = max(largest_history, len(json.dumps(request['input'])))
        assert request['tool_choice'] == 'auto'
        assert not any(item.get('role') == 'developer' for item in request['input'])
        if calls > 1:
            assert json.loads(request['input'][-1]['output'])['total_matches'] == 2
        if calls <= 30:
            return response(arguments=filters(), call_id=f'search_{calls}')
        return response(body={'tactical_insights': [], 'positional_insights': []})
    graph = build_insight_graph(store=LargeStore(), model_call=model)
    assert graph.config['recursion_limit'] == GRAPH_RECURSION_LIMIT
    if checkpointed:
        graph = graph.builder.compile(checkpointer=InMemorySaver()).with_config(graph.config)
    result = asyncio.run(graph.ainvoke({'snapshot_id': 'run'}, {'configurable': {'thread_id': 'long'}}))
    assert largest_history > 300000
    assert result['model_calls'] == 31 and result['search_calls'] == 30
    assert len(result['audit']) == 30 and len(result['inspected']) == 2
    assert result['usage']['total_tokens'] == 31 * 160
    assert result['report'] == {'tactical_insights': [], 'positional_insights': []}


def test_retired_budget_environment_variables_cannot_restore_caps(monkeypatch):
    for key in ('MAX_MODEL_CALLS', 'MAX_SEARCH_CALLS', 'MAX_RESULT_CHARS', 'MAX_CONTEXT_CHARS', 'RUN_TIMEOUT_SECONDS'):
        monkeypatch.setenv('INSIGHT_' + key, '1')
    assert set(InsightSettings.from_env().__dataclass_fields__) == {
        'model', 'reasoning_effort', 'max_output_tokens', 'timeout_seconds'}


def test_reused_studio_thread_clears_previous_evidence_and_optional_input_scope():
    contexts = []
    async def model(request):
        contexts.append(json.loads(request['input'][1]['content']))
        assert len(request['input']) == 2
        return response(body={'tactical_insights': [], 'positional_insights': []})
    async def run():
        graph = build_insight_graph(store=MemoryStore(), model_call=model).builder.compile(checkpointer=InMemorySaver())
        config = {'configurable': {'thread_id': 'reuse'}}
        await graph.ainvoke({'snapshot_id': 'old'}, config)
        await graph.ainvoke({'username': 'bob', 'time_class': 'blitz'}, config)
        await graph.ainvoke({'username': 'carol'}, config)
    asyncio.run(run())
    assert contexts[1]['scope']['username'] == 'bob'
    assert contexts[1]['scope']['time_class'] == 'blitz'
    assert contexts[2]['scope']['time_class'] is None


def test_studio_scope_does_not_leak_after_snapshot_preparation_fails():
    class FailedStore(MemoryStore):
        def snapshot(self, run_id):
            raise ValueError('Missing saved snapshot')
    async def model(request):
        scope = json.loads(request['input'][1]['content'])['scope']
        assert scope == {'username': 'bob', 'time_class': None, 'time_control': None}
        return response(body={'tactical_insights': [], 'positional_insights': []})
    async def run():
        graph = build_insight_graph(store=FailedStore(), model_call=model).builder.compile(checkpointer=InMemorySaver())
        config = {'configurable': {'thread_id': 'failed-then-new'}}
        with pytest.raises(ValueError, match='Missing saved snapshot'):
            await graph.ainvoke({'snapshot_id': 'missing', 'time_class': 'rapid'}, config)
        await graph.ainvoke({'username': 'bob'}, config)
    asyncio.run(run())


def seeded(db):
    games = [normalize_game(raw_game(i), 'alice') for i in (31, 32)]
    for game in games:
        db.save_import('alice', [game], 100)
        save_coach(db, game, save_move(db, game))
        save_move(db, game, 1)
    return games


def test_snapshot_keeps_legacy_datasets_and_survives_source_edits(test_db_url):
    db = Database(test_db_url)
    games = seeded(db)
    store = InsightStore(test_db_url)
    scope = Scope(username='ALICE').model_dump()
    row, created = store.start(scope, str(uuid4()), PROMPT.read_text(), InsightSettings())
    data = store.snapshot(row['id'])
    assert created
    dashboard = db.analytics('alice')['time_controls']
    for legacy, current in zip(data['analytics'], dashboard):
        assert set(legacy) == {'time_class', 'time_control_raw', 'tactical', 'decision_context',
                               'piece_comparison', 'context_outlook', 'phase', 'sharpness', 'outlook'}
        assert legacy['time_class'] == current['time_class']
        assert legacy['time_control_raw'] == current['time_control_raw']
        assert legacy['decision_context']['improve_count'] == 2
        assert set(current) == {'time_class', 'time_control_raw', 'opening', 'middlegame', 'endgame', 'coverage'}
        assert legacy['phase']['opening_moves'] == legacy['phase']['opening_errors'] == 2
        assert sum(value for key, value in legacy['sharpness'].items() if key.endswith('_moves')) == 2
        assert legacy['outlook']['better_moves'] == 2
    assert len(data['records']) == 2 and all(item['player_color'] == 'white' for item in data['records'])
    assert row['coverage']['reviewed_errors'] == 2
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET coach_position_explanation='Changed' WHERE game_id=%s", (games[0]['id'],))
    assert store.snapshot(row['id']) == data
    assert store.availability(Scope(username='alice', time_class='bullet').model_dump())['reviewed_errors'] == 0
    db.reset_analysis(games[0]['id'])
    assert store.get(row['id']) is None
    store.complete(row['id'], {'report': {}, 'usage': {}, 'audit': []})
    assert store.get(row['id']) is None


def test_api_click_idempotency_scope_history_and_background_lifecycle(test_db_url):
    db = Database(test_db_url)
    seeded(db)
    release = threading.Event()
    requests = []
    async def model(request):
        requests.append(request)
        while not release.is_set():
            await asyncio.sleep(.01)
        if not any(item.get('type') == 'function_call_output' for item in request['input']):
            return response(arguments=filters())
        records = json.loads(request['input'][-1]['output'])['results']
        return response(body=report(records))
    app = create_app(test_db_url, httpx.MockTransport(lambda request: pytest.fail('No external calls')),
                     insight_model_call=model)
    with TestClient(app) as client:
        assert client.get('/api/analytics/insights?username=alice').json() == []
        assert not requests
        body = {'username': ' ALICE ', 'time_class': None, 'time_control': None, 'request_id': str(uuid4())}
        started = client.post('/api/analytics/insights', json=body)
        assert started.status_code == 202, started.text
        run_id = started.json()['id']
        assert client.post('/api/analytics/insights', json=body).json()['id'] == run_id
        assert client.post('/api/analytics/insights', json={**body, 'request_id': str(uuid4())}).json()['id'] == run_id
        assert client.post('/api/analytics/insights', json={**body, 'time_class': 'blitz'}).status_code == 409
        release.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            saved = client.get(f'/api/analytics/insights/{run_id}?username=alice').json()
            if saved['status'] not in ('running', 'queued'):
                break
            time.sleep(.02)
        assert saved['status'] == 'completed', saved
        assert saved['usage']['total_tokens'] == 320
        assert saved['progress'] == {'model_calls': 2, 'search_calls': 1}
        assert client.get(f'/api/analytics/insights/{run_id}?username=bob').status_code == 404
        assert client.get('/api/lessons/multi-game?username=alice').json() == []
        assert client.post('/api/analytics/insights', json=body).json()['id'] == run_id
        assert len(requests) == 2


def test_reset_cancels_active_insight_and_does_not_restore_late_result(test_db_url):
    db = Database(test_db_url)
    games = seeded(db)
    entered = threading.Event()
    cancelled = threading.Event()
    async def model(request):
        entered.set()
        try:
            await asyncio.sleep(100)
        except asyncio.CancelledError:
            cancelled.set()
            raise
    with TestClient(create_app(test_db_url, insight_model_call=model)) as client:
        row = client.post('/api/analytics/insights', json={'username': 'alice', 'request_id': str(uuid4())}).json()
        assert entered.wait(5)
        assert client.post('/api/dev/analysis/reset', json={'game_id': games[0]['id']}).status_code == 200
        assert cancelled.wait(5)
        assert client.get(f"/api/analytics/insights/{row['id']}?username=alice").status_code == 404


def test_real_sdk_langsmith_records_tool_calls_and_usage_without_network(monkeypatch):
    import backend.insights.graph as module
    recorder = Mock(spec=Client)
    calls = []
    def upstream(request):
        calls.append(json.loads(request.content))
        assert '"async_"' not in json.dumps(calls[-1]['input'])
        return httpx2.Response(200, json=response(arguments=filters(), reasoning=True) if len(calls) == 1 else
                               response(body=report(MemoryStore().snapshot('run')['records'])))
    @asynccontextmanager
    async def client_factory(settings):
        async with AsyncOpenAI(api_key='test', max_retries=0,
                               http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(upstream))) as client:
            yield client
    monkeypatch.setattr(module, 'open_response_client', client_factory)
    async def run():
        with tracing_context(enabled=True, client=recorder, project_name='insight-test'):
            return await build_insight_graph(store=MemoryStore()).ainvoke({'snapshot_id': 'run'})
    result = asyncio.run(run())
    starts = [call.kwargs for call in recorder.create_run.call_args_list]
    assert len([item for item in starts if item['run_type'] == 'llm']) == 2
    tools = [item for item in starts if item['run_type'] == 'tool']
    assert len(tools) == 1 and tools[0]['name'] == 'search_mistakes'
    assert tools[0]['parent_run_id'] is not None
    assert result['usage']['total_tokens'] == 320 and result['trace_id']
    ends = [call.kwargs for call in recorder.update_run.call_args_list]
    assert any(item.get('outputs', {}).get('total_matches') == 2 for item in ends)
    assert any(item.get('outputs', {}).get('usage', {}).get('total_tokens') == 160 for item in ends)


def test_report_requires_inspected_distinct_examples_and_rejects_extra_output():
    data = [record(), record('g2')]
    value = report(data)
    assert InsightReport.model_validate(value).validate_evidence({reference_key(item) for item in data})
    with pytest.raises(ValueError):
        InsightReport.model_validate(report([record()])).validate_evidence({reference_key(record())})
    with pytest.raises(ValidationError):
        InsightReport.model_validate({**value, 'confidence': 'high'})
