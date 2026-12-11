"""Strict, side-effect-free validation of Ripple's portable graph format."""

from collections import deque
import json
import re

from .store import ValidationError

MAX_IMPORT_BYTES = 1024 * 1024
ITEM_KINDS = frozenset({"Source", "Assumption", "Decision", "Task"})
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}\Z")


class ImportSizeError(ValidationError):
    """The import exceeds the documented byte limit."""


def parse_project(raw: bytes):
    if len(raw) > MAX_IMPORT_BYTES:
        raise ImportSizeError("The JSON file must be at most 1 MiB")
    # Be independent of the host's recursion limit. Brackets inside quoted
    # content are ordinary text, including escaped quotes and backslashes.
    depth, in_string, escaped = 0, False, False
    for byte in raw:
        if in_string:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                in_string = False
        elif byte == 34:
            in_string = True
        elif byte in (91, 123):
            depth += 1
            if depth > 64:
                raise ValidationError("The JSON file is nested too deeply (maximum 64 levels)")
        elif byte in (93, 125):
            depth -= 1

    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValidationError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValidationError(f"Invalid JSON number: {value}")

    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=object_pairs,
                          parse_constant=invalid_constant)
    except UnicodeDecodeError:
        raise ValidationError("Use a UTF-8 encoded JSON file") from None
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}") from None
    except RecursionError:
        raise ValidationError("The JSON file is nested too deeply") from None


def validate_project(data, *, max_items=100, max_links=300):
    """Return a fresh validated copy. No database access or data coercion."""
    def record(value, fields, path):
        if not isinstance(value, dict):
            raise ValidationError(f"{path} must be an object")
        missing = fields - value.keys()
        extra = value.keys() - fields
        if missing:
            raise ValidationError(f"{path}: missing fields: {', '.join(sorted(missing))}")
        if extra:
            raise ValidationError(f"{path}: unknown fields: {', '.join(sorted(map(str, extra)))}")

    def text(value, path, limit):
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValidationError(f"{path} must be nonblank text, at most {limit} characters")
        # Lone surrogate escapes cannot be encoded into a valid UTF-8 store.
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValidationError(f"{path} must contain valid Unicode text") from None
        return value

    def identifier(value, path):
        if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
            raise ValidationError(f"{path}: use 1-100 ASCII letters, digits, underscores or hyphens; start with a letter or digit")
        return value

    record(data, {"schema_version", "items", "dependencies"}, "project")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValidationError("schema_version must be the integer 1")
    if not isinstance(data["items"], list) or not 1 <= len(data["items"]) <= max_items:
        raise ValidationError(f"items must contain 1-{max_items} items")
    if not isinstance(data["dependencies"], list) or len(data["dependencies"]) > max_links:
        raise ValidationError(f"dependencies must be a list of at most {max_links} links")

    items, ids = [], set()
    for index, value in enumerate(data["items"]):
        path = f"items[{index}]"
        record(value, {"id", "kind", "title", "content"}, path)
        item_id = identifier(value["id"], f"{path}.id")
        if item_id in ids:
            raise ValidationError(f"{path}.id: duplicate item id '{item_id}'")
        ids.add(item_id)
        if not isinstance(value["kind"], str) or value["kind"] not in ITEM_KINDS:
            raise ValidationError(f"{path}.kind must be Source, Assumption, Decision or Task")
        items.append({"id": item_id, "kind": value["kind"],
                      "title": text(value["title"], f"{path}.title", 200),
                      "content": text(value["content"], f"{path}.content", 20000)})

    links, seen = [], set()
    children, remaining = {i: [] for i in ids}, {i: 0 for i in ids}
    for index, value in enumerate(data["dependencies"]):
        path = f"dependencies[{index}]"
        record(value, {"dependent_id", "basis_id"}, path)
        dependent = identifier(value["dependent_id"], f"{path}.dependent_id")
        basis = identifier(value["basis_id"], f"{path}.basis_id")
        if dependent not in ids or basis not in ids:
            raise ValidationError(f"{path}: both endpoints must refer to items in this file")
        if dependent == basis:
            raise ValidationError(f"{path}: an item cannot depend on itself")
        if (dependent, basis) in seen:
            raise ValidationError(f"{path}: duplicate dependency '{dependent}' -> '{basis}'")
        seen.add((dependent, basis))
        links.append({"dependent_id": dependent, "basis_id": basis})
        children[basis].append(dependent)
        remaining[dependent] += 1

    ready = deque(i for i, count in remaining.items() if not count)
    visited = 0
    while ready:
        node = ready.popleft()
        visited += 1
        for dependent in children[node]:
            remaining[dependent] -= 1
            if remaining[dependent] == 0:
                ready.append(dependent)
    if visited != len(ids):
        raise ValidationError("dependencies contain a cycle; every chain must end at a foundation")
    return {"schema_version": 1, "items": items, "dependencies": links}
