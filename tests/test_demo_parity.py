"""Parity tests between Python RippleStore and JS browser demo engine, plus static build checks."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright

from ripple import ConflictError, RippleStore, ValidationError
from ripple.demo import ITEMS as DEMO_ITEMS, LINKS as DEMO_LINKS, seed_demo
from ripple.project_io import MAX_IMPORT_BYTES, validate_project

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = ROOT / "examples" / "project.json"
ENGINE_PATH = ROOT / "ripple" / "static" / "demo-engine.js"
BUILD_SCRIPT = ROOT / "scripts" / "build_static_demo.py"


def load_example():
    return json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))


def find_chromium_executable():
    candidates = [
        os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    return next((path for path in candidates if path and Path(path).exists()), None)


def canonicalize_item(item):
    return {
        "id": item["id"],
        "kind": item["kind"],
        "title": item["title"],
        "content": item["content"],
        "revision": item["revision"],
        "status": item.get("status"),
    }


def canonicalize_change(change):
    return {
        "kind": change["kind"],
        "item_id": change["item_id"],
        "old_title": change["old_title"],
        "new_title": change["new_title"],
        "old_content": change["old_content"],
        "new_content": change["new_content"],
        "old_revision": change["old_revision"],
        "new_revision": change["new_revision"],
        "dependency_id": change["dependency_id"],
    }


def canonicalize_queue(queue):
    cards = []
    for card in queue:
        cards.append({
            "item": canonicalize_item(card["item"]),
            "can_confirm": card["can_confirm"],
            "blocked_by": list(card["blocked_by"]),
            "reasons": [
                {
                    "change": canonicalize_change(reason["change"]),
                    "paths": [
                        [{"id": n["id"], "title": n["title"], "kind": n["kind"]} for n in path]
                        for path in reason["paths"]
                    ],
                    "more_paths": reason["more_paths"],
                }
                for reason in card["reasons"]
            ],
        })
    return cards


def canonicalize_snapshot(snapshot):
    return {
        "items": [canonicalize_item(item) for item in snapshot["items"]],
        "dependencies": list(snapshot["dependencies"]),
        "queue": canonicalize_queue(snapshot["queue"]),
        "is_demo": snapshot["is_demo"],
    }


def canonicalize_details(details):
    return {
        "item": canonicalize_item(details["item"]),
        "changes": [canonicalize_change(change) for change in details["changes"]],
        "reviews": [
            {
                "comment": review["comment"],
                "item_revision": review["item_revision"],
                "resolved_count": len(review["impact_ids"]),
            }
            for review in details["reviews"]
        ],
    }


class JSEngineHarness:
    """Runs ripple/static/demo-engine.js inside real headless Chromium."""

    def __init__(self):
        self._pw = sync_playwright().start()
        executable = find_chromium_executable()
        self._browser = self._pw.chromium.launch(
            headless=True,
            **({"executable_path": executable} if executable else {}),
        )
        self._context = self._browser.new_context()
        self._page = self._context.new_page()
        self._page.set_content("<!doctype html><html><body></body></html>")
        self._page.add_script_tag(path=str(ENGINE_PATH))

    def close(self):
        self._browser.close()
        self._pw.stop()

    def eval(self, script, arg=None):
        return self._page.evaluate(script, arg)


class BuildStaticDemoTests(unittest.TestCase):
    def test_build_script_produces_reproducible_self_contained_bundle(self):
        self.assertTrue(BUILD_SCRIPT.exists(), f"Missing build script: {BUILD_SCRIPT}")
        with TemporaryDirectory() as first, TemporaryDirectory() as second:
            out1 = Path(first) / "demo-web"
            out2 = Path(second) / "demo-web"
            for out in (out1, out2):
                completed = subprocess.run(
                    [sys.executable, str(BUILD_SCRIPT), "--output", str(out)],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)

            expected_files = {
                "index.html",
                "examples/project.json",
                "static/app.css",
                "static/app.js",
                "static/demo-engine.js",
                "static/demo-seed.js",
                "static/vendor/cytoscape.min.js",
                "static/vendor/CYTOSCAPE-LICENSE.txt",
            }
            files1 = {p.relative_to(out1).as_posix() for p in out1.rglob("*") if p.is_file()}
            files2 = {p.relative_to(out2).as_posix() for p in out2.rglob("*") if p.is_file()}
            self.assertEqual(files1, expected_files)
            self.assertEqual(files2, expected_files)

            # Byte-for-byte deterministic build across runs.
            for rel in sorted(expected_files):
                self.assertEqual((out1 / rel).read_bytes(), (out2 / rel).read_bytes(), rel)

            # Shared UI sources are reused directly without maintaining divergent copies.
            self.assertEqual((out1 / "static/app.css").read_bytes(), (ROOT / "ripple/static/app.css").read_bytes())
            self.assertEqual((out1 / "static/app.js").read_bytes(), (ROOT / "ripple/static/app.js").read_bytes())
            self.assertEqual((out1 / "examples/project.json").read_bytes(), EXAMPLE_PATH.read_bytes())

            # Built index.html uses relative static/example paths and loads demo scripts before app.js.
            html = (out1 / "index.html").read_text(encoding="utf-8")
            self.assertNotIn('href="/static/', html)
            self.assertNotIn('src="/static/', html)
            self.assertNotIn('href="/api/import/example"', html)
            self.assertIn('./static/app.css', html)
            self.assertIn('./examples/project.json', html)
            self.assertLess(html.index('./static/demo-seed.js'), html.index('./static/demo-engine.js'))
            self.assertLess(html.index('./static/demo-engine.js'), html.index('./static/app.js'))

    def test_build_script_uses_stdlib_only_without_importing_relate(self):
        # Simulate a clean static build host (like Netlify) without relate/fastapi installed.
        with TemporaryDirectory() as temp:
            out = Path(temp) / "demo-web"
            runner = (
                "import builtins, runpy, sys\n"
                "real_import = builtins.__import__\n"
                "def guarded(name, *a, **kw):\n"
                "    if name.split('.')[0] in {'relate', 'fastapi', 'uvicorn', 'pydantic'}:\n"
                "        raise ModuleNotFoundError(name)\n"
                "    return real_import(name, *a, **kw)\n"
                "builtins.__import__ = guarded\n"
                f"sys.argv = [{str(BUILD_SCRIPT)!r}, '--output', {str(out)!r}]\n"
                f"runpy.run_path({str(BUILD_SCRIPT)!r}, run_name='__main__')\n"
            )
            completed = subprocess.run(
                [sys.executable, "-c", runner],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)
            self.assertTrue((out / "index.html").is_file())


class DemoParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ENGINE_PATH.exists():
            raise AssertionError(f"Missing JS demo engine: {ENGINE_PATH}")
        cls.js = JSEngineHarness()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "js"):
            cls.js.close()

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.py_store = RippleStore(Path(self.temp.name) / "parity.rl")
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.py_store.close)
        seed_payload = {
            "items": [
                {"id": item_id, "kind": kind, "title": title, "content": content}
                for item_id, kind, title, content in DEMO_ITEMS
            ],
            "dependencies": [
                {"dependent_id": dep, "basis_id": basis}
                for dep, basis in DEMO_LINKS
            ],
        }
        self.js.eval(
            """(seed) => {
                window.__store = window.RippleDemoEngine.createDemoStore({
                    seed,
                    storage: window.RippleDemoEngine.createMemoryStorage(),
                    autoSeed: false,
                });
            }""",
            seed_payload,
        )

    def assert_parity(self, item_ids=None):
        py_snap = canonicalize_snapshot(self.py_store.workspace_snapshot())
        js_snap = canonicalize_snapshot(self.js.eval("() => window.__store.workspaceSnapshot()"))
        self.assertEqual(js_snap, py_snap)
        ids = item_ids if item_ids is not None else [item["id"] for item in py_snap["items"]]
        for item_id in ids:
            py_detail = canonicalize_details(self.py_store.item_details(item_id))
            js_detail = canonicalize_details(self.js.eval("(id) => window.__store.itemDetails(id)", item_id))
            self.assertEqual(js_detail, py_detail, f"Mismatch on item_details({item_id!r})")

    def test_examples_project_json_mutations_match_python_store_identically(self):
        project = load_example()

        # Import examples/project.json into both stores.
        py_preview = self.py_store.preview_import(project)
        js_preview = self.js.eval("(p) => window.__store.previewImport(p)", project)
        self.assertEqual(
            {k: v for k, v in js_preview.items() if k != "workspace_version"},
            {k: v for k, v in py_preview.items() if k != "workspace_version"},
        )
        self.py_store.import_project(project, expected_version=py_preview["workspace_version"], replace=False)
        self.js.eval(
            "({p, v}) => window.__store.importProject(p, {expectedVersion: v, replace: false})",
            {"p": project, "v": js_preview["workspace_version"]},
        )
        self.assert_parity()

        # 1. Source edit propagates to both provider-choice and build-client.
        py_res = self.py_store.update_item("api-limits", content="Free tier reduced to 1,000 requests/month.", expected_revision=1)
        js_res = self.js.eval(
            "() => window.__store.updateItem('api-limits', {content: 'Free tier reduced to 1,000 requests/month.', expectedRevision: 1})"
        )
        self.assertEqual(js_res["affected_ids"], py_res["affected_ids"])
        self.assertEqual(js_res["affected_ids"], ["build-client", "provider-choice"])
        self.assert_parity()

        # 2. No-op save creates no change and does not bump workspace_version.
        py_ver_before = self.py_store.workspace_snapshot()["workspace_version"]
        js_ver_before = self.js.eval("() => window.__store.workspaceSnapshot().workspace_version")
        py_noop = self.py_store.update_item("api-limits", content="Free tier reduced to 1,000 requests/month.", expected_revision=2)
        js_noop = self.js.eval(
            "() => window.__store.updateItem('api-limits', {content: 'Free tier reduced to 1,000 requests/month.', expectedRevision: 2})"
        )
        self.assertIsNone(py_noop["change"])
        self.assertIsNone(js_noop["change"])
        self.assertEqual(self.py_store.workspace_snapshot()["workspace_version"], py_ver_before)
        self.assertEqual(self.js.eval("() => window.__store.workspaceSnapshot().workspace_version"), js_ver_before)

        # 3. Blocked downstream review is rejected in both stores.
        py_blocked_card = next(c for c in self.py_store.review_queue() if c["item"]["id"] == "build-client")
        with self.assertRaises(ConflictError):
            self.py_store.confirm_review(
                "build-client",
                [r["impact_id"] for r in py_blocked_card["reasons"]],
                comment="Too early",
                expected_revision=1,
            )
        js_blocked_err = self.js.eval(
            """() => {
                const card = window.__store.reviewQueue().find(c => c.item.id === 'build-client');
                try {
                    window.__store.confirmReview('build-client', card.reasons.map(r => r.impact_id), {comment: 'Too early', expectedRevision: 1});
                    return null;
                } catch (e) { return {code: e.code, status: e.status}; }
            }"""
        )
        self.assertEqual(js_blocked_err, {"code": "conflict", "status": 409})

        # 4. Confirm provider-choice, then rename & edit provider-choice to verify path snapshot immutability + multi-reason queue.
        py_p_card = next(c for c in self.py_store.review_queue() if c["item"]["id"] == "provider-choice")
        self.py_store.confirm_review("provider-choice", [r["impact_id"] for r in py_p_card["reasons"]], comment="Checked limits", expected_revision=1)
        self.js.eval(
            """() => {
                const card = window.__store.reviewQueue().find(c => c.item.id === 'provider-choice');
                window.__store.confirmReview('provider-choice', card.reasons.map(r => r.impact_id), {comment: 'Checked limits', expectedRevision: 1});
            }"""
        )
        self.assert_parity()

        self.py_store.update_item("provider-choice", title="Switch to paid tier", content="Upgrade to paid plan.", expected_revision=1)
        self.js.eval(
            "() => window.__store.updateItem('provider-choice', {title: 'Switch to paid tier', content: 'Upgrade to paid plan.', expectedRevision: 1})"
        )
        self.assert_parity()

        # Verify first reason's path snapshot retained the OLD title while second reason has the NEW title.
        js_build_reasons = self.js.eval("() => window.__store.reviewQueue().find(c => c.item.id === 'build-client').reasons")
        self.assertEqual(len(js_build_reasons), 2)
        self.assertEqual(js_build_reasons[0]["paths"][0][1]["title"], "Choose the pilot provider")
        self.assertEqual(js_build_reasons[1]["paths"][0][1]["title"], "Switch to paid tier")

        # 5. Partial confirmation of first reason on build-client leaves second reason open.
        py_b_card = next(c for c in self.py_store.review_queue() if c["item"]["id"] == "build-client")
        self.py_store.confirm_review("build-client", [py_b_card["reasons"][0]["impact_id"]], comment="Reviewed first reason", expected_revision=1)
        self.js.eval(
            """() => {
                const card = window.__store.reviewQueue().find(c => c.item.id === 'build-client');
                window.__store.confirmReview('build-client', [card.reasons[0].impact_id], {comment: 'Reviewed first reason', expectedRevision: 1});
            }"""
        )
        self.assert_parity()

        # 6. Add a new source item and dependency onto provider-choice -> impacts provider-choice and build-client.
        self.py_store.create_item("Source", "Legal terms", "Commercial pilots require paid plan.", item_id="legal-terms")
        self.js.eval("() => window.__store.createItem('Source', 'Legal terms', 'Commercial pilots require paid plan.', {itemId: 'legal-terms'})")
        py_dep = self.py_store.add_dependency("provider-choice", "legal-terms", expected_revision=2)
        js_dep = self.js.eval("() => window.__store.addDependency('provider-choice', 'legal-terms', {expectedRevision: 2})")
        self.assertEqual(js_dep["affected_ids"], py_dep["affected_ids"])
        self.assert_parity()

        # 7. Drain remaining queue in deterministic order and verify full change & review history parity.
        while queue := self.py_store.review_queue():
            ready = next(c for c in queue if c["can_confirm"])
            target_id = ready["item"]["id"]
            self.py_store.confirm_review(
                target_id,
                [r["impact_id"] for r in ready["reasons"]],
                comment=f"Final review for {target_id}",
                expected_revision=ready["item"]["revision"],
            )
            self.js.eval(
                """({id, comment}) => {
                    const card = window.__store.reviewQueue().find(c => c.item.id === id);
                    window.__store.confirmReview(id, card.reasons.map(r => r.impact_id), {comment, expectedRevision: card.item.revision});
                }""",
                {"id": target_id, "comment": f"Final review for {target_id}"},
            )
            self.assert_parity()

        # 8. Exported JSON validates in Python and matches current graph.
        exported = self.js.eval("() => window.__store.exportProject()")
        validated = validate_project(exported)
        self.assertEqual(len(validated["items"]), 4)
        self.assertEqual(len(validated["dependencies"]), 3)

    def test_four_path_cap_and_launch_demo_parity(self):
        # Build 4 parallel paths to verify exact path ordering and more_paths=True cap.
        for item_id, kind in [("source", "Source"), ("task", "Task"), ("independent", "Task")]:
            self.py_store.create_item(kind, item_id.title(), f"Content {item_id}", item_id=item_id)
            self.js.eval(
                "({id, kind}) => window.__store.createItem(kind, id[0].toUpperCase() + id.slice(1), 'Content ' + id, {itemId: id})",
                {"id": item_id, "kind": kind},
            )
        for idx in range(4):
            mid = f"assumption-{idx}"
            self.py_store.create_item("Assumption", mid.title(), f"Content {mid}", item_id=mid)
            self.js.eval(
                "({id}) => window.__store.createItem('Assumption', id[0].toUpperCase() + id.slice(1), 'Content ' + id, {itemId: id})",
                {"id": mid},
            )
            self.py_store.add_dependency(mid, "source", expected_revision=1)
            self.js.eval("(id) => window.__store.addDependency(id, 'source', {expectedRevision: 1})", mid)
            task_rev = self.py_store.get_item("task")["revision"]
            self.py_store.add_dependency("task", mid, expected_revision=task_rev)
            self.js.eval("({id, rev}) => window.__store.addDependency('task', id, {expectedRevision: rev})", {"id": mid, "rev": task_rev})

        # Drain setup reviews.
        while queue := self.py_store.review_queue():
            ready = next(c for c in queue if c["can_confirm"])
            tid = ready["item"]["id"]
            self.py_store.confirm_review(tid, [r["impact_id"] for r in ready["reasons"]], comment="Setup", expected_revision=ready["item"]["revision"])
            self.js.eval(
                """(id) => {
                    const card = window.__store.reviewQueue().find(c => c.item.id === id);
                    window.__store.confirmReview(id, card.reasons.map(r => r.impact_id), {comment: 'Setup', expectedRevision: card.item.revision});
                }""",
                tid,
            )

        self.py_store.update_item("source", content="Changed root", expected_revision=1)
        self.js.eval("() => window.__store.updateItem('source', {content: 'Changed root', expectedRevision: 1})")
        self.assert_parity()

        task_reason = self.js.eval("() => window.__store.reviewQueue().find(c => c.item.id === 'task').reasons[0]")
        self.assertEqual(len(task_reason["paths"]), 3)
        self.assertTrue(task_reason["more_paths"])

        # Also check full 13-item launch demo propagation parity.
        py_demo_temp = TemporaryDirectory()
        self.addCleanup(py_demo_temp.cleanup)
        py_demo = RippleStore(Path(py_demo_temp.name) / "demo.rl")
        self.addCleanup(py_demo.close)
        seed_demo(py_demo)
        self.js.eval("() => window.__store.resetDemo()")

        self.assertEqual(
            canonicalize_snapshot(self.js.eval("() => window.__store.workspaceSnapshot()")),
            canonicalize_snapshot(py_demo.workspace_snapshot()),
        )
        py_demo.update_item("pricing", content="Free tier: 1,000 requests per month.", expected_revision=1)
        self.js.eval("() => window.__store.updateItem('pricing', {content: 'Free tier: 1,000 requests per month.', expectedRevision: 1})")
        self.assertEqual(
            canonicalize_snapshot(self.js.eval("() => window.__store.workspaceSnapshot()")),
            canonicalize_snapshot(py_demo.workspace_snapshot()),
        )

    def test_js_parser_and_validator_reject_broken_and_malicious_json(self):
        self.js.eval("() => window.__store.resetDemo()")
        before = self.js.eval("() => window.__store.workspaceSnapshot()")

        raw_cases = [
            ('{"broken":', 422),
            ("", 422),
            ('{"items":[],"items":[]}', 422),
            ('{"schema_version":1,"items":[{"id":"a","id":"b"}],"dependencies":[]}', 422),
            ('{"value":NaN}', 422),
            ('{"value":Infinity}', 422),
            ("[" * 70 + "]" * 70, 422),
            (" " * (MAX_IMPORT_BYTES + 1), 413),
        ]
        for raw, expected_status in raw_cases:
            with self.subTest(raw=raw[:60]):
                err = self.js.eval(
                    """(raw) => {
                        try {
                            const parsed = window.RippleDemoEngine.parseProject(raw);
                            window.RippleDemoEngine.validateProject(parsed);
                            return null;
                        } catch (e) {
                            return {status: e.status, code: e.code, message: e.message};
                        }
                    }""",
                    raw,
                )
                self.assertIsNotNone(err)
                self.assertEqual(err["status"], expected_status, err)

        invalid_objects = [None, [], {}, {"schema_version": 1, "items": [], "dependencies": []}]
        def mutated(fn):
            d = load_example()
            fn(d)
            invalid_objects.append(d)

        mutated(lambda d: d.update(schema_version=True))
        mutated(lambda d: d.update(schema_version="1"))
        mutated(lambda d: d.update(schema_version=2))
        mutated(lambda d: d.update(extra="nope"))
        mutated(lambda d: d["items"].append(deepcopy(d["items"][0])))
        mutated(lambda d: d["items"][0].pop("content"))
        mutated(lambda d: d["items"][0].update(title="   "))
        mutated(lambda d: d["items"][0].update(id="bad/id"))
        mutated(lambda d: d["items"][0].update(id="__reserved"))
        mutated(lambda d: d["items"][0].update(kind="Other"))
        mutated(lambda d: d["dependencies"][0].update(basis_id="missing"))
        mutated(lambda d: d["dependencies"][0].update(basis_id="provider-choice"))
        mutated(lambda d: d["dependencies"].append(deepcopy(d["dependencies"][0])))
        mutated(lambda d: d["dependencies"].append({"dependent_id": "api-limits", "basis_id": "build-client"}))

        for obj in invalid_objects:
            with self.subTest(obj=repr(obj)[:120]):
                err = self.js.eval(
                    """(obj) => {
                        try {
                            window.__store.previewImport(obj);
                            return null;
                        } catch (e) {
                            return {status: e.status, code: e.code};
                        }
                    }""",
                    obj,
                )
                self.assertEqual(err, {"status": 422, "code": "validation_error"})

        self.assertEqual(self.js.eval("() => window.__store.workspaceSnapshot()"), before)

    def test_storage_fallback_on_throwing_and_corrupted_local_storage(self):
        result = self.js.eval(
            """() => {
                const seed = {
                    items: [{id: 'src', kind: 'Source', title: 'Src', content: 'v1'},
                            {id: 'dec', kind: 'Decision', title: 'Dec', content: 'd1'}],
                    dependencies: [{dependent_id: 'dec', basis_id: 'src'}],
                };
                // 1. Storage getter throws SecurityError.
                const throwingAdapter = window.RippleDemoEngine.createBrowserStorage('test-key', () => {
                    throw new DOMException('Blocked', 'SecurityError');
                });
                const store1 = window.RippleDemoEngine.createDemoStore({seed, storage: throwingAdapter});
                store1.updateItem('src', {content: 'v2', expectedRevision: 1});
                const mode1 = throwingAdapter.mode;
                const queueLen1 = store1.reviewQueue().length;

                // 2. Storage throws QuotaExceededError on setItem after initial read.
                const quotaBackend = {
                    getItem() { return null; },
                    setItem() { throw new DOMException('Full', 'QuotaExceededError'); },
                    removeItem() {},
                };
                const quotaAdapter = window.RippleDemoEngine.createBrowserStorage('test-key', () => quotaBackend);
                const store2 = window.RippleDemoEngine.createDemoStore({seed, storage: quotaAdapter});
                store2.updateItem('src', {content: 'v2', expectedRevision: 1});
                const mode2 = quotaAdapter.mode;
                const queueLen2 = store2.reviewQueue().length;

                // 3. Corrupted persisted JSON recovers cleanly to demo seed.
                let saved = '{corrupted';
                const corruptBackend = {
                    getItem() { return saved; },
                    setItem(_k, v) { saved = v; },
                    removeItem() { saved = null; },
                };
                const corruptAdapter = window.RippleDemoEngine.createBrowserStorage('test-key', () => corruptBackend);
                const store3 = window.RippleDemoEngine.createDemoStore({seed, storage: corruptAdapter});
                const items3 = store3.listItems().length;

                return {mode1, queueLen1, mode2, queueLen2, items3};
            }"""
        )
        self.assertEqual(result, {
            "mode1": "memory",
            "queueLen1": 1,
            "mode2": "memory",
            "queueLen2": 1,
            "items3": 2,
        })


if __name__ == "__main__":
    unittest.main()
