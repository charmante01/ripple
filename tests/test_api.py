"""HTTP contract tests with a real Relate store and ASGI lifespan."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from ripple.api import create_app


class APITests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.database = Path(self.temp.name) / "project.rl"
        self.app = create_app(self.database)
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.client.__enter__()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: self.client.__exit__(None, None, None))

    def snapshot(self):
        response = self.client.get("/api/workspace")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_first_run_seeds_an_intact_reviewed_graph_and_serves_assets(self):
        snapshot = self.snapshot()
        self.assertEqual(len(snapshot["items"]), 13)
        self.assertEqual(len(snapshot["dependencies"]), 12)
        self.assertEqual(snapshot["queue"], [])
        self.assertTrue(snapshot["is_demo"])
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})
        self.assertIn("text/html", self.client.get("/").headers["content-type"])
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)
        self.assertEqual(self.client.get("/static/app.css").status_code, 200)

    def test_edit_retrieve_review_and_independent_branch(self):
        response = self.client.patch("/api/items/pricing", json={"content": "1000 requests", "expected_revision": 1})
        self.assertEqual(response.status_code, 200)
        affected = response.json()["affected_ids"]
        self.assertEqual(set(affected), {"capacity", "budget", "provider", "rollout", "integration", "billing", "launch"})
        self.assertNotIn("logo", affected)
        queue = self.client.get("/api/reviews").json()
        card = next(c for c in queue if c["item"]["id"] == "budget")
        response = self.client.post("/api/items/budget/reviews", json={
            "impact_ids": [r["impact_id"] for r in card["reasons"]],
            "comment": "Budget updated in planning", "expected_revision": card["item"]["revision"],
        })
        self.assertEqual(response.status_code, 201)
        detail = self.client.get("/api/items/budget").json()
        self.assertEqual(detail["item"]["status"], "up_to_date")
        self.assertEqual(detail["reviews"][0]["comment"], "Budget updated in planning")
        self.assertEqual(self.client.get("/api/items/pricing").json()["changes"][0]["old_revision"], 1)

    def test_request_validation_missing_items_and_conflicts_are_structured(self):
        for payload in [{"expected_revision": True}, {"expected_revision": 1, "unknown": "field"},
                        {"expected_revision": 1, "content": "  "}]:
            response = self.client.patch("/api/items/pricing", json=payload)
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["error"]["code"], "validation_error")
        response = self.client.get("/api/items/missing")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "not_found")
        self.client.patch("/api/items/pricing", json={"expected_revision": 1, "content": "New limits"})
        response = self.client.patch("/api/items/pricing", json={"expected_revision": 1, "content": "Stale"})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "conflict")

    def test_blocked_and_invalid_reviews_do_not_clear_pending_reasons(self):
        self.client.patch("/api/items/pricing", json={"expected_revision": 1, "content": "1000"})
        queue = self.client.get("/api/reviews").json()
        card = next(c for c in queue if c["item"]["id"] == "provider")
        payload = {"impact_ids": [r["impact_id"] for r in card["reasons"]], "comment": "Checked", "expected_revision": 1}
        self.assertEqual(self.client.post("/api/items/provider/reviews", json=payload).status_code, 409)
        payload["comment"] = " "
        self.assertEqual(self.client.post("/api/items/provider/reviews", json=payload).status_code, 422)
        self.assertEqual(len(self.client.get("/api/reviews").json()), len(queue))

    def test_create_item_and_dependency_reject_cycle(self):
        response = self.client.post("/api/items", json={"kind": "Decision", "title": "Choose region", "content": "Use EU"})
        self.assertEqual(response.status_code, 201)
        new_id = response.json()["id"]
        response = self.client.post("/api/dependencies", json={"dependent_id": new_id, "basis_id": "residency", "expected_revision": 1})
        self.assertEqual(response.status_code, 201)
        self.assertIn(new_id, response.json()["affected_ids"])
        response = self.client.post("/api/dependencies", json={"dependent_id": "residency", "basis_id": new_id, "expected_revision": 1})
        self.assertEqual(response.status_code, 422)

    def test_demo_never_overwrites_existing_graph(self):
        before = self.snapshot()
        self.assertEqual(self.client.post("/api/demo").status_code, 409)
        self.assertEqual(self.snapshot(), before)

    def test_unexpected_errors_are_sanitized(self):
        with patch.object(self.app.state.store, "workspace_snapshot", side_effect=RuntimeError("private internal data")):
            with self.assertLogs("ripple", level="ERROR"):
                response = self.client.get("/api/workspace")
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("private internal data", response.text)

    def test_empty_mode_load_demo_and_persistence(self):
        path = Path(self.temp.name) / "empty.rl"
        with TestClient(create_app(path, demo=False)) as client:
            self.assertEqual(client.get("/api/workspace").json()["items"], [])
            self.assertEqual(client.post("/api/demo").status_code, 201)
            self.assertEqual(client.patch("/api/items/pricing", json={"content": "1000", "expected_revision": 1}).status_code, 200)
            before = client.get("/api/workspace").json()
        with TestClient(create_app(path)) as client:
            self.assertEqual(client.get("/api/workspace").json(), before)


if __name__ == "__main__":
    unittest.main()
