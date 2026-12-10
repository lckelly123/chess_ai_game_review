import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdir, unlink} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {build} from 'esbuild';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {replayGame} from './fixtures/replayGame.mjs';
import {endgameGame} from './fixtures/endgameGame.mjs';
import {replayNavigation, replayStops, restoreReplay} from '../src/replayNavigation.ts';

const output = new URL(`../node_modules/.cache/replay-display-${process.pid}.mjs`, import.meta.url);
await mkdir(new URL('.', output), {recursive: true});
await build({entryPoints: [fileURLToPath(new URL('../src/Replay.tsx', import.meta.url))],
  bundle: true, platform: 'node', format: 'esm', packages: 'external', jsx: 'automatic', loader: {'.css': 'empty'}, outfile: fileURLToPath(output)});
const {default: Replay} = await import(output.href);
await unlink(output);

function render(ply, game = replayGame, username = game.black, completed = false) {
  const previousWindow = globalThis.window, previousStorage = globalThis.localStorage;
  globalThis.window = {matchMedia: () => ({matches: true})};
  globalThis.localStorage = {getItem: key => key === `position:${game.id}` ? String(ply)
    : completed && key.startsWith('review-practice:') ? JSON.stringify([{uci: 'b8b2', san: 'Qb2', at: 'now', quality: 'good', status: 'graded', lossPp: 0}]) : null};
  if (completed) game = {...game, review_sessions: Object.fromEntries(game.moves.map((move, ply) => [String(ply), {
    review_id: ply + 1, move_id: ply + 1, review_number: 1, created_at: 'now', status: 'completed',
    tried_moves: [{submission_id: 'one', uci: 'b8b2', quality: 'Good', grading_status: 'graded'}],
  }]))};
  try { return renderToStaticMarkup(React.createElement(Replay, {game, username})); }
  finally {
    if (previousWindow === undefined) delete globalThis.window; else globalThis.window = previousWindow;
    if (previousStorage === undefined) delete globalThis.localStorage; else globalThis.localStorage = previousStorage;
  }
}

test('a new error shows its origin and destination in red, keeps the piece at its origin and reveals only the hint', () => {
  const html = render(1);
  assert.match(html, /Original move Qb4\+: from b8 to b4; both squares highlighted in red/);
  assert.match(html, /aria-label="b8, Black queen, original move origin"/);
  assert.match(html, /aria-label="b4, empty, original move destination"/);
  assert.equal((html.match(/class="square[^"]*error-move/g) ?? []).length, 2);
  assert.match(html, /original-move-arrow/);
  assert.match(html, /Find a better move than Qb4\+/);
  assert.match(html, /Consider the queen and king/);
  assert.doesNotMatch(html, /Review of Qb4|Saved assessment|Understand the position|candidate-arrow/);
  assert.match(html, /aria-label="Replay position" aria-valuetext="After Qb4\+, half-move 1"/);
});

test('a solved error restores the original move and its expanded assessment without repeating the exercise', () => {
  const html = render(1, replayGame, replayGame.black, true);
  assert.match(html, /Black queen b4/);
  assert.match(html, /Original move Qb4\+: from b8 to b4; both squares highlighted in red/);
  assert.match(html, /Played<\/span><div class="overview-played-move"><strong>12… Qb4\+<\/strong><span class="move-quality mistake">Mistake<\/span>/);
  assert.match(html, /<dt>Move evaluation<\/dt><dd class="unfavourable" title="Favours Black · depth 18">−5.00<\/dd>/);
  assert.match(html, /Review of Qb4\+/);
  assert.match(html, /Hide explanation for Qb4\+, player move/);
  assert.match(html, /Saved assessment of Qb4\+/);
  assert.doesNotMatch(html, /Black queen b8|Review of Qb2|Find a better move|candidate-arrow|original-move-arrow/);
  assert.match(html, /aria-label="Replay position" aria-valuetext="After Qb4\+, half-move 1"/);
});

