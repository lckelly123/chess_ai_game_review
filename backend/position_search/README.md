# Position similarity

Offline commands prepare a corpus of unique chess positions. The app's Practice
tab browses the top 30 matches through a read-only HTTP endpoint. Importing,
encoding, and indexing remain explicit CLI operations; the web app does not
start them automatically.

## Browse from a game review

Select **Find similar positions** beneath Position concepts to open **Practice**.
The search uses the original pre-move game position described by the concepts
panel, even while a variation is displayed. Its saved classification must contain
at least one concept; otherwise the button is gray and disabled. The server also
requires a current saved classification and verifies the requested FEN against
the recorded move. Replay reads saved labels directly from that move, including
when no whole-game analysis job or coaching response exists. No structural-only
fallback or automatic classification runs.

All corpus rows with `phase='midd'` and non-null `concept_labels` are scored
before taking the top 30. For each source concept, award 1 for an exact candidate
match, otherwise 0.25 if any candidate concept shares its parent pillar, otherwise
0. Average these credits over the source concepts. Extra candidate concepts do
not penalize a result; shared zero bits earn nothing. An all-zero labeled candidate
has concept score 0. Final relevance is `0.7 * concept_score + 0.3 * structure_score`,
where structural similarity retains `min(1, max(0, raw_bm25 / 210))` and the existing
index's corpus statistics. Ties use raw BM25, then FEN. The canonical query FEN is
excluded. Scores are relevance measures, not probabilities.

Practice starts at the original position, keeps the side to move at the bottom
for every original or matched position, and displays
three-decimal scores and concept/structure components. Browse with the arrows or
return via **Original position**. The API retains `raw_score` and reports structural
`score_normalization`, weights, source concepts, and the number of candidates scored.

`GET /api/positions/similar?game_id=<id>&decision_ply=<pre-move ply>&fen=<full FEN>`
returns at most 30 matches. Invalid inputs return 422; unavailable classification
or a mismatched original FEN returns 409; an unavailable database or missing/stale index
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
`similarity_positions`, with five columns:

| Column | Type | Meaning |
| --- | --- | --- |
| `fen` | `TEXT PRIMARY KEY` | Normalized full FEN; unique position identity |
| `features` | nullable `JSONB` | `{"version":"csslab-safe-v1","tokens":[...]}` |
| `phase` | non-null `TEXT` | `opening`, `midd`, or `end` |
| `engine_analysis` | nullable `JSONB` | Saved Stockfish position evidence and analysis metadata |
| `concept_labels` | nullable `JSONB` | Versioned 23-entry multi-hot vector and labeling metadata |

Phase one inserts FENs and their game phase, leaving features `NULL`. Phase two independently fills
missing features. Normalization preserves board placement, side to move,
castling rights, and legal en passant; counters become `0 1`. This deliberately
collapses different move-counter/draw contexts. Original source files remain
unchanged. Only standard chess is accepted.

Game phase uses the app's Lichess Divider rules on each standalone board, with
`middlegame` stored as `midd` and `endgame` as `end`. The corpus has no game
history, so earlier phase transitions are not available. `init` (also run before
imports, encoding, and index builds) upgrades existing two-column corpora and
backfills phases transactionally without changing FENs or features. Rebuild the
positions worker after updating, then run `init` to upgrade an existing corpus.
Adding phases does not require a search-index rebuild.

## Concept-label storage

`concept_labels` remains SQL `NULL` until a position has actually been labeled.
An all-zero vector is a completed classification with no applicable concepts.
Adding the column does not run the classifier or create any annotations.

The version-1 format is:

```json
{
  "schema_version": 1,
  "multi_hot": [0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  "metadata": {
    "prompt_version": 1,
    "model": null,
    "source": "codex",
    "labeled_at": "2026-12-10T00:00:00Z"
  }
}
```

This illustrative vector selects `pawn_break` (index 2) and `bishop_play`
(index 7). The permanent zero-based ordering is `CONCEPT_ORDER_V1` in
[concept_labels.py](concept_labels.py); `schema_version` identifies both the
format and this ordering. Changing the vocabulary or bit positions requires a
new version, preserving the old mapping for historical rows.

`prompt_version` identifies the labeling rubric independently of the vector
version. `source` identifies the labeling workflow; record the actual `model`
when known, otherwise use JSON `null`. `labeled_at` is an ISO 8601 timestamp with
a timezone. Additional metadata, such as a prompt hash or response ID, can be
included without changing the vector ordering.

`make_concept_labels` builds a vector from unique concept IDs and records the
current UTC timestamp unless one is supplied. `save_concept_labels` validates
the payload (including timestamp timezone) and writes only previously unlabeled
rows. Database constraints also reject unsupported vector versions, incorrect
lengths, nonbinary values, and missing/invalid required metadata fields. `init`
upgrades existing corpora without modifying their saved data, and `status`
reports `concept_labeled`.

