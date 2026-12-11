"""Real browser acceptance checks. Run: python -m scripts.check_browser.

Uses installed Chrome/Edge on Windows, or Playwright's Chromium elsewhere.
Only temporary projects are edited; screenshots and a report go to outputs/.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
from threading import Thread
import time

from playwright.sync_api import expect, sync_playwright
import uvicorn

from ripple.api import create_app

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs"


@contextmanager
def serve(database, *, demo=True):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(database, demo=demo), log_level="warning"))
    thread = Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("Test server could not start")
            time.sleep(.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        listener.close()


def run():
    OUT.mkdir(exist_ok=True)
    checks, page_errors, remote_requests = [], [], []
    candidates = [os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE", ""),
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
    executable = next((path for path in candidates if path and Path(path).exists()), None)
    with TemporaryDirectory(prefix="ui-test-", dir=OUT) as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **({"executable_path": executable} if executable else {}))
        context = browser.new_context(viewport={"width": 1440, "height": 1050}, reduced_motion="reduce")

        def local_only(route):
            if route.request.url.startswith("http://127.0.0.1:"):
                route.continue_()
            else:
                remote_requests.append(route.request.url)
                route.abort()

        context.route("**/*", local_only)
        page = context.new_page()
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        with serve(Path(temp) / "project.rl") as base:
            page.goto(base)
            expect(page.locator("#item-count")).to_have_text("13")
            page.wait_for_function("typeof cy !== 'undefined' && cy.nodes().length === 13")
            expect(page.locator("#queue-count")).to_have_text("0")
            page.screenshot(path=str(OUT / "ripple-desktop.png"), full_page=True)
            checks.append("first_run_and_local_graph_assets")

            position = page.evaluate("cy.getElementById('budget').renderedPosition()")
            page.locator("#graph").click(position=position)
            expect(page.locator(".detail-heading h2")).to_have_text("API budget estimate")
            checks.append("graph_node_selects_item_details")

            page.locator("#item-list [data-select=pricing]").click()
            page.locator("#edit-form textarea").fill("Free tier: 1,000 requests per month.\nPaid plan: $29 per month for 100,000 requests.")
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#queue-count")).to_have_text("7")
            expect(page.locator("#item-list [data-select=logo] .review-dot")).to_have_count(0)
            page.locator("#show-affected").click()
            assert page.evaluate("cy.getElementById('logo').length") == 0
            page.locator("#show-all").click()
            checks.append("source_edit_updates_queue_and_preserves_independent_branch")

            page.locator("#review-queue [data-select=provider]").click()
            expect(page.locator("#confirm-review")).to_be_disabled()
            expect(page.locator(".blocked-note")).to_contain_text("Pilot capacity plan")
            page.locator(".trace-path").first.click()
            assert page.evaluate("cy.nodes('.traced').length") >= 3
            page.screenshot(path=str(OUT / "ripple-review.png"), full_page=True)
            checks.append("blocked_review_and_trace_highlight")

            for item_id in ["budget", "capacity"]:
                page.locator(f"#item-list [data-select={item_id}]").click()
                page.locator("#review-form textarea").fill("Reviewed the current limit; next decision must account for the new plan.")
                page.locator("#confirm-review").click()
                expect(page.locator(".status-badge")).to_have_text("Up to date")
            expect(page.locator("#queue-count")).to_have_text("5")
            checks.append("upstream_reviews_unlock_downstream")

            page.locator("#item-list [data-select=terms]").click()
            page.locator("#edit-form textarea").fill("Commercial pilots now require a paid plan.")
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#toast")).to_contain_text("Change saved")
            page.locator("#item-list [data-select=provider]").click()
            expect(page.locator("input[name=impact]")).to_have_count(2)
            page.locator("input[name=impact]").nth(1).uncheck()
            page.locator("#review-form textarea").fill("Capacity reviewed. Commercial use policy needs a separate check.")
            page.locator("#confirm-review").click()
            expect(page.locator("input[name=impact]")).to_have_count(1)
            expect(page.locator(".status-badge")).to_contain_text("Needs a second look")
            checks.append("partial_confirmation_retains_other_reason")

            page.reload()
            expect(page.locator("#queue-count")).to_have_text("5")
            page.locator("#item-list [data-select=provider]").click()
            expect(page.locator("input[name=impact]")).to_have_count(1)
            page.locator(".history summary").click()
            expect(page.locator("#history-content")).to_contain_text("Capacity reviewed")
            checks.append("reload_preserves_reasons_and_review_comment")

            page.locator("#new-item").click()
            page.locator("#create-form select").select_option("Task")
            page.locator('#create-form input[name=title]').fill("Review launch checklist")
            page.locator("#create-form textarea").fill("<script>window.injected = true</script>")
            page.locator("#create-form button[type=submit]").click()
            expect(page.locator("#item-count")).to_have_text("14")
            expect(page.locator(".detail-heading h2")).to_have_text("Review launch checklist")
            assert page.evaluate("window.injected") is None
            page.locator(".add-link summary").click()
            page.locator("#dependency-form select").select_option("provider")
            page.locator("#dependency-form button").click()
            expect(page.locator("#confirm-review")).to_be_disabled()
            expect(page.locator(".blocked-note")).to_contain_text("Use Provider A")
            checks.append("create_item_and_dependency_with_safe_text_rendering")

            # Another client changes the same item; the stale browser must keep its draft.
            snapshot = context.request.get(base + "/api/workspace").json()
            item = next(item for item in snapshot["items"] if item["title"] == "Review launch checklist")
            response = context.request.patch(base + f"/api/items/{item['id']}", data={"content": "External update", "expected_revision": item["revision"]})
            assert response.status == 200
            page.locator("#edit-form textarea").fill("My unsaved draft")
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#error-banner")).to_contain_text("reload")
            expect(page.locator("#edit-form textarea")).to_have_value("My unsaved draft")
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#error-reload").click()
            expect(page.locator("#edit-form textarea")).to_have_value("External update")
            checks.append("stale_save_keeps_draft_and_requires_explicit_reload")

            page.route("**/api/workspace", lambda route: route.fulfill(status=503, json={"error": {"message": "Temporary failure"}}), times=1)
            page.locator("#refresh").click()
            expect(page.locator("#error-banner")).to_contain_text("Temporary failure")
            page.locator("#refresh").click()
            expect(page.locator("#error-banner")).to_be_hidden()
            checks.append("failed_refresh_is_recoverable")

            page.set_viewport_size({"width": 390, "height": 844})
            page.evaluate("window.scrollTo(0,0)")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.screenshot(path=str(OUT / "ripple-mobile.png"), full_page=True)
            checks.append("mobile_layout_has_no_horizontal_overflow")

            # JSON imports must not change the saved graph OR discard a draft
            # during file checking, cancellation, validation failure or conflict.
            page.set_viewport_size({"width": 1440, "height": 1050})
            page.locator("#edit-form textarea").fill("Keep this draft if import fails")
            before_import = context.request.get(base + "/api/workspace").json()
            page.locator("#import-project").click()
            page.locator("#import-file").set_input_files({"name":"broken.json", "mimeType":"application/json", "buffer":b'{"broken":'})
            expect(page.locator("#import-error")).to_contain_text("Invalid JSON")
            expect(page.locator("#commit-import")).to_be_disabled()
            assert context.request.get(base + "/api/workspace").json() == before_import
            checks.append("invalid_import_does_not_change_saved_project")

            project = json.loads((ROOT / "examples" / "project.json").read_text(encoding="utf-8"))
            # This valid ID previously collided with graph edge IDs. It must
            # remain a usable node after import, alongside both real edges.
            project["items"][0]["id"] = "edge-0"
            project["dependencies"][0]["basis_id"] = "edge-0"
            project_bytes = json.dumps(project).encode()
            cycle = json.loads(project_bytes)
            cycle["dependencies"].append({"dependent_id":"edge-0", "basis_id":"build-client"})
            page.locator("#import-file").set_input_files({"name":"cycle.json", "mimeType":"application/json", "buffer":json.dumps(cycle).encode()})
            expect(page.locator("#import-error")).to_contain_text("cycle")
            assert context.request.get(base + "/api/workspace").json() == before_import
            checks.append("cyclic_import_is_rejected_without_writes")

            file = {"name":"project.json", "mimeType":"application/json", "buffer":project_bytes}
            page.locator("#import-file").set_input_files(file)
            expect(page.locator("#import-preview")).to_contain_text("3 items · 2 dependencies")
            expect(page.locator("#commit-import")).to_be_disabled()
            page.locator("#cancel-import").click()
            expect(page.locator("#edit-form textarea")).to_have_value("Keep this draft if import fails")
            assert context.request.get(base + "/api/workspace").json() == before_import
            checks.append("preview_and_cancel_preserve_workspace_and_draft")

            page.locator("#import-project").click()
            page.locator("#import-file").set_input_files(file)
            expect(page.locator("#import-preview")).to_be_visible()
            page.locator("#confirm-replace").check()
            page.screenshot(path=str(OUT / "ripple-import-preview.png"), full_page=True)
            page.route("**/api/import", lambda route: route.fulfill(status=500, json={"error":{"message":"Import could not complete"}}), times=1)
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#commit-import").click()
            expect(page.locator("#import-error")).to_contain_text("Import could not complete")
            assert context.request.get(base + "/api/workspace").json() == before_import
            page.locator("#cancel-import").click()
            expect(page.locator("#edit-form textarea")).to_have_value("Keep this draft if import fails")
            checks.append("failed_import_preserves_workspace_and_visible_draft")

            page.locator("#import-project").click()
            page.locator("#import-file").set_input_files(file)
            expect(page.locator("#import-preview")).to_be_visible()
            current_source = next(i for i in before_import["items"] if i["id"] == "pricing")
            assert context.request.patch(base + "/api/items/pricing", data={"content":"Concurrent update during import preview", "expected_revision":current_source["revision"]}).status == 200
            after_concurrent = context.request.get(base + "/api/workspace").json()
            page.locator("#confirm-replace").check()
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#commit-import").click()
            expect(page.locator("#import-error")).to_contain_text("workspace changed")
            assert context.request.get(base + "/api/workspace").json() == after_concurrent
            expect(page.locator("#commit-import")).to_be_disabled()
            page.locator("#validate-import").click()
            expect(page.locator("#import-preview")).to_be_visible()
            expect(page.locator("#confirm-replace")).not_to_be_checked()
            checks.append("stale_preview_requires_recheck_and_fresh_confirmation")

            page.locator("#confirm-replace").check()
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#commit-import").click()
            expect(page.locator("#item-count")).to_have_text("3")
            expect(page.locator("#queue-count")).to_have_text("0")
            expect(page.locator("#demo-hint")).to_be_hidden()
            page.wait_for_function("cy.nodes().length === 3 && cy.edges().length === 2")
            page.locator("#item-list [data-select='edge-0']").click()
            page.locator("#edit-form textarea").fill("New imported limit: 1000 requests")
            page.locator("#edit-form button[type=submit]").click()
            expect(page.locator("#queue-count")).to_have_text("2")
            page.reload()
            expect(page.locator("#item-count")).to_have_text("3")
            expect(page.locator("#queue-count")).to_have_text("2")
            checks.append("confirmed_import_replaces_graph_and_supports_persistent_workflow")

        with serve(Path(temp) / "empty.rl", demo=False) as base:
            page.goto(base)
            expect(page.locator("#item-count")).to_have_text("0")
            page.locator("#load-demo").click()
            expect(page.locator("#item-count")).to_have_text("13")
            checks.append("empty_workspace_loads_demo_without_overwrite")

        with serve(Path(temp) / "empty-import.rl", demo=False) as base:
            page.goto(base)
            expect(page.locator("#item-count")).to_have_text("0")
            page.locator("#import-project").click()
            page.locator("#import-file").set_input_files(file)
            expect(page.locator("#import-preview")).to_contain_text("workspace is empty")
            expect(page.locator("#replace-label")).to_be_hidden()
            expect(page.locator("#commit-import")).to_be_enabled()
            page.locator("#commit-import").click()
            expect(page.locator("#item-count")).to_have_text("3")
            checks.append("empty_workspace_import_needs_no_replacement_confirmation")

        with serve(Path(temp) / "lost-response.rl") as base:
            page.goto(base)
            expect(page.locator("#item-count")).to_have_text("13")
            page.locator("#import-project").click()
            page.locator("#import-file").set_input_files(file)
            expect(page.locator("#import-preview")).to_be_visible()
            page.locator("#confirm-replace").check()

            def lose_response(route):
                response = route.fetch()  # Real import commits, but its response is lost.
                assert response.status == 201
                response.dispose()
                route.abort()

            page.route("**/api/import", lose_response, times=1)
            page.locator("#commit-import").click()
            expect(page.locator("#import-error")).to_contain_text("Could not confirm whether the import completed")
            expect(page.locator("#commit-import")).to_be_disabled()
            assert len(context.request.get(base + "/api/workspace").json()["items"]) == 3
            page.locator("#cancel-import").click()
            page.locator("#refresh").click()
            expect(page.locator("#item-count")).to_have_text("3")
            checks.append("lost_import_response_requires_refresh_not_blind_retry")
        browser.close()

    assert not page_errors, page_errors
    assert not remote_requests, remote_requests
    report = {"checks": checks, "page_errors": page_errors, "remote_requests": remote_requests,
              "browser_executable": executable or "Playwright Chromium"}
    (OUT / "ui-verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    run()