test('each forward and backward step keeps the board, selected move and review on the same half-move', () => {
  let state = restoreReplay(replayStops(replayGame.positions), 0);
  assert.match(render(0), /Play a move to see its review/);
  assert.doesNotMatch(render(0), /class="square[^"]*last-move|Review of Qb4/);
  for (const direction of [1, 1, 1, -1, -1, -1]) {
    state = replayNavigation(state, {type: 'step', direction});
    const html = render(state.ply, replayGame, replayGame.black, true);
    if (state.ply) {
      const move = replayGame.moves[state.ply - 1];
      assert.ok(html.includes(`${move.color === 'black' ? 'Original move' : 'Last move'} ${move.san}: from ${move.uci.slice(0, 2)} to ${move.uci.slice(2, 4)}`));
      assert.ok(html.includes(`After ${move.san}, half-move ${state.ply}`));
    }
    assert.doesNotMatch(html, /Find a better move|candidate-arrow|original-move-arrow/);
  }
  assert.match(render(2), /Opponent’s moves/);
  assert.match(render(3, replayGame, replayGame.black, true), /Review of Qb2/);
  assert.match(render(3, replayGame, replayGame.black, true), /Black queen b2/);
  assert.match(render(3, replayGame, replayGame.black, true), /Final position/);
});

test('empty games and missing saved analysis keep an honest board without a next-move review', () => {
  const empty = {...replayGame, moves: [], positions: replayGame.positions.slice(0, 1), coach_responses: {}, engine_analyses: {}};
  assert.match(render(0, empty), /Starting position/);
  assert.doesNotMatch(render(0, empty), /Last move Qb4|Review of Qb4|candidate-arrow/);
  const missing = {...replayGame, coach_responses: {}, engine_analyses: {}};
  assert.match(render(1, missing), /Black queen b4/);
  assert.doesNotMatch(render(1, missing), /Review of Qb4|Find a better move|candidate-arrow/);
});

function withConcepts(concepts, status = 'completed') {
  return {...replayGame, positions: replayGame.positions.map((position, index) => ({...position,
    phase: index < 2 ? 'middlegame' : 'endgame'})),
    engine_analyses: {black: {...replayGame.engine_analyses.black, concept_status: status,
      moves: {...replayGame.engine_analyses.black.moves, 0: {...replayGame.engine_analyses.black.moves[0], position_concepts: concepts}},
      opponent_moves: {1: {...replayGame.engine_analyses.black.opponent_moves[1], position_concepts: ['king_defense']}}}}};
}

test('position concepts follow the selected pre-move position, including opponent turns', () => {
  const game = withConcepts(['pawn_break', 'pawn_piece_relationship', 'bishop_play']);
  const html = render(1, game, game.black, true);
  assert.match(html, /Position concepts/);
  assert.match(html, /Before 12… Qb4\+/);
  assert.match(html, /<li>Pawn break<\/li><li>Pawn–piece relationship<\/li><li>Bishop play<\/li>/);
  assert.ok(html.indexOf('class="position-concepts"') > html.indexOf('class="coach-result"'));
  const opponent = render(2, game, game.black, true);
  assert.match(opponent, /Before 13\. Kf1/);
  assert.match(opponent, /<li>King defense<\/li>/);
  assert.doesNotMatch(opponent, /<li>Pawn break/);
  assert.match(render(3, game, game.black, true), /Endgame type unavailable/);
  assert.match(render(0, game), /Select a move to view its concepts/);
});

test('practice conceals concepts, and pending, empty and failed classifications stay distinct', () => {
  const hidden = render(1, withConcepts(['pawn_break']));
  assert.match(hidden, /Finish this practice to reveal the concepts/);
  assert.doesNotMatch(hidden, /<li>Pawn break/);
  assert.match(render(1, withConcepts([]), replayGame.black, true), /No priority concepts identified/);
  assert.match(render(1, withConcepts(null, 'running'), replayGame.black, true), /Waiting for classification/);
  assert.match(render(1, withConcepts(null, 'not_run'), replayGame.black, true), /Not classified yet/);
  assert.match(render(1, withConcepts(null, 'failed'), replayGame.black, true), /Classification paused/);
  assert.match(render(1, withConcepts(null, 'paused'), replayGame.black, true), /Start classification from the game library/);
  assert.match(render(1, withConcepts(['pawn_break'], 'paused'), replayGame.black, true), /<li>Pawn break<\/li>/);
});

