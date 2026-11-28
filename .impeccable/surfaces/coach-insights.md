# Coach’s insight

Mode: Operate / Read. Routes: `#analytics` (launcher),
`#analytics/insights` (history), `#analytics/insights/:id` (saved response).
Build path: code. Targets: `frontend/src/CoachInsights.tsx`,
`frontend/src/InsightLauncher.tsx`, `frontend/src/insights.css`, and
`frontend/src/insightsData.ts`; integrated by `Analytics.tsx` and `App.tsx`.

## Direction contract

Extend Analytics within its established pure-black canvas, DM Sans, soft white
actions, muted sky-blue links, and fine dividers. The user-requested feature
introduces no new visual identity or generated imagery. The launcher sits beside
Refresh and opens the insight screen without generating anything; selected player,
speed, and exact time control determine the investigation scope.

The screen begins with Back to analytics, the title and Run analysis action (Run
again for a saved response), then
player, scope, coverage, and a local timestamp. Tactical and positional findings
form separate unboxed reading sections. Each finding pairs its explanation with
“Try this in your next game” and a native Supporting examples disclosure. Dated
history follows the report, with current selection and written run status.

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
screen explains unavailable saved error reviews and links to an active investigation
instead of permitting another start.
Queued/running responses show durable progress and allow leaving the screen;
history and the selected response are polled while work is active. Loading,
refreshing, and revisiting saved results do not generate a new report. Failure
and interruption states retain access to previous responses. A completed empty
report explains insufficient support without claiming mistakes are absent.

Saved response scope determines Back to analytics and Run again. The return URL
retains the saved player and speed/control filters, including when another
player was remembered locally. Evidence links carry game, player, move number,
side, and the response return URL, opening the matching recorded half-move.
Replay offers Back to insight. History links retain each response's own scope.

## Finish evidence

The finish reviewer scored both listed corrections resolved: preserve the saved
player on return, and replace opaque evidence identifiers with opponent and
date/time. The reviewer disposition was **ship** for that correction list.
Browser checks confirmed a single explicit generation POST, no generation on
refresh, usable scoped replay links, mobile layout without horizontal overflow,
and restoring the response's player when another account was remembered.
Review captures: `.impeccable/review/desktop.png`, `mobile.png`,
`analytics-desktop.png`, and `analytics-mobile.png`.

These are local surface decisions; they add no global design-system rule.
