"""Synthetic launch-planning graph. Seeding is atomic and never replaces a project."""

from .store import ConflictError

ITEMS = [
    ("pricing", "Source", "Pricing & free-tier limits", "Free tier: 10,000 requests per month.\nPaid plan: $29 per month for 100,000 requests."),
    ("terms", "Source", "Commercial use policy", "Commercial pilots are permitted on the free tier. No attribution is required."),
    ("residency", "Source", "Data hosting regions", "Provider A offers an EU hosting region for pilot workspaces."),
    ("capacity", "Assumption", "Pilot capacity plan", "Plan for 5,000 requests per month. Check this plan against the provider's current limits."),
    ("budget", "Assumption", "API budget estimate", "The API budget for the pilot is $0, based on the free-tier allowance."),
    ("region", "Assumption", "EU hosting availability", "We can keep the pilot's data in the EU using the provider's EU region."),
    ("provider", "Decision", "Use Provider A", "Use Provider A on the free tier for the pilot, subject to capacity, budget and hosting requirements."),
    ("rollout", "Decision", "Approve the pilot launch", "Launch the pilot once the provider integration and budget are confirmed."),
    ("integration", "Task", "Build the API integration", "Implement the Provider A client and configure its request limits."),
    ("billing", "Task", "Configure billing alerts", "Configure alerts against the approved API budget."),
    ("launch", "Task", "Schedule the pilot release", "Prepare a release date based on the approved launch decision."),
    ("logo", "Task", "Create the product identity", "Choose typography and a logo for the product launch."),
    ("copy", "Task", "Write the landing page", "Prepare launch copy using the approved product identity."),
]
LINKS = [
    ("capacity", "pricing"), ("budget", "pricing"), ("region", "residency"),
    ("provider", "capacity"), ("provider", "budget"), ("provider", "terms"),
    ("provider", "region"), ("rollout", "provider"), ("integration", "provider"),
    ("billing", "budget"), ("launch", "rollout"), ("copy", "logo"),
]


def seed_demo(store):
    with store._transaction():
        if store._rows("MATCH (n:Item) RETURN count(n) AS n")[0]["n"]:
            raise ConflictError("The demo can only be loaded into an empty workspace")
        now = store._now()
        for item_id, kind, title, content in ITEMS:
            store._rows(
                "CREATE (:Item {id:$id, kind:$kind, title:$title, content:$content, "
                "revision:1, created_at:$now, updated_at:$now})",
                {"id": item_id, "kind": kind, "title": title, "content": content, "now": now},
            )
        for dependent, basis in LINKS:
            store._rows(
                "MATCH (n:Item {id:$dependent}), (b:Item {id:$basis}) CREATE (n)-[:DEPENDS_ON]->(b)",
                {"dependent": dependent, "basis": basis},
            )
        store._bump_project_version()
        store._rows("MATCH (p:Workspace {id:'workspace'}) SET p.is_demo=true")
