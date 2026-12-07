# Algorithm and data provenance

## CSSLab reference

Repository: https://github.com/CSSLab/chess-similarpos

Pinned revision: `4f1794a03207641e11f100e06794a350d2c53e4c`.

`upstream/encoding.py`, `upstream/evaluate.py`, and `upstream/README.md` are
unaltered copies from that revision. The upstream repository did not contain
a license file at the time of retrieval; no additional license is asserted for
those files here.

The local `encoding.py` adapts that implementation as **csslab-safe-v1**:

- Retains piece/square, weighted-reachability text, attack, defense and ray tokens.
- Uses integer move squares, so promotions do not crash the upstream UCI slicing.
- Treats en passant as a capture and only exposes it to the actual side to move.
- Uses independent temporary boards for counterfactual defense and ray features.
- Removes empty whitespace tokens, retaining nonempty-token multiplicities.
- Returns a versioned JSON object suitable for persistence.

Tests compare its feature multiset with the pinned original on ordinary
positions. The upstream defense rule replaces the defended piece with an
opposite-color pawn; the ray rule removes other pieces. These heuristic rules
are deliberately retained, including their limitations around pins and kings.

**This is a repository baseline, not a faithful reproduction of every detail
of the 2014 paper.** In particular, the repository's `pieceSquare|weight` values
remain literal token strings. They do not apply numeric weighting in BM25.
Changing that behavior requires a new encoder/scorer version and regeneration;
it must not silently change an existing experiment.

The small-corpus `search --engine reference` uses `rank_bm25.BM25Okapi` on the
persisted adapter tokens. The scalable default uses Tantivy's BM25. Their IDF
and ranking conventions differ; scores and rankings are not promised to be
identical. Both use the same chess features. Search preserves case, punctuation,
and repeated query tokens, and excludes the exact query position by default.

Paper: Ganguly, Leveling and Jones, *Retrieval of Similar Chess Positions* (2014):
https://doras.dcu.ie/20378/1/ganguly-sigir2014.pdf

## ChessBench

Official repository: https://github.com/google-deepmind/searchless_chess

Format reference revision: `90ae0e6b121673fc3079aaeffa047580bb600c0a`.
The `src/bagz.py` record-offset layout and `src/constants.py` Beam tuple schemas
describe the `.bag` reader. Our reader only extracts the first nested UTF-8 FEN
field, without requiring the training stack or interpreting value/move labels.

Official dataset links are listed in that repository's README. Downloads come
from `https://storage.googleapis.com/searchless_chess/data/`, recording source
URL, ETag, size, and the server's MD5 checksum beside the downloaded file.
The default test/state-value file is approximately 4.6 MB. Training files can
be tens of GB; training downloads require explicitly selecting `--split train`.
