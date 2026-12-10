# Analytics storage contract

The complete field types, nullability, constraints and indexes are in `backend/schema.sql`.

## Opening names

`games.opening_name` contains the full Lichess opening name for the game, shared
by both players. Imports and reimports classify the saved PGN locally using the
bundled, revision-pinned CC0 opening tables and Scalachess's position-matching
rules: the latest named position within 40 half-moves, stopping before positions
with fewer than 20 pieces. Position keys include turn, castling rights and legal
en passant, but omit move counters so transpositions match. Unmatched games and
custom starting positions remain null; PGN opening headers are not a fallback.

The `lichess_opening_names_v1` startup migration backfills all existing games
once under the schema transaction and advisory lock. It changes only
`opening_name`; original PGN/metadata, source ECO codes, moves, analysis and
practice history are preserved. The existing game API exposes the name as
`opening` (an empty string for null). No engine, model or network calls are needed.

## Endgame types

`game_moves.endgame_type` is a Phase 1 board feature describing `fen_before`,
calculated during import alongside `phase_before` and material counts. Only
positions already in the endgame phase receive a type. Opening and middlegame
positions have `NULL`; unmatched endgames receive `other`.

The single-position classifier adapts the bundled Lichess puzzler material rules:
`pawn`, `queen`, `rook`, `bishop`, and `knight` allow only kings, optional pawns,
and the named piece type, which must be present (including a pawn for `pawn`).
`queen_rook` requires exactly one queen across both sides, at least one rook,
and no minor pieces. All other combinations, including bare kings and two
queens with rooks, receive `other`. Pieces need not be present on both sides.
The type is recomputed at each decision, so exchanges and promotions can change
it while the game remains in the endgame phase.

The `lichess_endgame_types_v1` startup migration adds the classifications to
existing endgame rows using saved `fen_before` and `phase_before`, once under
the schema transaction and advisory lock. It updates only `endgame_type`;
move IDs, source data, engine evidence, coaching, concepts, and practice history
are preserved. Reimports recalculate it, while analysis resets retain it.
Import and backfill require no engine, model, or network calls.

Game-detail replay positions expose the saved `endgame_type` independently of
engine and coach results. The final board's type is derived locally because no
recorded decision row owns it. The position panel shows the selected move's
pre-move type under Endgame type, with the existing Before move caption and
practice concealment. Middlegames continue to show saved LLM position concepts.

## Dashboard summaries

The Analytics tab reads three persisted phase-performance tables, with one row
per category within `(username, time_class, time_control_raw)`. All rows have `calculation_version` and
`updated_at`. Source decisions remain in `game_moves`; summaries are replaceable.

| Table | Stored measures / grouping |
| --- | --- |
| `analytics_opening` | Accuracy totals and counts per `opening_family`, using only opening decisions |
| `analytics_middlegame` | Accuracy totals and counts per `category_type` (pillar/subconcept) and `category_id` |
| `analytics_endgame` | Accuracy totals and counts per `endgame_type` × `position_outlook` |

Each performance row stores `weighted_accuracy_sum`, `weight_sum`,
`inverse_accuracy_sum`, `move_count`, `error_count`, and `game_count`.
Accuracy is `(weighted_accuracy_sum / weight_sum + move_count / inverse_accuracy_sum) / 2`.
The inverse accumulator sums `1 / max(1, move_accuracy)`, retaining the existing
harmonic floor. The shared game-accuracy functions calculate each decision's
accuracy and volatility weight on its original full game timeline **before**
filtering by player, phase, or category. Opponent evaluations and the saved
final-board evaluation are required. Missing, bounded, stale-PGN, or incomplete
timelines contribute no performance samples. Separately searched played-move
scores never substitute for the next board's rank-one score. No engine or model
request is made to rebuild these summaries.

Performance uses the same accuracy-eligible moves as whole-game accuracy,
independently of categorical move grades. Error counts include only Inaccuracy,
Mistake and Blunder among those moves. The older Tactical and Positional
dashboard sections are removed. The analytics coach shares the performance
aggregation and category membership functions. It reads complete timelines in
its snapshot transaction, merges the selected time controls, and freezes the
computed statistics alongside searchable graded decisions. No engine or model
work is needed to prepare these inputs.

Opening families use the pinned opening name's text before its first colon.
Imports populate `games.opening_family`; unmatched/custom-start games remain
null and appear as “Unclassified opening” if they contain eligible opening moves.
Full opening names and PGNs are preserved.

