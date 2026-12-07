# Coach’s insight

Mode: Operate / Read. Routes: `#analytics` (launcher),
`#analytics/insights` (history), `#analytics/insights/:id` (saved response).
Build path: code. Targets: `frontend/src/CoachInsights.tsx`,
`frontend/src/InsightLauncher.tsx`, `frontend/src/AnalyticsTakeaways.tsx`,
`frontend/src/InsightSection.tsx`, `frontend/src/insights.css`, and
`frontend/src/insightsData.ts`; integrated by `Analytics.tsx` and `App.tsx`.

## Direction contract

Extend Analytics within its established pure-black canvas, DM Sans, soft white
actions, muted sky-blue links, and fine dividers. The user-requested feature
introduces no new visual identity or generated imagery. The launcher sits beside
Refresh and opens the insight screen without generating anything; selected player,
speed, and exact time control determine the investigation scope.

The screen begins with Back to analytics, the title and Run analysis action (Run
again for a saved response), then player, scope, coverage, and a local timestamp.
New reports contain middlegame takeaways. Each native disclosure starts collapsed
with a title and one-sentence summary; expanding it reveals the focus pillars,
concepts, finding, “Try this in your next game” recommendation, and a nested
Supporting examples disclosure. Analytics shows the newest completed takeaway
report for the exact selected player, speed, and time control above Performance
Data, using the same renderer as the saved response. Older tactical and positional
reports retain their separate unboxed sections. Dated history follows the saved
report, with current selection and written run status.

## Implemented presentation

Report prose uses inherited DM Sans at 16px / 1.75 and a maximum width of 75ch.
Section headings use 24px and finding titles 19px at weight 550; recommendation
labels use 13px in the existing lighter blue. Fine rules and generous vertical
spacing separate findings without introducing cards or shadows. Evidence links
identify side and move number, opponent, and the game's local date/time; missing
legacy metadata falls back to “Open reviewed game”, never an opaque identifier.

Below 700px, header actions wrap and align left, scope metadata stacks, section
headings become 22px, and history rows reduce horizontal padding. Text wraps
within the available width. Primary actions, Back to analytics, evidence
disclosures, and evidence links retain at least 44px targets and inherited
keyboard focus.
Loading uses the existing spinner and reduced-motion treatment; request status
uses polite live regions and failures use alerts. The response heading receives
focus on entry.

## State and navigation contract

Opening the screen is navigation only. Starting or rerunning from the screen is
explicit and disables duplicate submission while the request is pending. The
screen explains unavailable saved middlegame error reviews and links to an active investigation
instead of permitting another start.
Queued/running responses show durable progress and allow leaving the screen;
history and the selected response are polled while work is active. Loading,
refreshing, and revisiting saved results do not generate a new report. Failure
and interruption states retain access to previous responses. A completed empty
report explains insufficient support without claiming mistakes are absent.

Availability counts reviewed middlegame errors. Each new takeaway contains
`primary_pillars`, `concepts`, `title`, `summary`, `finding`, `recommendation`, and
`evidence`; final evidence requires at least two distinct inspected middlegame
errors with saved explanations. Successful decisions remain available to challenge
the investigation's hypotheses, but are not final citations. Phase-performance
input statistics and the four-filter decision-search contract are unchanged.

Saved response scope determines Back to analytics and Run again. The return URL
retains the saved player and speed/control filters, including when another
player was remembered locally. Evidence links carry game, player, move number,
side, and the response return URL, opening the matching recorded half-move.
Replay offers Back to insight. History links retain each response's own scope.

## Finish evidence

The finish reviewer disposition is **SHIP** for this scoped takeaway addition,
with no material UI issues. Browser checks confirmed keyboard disclosure toggles,
evidence URLs, legacy report reading, exact scope matching, one explicit generation
POST and no automatic generation, and no horizontal overflow at 320px or 390px.
The saved-player return behavior and opponent/date evidence labels remain intact.
Validation passed: 117 frontend tests, 64 targeted backend tests, and the frontend
build. Review captures: `.impeccable/review/desktop.png`, `mobile.png`,
`mobile-320.png`, `analytics-desktop.png`, and `analytics-mobile.png`.

These are local surface decisions; they add no global design-system rule.
