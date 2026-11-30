// Synthetic rook exchange for Phase 1 replay checks; no engine or model results.
export const endgameGame = {
  id: 'synthetic-endgame-replay', white: 'White player', black: 'Black player',
  white_rating: 1200, black_rating: 1200, result: '1/2-1/2', opening: '',
  coach_responses: {}, engine_analyses: {},
  moves: [
    {ply: 1, number: 1, color: 'white', san: 'Rxd5', uci: 'd4d5'},
    {ply: 2, number: 1, color: 'black', san: 'Kxd5', uci: 'e6d5'},
    {ply: 3, number: 2, color: 'white', san: 'a4', uci: 'a2a4'},
  ],
  positions: [
    {fen: '8/7p/4k3/3r4/3R4/4K3/P7/8 w - - 0 1', last_move: null, endgame_type: 'rook'},
    {fen: '8/7p/4k3/3R4/8/4K3/P7/8 b - - 0 1', last_move: ['d4', 'd5'], endgame_type: 'rook'},
    {fen: '8/7p/8/3k4/8/4K3/P7/8 w - - 0 2', last_move: ['e6', 'd5'], endgame_type: 'pawn'},
    {fen: '8/7p/8/3k4/P7/4K3/8/8 b - - 0 2', last_move: ['a2', 'a4'], endgame_type: 'pawn'},
  ].map(position => ({...position, phase: 'endgame', check_square: null})),
};
