"""Behavioral checks against real persistent Relate stores, not database mocks."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ripple import ConflictError, NotFoundError, RippleStore, ValidationError


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.path = Path(self.temp.name) / "project.rl"
        self.store = RippleStore(self.path)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(lambda: self.store.close())

    def item(self, item_id, kind="Source"):
        return self.store.create_item(kind, item_id.title(), "Initial " + item_id, item_id=item_id)

    def link(self, dependent, basis):
        return self.store.add_dependency(dependent, basis,
            expected_revision=self.store.get_item(dependent)["revision"])

    def edit(self, item_id, content):
        return self.store.update_item(item_id, content=content,
            expected_revision=self.store.get_item(item_id)["revision"])

    def card(self, item_id):
        return next(c for c in self.store.review_queue() if c["item"]["id"] == item_id)

    def confirm(self, item_id, impact_ids=None):
        card = self.card(item_id)
        return self.store.confirm_review(item_id,
            impact_ids if impact_ids is not None else [r["impact_id"] for r in card["reasons"]],
            comment="Checked against current evidence", expected_revision=card["item"]["revision"])

    def drain(self):
        while queue := self.store.review_queue():
            ready = [c for c in queue if c["can_confirm"]]
            self.assertTrue(ready, "Acyclic graph must allow review progress")
            self.confirm(ready[0]["item"]["id"])

    def graph(self):
        for item_id, kind in [("limits", "Source"), ("terms", "Source"),
                              ("capacity", "Assumption"), ("vendor", "Decision"),
                              ("integration", "Task"), ("branding", "Task")]:
            self.item(item_id, kind)
        self.link("capacity", "limits")
        self.link("vendor", "capacity")
        self.link("vendor", "terms")
        self.link("integration", "vendor")
        self.link("integration", "capacity")
        self.drain()

    def test_transitive_impacts_deduplicate_and_exclude_independent_branch(self):
        self.graph()
        result = self.edit("limits", "1000 requests")
        self.assertEqual(result["affected_ids"], ["capacity", "integration", "vendor"])
        queue = self.store.review_queue()
        self.assertEqual(len(queue), 3)
        self.assertTrue(all(len(c["reasons"]) == 1 for c in queue))
        self.assertEqual(self.store.get_item("branding")["status"], "up_to_date")
        reason = self.card("integration")["reasons"][0]
        self.assertEqual(reason["change"]["item_id"], "limits")
        self.assertEqual(len(reason["paths"]), 2)
        for chain in reason["paths"]:
            self.assertEqual(chain[0]["id"], "integration")
            self.assertEqual(chain[-1]["id"], "limits")

    def test_identical_save_does_not_add_revision_event_or_impact(self):
        self.graph()
        before = self.store.get_item("limits")
        result = self.edit("limits", before["content"])
        self.assertIsNone(result["change"])
        self.assertEqual(result["item"]["revision"], before["revision"])
        self.assertEqual(self.store.change_history("limits"), [])
        self.assertEqual(self.store.review_queue(), [])

    def test_versions_and_change_snapshots(self):
        self.item("limits")
        self.edit("limits", "1000")
        self.edit("limits", "500")
        history = self.store.change_history("limits")
        self.assertEqual([(e["old_revision"], e["new_revision"]) for e in history], [(1, 2), (2, 3)])
        self.assertEqual(history[0]["old_content"], "Initial limits")
        self.assertEqual(history[0]["new_content"], "1000")
        self.assertEqual(history[1]["new_content"], "500")

    def test_confirm_one_of_two_causes_keeps_other_open(self):
        self.graph()
        change_a = self.edit("limits", "1000")["change"]["id"]
        change_b = self.edit("terms", "New terms")["change"]["id"]
        self.confirm("capacity")
        reasons = self.card("vendor")["reasons"]
        self.assertEqual({r["change"]["id"] for r in reasons}, {change_a, change_b})
        selected = next(r["impact_id"] for r in reasons if r["change"]["id"] == change_a)
        result = self.confirm("vendor", [selected])
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual([r["change"]["id"] for r in self.card("vendor")["reasons"]], [change_b])
        self.assertEqual(self.store.review_history("vendor")[-1]["impact_ids"], [selected])

    def test_new_change_reopens_previously_reviewed_item(self):
        self.graph()
        self.edit("limits", "1000")
        self.drain()
        self.assertEqual(self.store.review_queue(), [])
        event = self.edit("limits", "500")["change"]["id"]
        self.assertEqual(self.store.get_item("vendor")["status"], "needs_review")
        self.assertEqual(self.card("vendor")["reasons"][0]["change"]["id"], event)

    def test_unseen_new_reason_is_not_cleared_by_old_selection(self):
        self.item("source")
        self.item("decision", "Decision")
        self.link("decision", "source")
        self.drain()
        self.edit("source", "First update")
        old_card = self.card("decision")
        old_ids = [r["impact_id"] for r in old_card["reasons"]]
        second = self.edit("source", "Second update")["change"]["id"]
        self.store.confirm_review("decision", old_ids, comment="Checked first update only",
            expected_revision=old_card["item"]["revision"])
        self.assertEqual([r["change"]["id"] for r in self.card("decision")["reasons"]], [second])

    def test_upstream_pending_blocks_confirmation(self):
        self.graph()
        self.edit("limits", "1000")
        card = self.card("vendor")
        self.assertFalse(card["can_confirm"])
        self.assertIn("capacity", card["blocked_by"])
        with self.assertRaises(ConflictError):
            self.confirm("vendor")
        self.confirm("capacity")
        self.assertTrue(self.card("vendor")["can_confirm"])
        self.confirm("vendor")

    def test_new_dependency_impacts_itself_and_descendants(self):
        self.graph()
        self.item("policy")
        result = self.link("capacity", "policy")
        self.assertEqual(result["affected_ids"], ["capacity", "integration", "vendor"])
        reason = self.card("capacity")["reasons"][0]
        self.assertEqual(reason["change"]["kind"], "dependency_added")
        self.assertEqual(reason["change"]["dependency_id"], "policy")
        self.assertEqual([n["id"] for n in reason["paths"][0]], ["capacity"])

    def test_cycles_duplicates_self_links_and_missing_items_rejected_atomically(self):
        self.graph()
        old_revision = self.store.get_item("limits")["revision"]
        for dependent, basis in [("limits", "integration"), ("limits", "limits"), ("capacity", "limits")]:
            with self.assertRaises(ValidationError):
                self.link(dependent, basis)
        with self.assertRaises(NotFoundError):
            self.link("limits", "missing")
        self.assertEqual(self.store.get_item("limits")["revision"], old_revision)
        self.assertEqual(len(self.store.list_dependencies()), 5)
        self.assertEqual(self.store.review_queue(), [])

    def test_stale_edit_and_stale_review_rejected(self):
        self.graph()
        self.edit("limits", "1000")
        with self.assertRaises(ConflictError):
            self.store.update_item("limits", content="Stale", expected_revision=1)
        self.confirm("capacity")
        old_card = self.card("vendor")
        self.edit("vendor", "Use provider B")
        with self.assertRaises(ConflictError):
            self.store.confirm_review("vendor", [r["impact_id"] for r in old_card["reasons"]],
                comment="Stale review", expected_revision=old_card["item"]["revision"])

    def test_invalid_or_replayed_review_does_not_clear_anything(self):
        self.graph()
        self.edit("limits", "1000")
        card = self.card("capacity")
        own = card["reasons"][0]["impact_id"]
        foreign = self.card("vendor")["reasons"][0]["impact_id"]
        revision = card["item"]["revision"]
        for ids, comment, error in [([], "Checked", ValidationError),
                ([own, own], "Checked", ValidationError), ([own], "  ", ValidationError),
                ([own, foreign], "Checked", ConflictError), ([own, "missing"], "Checked", ConflictError)]:
            with self.assertRaises(error):
                self.store.confirm_review("capacity", ids, comment=comment, expected_revision=revision)
            self.assertEqual(self.card("capacity")["reasons"][0]["impact_id"], own)
        self.confirm("capacity")
        with self.assertRaises(ConflictError):
            self.store.confirm_review("capacity", [own], comment="Replay", expected_revision=revision)

    def test_failed_impact_creation_rolls_back_content_version_and_event(self):
        self.graph()
        create_impacts = self.store._create_impacts

        def fail_after_writes(*args, **kwargs):
            create_impacts(*args, **kwargs)
            raise RuntimeError("Failure after impacts have been written")

        with patch.object(self.store, "_create_impacts", side_effect=fail_after_writes):
            with self.assertRaises(RuntimeError):
                self.edit("limits", "Will not commit")
        self.assertEqual(self.store.get_item("limits")["content"], "Initial limits")
        self.assertEqual(self.store.get_item("limits")["revision"], 1)
        self.assertEqual(self.store.change_history("limits"), [])
        self.assertEqual(self.store.review_queue(), [])
        self.edit("limits", "Transaction still usable")

    def test_failed_multi_reason_confirmation_rolls_back_entire_review(self):
        self.graph()
        self.edit("limits", "1000")
        self.edit("limits", "500")
        before_queue = self.store.review_queue()
        before_history = self.store.review_history("capacity")
        execute = self.store._rows
        writes = 0

        def fail_second_resolution(statement, params=None):
            nonlocal writes
            if "SET i.status='reviewed'" in statement:
                writes += 1
                if writes == 2:
                    raise RuntimeError("Failure after first reason was resolved")
            return execute(statement, params)

        with patch.object(self.store, "_rows", side_effect=fail_second_resolution):
            with self.assertRaises(RuntimeError):
                self.confirm("capacity")
        self.assertEqual(self.store.review_queue(), before_queue)
        self.assertEqual(self.store.review_history("capacity"), before_history)

    def test_explanation_cap_does_not_truncate_affected_items(self):
        self.item("source")
        self.item("task", "Task")
        for i in range(4):
            middle = f"assumption-{i}"
            self.item(middle, "Assumption")
            self.link(middle, "source")
            self.link("task", middle)
        self.drain()
        result = self.edit("source", "New evidence")
        self.assertEqual(len(result["affected_ids"]), 5)
        reason = self.card("task")["reasons"][0]
        self.assertEqual(len(reason["paths"]), 3)
        self.assertTrue(reason["more_paths"])

    def test_persistent_queue_snapshots_and_reviews_survive_reopen(self):
        self.graph()
        self.edit("limits", "1000")
        self.confirm("capacity")
        before_queue = self.store.review_queue()
        before_history = self.store.review_history("capacity")
        self.store.close()
        self.store = RippleStore(self.path)
        self.assertEqual(self.store.review_queue(), before_queue)
        self.assertEqual(self.store.review_history("capacity"), before_history)
        self.assertEqual(self.store.get_item("limits")["content"], "1000")
        self.assertEqual(len(self.store.change_history("limits")), 1)

    def test_content_edit_of_decision_propagates_and_does_not_auto_clear_its_review(self):
        self.graph()
        self.edit("limits", "1000")
        self.confirm("capacity")
        self.edit("vendor", "Use paid plan")
        self.assertEqual(len(self.card("vendor")["reasons"]), 1)
        self.assertEqual(len(self.card("integration")["reasons"]), 2)

    def test_snapshot_titles_do_not_silently_change_after_rename(self):
        self.graph()
        self.edit("limits", "1000")
        snapshot = self.card("integration")["reasons"][0]["paths"]
        self.store.update_item("capacity", title="Renamed assumption",
            expected_revision=self.store.get_item("capacity")["revision"])
        self.assertEqual(self.card("integration")["reasons"][0]["paths"], snapshot)

    def test_project_limits_and_text_validation(self):
        with self.assertRaises(ValidationError):
            self.store.create_item("Other", "Title", "Content")
        with self.assertRaises(ValidationError):
            self.store.create_item("Source", "  ", "Content")
        self.item("a")
        with self.assertRaises(ValidationError):
            self.item("a")
        self.item("b")
        self.item("c")
        with patch.object(self.store, "MAX_ITEMS", 3):
            with self.assertRaises(ValidationError):
                self.item("d")
        self.link("b", "a")
        with patch.object(self.store, "MAX_LINKS", 1):
            with self.assertRaises(ValidationError):
                self.link("c", "a")


if __name__ == "__main__":
    unittest.main()
