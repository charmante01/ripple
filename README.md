# Ripple

When information changes, know which decisions need a second look.

Ripple stores sources, assumptions, decisions and tasks in an
embedded Relate graph. Editing information opens review reasons for dependent
items, with an explanation of how they depend on the changed information.
The local web app includes an interactive dependency graph, editable item cards,
and a review queue with individual reasons and explanation paths. No API key is
needed. Import your own graph from a validated JSON file, with a preview and
explicit confirmation before replacing existing data.

![Ripple workspace showing 7 affected items in the review queue and a highlighted dependency path after changing the free-tier limit](docs/screenshots/ripple-review.png)

*Captured from the local demo workspace after changing **Pricing & free-tier limits** from 10,000 to 1,000 requests/month and tracing why **Use Provider A** needs review.*

## Run the app

Requires Python 3.12 for the tested configuration (Windows, `relate-db==1.6.0`).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m ripple
```

Open [Ripple](http://127.0.0.1:8000). On Windows, use `py -3.12 -m venv .venv`
if Python is available through the Windows launcher. On macOS or Linux, use
the corresponding shell commands:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m ripple
```

The clean clone was verified on Windows with Python 3.12.16. The app runs
locally in a browser after Python dependencies are installed. Runtime assets
are bundled, and the app does not require an external database or API key.

The default store is `data/ripple.rl`, retained between runs. On the first run
an empty store receives a synthetic, reviewed example with 13 items and 12 links.
Starting the server never replaces existing data. For a separate project or port:

```powershell
.\.venv\Scripts\python.exe -m ripple --database data/my-project.rl --port 8001 --empty
```

`--empty` skips automatic demo creation. An empty UI offers a load-example button;
the API refuses to load it over existing items. Run one server per project file.
The server binds only to 127.0.0.1, with one application worker.

## Interactive browser demo (zero-backend / Netlify)

Ripple also includes a zero-backend static browser demo that runs entirely in
the browser without a local Python or Relate process. It reuses the exact same
UI (`ripple/static/index.html`, `app.css`, `app.js`, and local `Cytoscape.js`)
paired with a client-side graph engine (`ripple/static/demo-engine.js`) that
mirrors `ripple/store.py` and `ripple/project_io.py`: dependency path tracing,
review reasons and blocking rules, card editing, validated JSON import/export,
and a **Reset demo** button. State is stored in `localStorage` with an automatic
in-memory fallback when browser storage is unavailable, respects
`prefers-reduced-motion`, and makes zero external network requests.

### Build and preview locally

Building the static bundle uses only the Python 3 standard library (no `pip
install` required):

```powershell
python scripts/build_static_demo.py
python -m http.server 8080 --directory demo-web
```

On macOS or Linux:

```sh
python3 scripts/build_static_demo.py
python3 -m http.server 8080 --directory demo-web
```

Then open `http://127.0.0.1:8080`. The generated `demo-web/` directory is
reproducible and gitignored.

### Deploy to Netlify

The repository includes [`netlify.toml`](netlify.toml) configured to build and
publish `demo-web`:

```toml
[build]
  command = "python3 scripts/build_static_demo.py"
  publish = "demo-web"
```

- **Git continuous deployment:** connect the repository in Netlify. Netlify
  reads `netlify.toml`, runs `python3 scripts/build_static_demo.py`, and
  publishes `demo-web` automatically without installing Python backend packages.
- **Manual / CLI deploy:** build locally with `python3 scripts/build_static_demo.py`,
  then run `netlify deploy --prod --dir=demo-web` (or upload `demo-web/` via
  Netlify Drop).

## Where the data lives

[`examples/launch-demo.rl`](examples/launch-demo.rl) is the persistent Relate
snapshot included for inspection. It contains 13 fictional items and 12
dependencies with an empty review queue. To try that exact snapshot, copy it
first so your edits do not modify the version in the repository:

```powershell
New-Item -ItemType Directory -Path data -Force | Out-Null
Copy-Item examples/launch-demo.rl data/judge-demo.rl -ErrorAction Stop -Confirm
.\.venv\Scripts\python.exe -m ripple --database data/judge-demo.rl
```

Use a new destination filename if you already have a working copy. Standard
startup builds the same demo graph in `data/ripple.rl` when that store is empty.

## Try the main workflow

1. Select **Pricing & free-tier limits** and change the free-tier limit to 1,000.
2. Save. Seven dependent items enter the review queue; the independent product
   identity and landing-page tasks remain up to date.
3. Select a queued item. See before/after information and click an explanation
   path to highlight the chain in the graph. Arrows point from dependent to basis.
4. Review the budget and capacity foundations first. Add comments and confirm
   selected reasons; the provider decision then becomes available to review.
5. Make a second source change to see multiple reasons on one item. Uncheck a
   reason before confirming: it stays open. Refresh or restart to verify persistence.

Use **New item** to add content and **Add a dependency** in an item's detail card
to connect it. The graph supports pan, zoom, fit, and a review-context filter.
Selecting either a graph node or a list/queue row opens the same item. Titles and
content are rendered as text. All scripts/styles, including Cytoscape, are local.

