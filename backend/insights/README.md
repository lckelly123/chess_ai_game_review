# Analytics coach

Analytics shows the latest saved middlegame takeaways for the exact selected
player, speed, and time control. Each collapsed takeaway shows its title and
one-sentence summary; expanding it reveals pillar/concept labels, the finding,
recommendation, and supporting mistakes. **Coach’s insight** opens the insight screen for the
selected player, speed, and exact time control. **Run analysis** on that screen
explicitly starts a background investigation and opens its saved response.
Opening the screen, navigation, polling, refresh, and history reads do not start model calls. Repeating
the same request ID is idempotent; an active run for the same scope is reopened.
A different active scope for that player returns a conflict. Use one API worker.

The agent receives opening-family, middlegame pillar/concept, and endgame
material/outlook performance datasets, the pillar vocabulary, definitions, and coverage.
Accuracy and counts reuse the dashboard calculation; selected time controls merge
accumulators before calculating scores. Its only tool is `search_decisions`.
The same model can search repeatedly before returning a single `takeaways`
array. Each takeaway has `primary_pillars`, `concepts`, `title`, `summary`,
`finding`, `recommendation`, and `evidence`. Pillar/concept IDs must be unique,
come from the supplied vocabulary, and each concept must belong to an assigned
pillar. Empty classifications and empty takeaways are valid. Final evidence references use
`game_id`, `move_number`, and `player_color`; every cited decision must have been
returned with saved position and played-move explanations and must identify a
middlegame error. A recurring finding requires at least two distinct decisions.
Successful decisions can challenge hypotheses but cannot be final citations.
The old tactical/positional report format remains readable in saved history.

## Data and search

One repeatable-read transaction captures the selected games, analytics, and graded decision
records in `multi_game_analysis.input_snapshot`. The snapshot is server-side:
the initial model input contains no individual reviews. Queries search the frozen
records, preserving consistency while imports and coaching continue. Capturing
the source game rows under shared locks ensures a concurrent reset either
invalidates the newly saved run or prevents its creation from stale source data.

The tool requires exactly `opening_families`, `middlegame_categories`,
`endgame_materials` (arrays) and `error` (`yes`, `no`, `either`). Populate at most
one category array; values combine with OR. Empty arrays remove category restrictions.
Categories select only their phase, and pillars include their constituent concepts
without duplicating decisions. `yes` selects Inaccuracy/Mistake/Blunder; `no`
selects Best/Excellent/Good; `either` selects both. Unsupported fields, categories,
and combinations are rejected. Opening family names come from the supplied statistics.

Capture reads both players' complete timelines before selecting the user's moves.
Search excludes incomplete/stale timelines and uncertain/ungraded decisions. Accuracy
may include decisions without a reliable grade; coverage records this difference.
Missing middlegame concepts produce no category row but do not exclude graded
decisions from unrestricted searches. Run availability uses the same timeline eligibility
and requires saved middlegame error explanations. The availability endpoint and
snapshot coverage expose `reviewed_middlegame_errors`; coverage retains
`reviewed_errors` for the full corpus. No new coaching is generated for successful moves.

Search results contain only `total_matches` and `results`. Each record contains
game/move/color/time-class metadata, `is_error`, phase/category/outlook metadata, complete saved review text,
and played/top engine evaluations. CP and mate scores remain separate and are
player-relative. Bounded/unusable scores are null. Engine candidates retain rank
order and are separate from coaching candidates. No FEN, board, raw PV, severity,
or internal move IDs are exposed. Missing explanations stay null and cannot
support citations, including for successful moves. No Stockfish work or individual coaching is triggered.

There are no limit/offset parameters or search-result character caps. A successful
query returns every match with its complete review text. Conversation history is
not capped by the app. Provider context limits still apply; oversized requests
are rejected rather than silently truncating history.
Saved app responses also carry opponent/date labels for evidence navigation and
the snapshot's pillar vocabulary for displaying takeaway classifications.
Opponent/date display labels are outside the model input, tool results, and final report schema.

## Runtime and storage

