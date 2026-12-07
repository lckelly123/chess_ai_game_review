# Position similarity

Offline commands prepare a corpus of unique chess positions. The app's Practice
tab browses the top 30 matches through a read-only HTTP endpoint. Importing,
encoding, and indexing remain explicit CLI operations; the web app does not
start them automatically.

## Browse from a game review

Select **Find similar positions** beneath Position concepts to open **Practice**.
The board initially shows the exact position displayed when you clicked,
including candidate and variation positions, in the same orientation. The arrows
below the board browse up to 30 matches in score order. The original remains the
search reference and is accessible before match 1 or via **Original position**.
Scores use linear normalization: `min(1, max(0, raw_bm25 / 210))`. Practice
displays three decimal places on a 0–1 scale; higher means a closer match.
Ranking still uses raw BM25 scores, including when normalized scores tie at 1.
The API retains `raw_score` for diagnostics and reports `score_normalization`
with the method and ceiling. A score of 1 means the ceiling was reached, not
that the positions are identical or that this is a probability.
The exact normalized query FEN is excluded from the ranked results.

`GET /api/positions/similar?fen=<full FEN>` always limits retrieval to 30 matches.
Invalid positions return 422; an unavailable database or missing/stale index
returns 503. No engine or coaching work is started. Results and the selected rank
remain available when switching tabs during the current app session; reloading
starts with an empty Practice view.

Compose shares `positions-data` with the app at `/data/positions`. The mount must
be writable because Tantivy acquires a reader lock file; the endpoint does not
modify corpus rows, features, or index documents. Rebuild the app image after
updating to install its Tantivy dependency. For local
Python runs, set `POSITIONS_STATE_DIR` to the same directory used by the CLI and
connect to the same corpus database. Build an index using the commands below
before searching.

## Storage and the two ingestion phases

The existing PostgreSQL database contains **one corpus table**,
`similarity_positions`, with exactly two columns:

| Column | Type | Meaning |
| --- | --- | --- |
| `fen` | `TEXT PRIMARY KEY` | Normalized full FEN; unique position identity |
| `features` | nullable `JSONB` | `{"version":"csslab-safe-v1","tokens":[...]}` |

Phase one inserts FENs, leaving features `NULL`. Phase two independently fills
missing features. Normalization preserves board placement, side to move,
castling rights, and legal en passant; counters become `0 1`. This deliberately
collapses different move-counter/draw contexts. Original source files remain
unchanged. Only standard chess is accepted.

The primary key enforces uniqueness. A partial index accelerates finding rows
with missing features. The CLI initializes only this corpus schema; it does not
invoke the application database migrations or analyze/coach games.

## Docker setup

Use the project's existing `.env` and running database. Build the dedicated
worker image once:

```sh
docker compose --profile positions build positions
docker compose run --rm positions init
```

The worker connects to `db` using the existing PostgreSQL settings. Its image
contains Python and retrieval dependencies, without the frontend or model
runtime. The Compose profile prevents it running as part of normal app startup.

`positions-data` persists downloaded datasets, import checkpoints, error reports,
and search indexes at `/data/positions`. PostgreSQL rows persist in the existing
`postgres-data` volume. Ordinary container removal does not delete either.

If running from a worktree without `.env`, prepend
`docker compose --env-file /absolute/path/to/the/project/.env -p chess_ai_game_review`
to commands. If the database is already running, `run --rm --no-deps positions`
uses it without recreating any other service.

## Use downloaded local files

Set `CHESSBENCH_DATA_DIR` to the host folder in `.env`, for example
`C:/ML/chess-engine-testing/data`. Docker mounts it read-only at `/input`.
Supported inputs: official ChessBench `.bag`/`.bagz`, `.fen`/`.txt` (one full FEN
per line), `.csv` (FEN column), `.jsonl` (FEN string or object with `fen`), and
standard `.pgn`. Text formats may be gzip-compressed. A directory is traversed
in sorted order. Parquet and bag files with separate offset sidecars are not
supported by this version.

```sh
# Phase one only. --limit bounds source records, not unique inserted rows.
docker compose run --rm positions import-fens /input --limit 10000
docker compose run --rm positions status

# Phase two only. Previously completed features are reused.
docker compose run --rm positions encode-features
docker compose run --rm positions status
```

