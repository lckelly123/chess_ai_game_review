import test from 'node:test';
import assert from 'node:assert/strict';
import { combineAnalytics, emptySummary, groupedOutlook, performanceAccuracy } from '../src/analyticsData.ts';

const row = (control) => ({...emptySummary(), time_class: 'blitz', time_control_raw: control});
const totals = (values, errors = 0) => ({
  weighted_accuracy_sum: values.reduce((sum, [a, w]) => sum + a * w, 0),
  weight_sum: values.reduce((sum, [, w]) => sum + w, 0),
  inverse_accuracy_sum: values.reduce((sum, [a]) => sum + 1 / Math.max(1, a), 0),
  move_count: values.length, error_count: errors, game_count: 1,
});

test('combining controls preserves the exact weighted/harmonic accuracy formula', () => {
  const rows = [row('180+2'), row('300')];
  rows[0].opening = [{opening_family: 'Scotch Game', ...totals([[25, 12], [100, .5]], 1)}];
  rows[1].opening = [{opening_family: 'Scotch Game', ...totals([[90, 4], [80, 2]], 1)}];
  const before = structuredClone(rows);
  const combined = combineAnalytics(rows);
  const expected = performanceAccuracy(totals([[25, 12], [100, .5], [90, 4], [80, 2]]));
  assert.equal(performanceAccuracy(combined.opening[0]), expected);
  assert.equal(combined.opening[0].move_count, 4);
  assert.equal(combined.opening[0].error_count, 2);
  assert.equal(combined.opening[0].game_count, 2);
  assert.notEqual(expected, (performanceAccuracy(rows[0].opening[0]) + performanceAccuracy(rows[1].opening[0])) / 2);
  assert.deepEqual(rows, before);
});

test('missing samples stay missing and the existing harmonic floor is preserved', () => {
  assert.equal(performanceAccuracy(undefined), null);
  assert.equal(performanceAccuracy({...totals([]), game_count: 0}), null);
  assert.equal(performanceAccuracy(totals([[0, 12]])), .5);
  assert.equal(performanceAccuracy(totals([[100, .5]])), 100);
});

test('pillars and subconcepts remain separate and coverage never sums their overlapping moves', () => {
  const a = row('180'), b = row('300');
  a.middlegame = ['pillar', 'subconcept'].map(category_type => ({category_type, category_id: 'example', ...totals([[80, 2]])}));
  b.middlegame = [{category_type: 'pillar', category_id: 'example', ...totals([[60, 4]])}];
  a.coverage.graded_move_count = b.coverage.graded_move_count = 1;
  a.endgame = [{endgame_type: 'single_rook', position_outlook: 'Equal', ...totals([[80, 2]])}];
  b.endgame = [{endgame_type: 'single_rook', position_outlook: 'Winning', ...totals([[90, 4]])}];
  const result = combineAnalytics([a, b]);
  assert.equal(result.middlegame.length, 2);
  assert.equal(result.middlegame.find(row => row.category_type === 'pillar').move_count, 2);
  assert.equal(result.middlegame.find(row => row.category_type === 'subconcept').move_count, 1);
  assert.equal(result.coverage.graded_move_count, 2);
  assert.equal(result.endgame.length, 2);
});

test('all six piece rows and columns survive aggregation with actual piece on rows', () => {
  const a = row('180', 0, 0), b = row('300', 0, 0);
  a.piece_comparison.counts.pawn.knight = 2;
  b.piece_comparison.counts.pawn.knight = 3;
  b.piece_comparison.counts.knight.pawn = 1;
  const matrix = combineAnalytics([a, b]).piece_comparison.counts;
  assert.equal(Object.keys(matrix).length, 6);
  assert.ok(Object.values(matrix).every(inner => Object.keys(inner).length === 6));
  assert.equal(matrix.pawn.knight, 5);
  assert.equal(matrix.knight.pawn, 1);
});

test('positional chart folds Worse and Better while the original five-band data stays intact', () => {
  const counts = emptySummary().context_outlook.counts;
  counts.Losing.Attack = 2;
  counts.Worse.Attack = 3;
  counts.Equal.Improve = 4;
  counts.Better.Convert = 5;
  counts.Winning.Convert = 6;
  const before = structuredClone(counts);
  assert.deepEqual(groupedOutlook(counts), [
    {label: 'Losing', values: [5, 0, 0, 0]}, {label: 'Equal', values: [0, 0, 4, 0]},
    {label: 'Winning', values: [0, 0, 0, 11]},
  ]);
  assert.deepEqual(counts, before);
});
