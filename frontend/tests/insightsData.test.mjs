import test from 'node:test';
import assert from 'node:assert/strict';
import {analyticsHref, analyticsPlayer, evidenceHref, evidencePly, insightHref, readInsightRoute, scopeParams} from '../src/insightsData.ts';

test('insight navigation round trips player and exact time-control scope', () => {
  const scope = {username: 'alice', time_class: 'blitz', time_control: '180+2'};
  assert.deepEqual(readInsightRoute(insightHref(scope, 'run-123')), {id: 'run-123', scope});
  assert.equal(analyticsHref(scope), '#analytics?username=alice&speed=blitz&control=180%2B2');
  assert.equal(analyticsPlayer(analyticsHref(scope)), 'alice');
  assert.equal(analyticsPlayer(insightHref(scope, 'saved')), 'alice');
  assert.equal(analyticsPlayer('#games?username=bob'), '');
  assert.equal(scopeParams(scope).get('time_control'), '180+2');
  assert.equal(readInsightRoute('#analytics'), null);
  assert.equal(readInsightRoute('#analytics-unrelated'), null);
});

test('evidence resolves recorded move numbers and colors even with a custom starting position', () => {
  const moves = [{number: 17, color: 'black', ply: 1}, {number: 18, color: 'white', ply: 2}, {number: 18, color: 'black', ply: 3}];
  assert.equal(evidencePly(moves, '17', 'black'), 1);
  assert.equal(evidencePly(moves, '18', 'white'), 2);
  assert.equal(evidencePly(moves, '18', 'black'), 3);
  assert.equal(evidencePly(moves, '17', 'white'), undefined);
  assert.equal(evidencePly(moves, 'invalid', 'white'), undefined);
  const item = {game_id: 'game-1', move_number: 18, player_color: 'black'};
  const href = evidenceHref(item, 'alice', '#analytics/insights/run-1?username=alice');
  const query = new URLSearchParams(href.split('?')[1]);
  assert.equal(query.get('return'), '#analytics/insights/run-1?username=alice');
  assert.equal(query.get('move'), '18');
  assert.equal(query.get('color'), 'black');
});