### Read and annotate one position

[labeling.py](labeling.py) exposes two functions for a human or agent labeling
loop, without invoking Stockfish or a model API:

- `get_labeling_input(store, fen=None)` reads a specific middlegame FEN, or the
  next unlabeled middlegame with saved engine candidates when FEN is omitted.
  It returns the unmodified result of the existing classifier's `build_request`
  under `request`, plus the FEN, versioned concept ordering, prompt version,
  prompt hash, and an `input_sha256` fingerprint. No remaining eligible row
  returns `None`; explicit requests for ineligible/already labeled rows fail.
- `submit_concept_labels(store, fen, concepts, input_sha256=..., source=...,
  model=None)` converts chosen concept IDs into the multi-hot vector, records
  the actual labeler and UTC timestamp, and saves the row atomically. It rejects
  stale input, unknown concepts, and conflicting existing labels. An identical
  retry returns `already_saved` without replacing the original timestamp.

The command-line wrappers use the full backend through `positions-engine`:

```sh
docker compose --profile positions run --rm --no-deps positions-engine labeling-input
docker compose --profile positions run --rm --no-deps positions-engine labeling-input --fen "<FEN>"
```

The output has a `position` field containing the packet, or `null` when no
eligible unlabeled positions remain. Read `position.request.input` to see the
exact system prompt and position/engine message. The reference classifier's
model, reasoning settings, and output schema are included in `request`; no
model call is made and these settings do not change the annotating agent.

Submit one JSON object on standard input, using the FEN and fingerprint from
that packet. The concept list may be empty for a completed all-zero annotation:

```json
{
  "fen": "<FEN from the packet>",
  "input_sha256": "<fingerprint from the packet>",
  "concepts": ["pawn_break", "bishop_play"],
  "source": "codex",
  "model": null
}
```

For example, in PowerShell:

```powershell
Get-Content -Raw .\annotation.json | docker compose --profile positions run --rm --no-deps -T positions-engine save-labels
```

`save-labels --input /path/to/annotation.json` can instead read a file available
inside the worker. The save records input/prompt fingerprints and the selected
concept IDs as metadata alongside the vector. Supply the actual labeler model
only when known; the reference classifier's model is never assumed to be the
labeler. Fetching does not reserve a row; concurrent conflicting saves are
rejected under a database row lock. A successful save makes the next fetch
advance automatically. The corpus tests for this workflow require the full
`tests` image, for example `docker compose -f compose.test.yaml run --build --rm
tests python -m pytest backend/position_search/tests/test_labeling.py -q -p
no:cacheprovider`. Run the remaining corpus tests in `positions-tests`, which
also includes the retrieval baseline dependencies.

## Engine evidence for concept labeling

The separate `analyze-engine` command fills only missing `engine_analysis`
values. The dedicated worker reuses the existing full app image, which has the
same Stockfish binary and settings as game review:

```sh
docker compose --profile positions run --rm --no-deps positions-engine analyze-engine --workers 8
```

The lightweight `positions` image remains for ingestion and search and does not
include Stockfish or the coach runtime. The engine worker mounts this checkout's
`backend/position_search` directory read-only at `/app/backend/position_search`
to use the current corpus CLI without replacing the running app. Its environment
contains database and engine settings, without model credentials.

Analysis calls the existing `analyze_position` routine with the app's
`STOCKFISH_DEPTH`, `STOCKFISH_TIME_LIMIT`, `STOCKFISH_THREADS`, and
`STOCKFISH_HASH_MB` settings. Defaults are depth 18, a 10-second search limit,
two threads, and 128 MB hash per engine. It saves up to five legal candidate
moves, side-to-move scores, achieved depths, UCI/SAN variations, WDL, and the
existing derived evidence. Metadata records the settings, generation time,
elapsed time, and FEN-only history. Terminal positions are completed records
with no candidates and cannot be passed to the concept classifier.

Each result is committed immediately; restarting skips completed rows. `--limit`
bounds attempted positions, while `--workers` controls concurrent engine
processes, each retaining the configured thread/hash limits. Failures remain
NULL, are logged under `errors/engine-*.jsonl`, and can be retried with the same
command. No LLM requests are made. FENs, phases, features, and the search index
are preserved. `status` includes `engine_analyzed` and `engine_pending` counts.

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
the five-column contract, concept-label validation, phase backfill, resumable engine evidence, canonical identity, duplicate imports, resume after
commit-before-checkpoint failure, feature failures/retries, special chess moves,
upstream feature parity, index persistence/publication, token fidelity, and
resumable checksum-verified downloads. They do not download remote datasets.
