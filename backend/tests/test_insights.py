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

from backend.chess_games import normalize_game, replay
from backend.game_analysis import pgn_fingerprint
from backend.database import Database
from backend.insights.contracts import InsightReport, SEARCH_TOOL, Scope, SearchFilters, reference_key
from backend.insights.data import CONTRACT_VERSION, decision, make_snapshot, reviewed, search_tool
from backend.insights.graph import GRAPH_RECURSION_LIMIT, InsightSettings, PROMPT, build_insight_graph
from backend.insights.storage import InsightStore
from backend.main import create_app
from backend.tests.test_app import raw_game
from backend.tests.test_coach import completed_response
from backend.tests.test_dashboard_analytics import save_coach, save_move
from backend.tests.test_performance_analytics import saved_rows
from backend.analytics import position_outlook
from backend.game_statistics import accuracy_from_totals
from backend.performance import DIMENSIONS, PILLARS, aggregate_performance


def filters(**changes):
    return {'opening_families': [], 'middlegame_categories': [], 'endgame_materials': [],
            'error': 'either', **changes}


def record(game='g1', is_error=True, **tags):
    return {'game_id': game, 'move_number': 14, 'player_color': 'white', 'time_class': 'rapid',
            'is_error': is_error,
            'categories': {'phase': 'middlegame', 'opening_family': None,
                'middlegame_categories': ['pawn_structures', 'pawn_break', 'pawn_tension'],
                'endgame_material': None, 'outlook': 'Better', **tags},
            'review': {'position_overview': 'Activate a piece.', 'understand_the_position': 'Saved full position explanation.',
                       'played_move_explanation': 'Saved full move explanation.', 'candidate_moves': []},
            'engine_summary': {'played_move': {'san': 'h3', 'score': {'cp': 40, 'mate': None}}, 'top_moves': []}}


def snapshot(records=None):
    return {'contract_version': CONTRACT_VERSION, 'scope': {'username': 'alice', 'time_class': None, 'time_control': None},
            'analytics': {'opening': [], 'middlegame': [], 'endgame': []}, 'pillars': PILLARS,
            'definitions': {}, 'prompt': PROMPT.read_text(encoding='utf-8'),
            'coverage': {'games': 2, 'graded_moves': 8, 'errors': 2, 'reviewed_errors': 2, 'reviewed_middlegame_errors': 2},
            'source_games': [], 'records': records if records is not None else [record(), record('g2')]}


class MemoryStore:
    def snapshot(self, run_id):
        return snapshot([record(run_id + '1'), record(run_id + '2')])

    def prepare(self, scope, prompt):
        return {**snapshot([record(scope['username'] + '1'), record(scope['username'] + '2')]), 'scope': scope}


def report(records):
    return {'takeaways': [{'primary_pillars': ['piece_play'], 'concepts': ['piece_coordination'],
        'title': 'Activity before precautions', 'summary': 'Compare development with the need for precautions.',
        'finding': 'The inspected reviews describe delaying development for pawn moves.',
        'recommendation': 'Compare improving the least active piece with the need for a precaution.',
        'evidence': [{key: item[key] for key in ('game_id', 'move_number', 'player_color')} |
                     {'relevance': 'The saved explanation describes this priority.'} for item in records]}]}


def response(*, arguments=None, body=None, call_id='call_search', reasoning=False):
    output = []
    if reasoning:
        output.append({'type': 'reasoning', 'id': 'rs_test', 'summary': [], 'encrypted_content': 'opaque-state'})
    if arguments is not None:
        output.append({'type': 'function_call', 'id': 'fc_' + call_id, 'call_id': call_id, 'name': 'search_decisions',
                       'arguments': json.dumps(arguments), 'status': 'completed'})
    else:
        output.append({'type': 'message', 'id': 'msg_test', 'role': 'assistant', 'status': 'completed',
                       'content': [{'type': 'output_text', 'text': json.dumps(body), 'annotations': []}]})
    return completed_response(output=output)


