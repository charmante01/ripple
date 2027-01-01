"""Headless Playwright smoke tests against the built zero-backend static demo."""

from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from playwright.sync_api import expect, sync_playwright

from ripple.project_io import validate_project
from scripts.build_static_demo import build_static_demo

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PATH = ROOT / "examples" / "project.json"


def find_chromium_executable():
    candidates = [
        os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    return next((path for path in candidates if path and Path(path).exists()), None)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return


@contextmanager
def serve_static_dir(directory: Path):
    handler = partial(QuietHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


class DemoBrowserSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp = TemporaryDirectory(prefix="ripple-demo-web-")
        cls.bundle_dir = build_static_demo(Path(cls._temp.name) / "demo-web")
        cls._server_cm = serve_static_dir(cls.bundle_dir)
        cls.base_url = cls._server_cm.__enter__()
        cls._pw = sync_playwright().start()
        executable = find_chromium_executable()
        cls._browser = cls._pw.chromium.launch(
            headless=True,
            **({"executable_path": executable} if executable else {}),
        )

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "_browser"):
            cls._browser.close()
        if hasattr(cls, "_pw"):
            cls._pw.stop()
        if hasattr(cls, "_server_cm"):
            cls._server_cm.__exit__(None, None, None)
        if hasattr(cls, "_temp"):
            cls._temp.cleanup()

    @contextmanager
    def open_context(self, *, viewport=None, reduced_motion="no-preference", init_script=None):
        context = self._browser.new_context(
            viewport=viewport or {"width": 1440, "height": 1050},
            reduced_motion=reduced_motion,
            accept_downloads=True,
        )
        remote_requests = []
        console_errors = []
        page_errors = []

        def local_only(route):
            url = route.request.url
            if url.startswith(self.base_url) or url.startswith("data:") or url.startswith("blob:"):
                route.continue_()
            else:
                remote_requests.append(url)
                route.abort()

        context.route("**/*", local_only)
        page = context.new_page()
        if init_script:
            page.add_init_script(init_script)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        try:
            yield page, console_errors, page_errors, remote_requests
        finally:
            context.close()

    def test_static_demo_end_to_end_workflow_and_reset(self):
        with self.open_context() as (page, console_errors, page_errors, remote_requests):
            page.goto(self.base_url)
            expect(page.locator("#item-count")).to_have_text("13")
            expect(page.locator("#link-count")).to_have_text("12")
            expect(page.locator("#queue-count")).to_have_text("0")
            page.wait_for_function("typeof cy !== 'undefined' && cy.nodes().length === 13 && cy.edges().length === 12")
            expect(page.locator("#reset-demo")).to_be_visible()
            expect(page.locator("#export-project")).to_be_visible()
            expect(page.locator(".local-indicator")).to_contain_text("Saved in this browser")

            # Edit source -> 7 dependent items enter review queue, independent branch untouched.
            page.locator("#item-list [data-select=pricing]").click()
            page.locator("#edit-form textarea").fill(
                "Free tier: 1,000 requests per month.\nPaid plan: $29 per month for 100,000 requests."
            )
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#queue-count")).to_have_text("7")
            expect(page.locator("#review-count")).to_have_text("7")
            expect(page.locator("#item-list [data-select=logo] .review-dot")).to_have_count(0)

            # Verify both a dependent Task (billing) and Decision (provider) receive review reasons.
            page.locator("#review-queue [data-select=billing]").click()
            expect(page.locator("#review-details")).to_contain_text("Pricing & free-tier limits updated")
            expect(page.locator("#confirm-review")).to_be_disabled()
            expect(page.locator(".blocked-note")).to_contain_text("API budget estimate")

            # Inspect blocked dependent decision and trace explanation path on Cytoscape graph.
            page.locator("#review-queue [data-select=provider]").click()
            expect(page.locator("#confirm-review")).to_be_disabled()
            expect(page.locator(".blocked-note")).to_contain_text("Pilot capacity plan")
            expect(page.locator(".blocked-note")).to_contain_text("API budget estimate")
            page.locator(".trace-path").first.click()
            self.assertGreaterEqual(page.evaluate("cy.nodes('.traced').length"), 3)

            # Resolve upstream foundations -> unlocks provider decision.
            for item_id in ("budget", "capacity"):
                page.locator(f"#item-list [data-select={item_id}]").click()
                page.locator("#review-form textarea").fill(f"Reviewed {item_id} against 1,000 request limit.")
                page.locator("#confirm-review").click()
                expect(page.locator(".status-badge")).to_have_text("Up to date")
            expect(page.locator("#queue-count")).to_have_text("5")

            # Resolve provider decision now that its bases are up to date.
            page.locator("#item-list [data-select=provider]").click()
            expect(page.locator("#confirm-review")).to_be_enabled()
            page.locator("#review-form textarea").fill("Confirmed Provider A after reviewing budget and capacity.")
            page.locator("#confirm-review").click()
            expect(page.locator(".status-badge")).to_have_text("Up to date")
            expect(page.locator("#queue-count")).to_have_text("4")

            # Reload preserves browser demo edits and review progress via localStorage.
            page.reload()
            expect(page.locator("#queue-count")).to_have_text("4")
            page.locator("#item-list [data-select=provider]").click()
            page.locator(".history summary").click()
            expect(page.locator("#history-content")).to_contain_text("Confirmed Provider A")

            # Reset demo restores pristine 13-item graph and persists across reload.
            page.locator("#reset-demo").click()
            expect(page.locator("#item-count")).to_have_text("13")
            expect(page.locator("#queue-count")).to_have_text("0")
            page.locator("#item-list [data-select=pricing]").click()
            expect(page.locator("#edit-form textarea")).to_contain_text("10,000 requests per month")
            page.reload()
            expect(page.locator("#queue-count")).to_have_text("0")

            self.assertEqual(console_errors, [])
            self.assertEqual(page_errors, [])
            self.assertEqual(remote_requests, [])

    def test_static_demo_import_validation_and_export_roundtrip(self):
        with self.open_context() as (page, console_errors, page_errors, remote_requests):
            page.goto(self.base_url)
            expect(page.locator("#item-count")).to_have_text("13")

            # Export current demo workspace and validate against Python project_io schema.
            with page.expect_download() as download_info:
                page.locator("#export-project").click()
            exported_path = Path(download_info.value.path())
            exported_data = validate_project(json.loads(exported_path.read_text(encoding="utf-8")))
            self.assertEqual(len(exported_data["items"]), 13)
            self.assertEqual(len(exported_data["dependencies"]), 12)

            # Example download link in the static import dialog resolves to bundled project.json.
            page.locator("#import-project").click()
            example_href = page.locator("#import-dialog a[download]").get_attribute("href")
            self.assertEqual(example_href, "./examples/project.json")
            example_resp = page.request.get(f"{self.base_url}/examples/project.json")
            self.assertEqual(example_resp.status, 200)
            self.assertEqual(example_resp.json(), json.loads(EXAMPLE_PATH.read_text(encoding="utf-8")))

            # Broken, duplicate-key, and cyclic JSON are rejected without altering the workspace.
            page.locator("#import-file").set_input_files({
                "name": "broken.json",
                "mimeType": "application/json",
                "buffer": b'{"broken":',
            })
            expect(page.locator("#import-error")).to_contain_text("Invalid JSON")
            expect(page.locator("#commit-import")).to_be_disabled()

            page.locator("#import-file").set_input_files({
                "name": "dup.json",
                "mimeType": "application/json",
                "buffer": b'{"items":[],"items":[]}',
            })
            expect(page.locator("#import-error")).to_contain_text("Duplicate JSON key")
            expect(page.locator("#commit-import")).to_be_disabled()

            example = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
            cyclic = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
            cyclic["dependencies"].append({"dependent_id": "api-limits", "basis_id": "build-client"})
            page.locator("#import-file").set_input_files({
                "name": "cycle.json",
                "mimeType": "application/json",
                "buffer": json.dumps(cyclic).encode("utf-8"),
            })
            expect(page.locator("#import-error")).to_contain_text("cycle")
            expect(page.locator("#commit-import")).to_be_disabled()
            expect(page.locator("#item-count")).to_have_text("13")

            # Valid examples/project.json imports cleanly after explicit replace confirmation.
            page.locator("#import-file").set_input_files({
                "name": "project.json",
                "mimeType": "application/json",
                "buffer": json.dumps(example).encode("utf-8"),
            })
            expect(page.locator("#import-preview")).to_contain_text("3 items · 2 dependencies")
            expect(page.locator("#commit-import")).to_be_disabled()
            page.locator("#confirm-replace").check()
            expect(page.locator("#commit-import")).to_be_enabled()
            page.locator("#commit-import").click()

            expect(page.locator("#item-count")).to_have_text("3")
            expect(page.locator("#link-count")).to_have_text("2")
            expect(page.locator("#queue-count")).to_have_text("0")
            expect(page.locator("#demo-hint")).to_be_hidden()
            page.wait_for_function("cy.nodes().length === 3 && cy.edges().length === 2")

            # Edit imported source -> 2 items flagged -> export modified project and verify content.
            page.locator("#item-list [data-select='api-limits']").click()
            page.locator("#edit-form textarea").fill("Updated free tier: 2,500 requests per month.")
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#queue-count")).to_have_text("2")

            with page.expect_download() as download_info2:
                page.locator("#export-project").click()
            re_exported = validate_project(json.loads(Path(download_info2.value.path()).read_text(encoding="utf-8")))
            limits_item = next(i for i in re_exported["items"] if i["id"] == "api-limits")
            self.assertEqual(limits_item["content"], "Updated free tier: 2,500 requests per month.")

            # Reset returns to the 13-item launch demo.
            page.locator("#reset-demo").click()
            expect(page.locator("#item-count")).to_have_text("13")
            expect(page.locator("#queue-count")).to_have_text("0")

            self.assertEqual(console_errors, [])
            self.assertEqual(page_errors, [])
            self.assertEqual(remote_requests, [])

    def test_static_demo_in_memory_fallback_when_local_storage_unavailable(self):
        block_storage = """
            Object.defineProperty(window, 'localStorage', {
                configurable: true,
                get() { throw new DOMException('Blocked by privacy settings', 'SecurityError'); }
            });
        """
        with self.open_context(init_script=block_storage) as (page, console_errors, page_errors, remote_requests):
            page.goto(self.base_url)
            expect(page.locator("#item-count")).to_have_text("13")
            expect(page.locator(".local-indicator")).to_contain_text("In-memory demo")

            page.locator("#item-list [data-select=pricing]").click()
            page.locator("#edit-form textarea").fill("1,000 requests per month.")
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#queue-count")).to_have_text("7")

            page.locator("#item-list [data-select=budget]").click()
            page.locator("#review-form textarea").fill("Reviewed in memory.")
            page.locator("#confirm-review").click()
            expect(page.locator("#queue-count")).to_have_text("6")

            page.locator("#reset-demo").click()
            expect(page.locator("#queue-count")).to_have_text("0")

            self.assertEqual(console_errors, [])
            self.assertEqual(page_errors, [])
            self.assertEqual(remote_requests, [])

    def test_static_demo_respects_prefers_reduced_motion_and_mobile_viewport(self):
        track_scroll = """
            window.__scrollBehaviors = [];
            const origScrollIntoView = Element.prototype.scrollIntoView;
            Element.prototype.scrollIntoView = function(arg) {
                window.__scrollBehaviors.push(typeof arg === 'object' && arg ? arg.behavior : arg);
                return origScrollIntoView.apply(this, arguments);
            };
        """
        with self.open_context(reduced_motion="reduce", init_script=track_scroll) as (
            page, console_errors, page_errors, remote_requests
        ):
            page.goto(self.base_url)
            expect(page.locator("#item-count")).to_have_text("13")

            transition_duration = page.evaluate("getComputedStyle(document.querySelector('#new-item')).transitionDuration")
            self.assertEqual(transition_duration, "0s")

            page.locator("#item-list [data-select=pricing]").click()
            page.locator("#edit-form textarea").fill("1,000 requests per month.")
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#queue-count")).to_have_text("7")

            page.locator("#queue-shortcut").click()
            page.locator("#review-queue [data-select=budget]").click()

            behaviors = page.evaluate("window.__scrollBehaviors")
            self.assertGreaterEqual(len(behaviors), 2)
            self.assertNotIn("smooth", behaviors)
            self.assertTrue(all(b == "auto" for b in behaviors), behaviors)

            # Mobile viewport has no horizontal overflow with Export JSON and Reset demo actions.
            page.set_viewport_size({"width": 390, "height": 844})
            page.evaluate("window.scrollTo(0, 0)")
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))

            self.assertEqual(console_errors, [])
            self.assertEqual(page_errors, [])
            self.assertEqual(remote_requests, [])


if __name__ == "__main__":
    unittest.main()