Middlegame stores six pillar rows and up to 23 subconcept rows per scope. The
fixed taxonomy is returned as `pillars` in the analytics API. Every qualifying
move counts once per concept and once per relevant pillar, even with multiple
concepts under that pillar. Null or empty concepts produce no category row.
Pillar statistics must not be assembled by adding their overlapping subconcepts.

Endgame material is derived from each pre-move material snapshot. Pawn, bishop,
knight and queen categories allow only kings, optional pawns and that piece type.
Rook-only endings use the largest rook count on either side: one is
`single_rook`, two is `double_rook`; asymmetrical configurations are allowed.
Other combinations, including more than two rooks on either side, use
`mixed_material`. The existing replay `game_moves.endgame_type` classification
is preserved; this finer dashboard grouping does not modify coaching or replay.

Outlook uses the exact pre-move rank-one evaluation, converted from stored White
perspective to the player/mover: Losing below −300 cp, Worse from −300 to below
−50, Equal from −50 through +50, Better above +50 through +300, Winning above
+300. Forced mates map to Winning or Losing. The endgame heatmap displays all five.

Selected time controls sum accuracy accumulators before calculating the score.
Distinct-game counts are additive across disjoint time controls for the same
category, never across overlapping categories. Overall coverage is counted from
source decisions and returned per time control, rather than summing pillar rows.
Unanalyzed or partially analyzed controls remain available through source coverage
even when they have no performance rows; they do not need placeholder summary rows.
Absent performance rows display “No data”, never zero accuracy. Numeric cell
labels, keyboard-operable cell details and expandable data tables expose samples,
errors and distinct games.

The transactional `dashboard_performance_v3` startup migration populates opening
families, rebuilds the three phase summaries and drops `analytics_tactical`,
`analytics_decision_context`, `analytics_piece_comparison`, `analytics_context_outlook`,
`analytics_phase`, `analytics_sharpness`, and `analytics_outlook`. It preserves games, moves,
engine evidence, concepts, coaching and practice history. Imports, saved engine
results, saved final game statistics, successful concept classifications,
game-linked coach saves, and resets rebuild affected players. Per-player advisory
locks serialize rebuilds; reads use repeatable-read snapshots.

`GET /api/analytics?username=...` reads summaries; `POST
/api/analytics/refresh?username=...` rebuilds and returns them. Page-load refresh
runs independently of game syncing, and the Analytics page offers manual refresh
and reads saved updates every ten seconds while visible. Sync failure cannot
prevent refresh from saved evidence. Unanalyzed imports establish time-control
choices without launching analysis.

```mermaid
erDiagram
    games ||--o{ game_moves : contains
    game_moves ||--o{ review_attempts : practiced_in
```

## Phase ownership

| Phase | Trigger | Reads | Writes |
| --- | --- | --- | --- |
| 1: import | Import or account sync | Provider payload and PGN | `games` source fields and every `game_moves` source/clock/board field, including `phase_before` and `endgame_type` |
| 2.0: engine | Analyze/resume game, or explicit game-linked coaching needing evidence | Recorded pre-move position and original UCI | Per-move top-five and played CP/mate/depth/bound/PV columns, search provenance, status and final-board evidence |
| 2.5: metrics | Successful evidence persistence; complete timeline | Saved engine scores | Move quality, pre-move sharpness score/classification, both game accuracy fields |
| 3: coaching | Selected player error, or explicit game-linked coach request | Position, preceding move, approved engine moves, original move | Explanations, candidates, category and subcategory, exact raw response, model/usage/version metadata |
| 3.5: concepts | Analyze requested and coaching complete; review queue idle | Selected player's middlegame pre-move position and saved ranked engine evidence | Ordered JSONB concept identifiers and independent classifier status/metadata |
| 4: practice | Legal submission or deliberate repeat review | Original `move_id` and pre-move position | Review session and ordered submissions, including the final Best, Excellent or Good move |

All schema columns exist from the start. Import creates source rows; engine and coaching enrich them. Practice creates separate session rows. Import never starts an engine or model request. Whole-game analysis evaluates both colors, completes accuracy, then coaches only the selected player's inaccuracies, mistakes and blunders. Direct coaching saves new engine evidence before contacting the model, so a model failure does not lose completed phase 2 work.

## Identities and conventions