def test_category_filters_error_partition_phase_gates_and_full_text():
    records = [record(), record('g2', is_error=False), record('g3', middlegame_categories=[]),
               record('g4', phase='opening', opening_family='Sicilian Defense'),
               record('g5', phase='endgame', endgame_material='single_rook')]
    search = search_tool(records)
    assert search(**filters())['total_matches'] == 5
    result = search(**filters(middlegame_categories=['pawn_structures', 'pawn_break', 'pawn_tension']))
    assert [item['game_id'] for item in result['results']] == ['g1', 'g2']
    assert result['results'][0]['review'] == records[0]['review']
    assert search(**filters(error='no'))['results'] == [records[1]]
    assert search(**filters(error='yes'))['total_matches'] == 4
    assert search(**filters(middlegame_categories=['pawn_break'], error='yes'))['results'] == [records[0]]
    assert search(**filters(opening_families=['Sicilian Defense', 'French Defense']))['results'] == [records[3]]
    assert search(**filters(endgame_materials=['single_rook']))['results'] == [records[4]]
    for changes in ({'opening_families': ['Sicilian Defense'], 'middlegame_categories': ['pawn_break']},
                    {'middlegame_categories': ['fork']}, {'endgame_materials': ['rook']},
                    {'error': 'unknown'}, {'error': True}, {'opening_families': [' ']},
                    {'phases': ['opening']}, {'outlooks': ['Better']}, {'limit': 5}):
        with pytest.raises(ValidationError):
            search(**filters(**changes))
    with pytest.raises(ValidationError):
        SearchFilters.model_validate({'error': 'either'})
    assert SEARCH_TOOL['name'] == 'search_decisions'
    assert set(SEARCH_TOOL['parameters']['properties']) == set(filters())
    assert set(SEARCH_TOOL['parameters']['required']) == set(filters())


def test_large_search_returns_all_matches_and_complete_reviews():
    records = [record(), record('g2')]
    for item in records:
        item['review']['understand_the_position'] = 'Full saved review. ' * 4000
    result = search_tool(records)(**filters())
    assert len(json.dumps(result)) > 60000
    assert result == {'total_matches': 2, 'results': records}


def test_snapshot_merges_controls_and_exposes_only_graded_contributing_decisions():
    rows = saved_rows()
    second = saved_rows(scores=[-200, 250, -100, 100, -30, 0, 75, -150])
    for row in second:
        row.update(game_id='second', time_class='blitz', time_control_raw='180')
    rows += second
    for row in rows:
        row['opening_family'] = 'Test opening'
        if row['decision_ply'] in (2, 4):
            row.update(phase_before='middlegame', position_concepts=['pawn_break', 'pawn_tension', 'tactical_threat'])
        if row['decision_ply'] == 2:
            row.update(move_quality='Mistake', coach_position_explanation='A break is available.',
                       coach_move_explanation='The move delays the break.')
        if row['decision_ply'] == 6:
            row.update(phase_before='endgame', move_quality='Uncertain',
                       piece_counts_before={'white': {'king': 1, 'rook': 1}, 'black': {'king': 1, 'rook': 1}})
    before = deepcopy(rows)
    data = make_snapshot(Scope(username='alice').model_dump(), rows, [], 'prompt')
    groups = aggregate_performance(rows, 'alice', position_outlook)
    for phase, dimensions in DIMENSIONS.items():
        for actual in data['analytics'][phase]:
            sources = [item for group in groups.values() for item in group[phase]
                       if all(item[key] == actual[key] for key in dimensions)]
            totals = {key: sum(item[key] for item in sources) for key in
                      ('weighted_accuracy_sum', 'weight_sum', 'inverse_accuracy_sum', 'move_count', 'error_count', 'game_count')}
            assert actual['accuracy'] == pytest.approx(accuracy_from_totals(totals))
            for key in ('move_count', 'error_count', 'game_count'):
                assert actual[key] == totals[key]
    opening = data['analytics']['opening'][0]
    assert opening['game_count'] == 2
    assert opening['accuracy'] != pytest.approx(sum(accuracy_from_totals(group['opening'][0]) for group in groups.values()) / 2)
    assert data['coverage']['performance_moves'] == 8
    assert data['coverage']['searchable_moves'] == 6
    assert data['coverage']['ungraded_performance_moves'] == 2
    assert data['coverage']['reviewed_errors'] == 2
    search = search_tool(data['records'])
    assert search(**filters(error='yes'))['total_matches'] == 2
    assert search(**filters(error='no'))['total_matches'] == 4
    assert search(**filters(endgame_materials=['single_rook']))['total_matches'] == 0
    assert search(**filters(opening_families=['Test opening']))['total_matches'] == 2
    assert search(**filters(middlegame_categories=['pawn_structures', 'pawn_break', 'pawn_tension']))['total_matches'] == 4
    assert all(item['player_color'] == 'white' for item in data['records'])
    assert rows == before


