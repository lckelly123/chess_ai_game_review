---
version: 1
slug: "frontend-src-replay-tsx"
primary_target: "frontend/src/Replay.tsx"
related_targets: ["frontend/src/Board.tsx","frontend/src/GameOverview.tsx","frontend/src/gameOverview.css","frontend/src/overviewData.ts","frontend/src/MoveList.tsx","frontend/src/replayNavigation.ts","frontend/src/engineReview.ts","frontend/src/CoachCards.tsx","frontend/src/useCoachSpeech.tsx","frontend/src/styles.css"]
---

# Game replay

Mode: Operate. Route: `#game/{id}?player={username}`. Direction: `replay-moves-and-coach-navigation-2026-11-26`. Build path: code.

This is a user-approved extension of the existing dark study workspace. Preserve the pure-black palette, DM Sans outside Coach, Icy Sea board texture and Classic pieces. Coach uses Times New Roman, approved November 26, 2026. No generated comp or raster asset is introduced.

## Direction contract

- THESIS: Inspect every recorded half-move and move directly between saved coaching decisions.
- OWN-WORLD: Inherit flat dark surfaces, fine outlines, blue selection and focus, existing evaluation colors, and gently rounded panels.
- STORY: Select an error, try a better move from the original position, watch it undo and the original move replay, then read the saved assessment. Green arrows navigate the selected player's coached errors.
- FIRST VIEWPORT: Game overview left of the board with exactly matching top and bottom edges; board and controls in the middle; Coach at right, with review arrows below the response. Narrow layouts move Coach below the board, then the overview below the board controls.
- SIGNATURE INTERACTION: A solved exercise holds the better move briefly, reverses it, and replays the original move with sound. The position explanation then types out, followed by the automatically selected played-move assessment. Previously read text appears immediately.

## Data and behavior

The game summary shows one shared Opening field above the player names and accuracy, using trimmed `game.opening` or `Unclassified` when absent or blank. Long opening names wrap, including unbroken text. The field inherits DM Sans, the pure-black surface and existing colors, with a muted 10px label and 12px value at weight 550. Compact summaries scroll vertically when needed within the board-aligned panel; mobile retains natural height. No new design tokens are introduced.

The replay summary lists Best, Excellent, Good, Inaccuracy, Mistake, and Blunder in that order beneath accuracy, with White counts on the left and Black counts on the right. Seven table rows share the available summary height. Best uses the pale-lime `--quality-best` token, Excellent the mint `--quality-excellent` token, and Good the existing `--positive` sage. The same roles carry into library counts and move-quality labels. This narrow extension retains the existing summary composition, typography, pure-black surfaces, container-query compaction, and natural mobile height. Best, Excellent, and Good do not receive graph or timeline error markers.

Best requires an exact raw centipawn or mate-score tie. Other centipawn losses below 2.5 percentage points are Excellent; losses from 2.5 to below 5 percentage points are Good. Existing mate-distance behavior remains unchanged for non-ties. Missing or uncertain evidence remains explicitly ungraded.

Coach prose and move explanations use Times New Roman at 17px with 1.6 line height, 18px section headings, and a 20px panel title. Hint and structured explanation text reveal incrementally with short sentence pauses. Paragraphs reserve their final line wrapping; SAN and variation links appear as whole interactive units. Show all completes both queued explanation sections and preserves keyboard focus. Completed passages are remembered locally by response, section, and content so updated explanations still animate. Reduced-motion preferences show text immediately; screen readers receive complete text without character-by-character live announcements. Navigation cancels the previous passage's timers.

Normal navigation, error markers, and review jumps open unsolved player errors before the recorded move. Its origin and destination are red, a small red arrow indicates the mistake, and the original piece remains in place while the hint is shown. Accepted moves hold for 750ms, undo, and replay the original move in two 420ms stages with 300ms piece animations. Board sounds remain active throughout. Input is locked until the handoff finishes; manual navigation cancels grading and timers. Reduced motion shortens the stages and omits spatial movement. The review opens only after replay, with the played move active and its detail queued after position narration. Previously completed exercises restore that review directly with red squares and no arrow.

Move numbers include Black-to-move starts. Scores use each mover's perspective; mate scores stay distinct and missing evidence stays unavailable. Last move and its evaluation refer to the selected move, while phase and sharpness describe the displayed position. The first position has no selected move; the final move retains its highlights and saved review. Stored engine and coach evidence remains keyed by the preceding decision ply. The reusable move list also selects the resulting position after SAN.