- `games.game_id` is a stable internal identifier. Deduplicate by provider identity, falling back to source URL. Player identity and game-time ratings stay on the game.
- `game_moves.move_id` is stable across identical reimports. `(game_id, decision_ply)` is unique. The decision index starts at zero regardless of the starting full-move number or color.
- Changes to the starting FEN, ordered mainline moves, or result replace the recorded sequence and invalidate its downstream data atomically. Provider links, other headers, formatting, annotations, clock comments, and side variations do not invalidate analysis. Their latest PGN/metadata and source clock fields are still saved; move IDs, engine evidence, coaching, concepts, jobs, reports, and practice history remain intact. Resetting analysis preserves source rows and move IDs.
- `pgn_hash` is the versioned chess-game identity (starting FEN, mainline UCI moves, result), not a byte hash of PGN text. Job fingerprints additionally include the reset revision. The transactional `analysis_game_identity_v1` startup migration rekeys only matching legacy game, engine, job, and coach identities without changing results or reset revisions; stale evidence stays stale. Metadata sync therefore also preserves in-flight work.
- Stored engine evaluations use White's perspective. Each score populates exactly one of CP or mate. Black conversion negates scores and swaps lower/upper bounds, without changing candidate ranks. Unused candidate slots are null.
- The played move reuses a matching candidate's score, depth, bound and PV. Rank one supplies the pre-move evaluation. The final board has separate evidence on the last move; mate-in-zero retains its winner.
- Search metadata records limits, threads, hash, root scope, MultiPV, FEN-only history mode, evidence format and calculation policies. Optional comparison evidence retains original and recheck searches, also White-relative.
- Missing values remain null, including unsupported clocks and unavailable accuracy/sharpness. Uncertain means a move was graded but the evidence could not establish a reliable grade.
- `move_quality` stores Best, Excellent, Good, Inaccuracy, Mistake, Blunder or Uncertain using the shared player-move classifier. Exact comparable score ties are Best; other CP losses below 2.5 percentage points are Excellent, and losses from 2.5 to below 5 are Good. Mate scores follow the classifier's separate mate rules.
- `material_balance_before` is mover-relative, using 1/3/3/5/9; engine perspective does not change this convention. Game phase uses the existing sequential board-based rules.
- Timestamps are UTC-aware. PGN elapsed annotations take precedence over clock arithmetic. Supported base/increment controls use previous clock plus increment minus current clock; unknown initial clocks are not invented.

## Coaching

One current successful response belongs to each recorded move. `coach_output_raw` is the unmodified returned JSON text; queryable fields are populated after validation. The model category and subcategory populate `coach_error_category` and `coach_error_subcategory` directly. Positional errors use `positional` with Attack, Defend, Improve, or Convert; tactical errors retain their motif subcategories. Piece metadata remains separate. The one-time `coach_positional_objectives_v1` migration renames saved `other` errors to `positional`, moves their saved decision context into the subcategory, and removes `coach_decision_context`. Missing historical objectives stay null; raw responses and review history are preserved. Coach investigations count positional decision contexts using these saved objectives.

The metadata retains model, response ID, usage, generation time, contract/classification/sharpness versions, prior-move context and the engine evidence identity. A failed or stale generation cannot erase or replace successful coaching. Game-linked reads do not borrow standalone responses from another context.

## Position concepts

`game_moves.position_concepts` is a nullable JSONB array of unique concept identifiers in relevance order. It describes `fen_before`, using `phase_before='middlegame'`, independently of the played move's quality or coach error category. `NULL` is unclassified; `[]` is a successfully processed position with no applicable concepts. A GIN index supports containment and membership queries, for example:

```sql
SELECT game_id, decision_ply, position_concepts
FROM game_moves
WHERE position_concepts @> '["pawn_break", "bishop_play"]'::jsonb;
```

`concept_status` records not_run/running/completed/failed, `concept_error` stores a safe retry message, and `concept_metadata` retains classifier version, model, reasoning effort, response ID, usage, raw output, generation time and engine evidence timestamp. These columns are added without modifying existing reviews. Reset and replacement engine evidence clear them; stale results cannot restore data after a reset or PGN replacement.

Analyze persists `analysis_jobs.concept_requested=true` for the selected player's job before starting the review. This explicitly requests classification for that game after coaching succeeds, regardless of `CONCEPT_CLASSIFICATION_ENABLED`. Existing jobs default to false, so startup and read requests do not opt older games in. Without automatic backfill, a game needs a completed requested job before positions can be claimed; failed or interrupted coaching must be resumed first. Resume analysis retries missing results; completed labels are retained. Analysis reset or PGN replacement removes the job and its request along with downstream analysis. Requested classifications can resume on restart after coaching has completed.