@pytest.mark.parametrize('failure', ['opponent', 'final', 'stale', 'bound'])
def test_snapshot_excludes_incomplete_timelines_from_statistics_and_search(failure):
    rows = saved_rows()
    if failure == 'opponent': rows[1]['engine_status'] = 'not_run'
    if failure == 'final': rows[-1]['engine_final_position'] = None
    if failure == 'stale': rows[0]['engine_pgn_hash'] = 'old'
    if failure == 'bound': rows[1]['top_1_bound'] = 'lower'
    data = make_snapshot(Scope(username='alice').model_dump(), rows, [], 'prompt')
    assert data['analytics'] == {'opening': [], 'middlegame': [], 'endgame': []}
    assert data['records'] == []
    assert data['coverage']['performance_moves'] == data['coverage']['reviewed_errors'] == 0


@pytest.mark.parametrize('grade,error', [('Best', False), ('Excellent', False), ('Good', False),
                                      ('Inaccuracy', True), ('Mistake', True), ('Blunder', True),
                                      ('Uncertain', None), (None, None)])
def test_search_grade_eligibility_and_missing_concept_labels(grade, error):
    rows = saved_rows()
    for row in rows:
        row.update(move_quality=grade, phase_before='middlegame', position_concepts=None)
    rows[2]['position_concepts'] = []
    data = make_snapshot(Scope(username='alice').model_dump(), rows, [], 'prompt')
    assert data['analytics']['middlegame'] == []
    assert data['coverage']['classified_middlegame_moves'] == 1
    assert len(data['records']) == (0 if error is None else 4)
    assert all(item['is_error'] is error for item in data['records'])
    assert search_tool(data['records'])(**filters(middlegame_categories=['pawn_break']))['total_matches'] == 0


@pytest.mark.parametrize('invalid_citation', [False, True])
def test_investigation_compares_successes_without_fabricating_explanatory_evidence(invalid_citation):
    decisions = [record(), record('g2'), record('success', is_error=False)]
    decisions[-1]['review'] = {key: None for key in decisions[-1]['review']}
    class ComparisonStore(MemoryStore):
        def snapshot(self, run_id):
            return snapshot(decisions)
    requests = []
    async def model(request):
        requests.append(request)
        if len(requests) == 1:
            return response(arguments=filters(middlegame_categories=['pawn_break'], error='yes'))
        result = json.loads(request['input'][-1]['output'])
        if len(requests) == 2:
            assert result['total_matches'] == 2
            return response(arguments=filters(middlegame_categories=['pawn_break'], error='no'), call_id='successes')
        assert result['results'] == [decisions[-1]]
        return response(body=report(decisions if invalid_citation else decisions[:2]))
    graph = build_insight_graph(store=ComparisonStore(), model_call=model)
    if invalid_citation:
        with pytest.raises(Exception, match='unsupported evidence'):
            asyncio.run(graph.ainvoke({'snapshot_id': 'run'}))
    else:
        result = asyncio.run(graph.ainvoke({'snapshot_id': 'run'}))
        assert len(result['inspected']) == 2
        assert result['search_calls'] == 2
        assert result['report'] == report(decisions[:2])


@pytest.mark.parametrize('version', [None, 1])
def test_old_snapshot_is_rejected_before_any_model_call(version):
    class OldStore(MemoryStore):
        def snapshot(self, run_id):
            value = super().snapshot(run_id)
            value.pop('contract_version')
            if version is not None:
                value['contract_version'] = version
            return value
    async def model(request):
        pytest.fail('An old snapshot must not make a model call with the new tool schema')
    with pytest.raises(ValueError, match='older analytics/tool contract'):
        asyncio.run(build_insight_graph(store=OldStore(), model_call=model).ainvoke({'snapshot_id': 'old'}))


def test_black_score_orientation_mate_and_board_data_never_escape():
    board = chess.Board()
    board.push_san('e4')
    row = {'game_id': 'black', 'move_number': 1, 'color': 'black', 'time_class': 'blitz',
           'fen_before': board.fen(), 'san': 'e5', 'uci': 'e7e5', 'piece_moved': 'pawn', 'phase_before': 'opening',
           'sharpness_classification': None, 'top_1_uci': 'c7c5', 'top_1_cp': -150, 'top_1_mate': None,
           'top_1_bound': 'exact', 'top_1_depth': 12, 'played_cp': None, 'played_mate': 3,
           'played_depth': 12, 'played_bound': 'exact', 'opening_family': 'Sicilian Defense', 'move_quality': 'Good'}
    result = decision(row)
    assert result['engine_summary']['top_moves'][0] == {'san': 'c5', 'score': {'cp': 150, 'mate': None}}
    assert result['engine_summary']['played_move']['score'] == {'cp': None, 'mate': -3}
    assert result['categories']['outlook'] == 'Better'
    assert result['is_error'] is False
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
            return response(arguments=filters(middlegame_categories=['pawn_break']), call_id='second')
        return response(body=report(MemoryStore().snapshot('run')['records']))
    result = asyncio.run(build_insight_graph(store=MemoryStore(), model_call=model).ainvoke({'snapshot_id': 'run'}))
    assert result['model_calls'] == 3 and result['search_calls'] == 2
    assert result['usage']['total_tokens'] == 480
    assert result['usage']['output_tokens_details']['reasoning_tokens'] == 60
    assert len(result['inspected']) == 2 and len(result['audit']) == 2
    assert result['report']['takeaways'][0]['evidence'][0]['game_id'] == 'run1'


