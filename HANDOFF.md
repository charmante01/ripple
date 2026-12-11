# Ripple: implementation checkpoint

Deadline: 12 December 2026, 07:00 Kazakhstan (UTC+5).
Internal submission target: 04:00. No automation or background work is scheduled.

## Product contract

Local single-user tool: source changes -> dependent assumptions, decisions and tasks
need review -> inspect dependency paths -> human confirmation with a comment.
Changed information is not automatically false. Relations are entered by the user.
No LLM or API key is required for the core scenario.

## Architecture

Python + FastAPI, plain HTML/CSS/JS, Cytoscape.js; embedded Relate is the owning store.
Item kinds: Source, Assumption, Decision, Task. Relationship direction:
dependent -[:DEPENDS_ON]-> basis. Reject cycles, self-links and duplicate links.
Limit first version to 100 items / 300 links.

Persist changes with old/new content and revisions, impact records for each
(change, affected item), and review comments. New changes must reopen review;
confirming one cause must not clear another. Block confirmation while immediate
dependencies still need review. Content edits and new dependencies propagate impact.

## Resume here

Verified on 11 December 2026: Python 3.12.16, relate-db 1.6.0.
All eight spike checks passed. Report: outputs/relate-verification.json.
Retained persistent store: outputs/spike-495f07bd.rl.
The Codex sandbox temporarily failed with CreateProcessWithLogonW 1920;
the same local script passed when executed outside that sandbox.
The domain review workflow, HTTP API and browser interface are implemented.
Validated atomic JSON project import is implemented in the service, API and UI.

Domain checkpoint:
- Transactional item edits and dependency additions create change snapshots
  and distinct per-event impacts; unchanged saves create no new version.
- Review queue groups reasons per item, snapshots explanation paths and blocks
  confirmation until immediate upstream dependencies have been reviewed.
- Explicit impact selection and expected revisions prevent blanket clearing and
  stale saves. Comments, events and resolutions persist in Relate.
- 18 real-store behavior tests cover the domain workflow, including rollback
  after partial writes, explanation limits, two causes and persistent reopen.
- Run `.venv\Scripts\python.exe -m unittest discover -s tests -v`.
- Run `.venv\Scripts\python.exe -m scripts.demo_workflow` for a retained demo
  store and outputs/workflow-demo.json (only written after successful execution).

Web app checkpoint:
- Launch `.venv\Scripts\python.exe -m ripple`, open http://127.0.0.1:8000.
- Persistent default store: data/ripple.rl (ignored); new stores seed a reviewed
  synthetic demo with 13 nodes, 12 links and an independent branding branch.
- --empty skips seeding; --database and --port select a different local project.
- API: workspace, item details/history, edit/create, dependency create, grouped
  reviews, selected-reason confirmation, empty-only demo loading, health.
- IMPORTANT: Relate is thread-affine. API uses a dedicated one-thread executor
  for creation, all operations and closing. Never use the ASGI threadpool for
  individual calls on a connection created elsewhere.
- UI: local Cytoscape asset, node/list/queue selection, edit/create/link forms,
  pending highlights, path tracing, filters, comments/history, stale-draft handling,
  empty/loading/error states and a responsive layout. No CDN needed at runtime.
- Verification: 44 domain/API tests and 20 real Chrome acceptance checks passed.
  Browser report: outputs/ui-verification.json; screenshots: ripple-desktop.png,
  ripple-review.png and ripple-mobile.png under outputs/.
- Browser checks: `.venv\Scripts\python.exe -m scripts.check_browser`.
  Install requirements-dev.txt for tests; installed Chrome/Edge is used on Windows.

JSON import checkpoint:
- Format and example: examples/project.json; strict schema_version 1, items and
  dependencies. UTF-8 (BOM accepted), total at most 1 MiB, 100 items / 300 links.
- Pure parser/validator: ripple/project_io.py. Reject missing/unknown fields,
  wrong types, duplicate JSON keys/IDs/links, invalid IDs, missing endpoints,
  self-links, cycles, nonfinite JSON numbers and excessive nesting.
- preview_import does not write. import_project validates again, requires the
  preview's expected_version and replace=True for nonempty workspaces.
- Successful replacement resets item revisions to 1 and clears old history and
  pending reviews. The UI explicitly states that and requires a checkbox.
- All deletion/insertion/version updates are one Relate transaction. Real-store
  tests inject failure after deletion and partial insertion, verify complete
  rollback including prior review history, then reopen the old store successfully.
- A persisted workspace version changes on create/edit/link/review/import and
  prevents importing over concurrent changes. Unchanged saves preserve the token.
- API: POST /api/import/validate, POST /api/import with
  X-Ripple-Workspace-Version and X-Ripple-Replace, GET /api/import/example.
- UI: Import JSON -> choose file -> read-only preview -> explicit replacement
  confirmation. Failed/cancelled imports retain drafts; network-unknown outcomes
  require refresh rather than claiming rollback. Empty workspaces need no replace.
- is_demo metadata prevents an imported source named pricing from being labelled
  fictional demo data. Browser edge IDs use a prefix reserved from imported IDs.
- Import preview screenshot: outputs/ripple-import-preview.png. Browser report:
  outputs/ui-verification.json; run scripts.check_browser for current check list.

1. Read outputs/relate-verification.json if present: only a successful run creates it.
2. Run `.venv\Scripts\python.exe scripts\verify_relate.py` to verify real Relate.
3. Domain layer completed; use RippleStore from the API. Read README.md for
   method contracts, reason-selection rules and expected_revision requirements.
4. API and graph/review UI completed. See README.md for the browser workflow.
5. Item/link creation and validated atomic JSON import completed.
6. The release materials are in docs/devpost.md and docs/demo-video.md. The
   repository contains an inspectable synthetic Relate snapshot at
   examples/launch-demo.rl and launch instructions in README.md.
7. Publish the GitHub repository with topic relate, record and upload the demo,
   fill in the real links and author details, and submit on Devpost.

## Submission checklist

- Public GitHub repository with topic `relate`; keep it public through results.
- Working Relate integration and inspectable persistent store.
- Setup/run instructions, synthetic data notice, dependency licenses.
- Explain significant AI-assisted development and third-party tools.
- Accessible demo video and accurate project description.
- Verify the submission was sent and all links work.

Optional after core readiness: export, extra scenarios, LLM suggestions, public
hosting. Item search is already included in the UI.