The app starts one classification worker. It waits for all queued engine/coach jobs, shares the direct coach lock, and yields to new review work between calls. A requested job only unlocks middlegame positions whose `game_moves.color` matches its `analysis_jobs.player_color`, using existing engine evidence reoriented to the side to move. Opening, endgame, and opponent decisions are excluded from that request. A failure pauses that player's remaining classifications; retry processes only that player's missing results. The other player can be analyzed independently, and existing saved labels are retained. An interrupted in-flight position is made eligible again on startup. The review APIs expose player-specific `concept_total`, `concept_completed`, `concept_status` and `concept_error` fields, and move evidence includes `position_concepts`.

The optional `CONCEPT_CLASSIFICATION_ENABLED=true` flag additionally permits automatic historical backfill for the reviewed player's turns in unrequested completed reviews, and saved individually coached decisions on an imported profile's turns. It defaults to false; unrequested incomplete classifications report `concept_status='paused'`, with a Classify positions action for already reviewed games. Merely opening a game or receiving a coach notification does not request classification.

The classifier uses the supplied prompt unchanged, strict JSON validation, Astra with low reasoning, and no automatic SDK retry. Its root trace and Responses span inherit `LANGSMITH_PROJECT`; root metadata identifies the game, move, decision ply and classifier version. Engine/coach progress stays independent of classifier progress.

## Review sessions

`review_attempts` contains `review_id`, `move_id`, `review_number`, `created_at`, `status`, and `tried_moves`. Each ordered JSON entry contains `uci`, `quality`, and `grading_status`. It also has an operational `submission_id` for idempotent retries; this is not another analytics measure.

Every submission starts from the same original position, rather than continuing the previous trial. A graded Best, Excellent or Good move completes a session. Technical failures remain failed/ungraded and do not count as bad chess moves. Reopening resumes the latest session; a deliberate repeat creates the next number. A unique active-session index and transactional locks prevent duplicate concurrent sessions and lost appends. Restarted workers mark abandoned pending grades as failed so practice can continue.

Game detail includes the latest sessions for immediate restoration. The practice GET endpoint also returns full session history for that move. Browser storage is no longer the source of practice history; old browser attempts are not imported.

## Supporting storage and reset safety

- `analysis_jobs`: status and coaching progress per game/player, no duplicate move-evidence blobs.
- `profiles`, `profile_games`, `http_cache`: account sync and conditional provider requests.
- `coach_feedback`: standalone FEN/final-board commentary, where no recorded move owns the response.
- `multi_game_analysis`: cross-game job/report history and input snapshots.
- `schema_migrations`: applied schema markers.

Analytics investigations use `multi_game_analysis.workflow_version=2`; legacy
reports remain version 1. New investigation snapshots use `contract_version=1`
for the phase-performance data and four-filter `search_decisions` contract.
Each stores a frozen scope, the three datasets, pillar vocabulary and definitions,
graded decision records (including successes), coverage, display-only game labels, and
the exact prompt in `input_snapshot`. A request ID makes starts idempotent.
Previous reports remain readable. Old/unversioned snapshots cannot be executed
with the new tool contract; a fresh investigation is required.
Progress, accumulated token usage, tool arguments/results, prompt hash, and
LangSmith trace references persist beside the final validated report. Source
game IDs and revisions connect these runs to the existing reset transaction;
late updates cannot restore a deleted report. See [the analytics coach contract](../backend/insights/README.md).

The extra `games.analysis_revision` is a reset-generation guard; `games.statistics_version` identifies the accuracy policy. They are operational metadata beyond the PDF's analytics fields. Every worker write checks its source/reset identity. Reset clears move analysis, linked reviews, relevant reports and progress in one transaction. A previously running worker cannot restore them after reset or PGN replacement.

## Clean cutover

On the first startup against the retired `games.id` layout, the schema transaction drops only this application's named legacy tables, then creates the new schema. Existing data is intentionally discarded, as authorized. No backfill or dual writes are used. The old SQLite auto-import and volume mount are removed. Subsequent starts detect the new layout and preserve its data. The app remains a local single-user, single-API-worker service.

The Best/Excellent upgrade expands the existing move-quality constraint and recalculates stored move grades once from saved engine evidence. It updates the recorded grading policy without rerunning Stockfish or the coach. Source data, raw scores, accuracy, sharpness, coaching and review history remain intact.

Validation uses disposable PostgreSQL schemas, engine fixtures, mocked model responses and a real Stockfish game. No paid model call is needed for migration verification.