def test_invalid_search_can_be_corrected_and_unseen_evidence_cannot_complete():
    seen = []
    async def model(request):
        seen.append(request)
        if len(seen) == 1:
            return response(arguments=filters(middlegame_categories=['unknown']))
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
        return response(body={'takeaways': []})
    graph = build_insight_graph(store=LargeStore(), model_call=model)
    assert graph.config['recursion_limit'] == GRAPH_RECURSION_LIMIT
    if checkpointed:
        graph = graph.builder.compile(checkpointer=InMemorySaver()).with_config(graph.config)
    result = asyncio.run(graph.ainvoke({'snapshot_id': 'run'}, {'configurable': {'thread_id': 'long'}}))
    assert largest_history > 300000
    assert result['model_calls'] == 31 and result['search_calls'] == 30
    assert len(result['audit']) == 30 and len(result['inspected']) == 2
    assert result['usage']['total_tokens'] == 31 * 160
    assert result['report'] == {'takeaways': []}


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
        return response(body={'takeaways': []})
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
        return response(body={'takeaways': []})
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
        detail = replay(game['pgn'])
        for ply in range(1, len(detail['moves'])):
            save_move(db, game, ply)
        db.save_game_statistics(game['id'], 'white', pgn_fingerprint(game['pgn']), {'timeline': [{
            'status': 'evaluated', 'cp': 50, 'mate': None, 'mate_winner': None,
            'fen': detail['positions'][-1]['fen'], 'ply': len(detail['moves'])}]})
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET phase_before='middlegame' WHERE coach_position_explanation IS NOT NULL")
    db.analytics('alice', refresh=True)
    return games


def test_snapshot_matches_dashboard_and_survives_source_edits(test_db_url):
    db = Database(test_db_url)
    games = seeded(db)
    store = InsightStore(test_db_url)
    scope = Scope(username='ALICE').model_dump()
    row, created = store.start(scope, str(uuid4()), PROMPT.read_text(), InsightSettings())
    data = store.snapshot(row['id'])
    assert created
    dashboard = db.analytics('alice')['time_controls']
    assert data['contract_version'] == CONTRACT_VERSION
    assert set(data['analytics']) == {'opening', 'middlegame', 'endgame'}
    assert len(dashboard) == 1
    for phase, dimensions in DIMENSIONS.items():
        expected = [dict((key, item[key]) for key in (*dimensions, 'move_count', 'error_count', 'game_count')) |
                    {'accuracy': accuracy_from_totals(item)} for item in dashboard[0][phase]]
        assert data['analytics'][phase] == expected
    assert len(data['records']) == 8 and all(item['player_color'] == 'white' for item in data['records'])
    assert row['coverage']['reviewed_errors'] == 2
    assert store.availability(scope)['reviewed_middlegame_errors'] == 2
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET coach_position_explanation='Changed' WHERE game_id=%s", (games[0]['id'],))
    assert store.snapshot(row['id']) == data
    assert store.availability(Scope(username='alice', time_class='bullet').model_dump())['reviewed_middlegame_errors'] == 0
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
        return response(body=report([item for item in records if reviewed(item)]))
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


def test_availability_and_start_require_complete_timelines_in_selected_scope(test_db_url):
    db = Database(test_db_url)
    games = seeded(db)
    store = InsightStore(test_db_url)
    all_scope = Scope(username='alice').model_dump()
    rapid_scope = Scope(username='alice', time_class='rapid', time_control='600').model_dump()
    blitz_scope = Scope(username='alice', time_class='blitz', time_control='180').model_dump()
    with db.connection() as conn:
        conn.execute("UPDATE games SET time_class='blitz',time_control_raw='180' WHERE game_id=%s", (games[1]['id'],))
    assert store.availability(all_scope)['reviewed_middlegame_errors'] == 2
    for scope, game in ((rapid_scope, games[0]), (blitz_scope, games[1])):
        data = store.prepare(scope, 'prompt')
        assert {item['game_id'] for item in data['records']} == {game['id']}
        assert store.availability(scope)['reviewed_middlegame_errors'] == data['coverage']['reviewed_middlegame_errors'] == 1
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET engine_final_position=NULL WHERE game_id=%s", (games[0]['id'],))
    assert store.availability(rapid_scope)['reviewed_middlegame_errors'] == 0
    assert store.availability(all_scope)['reviewed_middlegame_errors'] == 1
    with pytest.raises(ValueError, match='complete game timelines'):
        store.start(rapid_scope, str(uuid4()), 'prompt', InsightSettings())


