import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdir, unlink } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { positionSearchSource, positionSearchUrl } from '../src/positionSearch.ts';

const before = {fen: 'original pre-move FEN', phase: 'middlegame', last_move: null, check_square: null};
const after = {...before, fen: 'recorded post-move FEN'};
const game = {id: 'test-game', positions: [before, after], moves: [{uci: 'e2e4', san: 'e4', number: 10, color: 'white'}]};
const review = {fen: before.fen, played_move: 'e2e4', position_concepts: ['bishop_play', 'pawn_break']};

test('search captures the classified pre-move game position and original orientation', () => {
  const source = positionSearchSource(game, 1, review, true);
  assert.deepEqual(source, {gameId: 'test-game', decisionPly: 0, position: before, concepts: review.position_concepts, flipped: true});
  assert.notEqual(source.position, before);
  assert.notEqual(source.concepts, review.position_concepts);
  const request = new URL(positionSearchUrl(source), 'http://localhost');
  assert.equal(request.searchParams.get('fen'), before.fen);
  assert.equal(request.searchParams.get('game_id'), game.id);
  assert.equal(request.searchParams.get('decision_ply'), '0');
  // Classification is resolved by the server, never supplied by the browser.
  assert.equal(request.searchParams.has('concepts'), false);
  assert.equal(positionSearchSource(game, 1, {...review, fen: 'variation FEN'}, true), null);
});

test('unclassified, empty, stale, starting, and non-middlegame positions cannot search', () => {
  for (const concepts of [undefined, null, []]) {
    assert.equal(positionSearchSource(game, 1, {...review, position_concepts: concepts}, false), null);
  }
  assert.equal(positionSearchSource(game, 1, undefined, false), null);
  assert.equal(positionSearchSource(game, 0, review, false), null);
  assert.equal(positionSearchSource(game, 4, review, false), null);
  assert.equal(positionSearchSource(game, 1, {...review, played_move: 'd2d4'}, false), null);
  assert.equal(positionSearchSource(game, 1, review, false, true), null);
  for (const phase of ['opening', 'endgame', undefined]) {
    assert.equal(positionSearchSource({...game, positions: [{...before, phase}, after]}, 1, review, false), null);
  }
  const source = positionSearchSource(game, 1, review, false);
  assert.equal(positionSearchUrl({...source, concepts: []}), null);
  assert.equal(positionSearchUrl({...source, decisionPly: -1}), null);
  assert.equal(positionSearchUrl({...source, position: {...before, phase: 'endgame'}}), null);
});

test('saved move classifications enable search without a whole-game analysis or coach review', () => {
  const saved = {...game, positions: [{...before, position_concepts: ['rook_play']}, after]};
  assert.deepEqual(positionSearchSource(saved, 1, undefined, false)?.concepts, ['rook_play']);
  assert.deepEqual(positionSearchSource(saved, 1, review, false)?.concepts, review.position_concepts);
  // A newer explicit empty classification takes precedence over the saved snapshot.
  assert.equal(positionSearchSource(saved, 1, {...review, position_concepts: []}, false), null);
});

const directory = new URL('../node_modules/.cache/', import.meta.url);
await mkdir(directory, {recursive: true});
const output = new URL(`position-search-${process.pid}.mjs`, directory);
await build({stdin: {contents: "export {default as PositionConcepts} from './PositionConcepts'; export {default as Practice} from './Practice';",
  resolveDir: fileURLToPath(new URL('../src/', import.meta.url)), loader: 'tsx'},
  bundle: true, platform: 'node', format: 'esm', packages: 'external', jsx: 'automatic',
  loader: {'.css': 'empty'}, outfile: fileURLToPath(output)});
const {PositionConcepts, Practice} = await import(output.href);
await unlink(output);

test('the actual concepts panel renders a disabled button until its source is eligible', () => {
  for (const concepts of [undefined, null, [], review.position_concepts]) {
    const source = positionSearchSource(game, 1, {...review, position_concepts: concepts}, false);
    const html = renderToStaticMarkup(React.createElement(PositionConcepts, {
      concepts, move: game.moves[0], phase: before.phase, concealed: false,
      canFindSimilar: source !== null, onFindSimilar() {},
    }));
    const button = html.match(/<button[^>]*class="find-similar-button"[^>]*>/)[0];
    assert.equal(button.includes('disabled=""'), !source);
    assert.ok(html.includes('Find similar positions'));
  }
});

test('Practice shows the combined score and its two components', () => {
  const source = positionSearchSource(game, 1, review, false);
  source.position.fen = 'r2q1rk1/ppp2ppp/2np1n2/4p3/4P3/2NP1N2/PPP2PPP/R2Q1RK1 w - - 0 1';
  const html = renderToStaticMarkup(React.createElement(Practice, {
    session: {source, matches: [{rank: 1, fen: source.position.fen, score: 0.7225, concept_score: 0.625,
      structure_score: 0.95, raw_score: 199.5, check_square: null}], index: 1, status: 'ready', error: ''},
    onSelect() {}, onRetry() {},
  }));
  assert.match(html, /0\.723/);
  assert.match(html, /Concepts 0\.625 · Structure 0\.950/);
  assert.match(html, /concepts \(70%\) and board structure \(30%\)/);
});
