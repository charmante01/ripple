"""JSON import validation, replacement preconditions, and actual Relate rollback."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from ripple import ConflictError, NotFoundError, RippleStore, ValidationError
from ripple.api import create_app
from ripple.project_io import ImportSizeError, MAX_IMPORT_BYTES, parse_project, validate_project

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "project.json"


def example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class ParseTests(unittest.TestCase):
    def test_utf8_bom_and_unicode_content(self):
        data = example()
        data["items"][0]["title"] = "Лимиты API · запросы"
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8-sig")
        self.assertEqual(validate_project(parse_project(raw)), data)

    def test_rejects_invalid_json_encoding_duplicate_keys_and_nonfinite_numbers(self):
        for raw in [b'{"broken":', b'\xff', b'{"items":[],"items":[]}',
                    b'{"value":NaN}', b'{"value":Infinity}', b'{"value":-Infinity}', b'']:
            with self.subTest(raw=raw), self.assertRaises(ValidationError):
                parse_project(raw)

    def test_rejects_oversized_and_deeply_nested_input(self):
        with self.assertRaises(ImportSizeError):
            parse_project(b" " * (MAX_IMPORT_BYTES + 1))
        with self.assertRaises(ValidationError):
            parse_project(b"[" * 2000 + b"]" * 2000)

    def test_validation_returns_a_defensive_copy(self):
        data = example()
        result = validate_project(data)
        data["items"][0]["title"] = "Changed caller object"
        data["dependencies"][0]["basis_id"] = "Changed"
        self.assertEqual(result, example())


class ImportStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.path = Path(self.temp.name) / "project.rl"
        self.store = RippleStore(self.path)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: self.store.close())
        for item_id, kind in [("old-source", "Source"), ("old-decision", "Decision"), ("old-task", "Task")]:
            self.store.create_item(kind, item_id, "Original information", item_id=item_id)
        for dependent, basis in [("old-decision", "old-source"), ("old-task", "old-decision")]:
            self.store.add_dependency(dependent, basis, expected_revision=1)
        while queue := self.store.review_queue():
            card = next(c for c in queue if c["can_confirm"])
            self.store.confirm_review(card["item"]["id"], [r["impact_id"] for r in card["reasons"]],
                comment="Original baseline reviewed", expected_revision=card["item"]["revision"])
        self.store.update_item("old-source", content="Changed source", expected_revision=1)
        card = next(c for c in self.store.review_queue() if c["item"]["id"] == "old-decision")
        self.store.confirm_review("old-decision", [r["impact_id"] for r in card["reasons"]],
            comment="Keep this recorded review", expected_revision=card["item"]["revision"])

    def capture(self):
        snapshot = self.store.workspace_snapshot()
        return {"snapshot": snapshot, "details": [self.store.item_details(i["id"]) for i in snapshot["items"]]}

    def commit(self, data, *, replace=True, token=None):
        return self.store.import_project(data, replace=replace,
            expected_version=token or self.store.workspace_snapshot()["workspace_version"])

    def test_preview_has_counts_and_does_not_change_items_history_queue_or_version(self):
        before = self.capture()
        preview = self.store.preview_import(example())
        self.assertEqual((preview["item_count"], preview["dependency_count"]), (3, 2))
        self.assertEqual(preview["current_item_count"], 3)
        self.assertEqual(preview["current_review_count"], 1)
        self.assertEqual(preview["workspace_version"], before["snapshot"]["workspace_version"])
        self.assertEqual(self.capture(), before)

    def test_invalid_projects_preserve_entire_existing_project(self):
        cases = [None, [], {}, {"schema_version": 1, "items": [], "dependencies": []}]

        def changed(mutate):
            data = example()
            mutate(data)
            cases.append(data)

        changed(lambda d: d.update(schema_version=True))
        changed(lambda d: d.update(schema_version="1"))
        changed(lambda d: d.update(schema_version=2))
        changed(lambda d: d.update(items="not a list"))
        changed(lambda d: d.update(dependencies=None))
        changed(lambda d: d.update(extra="unknown"))
        changed(lambda d: d["items"].append(deepcopy(d["items"][0])))
        changed(lambda d: d["items"][0].pop("content"))
        changed(lambda d: d["items"][0].update(title="  "))
        changed(lambda d: d["items"][0].update(title="t" * 201))
        changed(lambda d: d["items"][0].update(content="c" * 20001))
        changed(lambda d: d["items"][0].update(content="\ud800"))
        changed(lambda d: d["items"][0].update(kind=["Source"]))
        changed(lambda d: d["items"][0].update(kind="Unknown"))
        changed(lambda d: d["items"][0].update(id=True))
        changed(lambda d: d["items"][0].update(id="bad/id"))
        changed(lambda d: d["items"][0].update(id="__reserved"))
        changed(lambda d: d["items"][0].update(status="up_to_date"))
        changed(lambda d: d["dependencies"][0].update(basis_id="missing"))
        changed(lambda d: d["dependencies"][0].update(basis_id="provider-choice"))
        changed(lambda d: d["dependencies"].append(deepcopy(d["dependencies"][0])))
        changed(lambda d: d["dependencies"].append({"dependent_id": "api-limits", "basis_id": "build-client"}))
        changed(lambda d: d["dependencies"][0].update(extra="field"))
        before = self.capture()
        for data in cases:
            with self.subTest(data=repr(data)[:130]):
                with self.assertRaises(ValidationError):
                    self.store.preview_import(data)
                with self.assertRaises(ValidationError):
                    self.commit(data)
                self.assertEqual(self.capture(), before)

    def test_item_and_link_limits_enforced_before_any_change(self):
        before = self.capture()
        with patch.object(self.store, "MAX_ITEMS", 2), self.assertRaises(ValidationError):
            self.commit(example())
        with patch.object(self.store, "MAX_LINKS", 1), self.assertRaises(ValidationError):
            self.commit(example())
        self.assertEqual(self.capture(), before)

    def test_replacement_needs_explicit_confirmation(self):
        before = self.capture()
        with self.assertRaises(ConflictError):
            self.commit(example(), replace=False)
        with self.assertRaises(ValidationError):
            self.commit(example(), replace="true")
        self.assertEqual(self.capture(), before)

    def test_stale_preview_rejected_after_content_change_or_review(self):
        token = self.store.preview_import(example())["workspace_version"]
        self.store.update_item("old-source", content="Concurrent change", expected_revision=2)
        before = self.capture()
        with self.assertRaises(ConflictError):
            self.commit(example(), token=token)
        self.assertEqual(self.capture(), before)
        token = self.store.preview_import(example())["workspace_version"]
        card = next(c for c in self.store.review_queue() if c["can_confirm"])
        self.store.confirm_review(card["item"]["id"], [r["impact_id"] for r in card["reasons"]],
            comment="Concurrent review", expected_revision=card["item"]["revision"])
        before = self.capture()
        with self.assertRaises(ConflictError):
            self.commit(example(), token=token)
        self.assertEqual(self.capture(), before)

    def test_noop_save_does_not_invalidate_preview(self):
        preview = self.store.preview_import(example())
        item = self.store.get_item("old-source")
        self.store.update_item(item["id"], content=item["content"], expected_revision=item["revision"])
        self.assertEqual(self.store.preview_import(example())["workspace_version"], preview["workspace_version"])

    def test_failure_after_deletion_and_partial_insert_rolls_back_and_survives_restart(self):
        before = self.capture()
        original = self.store._write_import

        def partial_failure(data):
            original({"items": data["items"][:1], "dependencies": []})
            raise RuntimeError("Injected failure after writing first imported item")

        with patch.object(self.store, "_write_import", side_effect=partial_failure):
            with self.assertRaises(RuntimeError):
                self.commit(example())
        self.assertEqual(self.capture(), before)
        self.store.close()
        self.store = RippleStore(self.path)
        self.assertEqual(self.capture(), before)
        self.commit(example())  # The rolled-back store is still usable.

    def test_success_creates_a_new_persistent_baseline_and_blocks_replay(self):
        token = self.store.preview_import(example())["workspace_version"]
        result = self.commit(example(), token=token)
        self.assertEqual((result["item_count"], result["dependency_count"]), (3, 2))
        snapshot = self.store.workspace_snapshot()
        self.assertEqual(snapshot["queue"], [])
        self.assertTrue(all(item["revision"] == 1 for item in snapshot["items"]))
        self.assertEqual({i["id"] for i in snapshot["items"]}, {i["id"] for i in example()["items"]})
        self.assertEqual(self.store.change_history("api-limits"), [])
        self.assertEqual(self.store.review_history("provider-choice"), [])
        with self.assertRaises(NotFoundError):
            self.store.get_item("old-source")
        with self.assertRaises(ConflictError):
            self.commit(example(), token=token)
        self.store.close()
        self.store = RippleStore(self.path)
        self.assertEqual(self.store.workspace_snapshot(), snapshot)
        result = self.store.update_item("api-limits", content="New limit: 1000", expected_revision=1)
        self.assertEqual(result["affected_ids"], ["build-client", "provider-choice"])

    def test_import_into_empty_store_does_not_need_replace(self):
        with RippleStore(Path(self.temp.name) / "empty.rl") as store:
            preview = store.preview_import(example())
            store.import_project(example(), expected_version=preview["workspace_version"])
            self.assertEqual(len(store.list_items()), 3)


class ImportAPITests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.app = create_app(Path(self.temp.name) / "project.rl")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.client.__enter__()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: self.client.__exit__(None, None, None))

    def workspace(self):
        return self.client.get("/api/workspace").json()

    def headers(self, replace="true"):
        return {"X-Ripple-Workspace-Version": self.workspace()["workspace_version"],
                "X-Ripple-Replace": replace}

    def test_preview_import_and_download_example(self):
        before = self.workspace()
        download = self.client.get("/api/import/example")
        self.assertEqual(download.json(), example())
        self.assertIn("attachment", download.headers["content-disposition"])
        response = self.client.post("/api/import/validate", content=download.content)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["current_item_count"], 13)
        self.assertEqual(self.workspace(), before)
        headers = {"X-Ripple-Workspace-Version": response.json()["workspace_version"], "X-Ripple-Replace": "true"}
        self.assertEqual(self.client.post("/api/import", json=example(), headers=headers).status_code, 201)
        self.assertEqual(len(self.workspace()["items"]), 3)

    def test_invalid_input_size_and_syntax_preserve_current_project(self):
        before = self.workspace()
        for raw, status in [(b"{", 422), (b"[]", 422), (b'{"x":1,"x":2}', 422),
                            (b"\xff", 422), (b" " * (MAX_IMPORT_BYTES + 1), 413)]:
            for route in ("/api/import/validate", "/api/import"):
                response = self.client.post(route, content=raw, headers=self.headers())
                self.assertEqual(response.status_code, status, response.text)
                self.assertIn("error", response.json())
                self.assertEqual(self.workspace(), before)

    def test_missing_confirmation_token_and_stale_token(self):
        before = self.workspace()
        self.assertEqual(self.client.post("/api/import", json=example()).status_code, 422)
        self.assertEqual(self.client.post("/api/import", json=example(), headers=self.headers("false")).status_code, 409)
        old_headers = self.headers()
        self.client.patch("/api/items/pricing", json={"content": "Concurrent update", "expected_revision": 1})
        current = self.workspace()
        self.assertNotEqual(current, before)
        self.assertEqual(self.client.post("/api/import", json=example(), headers=old_headers).status_code, 409)
        self.assertEqual(self.workspace(), current)

    def test_server_side_failure_returns_500_and_preserves_everything(self):
        before = self.workspace()
        original = self.app.state.store._write_import

        def fail(data):
            original({"items": data["items"][:1], "dependencies": []})
            raise RuntimeError("Private failure details")

        with patch.object(self.app.state.store, "_write_import", side_effect=fail), self.assertLogs("ripple", level="ERROR"):
            response = self.client.post("/api/import", json=example(), headers=self.headers())
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("Private failure details", response.text)
        self.assertEqual(self.workspace(), before)

    def test_old_browser_cannot_edit_reused_id_after_replacement(self):
        old_version = self.workspace()["workspace_version"]
        data = example()
        data["items"][0]["id"] = "pricing"
        data["dependencies"][0]["basis_id"] = "pricing"
        self.assertEqual(self.client.post("/api/import", json=data, headers=self.headers()).status_code, 201)
        before = self.workspace()
        self.assertFalse(before["is_demo"])
        response = self.client.patch("/api/items/pricing", json={"content": "Old tab edit", "expected_revision": 1},
                                    headers={"X-Ripple-Workspace-Version": old_version})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.workspace(), before)


if __name__ == "__main__":
    unittest.main()
