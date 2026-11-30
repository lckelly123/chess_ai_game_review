# Lichess opening classification sources

`a.tsv` through `e.tsv` are verbatim copies of
[lichess-org/chess-openings](https://github.com/lichess-org/chess-openings/tree/48a8c0e733facfdc9a3723fe882e51ec28014074),
revision `48a8c0e733facfdc9a3723fe882e51ec28014074`. Each row contains
`eco`, `name`, and a representative `pgn`. The data is CC0; see `COPYING.txt`.

`backend/opening_classification.py` ports the position lookup and search limits
from [Scalachess OpeningDb.scala](https://github.com/lichess-org/scalachess/blob/9172e6cf08b0ca87cee25199552cbca8b4d09ad5/core/src/main/scala/opening/OpeningDb.scala),
revision `9172e6cf08b0ca87cee25199552cbca8b4d09ad5`, under the MIT license
preserved in `scalachess-LICENSE`.

The classifier replays at most 40 half-moves from the standard initial position,
stops before considering positions with fewer than 20 pieces, and retains the
last position with a name. Its EPD keys omit move counters and include en passant
only when legal, matching the upstream data generator. It ignores PGN opening
headers. Custom-start games and games without a match remain unclassified.

All data is bundled for offline use. To update, replace all five TSVs and the
CC0 notice from one upstream revision, update the revision above, run the opening
classification tests, and change `OPENING_MIGRATION` if existing games should be
reclassified. The startup migration only writes `games.opening_name`.
