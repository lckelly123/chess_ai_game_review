---
version: 1
slug: "practice"
primary_target: "frontend/src/Practice.tsx"
related_targets: ["frontend/src/practice.css","frontend/src/usePositionSearch.ts","frontend/src/App.tsx","frontend/src/Replay.tsx","frontend/src/PositionConcepts.tsx","frontend/src/Board.tsx","frontend/src/styles.css","backend/position_search/routes.py"]
---

# Practice similarity

Mode: Operate. Route: `#practice`. Direction: `practice-similarity-2026-12-06`. Build path: code.

This user-approved extension inherits the established pure-black workspace, DM Sans, Icy Sea board texture, and Classic pieces. It introduces no visual system, design tokens, generated comp, or raster assets; `DESIGN.md` and its sidecar remain unchanged.

## Direction contract

- THESIS: Inspect position similarity through one board and ranked results.
- OWN-WORLD: Retain flat black surfaces, existing text and divider colors, blue focus and selection treatments, and the established chess artwork. The review entry action uses the existing green positive token.
- STORY: Capture the displayed review position, open Practice immediately, browse up to 30 matches in order, and return to the fixed original.
- FIRST VIEWPORT: Practice follows Analytics as the third header destination. A centered board has the original or match rank above it and navigation arrows with the raw similarity score below. Empty, loading, error, and no-match states explain what happens next.
- SIGNATURE INTERACTION: The original occupies the first browsing position. Every match shares its captured orientation; selecting a match never replaces the search reference.

## Data and behavior

Find similar positions sits beneath the review's Position concepts or Endgame type content, including its placeholder and concealed states. It pauses replay autoplay and captures `shownPosition`, so a candidate preview, variation frame, or current practice position is searched exactly as displayed. The source keeps the complete FEN, including move counters, and the current orientation. The concepts panel's stored pre-move classification does not determine the search position.

The action starts a read-only `GET /api/positions/similar` request and immediately switches to Practice with Original position visible. Retrieval normalizes the query and excludes the source position; the endpoint and frontend cap matches at 30. Backend preparation and index behavior are documented in `backend/position_search/README.md`. Imports, encoding, and index building remain explicit offline operations. The shared Docker volume remains writable for the Tantivy reader's lockfile; the endpoint does not mutate the corpus.

Previous and next arrows traverse the original at index zero, then the returned matches in ranking order. A match displays Match N of M, side to move, check when applicable, and its raw Similarity score formatted to at most three decimal places. Scores are not percentages or calibrated probabilities. The Original position action returns directly to index zero; browsing does not launch another search. All boards retain the source orientation, omit last-move highlights, and change without piece-motion animation.

The current source, results, and selected index live at app level and survive tab changes. A reload clears the search session. A new search replaces the session and aborts any pending request, so a superseded response cannot replace the new source. Try again searches the captured original and returns to index zero.

Opening Practice without a session shows Choose a position to explore, explains the review action, and links to the game library. Loading retains the original with Finding similar positions. Failure retains the original, reports the error, and offers Try again. A completed empty result retains the original and suggests selecting another review position. The next arrow is disabled while loading, on errors, with no matches, or at the last match; the previous arrow and Original position action are disabled at the original.

## Surface rules

The board column fills available width up to (640px) and remains centered. Its heading pairs the position label with muted turn/check text. The navigation row places two (44px) arrow buttons around the score and ends with a fine divider; the footer pairs Original position with result count or score guidance. Scores use tabular numerals. At viewport widths of (420px) or less, the position heading becomes smaller and the score label stacks above its value. The constrained empty-state paragraph is centered within the existing centered empty state.

The review entry is a full-width green button with dark text, a minimum (44px) height, existing gently rounded corners, and DM Sans even within the serif Coach panel. Hover uses the existing excellent-move green. Preserve visible keyboard focus and the existing header's responsive behavior.

Practice focuses its heading on entry. Native buttons expose Previous position and Next position names and disabled endpoints. Position and score changes use polite status announcements; errors use an alert. The board remains a position viewer. This surface adds similarity exploration only, with no exercises, grading, or additional practice workflow.

## Quality bar and evidence

The independent finish reviewer returned `ship`; the sole empty-state paragraph alignment finding was resolved. Source evidence is `Practice.tsx`, `practice.css`, `usePositionSearch.ts`, the App route and header, and the review entry in `Replay.tsx` and `PositionConcepts.tsx`. Preserve the captured source through loading and failure, ranking order, endpoint behavior, retained session during navigation, and readable layouts down to (320px). No new raster provenance entry is needed because this extension reuses the documented board assets.