## Import and export a JSON project

Click **Import JSON**, select a UTF-8 `.json` file, inspect the validation preview,
and click **Import project**. Use **Download an example** inside the dialog or
start from [`examples/project.json`](examples/project.json). Click **Export JSON**
to download the current workspace graph in the same `schema_version: 1` format.

The root object has exactly these fields:

| Field | Required value |
| --- | --- |
| `schema_version` | Integer `1` |
| `items` | Array of 1–100 item objects |
| `dependencies` | Array of 0–300 dependency objects |

Each item contains exactly `id`, `kind`, `title`, `content`. IDs must be unique,
1–100 ASCII letters/digits/underscores/hyphens, starting with a letter or digit.
Kinds are `Source`, `Assumption`, `Decision`, `Task`. Titles are nonblank text
up to 200 characters; content is nonblank text up to 20,000 characters.
Unicode titles/content are supported. Each dependency has exactly `dependent_id`
and `basis_id`; both must exist in the same file. Direction is dependent → basis.

Files are limited to 1 MiB (1,048,576 UTF-8 bytes) in total, even when individual
field/count limits would allow more. Unknown/missing fields, duplicate JSON keys,
duplicate IDs or links, nonexistent endpoints, self-links and cycles are rejected.
JSON constants such as NaN/Infinity and nesting beyond 64 levels are rejected too.

Checking a file never changes the project or discards an unsaved draft. A valid
preview reports item/link counts and what will be replaced. A nonempty workspace
requires checking an explicit replacement checkbox; cancelling leaves it intact.
**A successful replacement removes the old graph and its change/review history.**
The import supplies a new baseline with revisions at 1 and an empty review queue;
it is not a history backup or merge format. To keep the old project separately,
launch a different `--database ... --empty` file before importing.

The server validates the full file again before writing. Removing the old graph,
writing all new items/links and updating the workspace version are one Relate
transaction. A validation or write failure retains the previous graph, history,
review queue and workspace version. The preview token becomes stale on content,
dependency, item or review changes: recheck and reconfirm before trying again.
If a network error hides the outcome of a valid import, the UI asks you to
refresh before retrying; it does not claim the operation was rolled back.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m scripts.check_browser
.\.venv\Scripts\python.exe -m scripts.demo_workflow
```

The browser check and Playwright test suites (`tests/test_demo_parity.py`,
`tests/test_demo_browser.py`, and `scripts/check_browser.py`) use installed
Chrome/Edge on Windows. Elsewhere install a browser with
`.venv\Scripts\python.exe -m playwright install chromium` (or
`.venv/bin/python -m playwright install chromium`) first, or set
`PLAYWRIGHT_CHROMIUM_EXECUTABLE` to a compatible browser executable.
`pytest -v` runs the Python Relate store/API/import tests together with the
Python-vs-JS propagation parity tests and headless browser smoke tests of the
built static demo. `scripts.check_browser` edits temporary stores, checks
desktop/mobile flows, and retains screenshots and `outputs/ui-verification.json`.
Both browser suites block external requests to verify that the app's runtime
assets are self-contained.

The standalone domain demonstration writes `outputs/workflow-demo.json` and a fresh
`outputs/workflow-<id>.rl` store on each run. Existing stores are never replaced.
Data is synthetic, not documentation of an actual API provider. No API key is needed.

## Local HTTP API

Interactive API reference: http://127.0.0.1:8000/docs.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/workspace` | Consistent items, dependencies and review queue |
| GET | `/api/items/{id}` | Item plus change and review history |
| POST | `/api/items` | Create an item: kind, title, content |
| PATCH | `/api/items/{id}` | Update title/content with expected_revision |
| POST | `/api/dependencies` | dependent_id, basis_id, expected_revision |
| GET | `/api/reviews` | Grouped pending reasons and readiness |
| POST | `/api/items/{id}/reviews` | impact_ids, comment, expected_revision |
| POST | `/api/demo` | Seed only an empty workspace |
| GET | `/api/import/example` | Download a valid example JSON file |
| POST | `/api/import/validate` | Validate raw project JSON; return counts and workspace_version |
| POST | `/api/import` | Atomically import raw project JSON with confirmation headers |
| GET | `/api/health` | Process health |

Request schemas reject unknown fields and non-integer revision values. Errors
use `{ "error": { "code": "...", "message": "..." } }`: 404 for missing
items, 409 for conflicts, 413 for an oversized import, and 422 for invalid input.
Unexpected errors return a generic 500; internal diagnostics stay in server logs.
The UI preserves a failed save's draft and offers an explicit reload.

For imports, send the project itself as the JSON request body (not multipart or
an envelope). First call `/api/import/validate`. Send its `workspace_version` as
`X-Ripple-Workspace-Version` to `/api/import`, plus `X-Ripple-Replace: true` when
replacing a nonempty workspace. Replayed/stale tokens return 409 without writes.
`GET /api/workspace` also returns `workspace_version` and `is_demo`. The UI sends
the workspace version on other writes too, so an old tab cannot overwrite an
imported item that happens to reuse an old ID and revision. API clients may use
that header on item creation/edits, dependency creation and review confirmation.