test('saved individual coach reviews also carry position concepts without a whole-game job', () => {
  const game = {...withConcepts(null), engine_analyses: {}, coach_responses: {
    0: {...replayGame.coach_responses[0], position_concepts: ['queen_play']},
  }};
  assert.match(render(1, game, game.black, true), /<li>Queen play<\/li>/);
});

test('saved per-position labels enable similarity without engine or coaching response objects', () => {
  const game = {...withConcepts(null), engine_analyses: {}, coach_responses: {}};
  game.positions = game.positions.map(position => ({...position, position_concepts: ['rook_play']}));
  const html = render(1, game, game.black, true);
  assert.match(html, /<li>Rook play<\/li>/);
  assert.doesNotMatch(html.match(/<button[^>]*class="find-similar-button"[^>]*>/)[0], /disabled/);
  const empty = render(1, {...game, positions: game.positions.map(position => ({...position, position_concepts: []}))}, game.black, true);
  assert.match(empty.match(/<button[^>]*class="find-similar-button"[^>]*>/)[0], /disabled/);
});

test('endgame types follow the recorded pre-move position without engine or model results', () => {
  assert.match(render(1, endgameGame), /<h3[^>]*>Endgame type<\/h3>/);
  assert.match(render(1, endgameGame), /<p class="endgame-type">Rook endgame<\/p>/);
  const afterExchange = render(2, endgameGame, endgameGame.white);
  assert.match(afterExchange, /Before 1… Kxd5/);
  assert.match(afterExchange, /<p class="endgame-type">Rook endgame<\/p>/);
  assert.doesNotMatch(afterExchange, /<p class="endgame-type">Pawn endgame/);
  const pawnDecision = render(3, endgameGame);
  assert.match(pawnDecision, /Before 2\. a4/);
  assert.match(pawnDecision, /<p class="endgame-type">Pawn endgame<\/p>/);
  assert.match(render(0, endgameGame), /Select a move to view its endgame type/);
});

test('all saved endgame labels are readable even when concept generation is paused', () => {
  const labels = {pawn: 'Pawn endgame', rook: 'Rook endgame', queen: 'Queen endgame',
    bishop: 'Bishop endgame', knight: 'Knight endgame', queen_rook: 'Queen and rook endgame', other: 'Other endgame'};
  for (const [type, label] of Object.entries(labels)) {
    const game = {...endgameGame, positions: endgameGame.positions.map(position => ({...position, endgame_type: type})),
      engine_analyses: {black: {status: 'completed', concept_status: 'paused', moves: {}, opponent_moves: {}}}};
    const html = render(1, game);
    assert.ok(html.includes(`<p class="endgame-type">${label}</p>`));
    assert.doesNotMatch(html, /Start classification from the game library|Waiting for classification|Concepts are classified for middlegame positions/);
  }
});

test('practice conceals endgame types and missing types are distinct from other endgames', () => {
  const game = {...replayGame, positions: replayGame.positions.map(position => ({...position, endgame_type: 'queen'}))};
  const hidden = render(1, game);
  assert.match(hidden, /Finish this practice to reveal the endgame type/);
  assert.doesNotMatch(hidden, /<p class="endgame-type">/);
  assert.match(render(1, game, game.black, true), /<p class="endgame-type">Queen endgame<\/p>/);
  const missing = {...endgameGame, positions: endgameGame.positions.map(position => ({...position, endgame_type: null}))};
  assert.match(render(1, missing), /Endgame type unavailable/);
  assert.doesNotMatch(render(1, missing), /Other endgame|Waiting for classification/);
});
