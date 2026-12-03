# Analytics

Mode: Operate. Route: `#analytics`. Build path: code.

Retain only the Opening, Middlegame, and Endgame performance views. Remove the
older Tactical and Positional dashboard sections and their persisted summaries. Inherit the established pure-black canvas, DM Sans, soft white
text, muted sky blue, and fine rules. Legacy Lessons bookmarks resolve to
Analytics. Coach investigations, datasets, saved coaching and reports remain
unchanged. This is a local extension of the existing surface.

## Direction contract

- Heading and manual refresh, then speed and exact time-control selectors.
- Performance Data: three bordered phase panels. Opening has accuracy bars by
  family; Middlegame has six native accordion pillars covering 23 subconcepts,
  with the parent accuracy marked on each subconcept bar; Endgame has seven
  material rows across five outlook columns.
- Stack the three phase panels on desktop and mobile. Performance bars show numeric accuracy and moves, errors and games. Wide
  tables scroll within their own region, with an endgame scroll hint on mobile.
- Endgame cells are named keyboard-operable buttons; selection exposes
  accuracy and sample details in a live text region. Missing accuracy uses a dash.
- Numeric heatmap values and expandable data tables expose
  the data. Native filters, accordions, refresh and retry retain keyboard access.

## Data contract

Three persisted tables feed the page per player and time control. Coverage comes
from source decisions, preserving filters before performance samples exist.
`analytics_opening` groups opening decisions by family; `analytics_middlegame`
stores separate pillar and subconcept rows; `analytics_endgame` groups material
and outlook. Only nonempty performance samples create stored rows.

Performance uses the exact whole-game weighted/harmonic calculation. Decision
accuracy and volatility weights come from the original complete game timeline,
including opponent and final-board evaluations, before player, phase or category
filtering. Missing, bounded, stale or incomplete timelines contribute no samples.
Each row stores weighted accuracy, weight and inverse-accuracy totals plus moves,
errors and distinct games. Selected time controls sum totals before calculating
accuracy; overlapping categories must not be added together. Errors are
Inaccuracy, Mistake and Blunder among accuracy-eligible decisions, independently
of categorical-grade eligibility. Missing accuracy remains “No data”, not zero.

Opening families use the imported opening name before its first colon; eligible
unmatched games use “Unclassified opening”. A middlegame move counts once per
concept and once per relevant pillar; pillar totals are not sums of subconcepts.
Null or empty concepts create no category row, and classification coverage is
shown separately. Endgame rows are King & pawn, Single rook, Double rook, Bishop,
Knight, Queen and Mixed material. Rook grouping uses the larger count on either
side and applies only to this dashboard, preserving replay classifications.

All outlooks are player-relative and pre-move: Losing < −300 cp, Worse −300 to
< −50, Equal −50 through +50, Better > +50 through +300, Winning > +300. Forced
mates map to Losing/Winning. Endgame displays all five.

Page load, manual refresh, imports, saved engine results, final game statistics,
concept classifications, game-linked coaching and resets update summaries without
engine/model calls. Read saved summaries every ten seconds while visible. Loading,
no-account, no-analysis and error/retry states remain explicit; refresh failures
retain the last loaded summary.

## Quality bar

Keep the phase layout usable at 1440, 390 and 320 pixels with no page-level horizontal overflow.
Accordion expansion, keyboard controls, endgame selection, filters, refresh
failure and empty states were exercised. Accuracy, samples, errors and distinct
games remain inspectable. Synthetic data stays in browser test fixtures only.