def test_older_reports_stay_readable_but_old_snapshots_cannot_run(test_db_url):
    db = Database(test_db_url)
    seeded(db)
    store = InsightStore(test_db_url)
    row, _ = store.start(Scope(username='alice').model_dump(), str(uuid4()), 'prompt', InsightSettings())
    saved_report = {'tactical_insights': [], 'positional_insights': [{'title': 'Legacy finding',
        'finding': 'Saved cross-phase pattern.', 'recommendation': 'Compare candidate moves.', 'evidence': []}]}
    store.complete(row['id'], {'report': saved_report, 'usage': {}, 'audit': []})
    with db.connection() as conn:
        conn.execute("UPDATE multi_game_analysis SET input_snapshot=input_snapshot-'contract_version' WHERE id=%s", (row['id'],))
    assert store.get(row['id'], 'alice')['report'] == saved_report
    assert store.history('alice')[0]['report'] == saved_report
    async def model(request):
        pytest.fail('Legacy snapshot must not start a model call')
    with pytest.raises(ValueError, match='older analytics/tool contract'):
        asyncio.run(build_insight_graph(store=store, model_call=model).ainvoke({'snapshot_id': row['id']}))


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
    assert len(tools) == 1 and tools[0]['name'] == 'search_decisions'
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


@pytest.mark.parametrize('tags,is_error', [({'phase': 'opening'}, True), ({'phase': 'endgame'}, True), ({}, False)])
def test_reviewed_non_middlegame_errors_and_successes_cannot_be_cited(tags, is_error):
    records = [record(), record('g2'), record('ineligible', is_error=is_error, **tags)]
    class MixedStore(MemoryStore):
        def snapshot(self, run_id):
            return snapshot(records)
    async def model(request):
        if len(request['input']) == 2:
            return response(arguments=filters())
        assert len(json.loads(request['input'][-1]['output'])['results']) == 3
        return response(body=report(records))
    with pytest.raises(Exception, match='unsupported evidence'):
        asyncio.run(build_insight_graph(store=MixedStore(), model_call=model).ainvoke({'snapshot_id': 'mixed'}))


@pytest.mark.parametrize('pillars,concepts', [(['pawns'], []), (['piece_play', 'piece_play'], []),
    (['pawn_structures'], ['bishop_play']), ([], ['pawn_break']), (['piece_play'], ['bishop_play', 'bishop_play']),
    (['piece_play'], ['invented_concept'])])
def test_takeaway_classification_rejects_unknown_duplicates_and_wrong_pillars(pillars, concepts):
    value = report([record(), record('g2')])
    value['takeaways'][0].update(primary_pillars=pillars, concepts=concepts)
    with pytest.raises(ValidationError):
        InsightReport.model_validate(value)


def test_takeaway_allows_broad_pillars_and_uncategorized_lessons_but_not_duplicate_evidence():
    value = report([record(), record('g2')])
    for pillars in ([], ['piece_play']):
        value['takeaways'][0].update(primary_pillars=pillars, concepts=[])
        assert InsightReport.model_validate(value)
    with pytest.raises(ValueError, match='same decision'):
        InsightReport.model_validate(report([record(), record()])).validate_evidence({reference_key(record())})
    assert InsightReport.model_validate({'takeaways': []})


def test_only_other_phase_errors_do_not_enable_middlegame_investigations(test_db_url):
    db = Database(test_db_url)
    seeded(db)
    with db.connection() as conn:
        conn.execute("UPDATE game_moves SET phase_before='opening'")
    store = InsightStore(test_db_url)
    scope = Scope(username='alice').model_dump()
    data = store.prepare(scope, PROMPT.read_text())
    assert data['coverage']['reviewed_errors'] == 2
    assert data['coverage']['reviewed_middlegame_errors'] == 0
    assert store.availability(scope) == {'reviewed_middlegame_errors': 0}
    with pytest.raises(ValueError, match='middlegame error reviews'):
        store.start(scope, str(uuid4()), PROMPT.read_text(), InsightSettings())