Relate connections are thread-affine. The API opens, queries and closes its one
connection on a dedicated single-thread executor. HTTP handling remains on the
ASGI event loop; database operations are serialized on that worker.

## How it uses Relate

- Mode: a persistent single-file `.rl` store.
- Why: one local project is portable and can be reopened and inspected.
- Graph: `Item -[:DEPENDS_ON]-> Item`, with Source, Assumption, Decision and Task kinds.
- History: `Change -[:CHANGED]-> Item`, `Impact -[:AFFECTS]-> Item`,
  `Impact -[:CAUSED_BY]-> Change`, `Review -[:REVIEWS]-> Item`,
  `Review -[:RESOLVES]-> Impact`.
- Relate queries find each breadth-first layer of dependents. This avoids
  enumerating every possible path when identifying all affected items.
- Item edits, change snapshots and generated impacts commit in one transaction.
  Review comments and the selected reason resolutions likewise commit atomically.
- JSON files supply import baselines and demonstration reports. Relate remains
  the application's owning data store; workspace metadata holds the version token.

## Domain service example

```python
from ripple import RippleStore

with RippleStore("my-project.rl") as store:
    source = store.create_item("Source", "API limits", "10000 requests", item_id="limits")
    decision = store.create_item("Decision", "Choose provider", "Use Provider A", item_id="vendor")
    store.add_dependency("vendor", "limits", expected_revision=decision["revision"])
    # Adding a dependency itself opens a review: it changes the decision's basis.
    card = store.review_queue()[0]
    store.confirm_review(
        "vendor", [reason["impact_id"] for reason in card["reasons"]],
        comment="Initial choice checked against the limits",
        expected_revision=card["item"]["revision"],
    )
    store.update_item("limits", content="1000 requests", expected_revision=source["revision"])
    print(store.review_queue())
```

Run the example against a new file: item IDs must be unique. `create_item`,
`get_item`, `list_items`, `update_item`, `add_dependency`, `list_dependencies`,
`review_queue`, `confirm_review`, `change_history`, `review_history`,
`workspace_snapshot`, `item_details`, `preview_import` and `import_project` return
ordinary Python dictionaries/lists. Direct imports require `expected_version`
from a preview and `replace=True` to replace a nonempty store.

## Behavior contract

- `needs_review` means affected information needs a human check, not that a
  decision has been proved wrong. Status is derived from unresolved impacts.
- Exact unchanged saves create no event or revision. A title edit counts as a
  change too; Ripple performs no semantic comparison of the text.
- Each event creates at most one impact per affected item, even with multiple paths.
  A card groups those impacts; it is not a single global reviewed flag.
- Each reason carries immutable old/new content and revision snapshots, up to
  three explanation paths with names at the time of the change, and a flag
  indicating that additional paths exist. Paths run from dependent to basis.
- Dependency-add events include `dependency_id` and affect the dependent itself
  as well as its descendants. The dependent's own explanation path has one item;
  the event records which new basis caused the review.
- Confirmation requires explicit unique impact IDs, a nonblank comment, and the
  item revision the reviewer saw. It never silently confirms unseen new reasons.
- Any pending review on an immediate dependency blocks confirmation. The queue
  returns `blocked_by` IDs and `can_confirm`, with ready cards first.
- Updating an affected item does not automatically confirm its existing reasons;
  it does open reasons on its dependents. Confirm after reviewing the new content.
- Repeating a source change creates fresh reasons, including for previously
  reviewed items. Reviewed reasons and comments remain in the history.
- Stale revisions raise `ConflictError`; invalid input/cycles/duplicates raise
  `ValidationError`; unknown items raise `NotFoundError`.
- Limits: 100 items, 300 dependencies, titles 200 characters, content 20000,
  comments 4000. Self-dependencies and cycles are rejected.
- One local project/user and one `RippleStore` per open file. Operations on that
  service are serialized; this is not a multi-user collaboration protocol.
- Use a domain service on the thread where it was opened. The API handles this
  through its dedicated database worker.

There is no delete operation, automatic website monitoring, semantic extraction,
or AI decision-making in this layer. Source URLs are not a field in import
schema version 1. See [`docs/HANDOFF.md`](docs/HANDOFF.md) for the continuation and submission checklist.

## Third-party browser assets

`ripple/static/vendor/cytoscape.min.js` is Cytoscape.js 3.33.1, used under its MIT
license included in `CYTOSCAPE-LICENSE.txt`. Source distribution:
https://cdn.jsdelivr.net/npm/cytoscape@3.33.1/dist/cytoscape.min.js.
The application does not fetch this CDN at runtime. Other runtime dependencies
are listed in `requirements.txt`; development tools are in `requirements-dev.txt`.

Ripple's source is available under the [MIT License](LICENSE). Dependencies
retain their own licenses. OpenAI Codex assisted with planning, implementation,
tests and documentation. Ripple's graph queries and review workflow run locally
without calling any AI service.