Replay buttons, keyboard arrows and the slider select every half-move. Autoplay pauses at unsolved errors and is available again after completion. Opponent turns show the top three engine choices and their evaluations; the played move is fourth only when outside those three. A selected row's move, badge and evaluation are not repeated below the list; only its explanatory text and classification expand.

Green Previous review and Next review controls target only the selected player's inaccuracy, mistake or blunder with a matching saved response. Endpoints disable unavailable directions. New game analyses save both sides' engine evidence; lesson counts and automatic coaching remain selected-player-only. Older analyses offer Analyze remaining moves and reuse saved evidence and current reviews.

Move explanations embed short SAN PV excerpts in double brackets. Each complete excerpt is one inline link, matched against saved legal PV positions. Clicking autoplays the excerpt at one ply per second and holds its final position. A compact status below the board distinguishes variation playback and exposes Back to game and Replay throughout. Canonical game navigation stays unchanged during the demonstration; navigating or selecting another move cancels it. Full engine-continuation lists and the comparison button are removed. Explicit alternative selections animate the current move back to the decision position, then play the chosen move and hold its resulting position. Candidate arrows and square highlights are removed; error squares retain borderless translucent red fill. Selecting the recorded move or toggling the alternative restores the game. Navigation cancels pending animation steps, and reduced motion preserves the sequence without piece movement. Unresolved excerpts stay readable as plain text.

## Quality bar and evidence

Opening field update: finish reviewer disposition `ship`, with no material findings. Production build and 108 frontend tests passed; detector result: `[]`.

Move-grade summary extension: independent visual review returned ship at 1440px, 1024px, 390px, and 320px widths, with no overflow or overlap. Evidence: `.impeccable/review/desktop.jpg`, `compact.jpg`, `mobile.jpg`, `mobile-small.jpg`, and `quality-summary.jpg`. The review confirms the six labeled grade rows, the distinct positive colors, and the retained composition. This is an extension of the existing visual world; no new comp or artwork was introduced.

Alternative preview update: 96 frontend tests, 86 focused backend tests, production build, and 12 browser checks covering borderless error squares, undo/play order, candidate switching, rapid clicks, both orientations, navigation and variation cancellation, original-move toggling, engine-only previews, reduced motion, and mobile overflow. Browser checks use synthetic games in React Strict Mode. Evidence: `.impeccable/review/candidate-browser-checks.json` and `candidate-*.png`. Database integration and Stockfish CLI checks require external test dependencies unavailable in this worktree.

Practice handoff update: 95 frontend tests, production build, and 21 browser checks covering initial red annotations, hint gating, rejected attempts, accepted/undo/replay order, audio playback, automatic played-move selection, persisted completion, duplicate summaries, interrupted requests and animation timers, legal-move retries, reduced motion, and desktop/390px/320px layouts. Synthetic games and mocked grading avoid production game changes and model calls. Evidence: `.impeccable/review/practice-browser-checks.json` and `practice-*.png`. The detector reports only the existing Markdown quotation exception.

Played-position update: 85 frontend tests, production build, and 19 browser checks covering Qb4+ on b4 with b8/b4 highlights, flipped boards, direct saved reviews, explicit candidate arrows, saved variation playback and return, one-ply forward/back/keyboard/slider/autoplay, review jumps, error markers, reload, final positions, and 390px/320px layouts. Browser checks use synthetic games and make no API requests. Evidence: `.impeccable/review/played-move-browser-checks.json` and `played-move-*.png`. The detector only flags the unchanged Markdown quotation rule, an existing documented exception.

Coach flow validation: 71 frontend tests, production build, and 29 browser checks covering natural typing order, automatic success handoff, wrong attempts, skip/focus behavior, move/PV interactions, interrupted narration, revisits/reload, reduced motion, restored practice, and desktop/tablet/390px/320px layouts. Synthetic evidence is in `.impeccable/review/coach-browser-checks.json` and `coach-*.png`. The detector's sole finding is the existing neutral Markdown quotation rule documented in DESIGN.md.

Native keyboard controls, distinguishable selection/focus, meaningful missing/loading/error states, exact board/panel alignment on desktop, and no horizontal overflow at 320px or larger. Synthetic browser evidence: `.impeccable/review/replay-browser-checks.json` and replay desktop, laptop, tablet, mobile, small-mobile, and opponent screenshots. Five viewport captures and interaction checks passed; finish reviewer returned ship after the sole Space-key finding was resolved. Reported validation: 513 backend tests, 65 frontend tests, production build. No production game data or model calls were used for visual checks.