`prepare_snapshot → call_model ↔ search_decisions → validate_report` is one
LangGraph graph. Responses function calls are executed by the application and
their outputs, original call items, and encrypted reasoning items are carried
into subsequent requests with `store=false`. Tools stay available until the model
chooses to return its final report. There is no app-imposed model-call count,
search-call count, or overall investigation deadline. Refusals, invalid citations,
and incomplete responses cannot be saved as completed reports. Reset and shutdown
cancellation still stop active work.

Defaults are `gpt-6-astra`, xhigh reasoning, 16,384 output tokens per call, and
600 seconds per provider call. These request settings remain configurable through
the `INSIGHT_*` variables in `.env.example`. The retired `INSIGHT_MAX_MODEL_CALLS`,
`INSIGHT_MAX_SEARCH_CALLS`, `INSIGHT_MAX_RESULT_CHARS`, `INSIGHT_MAX_CONTEXT_CHARS`,
and `INSIGHT_RUN_TIMEOUT_SECONDS` variables are ignored, including in existing
environment files. LangGraph requires an integer recursion ceiling; the graph
and app use the platform maximum (`sys.maxsize`) to avoid a practical loop cap.

Version-2 runs reuse `multi_game_analysis`; version-1 reports and endpoints remain
separate and intact. New snapshots use `contract_version=2` for the middlegame
takeaway output and citation contract, alongside the exact prompt and stored prompt hash.
The phase-performance input and four-filter search contracts are unchanged.
Old saved reports remain readable; attempting to execute an old/unversioned snapshot
fails before a model call and asks for a new investigation.
Progress, aggregate usage, complete search arguments/results, trace identifiers,
and the final report are durable. Resets remove affected reports and cancel app
tasks; guarded updates cannot recreate removed runs. Restarted app jobs become
interrupted and require an explicit new run. No automatic provider retries occur.

Endpoints:

- `POST /api/analytics/insights`: username, optional time_class/time_control, UUID request_id.
- `GET /api/analytics/insights?username=...`: saved version-2 history.
- `GET /api/analytics/insights/{id}?username=...`: progress and report.
- `GET /api/analytics/insights/availability?username=...`: `reviewed_middlegame_errors` count, with optional scope filters.

## LangSmith Studio and tracing

Select **analytics_coach** in the existing Studio server. Run against a saved
app snapshot with `{"snapshot_id":"<run id>"}`, or prepare a fresh snapshot with
`{"username":"player","time_class":"rapid","time_control":"600"}`.
Omit scope filters for all controls. Every invocation clears its previous
conversation, evidence, and optional input scope, including reused Studio threads.
Studio executions return graph state and do not create or overwrite app reports.

The Studio container now receives the same PostgreSQL settings as the app and
waits for the database. The app initializes the additive schema; start the app
before using the new graph against a fresh database. Graph import itself performs
no database or model calls. App requests still execute the graph directly and
do not depend on the Studio server or automatically create Studio threads.

Enable the existing `LANGSMITH_TRACING`, API key, endpoint/workspace, and project
settings. The graph emits nested model spans through `wrap_openai`, and each
executed search has an explicit `tool` span containing its filters and result.
Provider usage includes cached/reasoning detail when supplied; run totals sum
each call once. LangSmith calculates costs when model pricing is available.
The response screen links to the saved root trace when tracing is enabled.
Trace contents include coaching evidence; prompts and responses are sent to
the configured LangSmith project. Existing agent-based workspaces can use the
environment's `tracer_session_name` as `LANGSMITH_PROJECT`, as for the other coach.

The test suite uses an isolated PostgreSQL schema, the real OpenAI SDK with a
mock HTTP transport, and a local LangSmith recorder. It checks multi-turn search,
history continuity, schema and citation validation, usage aggregation, snapshots,
idempotency, resets, and tracing without provider charges. Long-run tests exercise
30 searches and history beyond 300,000 characters, with and without checkpointing.

A bounded live smoke test on synthetic data also completed two Responses calls
and one search, with nine graph/model/tool spans and per-call token usage read
back from LangSmith. Continuations serialize SDK fields using their API aliases.