## Download a small official ChessBench dataset

This downloads the approximately 4.6 MB test/state-value file, checks its MD5,
and does **not** import it automatically:

```sh
docker compose run --rm positions download-chessbench
docker compose run --rm positions import-fens /data/positions/downloads/test/state_value_data.bag --limit 10000
docker compose run --rm positions encode-features
```

An interrupted download resumes using HTTP Range and the original ETag.
An already complete file is checksum-verified and reused. Training data is an
explicit opt-in: `download-chessbench --split train --dataset state_value`.
That file is roughly 36 GB. Action-value training shards can be selected with
`--dataset action_value --shard 0`; their repeated FENs add no new position rows.
State-value or behavioral-cloning files are preferable for this corpus.

## Build the search index and query

```sh
docker compose run --rm positions build-index
docker compose run --rm positions search --fen "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1" --top 10
```

The Tantivy index is derived from populated feature rows. Each result has rank,
FEN, a normalized `score` between 0 and 1, and the original `raw_score`.
The exact normalized query
FEN is excluded unless `--include-self` is supplied. New imports do not become
searchable until feature generation and an index build have completed.

Index builds stream database rows into a fresh on-disk generation, then publish
an atomic pointer after a successful commit. An interrupted build leaves the
previous generation intact. Old generations are retained for inspection; they
consume disk until manually removed when no search is using them.

Feature generation invalidates an existing index before writing updates;
queries then require `build-index`. Metadata detects encoder, database, and
index-version mismatches. Use one state volume per corpus. Direct SQL edits
bypass revision tracking and must be followed by an explicit index rebuild.

For at most 10,000 encoded positions, `search --engine reference` runs the
`rank_bm25` baseline against the saved features. Compare results with Tantivy
before scaling. The reference engine deliberately retains its raw scores;
the 210 ceiling was calibrated for Tantivy, whose BM25 convention differs.
Compare its scores with Tantivy's `raw_score`.
See [algorithm differences and source revisions](PROVENANCE.md).

### Score calibration

The ceiling of 210 rounds the observed 99th percentile (209.22) of 30,000
top-30 hits: 1,000 unique positions from 1,000 TWIC 1673 games queried against
the existing 9,988-position index. Queries were phase-balanced (334 opening,
333 middlegame, 333 endgame). This is a fixed empirical display scale, not a
per-query rescaling. BM25 scores remain corpus- and query-dependent; review
the ceiling when the corpus, encoder, or scorer changes substantially.
Normalization does not alter the index format or require an index rebuild.

## Resume, errors, and resource controls

- Import commits batches before writing checkpoints. Source path, size, mtime,
  sampled content digest, database identity, and normalization version identify
  the checkpoint. `.bag` resumes at its record offset; text/PGN readers rescan
  preceding records. `--restart` rereads input safely without erasing features.
- Encoding resumes from remaining `NULL` rows. `--regenerate` explicitly
  recomputes existing features. A failed regeneration retains the old value;
  error reports identify it. After interruption, rerun `--regenerate` to finish
  replacing all existing features rather than mixing encoder versions.
- Bad records are reported under `/data/positions/errors`; successful batches
  remain committed. Encoding skips failures for the remainder of that pass so
  one bad row cannot stall the job. Retry by running the command again.
- Exit code 2 means the job completed with invalid/failed records; 1 means an
  operational error; 130 means interruption. Final output is JSON on stdout;
  progress/error messages go to stderr.
- Import defaults to batches of 2,000 records; encoding defaults to 500.
  Both support `--batch-size` and `--limit`. Indexing defaults to a 128 MB writer
  budget and two threads, configurable through `--heap-mb` and `--threads`.
- Corpus mutations and index builds use a PostgreSQL advisory lock. Searches
  can read the last published immutable index while a new one is building.

## Verification

```sh
docker compose -f compose.test.yaml --profile positions run --build --rm positions-tests
```

Tests use a separate PostgreSQL database and fresh per-test schemas. They cover
the two-column contract, canonical identity, duplicate imports, resume after
commit-before-checkpoint failure, feature failures/retries, special chess moves,
upstream feature parity, index persistence/publication, token fidelity, and
resumable checksum-verified downloads. They do not download remote datasets.
