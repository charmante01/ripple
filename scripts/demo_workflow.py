"""Run with: python -m scripts.demo_workflow (no keys or server required)."""

from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from ripple import RippleStore


def run():
    out = Path(__file__).resolve().parents[1] / "outputs"
    out.mkdir(exist_ok=True)
    database = out / f"workflow-{uuid4().hex[:8]}.rl"
    with RippleStore(database) as store:
        # Synthetic scenario; limits and terms do not describe a real provider.
        for item_id, kind, title, content in [
            ("limits", "Source", "Provider A free-tier limit", "10000 requests per month"),
            ("terms", "Source", "Provider A pilot terms", "Commercial pilots allowed"),
            ("capacity", "Assumption", "Pilot capacity requirement", "Support 5000 requests; plan against the provider limit"),
            ("vendor", "Decision", "Use Provider A", "Use the free plan for the pilot"),
            ("integration", "Task", "Build Provider A integration", "Configure the API client"),
            ("branding", "Task", "Prepare product logo", "Choose the launch artwork"),
        ]:
            store.create_item(kind, title, content, item_id=item_id)
        for dependent, basis in [("capacity", "limits"), ("vendor", "capacity"),
                                 ("vendor", "terms"), ("integration", "vendor"),
                                 ("integration", "capacity")]:
            store.add_dependency(dependent, basis,
                expected_revision=store.get_item(dependent)["revision"])

        # Establish the initial reviewed baseline. Adding evidence itself needs review.
        while queue := store.review_queue():
            card = next(c for c in queue if c["can_confirm"])
            store.confirm_review(card["item"]["id"], [r["impact_id"] for r in card["reasons"]],
                comment="Initial project reviewed against the original provider documentation",
                expected_revision=card["item"]["revision"])

        first = store.update_item("limits", content="1000 requests per month", expected_revision=1)
        queue_after_first = store.review_queue()
        second = store.update_item("terms", content="Commercial pilots require a paid plan", expected_revision=1)
        card = next(c for c in store.review_queue() if c["item"]["id"] == "capacity")
        store.confirm_review("capacity", [r["impact_id"] for r in card["reasons"]],
            comment="Demand estimate remains 5000; the provider decision must account for the lower limit",
            expected_revision=card["item"]["revision"])
        card = next(c for c in store.review_queue() if c["item"]["id"] == "vendor")
        first_impact = next(r["impact_id"] for r in card["reasons"]
                            if r["change"]["id"] == first["change"]["id"])
        store.confirm_review("vendor", [first_impact],
            comment="Provider selection remains provisional; terms change requires separate review",
            expected_revision=card["item"]["revision"])
        remaining = store.review_queue()
        assert next(c for c in remaining if c["item"]["id"] == "vendor")["reasons"][0]["change"]["id"] == second["change"]["id"]

    with RippleStore(database) as reopened:
        assert reopened.review_queue() == remaining
        report = {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "synthetic_data": True,
            "database": str(database.relative_to(out.parent)),
            "first_change": first,
            "queue_after_first_change": queue_after_first,
            "remaining_queue_after_partial_confirmation": reopened.review_queue(),
            "vendor_review_history": reopened.review_history("vendor"),
            "independent_item": reopened.get_item("branding"),
            "reopen_verified": True,
        }
    report_path = out / "workflow-demo.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Persistent store: {database}")
    print(f"Full report: {report_path}")
    print("Verified: transitive impacts, separate causes, partial confirmation, persistent reopen.")


if __name__ == "__main__":
    run()
