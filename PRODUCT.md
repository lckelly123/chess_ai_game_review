# AI Chess Tutor

<!-- impeccable:product-schema 1 -->

## Platform
web

## Stack
User-approved React/TypeScript frontend, Python/FastAPI backend, and PostgreSQL storage. Docker Compose runs the application with Stockfish and a PostgreSQL container with persistent storage. Successful move reviews are saved by complete FEN plus played move and restored when revisiting a position; older position-only feedback is preserved.

## Users
Chess players reviewing their own completed games to understand positions and plans.

## Product Purpose
Save a public Chess.com username once, keep its completed games in sync, browse the library, and replay exact positions. The coach teaches position evaluation and planning, then reviews the next recorded move against that plan and Stockfish evidence through two LangGraph nodes using the OpenAI Responses API (GPT-6 Astra with medium reasoning or GPT-6.1 Terra with medium reasoning). The Coach response is one box with two tabs: Position & plan groups the position character, concise thesis, needs, and selectable candidate moves; Evaluate your move contains the move review and colour-coded saved engine evaluations. Candidate selection animates the current move back to its decision position, then plays the selected alternative without arrows or instructional square highlights. Empty candidate lists are allowed when no legal moves exist. Older saved Markdown reviews retain their content within the same two tabs. Final positions receive position-only coaching; student questions remain disconnected.

## Operating Context
Initial local, single-user application. Account settings store a public Chess.com username for game syncing, not authenticated account linking; no password is required. Chess.com is an external provider; availability and freshness are not guaranteed.

## Capabilities and Constraints
The persistent header links Your game library and Analytics and provides one account dialog for adding or changing the remembered Chess.com username and selecting saved accounts throughout the app. Each app load or reload checks for completed standard-chess games while saved games remain usable. A first sync imports up to 50 recent games; subsequent checks catch up on new games without a count cap and deduplicate existing records. Sync completion preserves library filters and scroll; failures retain saved games and offer retry. Sync starts no engine or model analysis. The library-first opening screen has search and filters, with a separate game replay screen opened by Analyze. Returning to the library retains filters and list position. Replay includes position navigation and orientation controls. A Coach panel replaces the move list, with a read-only response area and an editable question draft saved per game; Run coach displays a response for the selected FEN while question drafts remain local. Original PGN and exact half-move indexes remain available for future coaching. No invented game data in the library. User approved proceeding directly in code.

Analytics replaces Lessons at `#analytics`; old `#lessons` and `#lessons/multi-game` bookmarks resolve there while saved coaching and multi-game reports remain intact. Analytics now contains only the Opening, Middlegame, and Endgame performance views. The older Tactical and Positional dashboard sections and their four persisted summaries are removed. The three phase views show opening-family accuracy, six expandable middlegame pillars covering 23 subconcepts, and a seven-material-by-five-outlook endgame heatmap. Subconcept bars mark their pillar's accuracy; keyboard-operable endgame cells reveal moves, errors, and distinct games. Expandable tables expose the underlying values. Performance uses the whole-game weighted/harmonic accuracy calculation, taking each move's weight from its original complete game timeline before category filtering. Three persisted summary tables support speed and exact time-control filters; performance accumulators are combined before calculating accuracy. Only eligible samples create performance rows, missing accuracy displays a dash or “No data”, and errors count inaccuracies, mistakes, and blunders. Opening families use the imported name before its first colon; the dashboard's single/double-rook grouping leaves replay classifications unchanged. Outlook is player-relative and measured before the move. Page load, manual refresh, imports, saved engine results, final game statistics, concepts, coaching, and resets update summaries without starting engine or model work; the visible page reads saved updates every ten seconds. Loading, account selection, missing analysis, and retry states remain explicit; refresh failures retain the last loaded summary. Coach investigations and their datasets remain unchanged.

Coach’s insight at the top of Analytics opens the insight screen for the selected player, speed, and exact time control without starting generation. Run analysis on that screen explicitly starts a background investigation of saved error reviews. The saved response at `#analytics/insights/:id` separates tactical and positional findings, gives a recommendation for each, and expands supporting examples into game and move links labeled with opponent and local date/time. Evidence opens the exact recorded move with a return link to the same response; Back to analytics restores the response’s player and filters even when a different account was remembered. Queued/running progress, failures, insufficient evidence, and dated previous responses remain readable across navigation and reloads. Loading, refreshing, or opening a saved response never starts a new investigation; Run again is explicit. An active investigation can be opened from the insight screen, and starting another is disabled while it runs.

The Dev link beside account settings opens `#dev`, where players can search all saved games across accounts and explicitly clear one game's analysis or clear all. Confirmation names the scope and preserves original games, PGNs, moves, and account associations. A reset stops affected work and removes engine results, coach reviews, practice attempts, and related multi-game report history, including reports for affected player libraries whose coverage counts would be stale. New feedback belongs to its game; shared legacy answers remain available only to untouched games. Database revisions and browser practice keys prevent old results or attempts from reappearing. Resetting never starts fresh analysis automatically.

## Brand Commitments
User approved replacing the light workspace with a focused charcoal theme: near-black canvas, dark panels, soft white text and primary actions, muted blue selection, and DM Sans for the working interface. On November 26, 2026, the user approved Times New Roman in Coach, incremental text narration, and an automatic animated handoff from the solved challenge to position and move explanations. Retain the blue-grey board and compact game list. On November 15, 2026, the user supplied a specific board reference and requested matching artwork: Icy Sea texture and Classic black-and-white pieces. These assets remain unchanged; no implied affiliation with Chess.com.

## Product Principles
- Replay advances one recorded half-move at a time. An unsolved player error opens before the move, with red origin/destination squares, a small red arrow and a practice hint. An accepted better move is undone, then the original move is played with sound before its saved review opens. Completed exercises restore the played position and expanded assessment directly.
- Make the selected position and side to move unambiguous.
- Preserve source games and make repeated imports safe.
- Keep interactions responsive during external requests.
- Explain loading, empty, and failure states in plain language.

## Open Decisions
Public hosting, authenticated user accounts, analysis workers, follow-up conversations remain future scope.
