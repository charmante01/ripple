"""Transactional domain service backed by a real embedded Relate graph.

One local project per store. All public operations are serialized on this
connection; Relate owns persistence and transactions. No network or LLM needed.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import RLock
from uuid import uuid4

import relate


class ValidationError(ValueError):
    """Invalid input or an operation that violates the project rules."""


class NotFoundError(LookupError):
    """The requested item does not exist."""


class ConflictError(RuntimeError):
    """Stale revision, blocked review, or an already processed impact."""


ITEM_FIELDS = """
n.id AS id, n.kind AS kind, n.title AS title, n.content AS content,
n.revision AS revision, n.created_at AS created_at, n.updated_at AS updated_at
"""
CHANGE_FIELDS = """
c.id AS id, c.kind AS kind, c.item_id AS item_id,
c.old_title AS old_title, c.new_title AS new_title,
c.old_content AS old_content, c.new_content AS new_content,
c.old_revision AS old_revision, c.new_revision AS new_revision,
c.dependency_id AS dependency_id, c.created_at AS created_at
"""


class RippleStore:
    MAX_ITEMS = 100
    MAX_LINKS = 300
    MAX_PATHS = 3
    KINDS = frozenset({"Source", "Assumption", "Decision", "Task"})

    def __init__(self, database: str | Path):
        self._lock = RLock()
        self._conn = relate.connect(str(database))
        self._conn.autocommit = False
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    @contextmanager
    def _transaction(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("Store is closed")
            try:
                yield
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def _rows(self, statement, params=None):
        return self._conn.execute(statement, params or {}).fetchall()

    @staticmethod
    def _text(value, name, *, limit, allow_empty=False):
        if not isinstance(value, str) or len(value) > limit:
            raise ValidationError(f"{name} must be text, at most {limit} characters")
        if not allow_empty and not value.strip():
            raise ValidationError(f"{name} must not be blank")
        return value

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="microseconds")

    def _project_version(self):
        rows = self._rows("MATCH (p:Workspace {id:'workspace'}) RETURN p.version AS version")
        return rows[0]["version"] if rows else "initial"

    def _bump_project_version(self):
        version = uuid4().hex
        self._rows("MERGE (p:Workspace {id:'workspace'}) SET p.version=$version", {"version": version})
        return version

    def _version(self):
        with self._transaction():
            return self._project_version()

    def _is_demo(self):
        with self._transaction():
            rows = self._rows("MATCH (p:Workspace {id:'workspace'}) RETURN p.is_demo AS is_demo")
            return bool(rows and rows[0]["is_demo"])

    def _item(self, item_id):
        rows = self._rows(f"MATCH (n:Item {{id:$id}}) RETURN {ITEM_FIELDS}", {"id": item_id})
        if not rows:
            raise NotFoundError(f"Unknown item: {item_id}")
        return dict(rows[0])

    @staticmethod
    def _expect_revision(item, expected_revision):
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValidationError("expected_revision must be a positive integer")
        if item["revision"] != expected_revision:
            raise ConflictError("Item changed; reload it before saving or reviewing")

    def _pending(self, item_id=None):
        where = " AND n.id=$item_id" if item_id is not None else ""
        return [dict(r) for r in self._rows(
            "MATCH (i:Impact)-[:AFFECTS]->(n:Item), (i)-[:CAUSED_BY]->(c:Change) "
            "WHERE i.status='pending'" + where + " RETURN i.id AS impact_id, "
            "n.id AS affected_id, i.paths_json AS paths_json, i.more_paths AS more_paths, "
            + CHANGE_FIELDS + " ORDER BY c.created_at, c.id, i.id",
            {"item_id": item_id} if item_id is not None else {},
        )]

    def create_item(self, kind, title, content, *, item_id=None):
        if not isinstance(kind, str) or kind not in self.KINDS:
            raise ValidationError("kind must be Source, Assumption, Decision or Task")
        self._text(title, "title", limit=200)
        self._text(content, "content", limit=20000)
        item_id = uuid4().hex if item_id is None else self._text(item_id, "item_id", limit=100)
        with self._transaction():
            if self._rows("MATCH (n:Item {id:$id}) RETURN n.id AS id", {"id": item_id}):
                raise ValidationError("Item id already exists")
            if self._rows("MATCH (n:Item) RETURN count(n) AS n")[0]["n"] >= self.MAX_ITEMS:
                raise ValidationError(f"Project limit: {self.MAX_ITEMS} items")
            now = self._now()
            self._rows(
                "CREATE (:Item {id:$id, kind:$kind, title:$title, content:$content, "
                "revision:1, created_at:$now, updated_at:$now})",
                {"id": item_id, "kind": kind, "title": title, "content": content, "now": now},
            )
            result = self._item(item_id)
            self._bump_project_version()
            return result

    def get_item(self, item_id):
        with self._transaction():
            item = self._item(item_id)
            item["status"] = "needs_review" if self._pending(item_id) else "up_to_date"
            return item

    def list_items(self):
        with self._transaction():
            pending = {r["affected_id"] for r in self._pending()}
            return [dict(r, status="needs_review" if r["id"] in pending else "up_to_date")
                    for r in self._rows(f"MATCH (n:Item) RETURN {ITEM_FIELDS} ORDER BY n.id")]

    def workspace_snapshot(self):
        """Consistent view for the local UI, serialized against all mutations."""
        with self._lock:
            return {"items": self.list_items(), "dependencies": self.list_dependencies(),
                    "queue": self.review_queue(), "workspace_version": self._version(),
                    "is_demo": self._is_demo()}

    def preview_import(self, project):
        from .project_io import validate_project
        validated = validate_project(project, max_items=self.MAX_ITEMS, max_links=self.MAX_LINKS)
        with self._lock:
            snapshot = self.workspace_snapshot()
            return {"item_count": len(validated["items"]),
                    "dependency_count": len(validated["dependencies"]),
                    "kinds": {kind: sum(i["kind"] == kind for i in validated["items"]) for kind in sorted(self.KINDS)},
                    "current_item_count": len(snapshot["items"]),
                    "current_review_count": len(snapshot["queue"]),
                    "workspace_version": snapshot["workspace_version"]}

    def _write_import(self, project):
        now = self._now()
        for item in project["items"]:
            self._rows("CREATE (:Item {id:$id, kind:$kind, title:$title, content:$content, "
                       "revision:1, created_at:$now, updated_at:$now})", dict(item, now=now))
        for link in project["dependencies"]:
            self._rows("MATCH (n:Item {id:$dependent_id}), (b:Item {id:$basis_id}) "
                       "CREATE (n)-[:DEPENDS_ON]->(b)", link)

    def import_project(self, project, *, expected_version, replace=False):
        """Validate first, then atomically replace the graph and its history.

        The preview token covers content, topology AND review changes. Requiring
        explicit replacement and that token prevents stale imports overwriting
        work performed since the user inspected the preview.
        """
        from .project_io import validate_project
        validated = validate_project(project, max_items=self.MAX_ITEMS, max_links=self.MAX_LINKS)
        if type(replace) is not bool:
            raise ValidationError("replace must be a boolean")
        if not isinstance(expected_version, str) or not expected_version:
            raise ValidationError("expected_version is required; validate the file first")
        with self._transaction():
            if expected_version != self._project_version():
                raise ConflictError("The workspace changed since validation. Check the file again before importing.")
            existing = self._rows("MATCH (n:Item) RETURN count(n) AS n")[0]["n"]
            if existing and not replace:
                raise ConflictError("Explicit replacement confirmation is required for a nonempty workspace")
            for label in ("Review", "Impact", "Change", "Item"):
                self._rows(f"MATCH (n:{label}) DETACH DELETE n")
            self._write_import(validated)
            version = self._bump_project_version()
            self._rows("MATCH (p:Workspace {id:'workspace'}) SET p.is_demo=false")
            return {"item_count": len(validated["items"]),
                    "dependency_count": len(validated["dependencies"]),
                    "workspace_version": version}

    def item_details(self, item_id):
        with self._lock:
            return {"item": self.get_item(item_id), "changes": self.change_history(item_id),
                    "reviews": self.review_history(item_id)}

    def _dependents(self, root_id):
        """Breadth-first graph queries avoid enumerating exponentially many paths."""
        seen, frontier = {root_id}, [root_id]
        while frontier:
            rows = self._rows(
                "MATCH (n:Item)-[:DEPENDS_ON]->(basis:Item) "
                "WHERE basis.id IN $frontier RETURN DISTINCT n.id AS id",
                {"frontier": frontier},
            )
            frontier = sorted({r["id"] for r in rows} - seen)
            seen.update(frontier)
        return seen - {root_id}

    def _links(self):
        return [dict(r) for r in self._rows(
            "MATCH (n:Item)-[:DEPENDS_ON]->(basis:Item) "
            "RETURN n.id AS dependent_id, basis.id AS basis_id "
            "ORDER BY dependent_id, basis_id"
        )]

    def list_dependencies(self):
        with self._transaction():
            return self._links()

    def _record_change(self, old, new, kind, dependency_id=""):
        event = {"id": uuid4().hex, "kind": kind, "item_id": old["id"],
                 "old_title": old["title"], "new_title": new["title"],
                 "old_content": old["content"], "new_content": new["content"],
                 "old_revision": old["revision"], "new_revision": new["revision"],
                 "dependency_id": dependency_id, "created_at": new["updated_at"]}
        self._rows(
            "MATCH (n:Item {id:$item_id}) CREATE (c:Change {id:$id, kind:$kind, "
            "item_id:$item_id, old_title:$old_title, new_title:$new_title, "
            "old_content:$old_content, new_content:$new_content, old_revision:$old_revision, "
            "new_revision:$new_revision, dependency_id:$dependency_id, created_at:$created_at})"
            "-[:CHANGED]->(n)", event,
        )
        return event

    def _create_impacts(self, event, *, include_root=False):
        root = event["item_id"]
        targets = self._dependents(root)
        if include_root:
            targets.add(root)
        items = {r["id"]: dict(r) for r in self._rows(f"MATCH (n:Item) RETURN {ITEM_FIELDS}")}
        adjacency = {item_id: [] for item_id in items}
        for link in self._links():
            adjacency[link["dependent_id"]].append(link["basis_id"])
        viable = targets | {root}
        for target in sorted(targets):
            # Snapshot at most 3 explanation paths and probe one extra. Restrict
            # traversal to nodes that can reach root, avoiding dead-end expansion.
            samples = []

            def walk(node, path):
                if len(samples) > self.MAX_PATHS:
                    return
                if node == root:
                    samples.append(path)
                    return
                for basis in adjacency[node]:
                    if basis in viable and basis not in path:
                        walk(basis, path + [basis])
                        if len(samples) > self.MAX_PATHS:
                            return

            walk(target, [target])
            paths = [[{"id": n, "title": items[n]["title"], "kind": items[n]["kind"]}
                      for n in path] for path in samples[:self.MAX_PATHS]]
            self._rows(
                "MATCH (n:Item {id:$item_id}), (c:Change {id:$change_id}) "
                "CREATE (i:Impact {id:$id, status:'pending', paths_json:$paths, more_paths:$more}), "
                "(i)-[:AFFECTS]->(n), (i)-[:CAUSED_BY]->(c)",
                {"id": uuid4().hex, "item_id": target, "change_id": event["id"],
                 "paths": json.dumps(paths, ensure_ascii=False), "more": len(samples) > self.MAX_PATHS},
            )
        return sorted(targets)

    def update_item(self, item_id, *, title=None, content=None, expected_revision):
        """Edit content/title; identical saves create neither revisions nor impacts."""
        if title is not None:
            self._text(title, "title", limit=200)
        if content is not None:
            self._text(content, "content", limit=20000)
        with self._transaction():
            old = self._item(item_id)
            self._expect_revision(old, expected_revision)
            new_title = old["title"] if title is None else title
            new_content = old["content"] if content is None else content
            if (new_title, new_content) == (old["title"], old["content"]):
                return {"item": old, "change": None, "affected_ids": []}
            self._rows(
                "MATCH (n:Item {id:$id}) SET n.title=$title, n.content=$content, "
                "n.revision=$revision, n.updated_at=$now",
                {"id": item_id, "title": new_title, "content": new_content,
                 "revision": old["revision"] + 1, "now": self._now()},
            )
            new = self._item(item_id)
            event = self._record_change(old, new, "content_updated")
            affected = self._create_impacts(event)
            self._bump_project_version()
            return {"item": new, "change": event, "affected_ids": affected}

    def add_dependency(self, dependent_id, basis_id, *, expected_revision):
        """New evidence requires review of the dependent itself and its descendants."""
        with self._transaction():
            old = self._item(dependent_id)
            self._item(basis_id)
            self._expect_revision(old, expected_revision)
            if dependent_id == basis_id:
                raise ValidationError("An item cannot depend on itself")
            links = self._links()
            if any(l["dependent_id"] == dependent_id and l["basis_id"] == basis_id for l in links):
                raise ValidationError("Dependency already exists")
            if len(links) >= self.MAX_LINKS:
                raise ValidationError(f"Project limit: {self.MAX_LINKS} dependencies")
            if basis_id in self._dependents(dependent_id):
                raise ValidationError("Dependency would create a cycle")
            self._rows(
                "MATCH (n:Item {id:$dependent}), (basis:Item {id:$basis}) "
                "CREATE (n)-[:DEPENDS_ON]->(basis)",
                {"dependent": dependent_id, "basis": basis_id},
            )
            self._rows(
                "MATCH (n:Item {id:$id}) SET n.revision=$revision, n.updated_at=$now",
                {"id": dependent_id, "revision": old["revision"] + 1, "now": self._now()},
            )
            new = self._item(dependent_id)
            event = self._record_change(old, new, "dependency_added", basis_id)
            affected = self._create_impacts(event, include_root=True)
            self._bump_project_version()
            return {"item": new, "change": event, "affected_ids": affected}

    def review_queue(self):
        """One card per item, one explicit reason per still-unreviewed change."""
        with self._transaction():
            rows = self._pending()
            pending_ids = {r["affected_id"] for r in rows}
            grouped = {}
            for row in rows:
                item_id = row["affected_id"]
                if item_id not in grouped:
                    grouped[item_id] = {"item": self._item(item_id), "reasons": [], "blocked_by": []}
                change = {key: value for key, value in row.items()
                          if key not in {"impact_id", "affected_id", "paths_json", "more_paths"}}
                grouped[item_id]["reasons"].append({
                    "impact_id": row["impact_id"], "change": change,
                    "paths": json.loads(row["paths_json"]), "more_paths": row["more_paths"],
                })
            for link in self._links():
                card = grouped.get(link["dependent_id"])
                if card and link["basis_id"] in pending_ids:
                    card["blocked_by"].append(link["basis_id"])
            for card in grouped.values():
                card["can_confirm"] = not card["blocked_by"]
                card["item"]["status"] = "needs_review"
            return sorted(grouped.values(), key=lambda c: (not c["can_confirm"], c["item"]["id"]))

    def confirm_review(self, item_id, impact_ids, *, comment, expected_revision):
        self._text(comment, "comment", limit=4000)
        if (not isinstance(impact_ids, list) or not impact_ids
                or any(not isinstance(i, str) or not i for i in impact_ids)
                or len(set(impact_ids)) != len(impact_ids)):
            raise ValidationError("Select a nonempty list of unique impact ids")
        with self._transaction():
            item = self._item(item_id)
            self._expect_revision(item, expected_revision)
            available = {r["impact_id"] for r in self._pending(item_id)}
            if not set(impact_ids) <= available:
                raise ConflictError("Some selected reasons are missing or already reviewed; reload")
            pending_ids = {r["affected_id"] for r in self._pending()}
            blocked = [l["basis_id"] for l in self._links()
                       if l["dependent_id"] == item_id and l["basis_id"] in pending_ids]
            if blocked:
                raise ConflictError("Review immediate dependencies first: " + ", ".join(blocked))
            review = {"id": uuid4().hex, "item_id": item_id, "comment": comment.strip(),
                      "item_revision": item["revision"], "created_at": self._now()}
            self._rows(
                "MATCH (n:Item {id:$item_id}) CREATE (r:Review {id:$id, comment:$comment, "
                "item_revision:$item_revision, created_at:$created_at})-[:REVIEWS]->(n)", review,
            )
            for impact_id in impact_ids:
                self._rows(
                    "MATCH (r:Review {id:$review_id}), (i:Impact {id:$impact_id}) "
                    "SET i.status='reviewed' CREATE (r)-[:RESOLVES]->(i)",
                    {"review_id": review["id"], "impact_id": impact_id},
                )
            self._bump_project_version()
            return dict(review, impact_ids=list(impact_ids),
                        status="needs_review" if available - set(impact_ids) else "up_to_date")

    def change_history(self, item_id):
        with self._transaction():
            self._item(item_id)
            return [dict(r) for r in self._rows(
                f"MATCH (c:Change)-[:CHANGED]->(n:Item {{id:$id}}) RETURN {CHANGE_FIELDS} "
                "ORDER BY c.new_revision", {"id": item_id},
            )]

    def review_history(self, item_id):
        with self._transaction():
            self._item(item_id)
            rows = self._rows(
                "MATCH (r:Review)-[:REVIEWS]->(n:Item {id:$id}), (r)-[:RESOLVES]->(i:Impact) "
                "RETURN r.id AS id, r.comment AS comment, r.item_revision AS item_revision, "
                "r.created_at AS created_at, i.id AS impact_id ORDER BY r.created_at, r.id, i.id",
                {"id": item_id},
            )
            grouped = {}
            for row in rows:
                review = grouped.setdefault(row["id"], {k: v for k, v in row.items() if k != "impact_id"})
                review.setdefault("impact_ids", []).append(row["impact_id"])
            return list(grouped.values())
