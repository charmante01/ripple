/* Zero-backend browser demo engine mirroring ripple/store.py, ripple/project_io.py, and ripple/api.py. */
(function (root) {
  "use strict";

  const MAX_ITEMS = 100;
  const MAX_LINKS = 300;
  const MAX_PATHS = 3;
  const MAX_IMPORT_BYTES = 1024 * 1024;
  const MAX_JSON_DEPTH = 64;
  const STORAGE_KEY = "ripple.browserDemo.v1";
  const KINDS = new Set(["Source", "Assumption", "Decision", "Task"]);
  const SORTED_KINDS = ["Assumption", "Decision", "Source", "Task"];
  const ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$/;

  class DemoError extends Error {
    constructor(message, code, status) {
      super(message);
      this.name = "DemoError";
      this.code = code;
      this.status = status;
    }
  }

  class ValidationError extends DemoError {
    constructor(message) {
      super(message, "validation_error", 422);
      this.name = "ValidationError";
    }
  }

  class ImportSizeError extends ValidationError {
    constructor(message) {
      super(message);
      this.name = "ImportSizeError";
      this.code = "import_too_large";
      this.status = 413;
    }
  }

  class NotFoundError extends DemoError {
    constructor(message) {
      super(message, "not_found", 404);
      this.name = "NotFoundError";
    }
  }

  class ConflictError extends DemoError {
    constructor(message) {
      super(message, "conflict", 409);
      this.name = "ConflictError";
    }
  }

  function cmpStr(a, b) {
    return a < b ? -1 : a > b ? 1 : 0;
  }

  function isPlainObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function hasLoneSurrogate(str) {
    for (let i = 0; i < str.length; i += 1) {
      const code = str.charCodeAt(i);
      if (code >= 0xd800 && code <= 0xdbff) {
        const next = i + 1 < str.length ? str.charCodeAt(i + 1) : 0;
        if (next >= 0xdc00 && next <= 0xdfff) {
          i += 1;
        } else {
          return true;
        }
      } else if (code >= 0xdc00 && code <= 0xdfff) {
        return true;
      }
    }
    return false;
  }

  function codePointLength(str) {
    let count = 0;
    for (let i = 0; i < str.length; i += 1) {
      const code = str.charCodeAt(i);
      if (code >= 0xd800 && code <= 0xdbff && i + 1 < str.length) {
        const next = str.charCodeAt(i + 1);
        if (next >= 0xdc00 && next <= 0xdfff) i += 1;
      }
      count += 1;
    }
    return count;
  }

  function randomHexId() {
    if (root.crypto && typeof root.crypto.getRandomValues === "function") {
      const bytes = new Uint8Array(16);
      root.crypto.getRandomValues(bytes);
      return Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
    }
    let out = "";
    for (let i = 0; i < 32; i += 1) {
      out += Math.floor(Math.random() * 16).toString(16);
    }
    return out;
  }

  function utf8ByteLength(str) {
    if (typeof TextEncoder !== "undefined") {
      return new TextEncoder().encode(str).byteLength;
    }
    let bytes = 0;
    for (let i = 0; i < str.length; i += 1) {
      const code = str.charCodeAt(i);
      if (code < 0x80) bytes += 1;
      else if (code < 0x800) bytes += 2;
      else if (code >= 0xd800 && code <= 0xdbff) {
        bytes += 4;
        i += 1;
      } else bytes += 3;
    }
    return bytes;
  }

  function parseProject(raw) {
    let text;
    if (raw instanceof Uint8Array) {
      if (raw.byteLength > MAX_IMPORT_BYTES) {
        throw new ImportSizeError("The JSON file must be at most 1 MiB");
      }
      try {
        text = new TextDecoder("utf-8", { fatal: true }).decode(raw);
      } catch {
        throw new ValidationError("Use a UTF-8 encoded JSON file");
      }
    } else if (typeof raw === "string") {
      if (utf8ByteLength(raw) > MAX_IMPORT_BYTES) {
        throw new ImportSizeError("The JSON file must be at most 1 MiB");
      }
      text = raw;
    } else {
      throw new ValidationError("Invalid JSON input");
    }

    if (text.length > 0 && text.charCodeAt(0) === 0xfeff) {
      text = text.slice(1);
    }

    let pos = 0;
    let line = 1;
    let col = 1;
    const len = text.length;

    function syntaxError(msg) {
      throw new ValidationError(`Invalid JSON at line ${line}, column ${col}: ${msg}`);
    }

    function advance() {
      const ch = text.charCodeAt(pos);
      pos += 1;
      if (ch === 10) {
        line += 1;
        col = 1;
      } else {
        col += 1;
      }
      return ch;
    }

    function skipWs() {
      while (pos < len) {
        const ch = text.charCodeAt(pos);
        if (ch === 32 || ch === 9 || ch === 10 || ch === 13) advance();
        else break;
      }
    }

    function parseString() {
      advance(); // opening quote
      let out = "";
      while (pos < len) {
        const ch = text.charCodeAt(pos);
        if (ch === 34) {
          advance();
          return out;
        }
        if (ch < 32) syntaxError("Unescaped control character in string");
        if (ch === 92) {
          advance();
          if (pos >= len) syntaxError("Unterminated escape sequence");
          const esc = advance();
          switch (esc) {
            case 34: out += '"'; break;
            case 92: out += "\\"; break;
            case 47: out += "/"; break;
            case 98: out += "\b"; break;
            case 102: out += "\f"; break;
            case 110: out += "\n"; break;
            case 114: out += "\r"; break;
            case 116: out += "\t"; break;
            case 117: {
              if (pos + 4 > len) syntaxError("Invalid Unicode escape");
              const hex = text.slice(pos, pos + 4);
              if (!/^[0-9a-fA-F]{4}$/.test(hex)) syntaxError("Invalid Unicode escape");
              for (let k = 0; k < 4; k += 1) advance();
              out += String.fromCharCode(parseInt(hex, 16));
              break;
            }
            default:
              syntaxError("Invalid escape character");
          }
        } else {
          out += String.fromCharCode(advance());
        }
      }
      syntaxError("Unterminated string");
    }

    function parseNumber() {
      const start = pos;
      if (text.charCodeAt(pos) === 45) advance();
      if (pos >= len) syntaxError("Invalid number");
      const first = text.charCodeAt(pos);
      if (first === 48) {
        advance();
      } else if (first >= 49 && first <= 57) {
        while (pos < len && text.charCodeAt(pos) >= 48 && text.charCodeAt(pos) <= 57) advance();
      } else {
        syntaxError("Invalid number");
      }
      if (pos < len && text.charCodeAt(pos) === 46) {
        advance();
        if (pos >= len || text.charCodeAt(pos) < 48 || text.charCodeAt(pos) > 57) {
          syntaxError("Invalid fractional number");
        }
        while (pos < len && text.charCodeAt(pos) >= 48 && text.charCodeAt(pos) <= 57) advance();
      }
      if (pos < len && (text.charCodeAt(pos) === 101 || text.charCodeAt(pos) === 69)) {
        advance();
        if (pos < len && (text.charCodeAt(pos) === 43 || text.charCodeAt(pos) === 45)) advance();
        if (pos >= len || text.charCodeAt(pos) < 48 || text.charCodeAt(pos) > 57) {
          syntaxError("Invalid exponent");
        }
        while (pos < len && text.charCodeAt(pos) >= 48 && text.charCodeAt(pos) <= 57) advance();
      }
      const num = Number(text.slice(start, pos));
      if (!Number.isFinite(num)) {
        throw new ValidationError(`Invalid JSON number: ${text.slice(start, pos)}`);
      }
      return num;
    }

    function parseArray(depth) {
      if (depth > MAX_JSON_DEPTH) {
        throw new ValidationError(`The JSON file is nested too deeply (maximum ${MAX_JSON_DEPTH} levels)`);
      }
      advance(); // [
      skipWs();
      const arr = [];
      if (pos < len && text.charCodeAt(pos) === 93) {
        advance();
        return arr;
      }
      while (true) {
        arr.push(parseValue(depth));
        skipWs();
        if (pos >= len) syntaxError("Unterminated array");
        const ch = text.charCodeAt(pos);
        if (ch === 93) {
          advance();
          return arr;
        }
        if (ch !== 44) syntaxError("Expected ',' or ']' in array");
        advance();
        skipWs();
      }
    }

    function parseObject(depth) {
      if (depth > MAX_JSON_DEPTH) {
        throw new ValidationError(`The JSON file is nested too deeply (maximum ${MAX_JSON_DEPTH} levels)`);
      }
      advance(); // {
      skipWs();
      const obj = {};
      const seenKeys = new Set();
      if (pos < len && text.charCodeAt(pos) === 125) {
        advance();
        return obj;
      }
      while (true) {
        if (pos >= len || text.charCodeAt(pos) !== 34) {
          syntaxError("Expecting property name enclosed in double quotes");
        }
        const key = parseString();
        if (seenKeys.has(key)) {
          throw new ValidationError(`Duplicate JSON key: ${key}`);
        }
        seenKeys.add(key);
        skipWs();
        if (pos >= len || text.charCodeAt(pos) !== 58) syntaxError("Expected ':' after property name");
        advance();
        skipWs();
        const value = parseValue(depth);
        Object.defineProperty(obj, key, {
          value,
          enumerable: true,
          writable: true,
          configurable: true,
        });
        skipWs();
        if (pos >= len) syntaxError("Unterminated object");
        const ch = text.charCodeAt(pos);
        if (ch === 125) {
          advance();
          return obj;
        }
        if (ch !== 44) syntaxError("Expected ',' or '}' in object");
        advance();
        skipWs();
      }
    }

    function parseLiteral(expected, value) {
      if (text.slice(pos, pos + expected.length) !== expected) {
        syntaxError(`Unexpected token while parsing ${expected}`);
      }
      for (let i = 0; i < expected.length; i += 1) advance();
      return value;
    }

    function parseValue(depth) {
      skipWs();
      if (pos >= len) syntaxError("Unexpected end of JSON input");
      const ch = text.charCodeAt(pos);
      if (ch === 123) return parseObject(depth + 1);
      if (ch === 91) return parseArray(depth + 1);
      if (ch === 34) return parseString();
      if (ch === 116) return parseLiteral("true", true);
      if (ch === 102) return parseLiteral("false", false);
      if (ch === 110) return parseLiteral("null", null);
      if (ch === 45 || (ch >= 48 && ch <= 57)) return parseNumber();
      syntaxError(`Unexpected character '${text[pos]}'`);
    }

    const result = parseValue(0);
    skipWs();
    if (pos !== len) syntaxError("Extra data after JSON value");
    return result;
  }

  function validateProject(data, { maxItems = MAX_ITEMS, maxLinks = MAX_LINKS } = {}) {
    function record(value, fields, path) {
      if (!isPlainObject(value)) {
        throw new ValidationError(`${path} must be an object`);
      }
      const keys = Object.keys(value);
      const keySet = new Set(keys);
      const missing = [...fields].filter(f => !keySet.has(f)).sort(cmpStr);
      const extra = keys.filter(k => !fields.has(k)).sort(cmpStr);
      if (missing.length) {
        throw new ValidationError(`${path}: missing fields: ${missing.join(", ")}`);
      }
      if (extra.length) {
        throw new ValidationError(`${path}: unknown fields: ${extra.join(", ")}`);
      }
    }

    function textField(value, path, limit) {
      if (typeof value !== "string" || !value.trim() || codePointLength(value) > limit) {
        throw new ValidationError(`${path} must be nonblank text, at most ${limit} characters`);
      }
      if (hasLoneSurrogate(value)) {
        throw new ValidationError(`${path} must contain valid Unicode text`);
      }
      return value;
    }

    function identifier(value, path) {
      if (typeof value !== "string" || !ID_PATTERN.test(value)) {
        throw new ValidationError(
          `${path}: use 1-100 ASCII letters, digits, underscores or hyphens; start with a letter or digit`
        );
      }
      return value;
    }

    record(data, new Set(["schema_version", "items", "dependencies"]), "project");
    if (typeof data.schema_version !== "number" || !Number.isInteger(data.schema_version) || data.schema_version !== 1) {
      throw new ValidationError("schema_version must be the integer 1");
    }
    if (!Array.isArray(data.items) || data.items.length < 1 || data.items.length > maxItems) {
      throw new ValidationError(`items must contain 1-${maxItems} items`);
    }
    if (!Array.isArray(data.dependencies) || data.dependencies.length > maxLinks) {
      throw new ValidationError(`dependencies must be a list of at most ${maxLinks} links`);
    }

    const items = [];
    const ids = new Set();
    const itemFields = new Set(["id", "kind", "title", "content"]);
    for (let i = 0; i < data.items.length; i += 1) {
      const value = data.items[i];
      const path = `items[${i}]`;
      record(value, itemFields, path);
      const itemId = identifier(value.id, `${path}.id`);
      if (ids.has(itemId)) {
        throw new ValidationError(`${path}.id: duplicate item id '${itemId}'`);
      }
      ids.add(itemId);
      if (typeof value.kind !== "string" || !KINDS.has(value.kind)) {
        throw new ValidationError(`${path}.kind must be Source, Assumption, Decision or Task`);
      }
      items.push({
        id: itemId,
        kind: value.kind,
        title: textField(value.title, `${path}.title`, 200),
        content: textField(value.content, `${path}.content`, 20000),
      });
    }

    const links = [];
    const seen = new Set();
    const children = new Map();
    const remaining = new Map();
    for (const id of ids) {
      children.set(id, []);
      remaining.set(id, 0);
    }

    const depFields = new Set(["dependent_id", "basis_id"]);
    for (let i = 0; i < data.dependencies.length; i += 1) {
      const value = data.dependencies[i];
      const path = `dependencies[${i}]`;
      record(value, depFields, path);
      const dependent = identifier(value.dependent_id, `${path}.dependent_id`);
      const basis = identifier(value.basis_id, `${path}.basis_id`);
      if (!ids.has(dependent) || !ids.has(basis)) {
        throw new ValidationError(`${path}: both endpoints must refer to items in this file`);
      }
      if (dependent === basis) {
        throw new ValidationError(`${path}: an item cannot depend on itself`);
      }
      const key = `${dependent}\0${basis}`;
      if (seen.has(key)) {
        throw new ValidationError(`${path}: duplicate dependency '${dependent}' -> '${basis}'`);
      }
      seen.add(key);
      links.push({ dependent_id: dependent, basis_id: basis });
      children.get(basis).push(dependent);
      remaining.set(dependent, remaining.get(dependent) + 1);
    }

    const ready = [];
    for (const [id, count] of remaining.entries()) {
      if (count === 0) ready.push(id);
    }
    let head = 0;
    let visited = 0;
    while (head < ready.length) {
      const node = ready[head];
      head += 1;
      visited += 1;
      for (const dep of children.get(node)) {
        const nextCount = remaining.get(dep) - 1;
        remaining.set(dep, nextCount);
        if (nextCount === 0) ready.push(dep);
      }
    }
    if (visited !== ids.size) {
      throw new ValidationError("dependencies contain a cycle; every chain must end at a foundation");
    }

    return { schema_version: 1, items, dependencies: links };
  }

  function createMemoryStorage() {
    let data = null;
    return {
      get mode() {
        return "memory";
      },
      load() {
        return data;
      },
      save(value) {
        data = value;
      },
      clear() {
        data = null;
      },
    };
  }

  function createBrowserStorage(key = STORAGE_KEY, getBackend = () => root.localStorage) {
    let memoryValue = null;
    let backend = null;
    let mode = "memory";

    try {
      const candidate = getBackend();
      if (candidate && typeof candidate.getItem === "function" && typeof candidate.setItem === "function" && typeof candidate.removeItem === "function") {
        const probeKey = `${key}.__probe__`;
        candidate.setItem(probeKey, "1");
        candidate.removeItem(probeKey);
        backend = candidate;
        mode = "localStorage";
      }
    } catch {
      backend = null;
      mode = "memory";
    }

    function downgrade() {
      backend = null;
      mode = "memory";
    }

    return {
      get mode() {
        return mode;
      },
      load() {
        if (backend) {
          try {
            const raw = backend.getItem(key);
            if (raw !== null) {
              memoryValue = raw;
              return raw;
            }
          } catch {
            downgrade();
          }
        }
        return memoryValue;
      },
      save(value) {
        memoryValue = value;
        if (backend) {
          try {
            backend.setItem(key, value);
          } catch {
            downgrade();
          }
        }
      },
      clear() {
        memoryValue = null;
        if (backend) {
          try {
            backend.removeItem(key);
          } catch {
            downgrade();
          }
        }
      },
    };
  }

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function createDemoStore({ seed = null, storage = null, autoSeed = true } = {}) {
    const adapter = storage || createMemoryStorage();
    let lastTimeMs = 0;
    let subMsCounter = 0;

    let items = new Map();
    let dependencies = [];
    let changes = [];
    let impacts = [];
    let reviews = [];
    let workspaceVersion = "initial";
    let isDemo = false;

    function nowIso() {
      const ms = Date.now();
      if (ms > lastTimeMs) {
        lastTimeMs = ms;
        subMsCounter = 0;
      } else {
        subMsCounter += 1;
        if (subMsCounter >= 1000) {
          lastTimeMs += 1;
          subMsCounter = 0;
        }
      }
      const iso = new Date(lastTimeMs).toISOString(); // YYYY-MM-DDTHH:mm:ss.sssZ
      const micro = String(subMsCounter).padStart(3, "0");
      return `${iso.slice(0, -1)}${micro}+00:00`;
    }

    function textCheck(value, name, { limit, allowEmpty = false }) {
      if (typeof value !== "string" || codePointLength(value) > limit) {
        throw new ValidationError(`${name} must be text, at most ${limit} characters`);
      }
      if (!allowEmpty && !value.trim()) {
        throw new ValidationError(`${name} must not be blank`);
      }
      if (hasLoneSurrogate(value)) {
        throw new ValidationError(`${name} must contain valid Unicode text`);
      }
      return value;
    }

    function expectRevision(item, expectedRevision) {
      if (typeof expectedRevision !== "number" || !Number.isInteger(expectedRevision) || expectedRevision < 1) {
        throw new ValidationError("expected_revision must be a positive integer");
      }
      if (item.revision !== expectedRevision) {
        throw new ConflictError("Item changed; reload it before saving or reviewing");
      }
    }

    function getRawItem(itemId) {
      const item = items.get(itemId);
      if (!item) throw new NotFoundError(`Unknown item: ${itemId}`);
      return { ...item };
    }

    function sortedLinks() {
      return dependencies
        .map(link => ({ dependent_id: link.dependent_id, basis_id: link.basis_id }))
        .sort((a, b) => cmpStr(a.dependent_id, b.dependent_id) || cmpStr(a.basis_id, b.basis_id));
    }

    function pendingImpacts(itemId = null) {
      const changeMap = new Map(changes.map(c => [c.id, c]));
      const rows = [];
      for (const imp of impacts) {
        if (imp.status !== "pending") continue;
        if (itemId !== null && imp.affected_id !== itemId) continue;
        const change = changeMap.get(imp.change_id);
        if (!change) continue;
        rows.push({
          impact_id: imp.id,
          affected_id: imp.affected_id,
          paths: clone(imp.paths),
          more_paths: Boolean(imp.more_paths),
          change: { ...change },
        });
      }
      rows.sort((a, b) =>
        cmpStr(a.change.created_at, b.change.created_at) ||
        cmpStr(a.change.id, b.change.id) ||
        cmpStr(a.impact_id, b.impact_id)
      );
      return rows;
    }

    function dependentsOf(rootId) {
      const seen = new Set([rootId]);
      let frontier = [rootId];
      while (frontier.length > 0) {
        const frontierSet = new Set(frontier);
        const nextSet = new Set();
        for (const link of dependencies) {
          if (frontierSet.has(link.basis_id) && !seen.has(link.dependent_id)) {
            nextSet.add(link.dependent_id);
          }
        }
        frontier = [...nextSet].sort(cmpStr);
        for (const id of frontier) seen.add(id);
      }
      seen.delete(rootId);
      return seen;
    }

    function recordChange(oldItem, newItem, kind, dependencyId = "") {
      const event = {
        id: randomHexId(),
        kind,
        item_id: oldItem.id,
        old_title: oldItem.title,
        new_title: newItem.title,
        old_content: oldItem.content,
        new_content: newItem.content,
        old_revision: oldItem.revision,
        new_revision: newItem.revision,
        dependency_id: dependencyId,
        created_at: newItem.updated_at,
      };
      changes.push(event);
      return { ...event };
    }

    function createImpacts(event, { includeRoot = false } = {}) {
      const rootId = event.item_id;
      const targets = dependentsOf(rootId);
      if (includeRoot) targets.add(rootId);

      const adjacency = new Map();
      for (const id of items.keys()) adjacency.set(id, []);
      for (const link of sortedLinks()) {
        adjacency.get(link.dependent_id).push(link.basis_id);
      }

      const viable = new Set(targets);
      viable.add(rootId);
      const sortedTargets = [...targets].sort(cmpStr);

      for (const target of sortedTargets) {
        const samples = [];
        function walk(node, path) {
          if (samples.length > MAX_PATHS) return;
          if (node === rootId) {
            samples.push(path);
            return;
          }
          for (const basis of adjacency.get(node) || []) {
            if (viable.has(basis) && !path.includes(basis)) {
              walk(basis, path.concat(basis));
              if (samples.length > MAX_PATHS) return;
            }
          }
        }
        walk(target, [target]);

        const paths = samples.slice(0, MAX_PATHS).map(path =>
          path.map(n => {
            const nodeItem = items.get(n);
            return { id: n, title: nodeItem.title, kind: nodeItem.kind };
          })
        );
        impacts.push({
          id: randomHexId(),
          status: "pending",
          affected_id: target,
          change_id: event.id,
          paths,
          more_paths: samples.length > MAX_PATHS,
        });
      }

      return sortedTargets;
    }

    function bumpVersion() {
      workspaceVersion = randomHexId();
      return workspaceVersion;
    }

    function persist() {
      const payload = {
        format_version: 1,
        workspace_version: workspaceVersion,
        is_demo: isDemo,
        items: [...items.values()],
        dependencies,
        changes,
        impacts,
        reviews,
      };
      adapter.save(JSON.stringify(payload));
    }

    function populateSeed({ replace = false } = {}) {
      if (!seed || !Array.isArray(seed.items) || !Array.isArray(seed.dependencies)) {
        throw new ValidationError("Demo seed data is unavailable");
      }
      if (!replace && items.size > 0) {
        throw new ConflictError("The demo can only be loaded into an empty workspace");
      }
      const validated = validateProject({
        schema_version: 1,
        items: seed.items,
        dependencies: seed.dependencies,
      });
      const now = nowIso();
      items = new Map();
      for (const item of validated.items) {
        items.set(item.id, {
          id: item.id,
          kind: item.kind,
          title: item.title,
          content: item.content,
          revision: 1,
          created_at: now,
          updated_at: now,
        });
      }
      dependencies = validated.dependencies.map(l => ({ ...l }));
      changes = [];
      impacts = [];
      reviews = [];
      isDemo = true;
      bumpVersion();
      persist();
    }

    function restoreFromStorage() {
      const raw = adapter.load();
      if (!raw) return false;
      try {
        const parsed = JSON.parse(raw);
        if (
          !isPlainObject(parsed) ||
          parsed.format_version !== 1 ||
          !Array.isArray(parsed.items) ||
          !Array.isArray(parsed.dependencies) ||
          !Array.isArray(parsed.changes) ||
          !Array.isArray(parsed.impacts) ||
          !Array.isArray(parsed.reviews) ||
          typeof parsed.workspace_version !== "string"
        ) {
          return false;
        }
        const restoredItems = new Map();
        for (const item of parsed.items) {
          if (!isPlainObject(item) || typeof item.id !== "string" || !KINDS.has(item.kind)) return false;
          restoredItems.set(item.id, {
            id: item.id,
            kind: item.kind,
            title: String(item.title),
            content: String(item.content),
            revision: Number(item.revision) || 1,
            created_at: String(item.created_at),
            updated_at: String(item.updated_at),
          });
        }
        items = restoredItems;
        dependencies = parsed.dependencies.map(l => ({ dependent_id: l.dependent_id, basis_id: l.basis_id }));
        changes = parsed.changes.map(c => ({ ...c }));
        impacts = parsed.impacts.map(i => clone(i));
        reviews = parsed.reviews.map(r => clone(r));
        workspaceVersion = parsed.workspace_version;
        isDemo = Boolean(parsed.is_demo);
        return true;
      } catch {
        return false;
      }
    }

    if (!restoreFromStorage() && autoSeed && seed) {
      populateSeed({ replace: true });
    }

    function getItem(itemId) {
      const item = getRawItem(itemId);
      item.status = pendingImpacts(itemId).length > 0 ? "needs_review" : "up_to_date";
      return item;
    }

    function listItems() {
      const pendingSet = new Set(pendingImpacts().map(r => r.affected_id));
      return [...items.values()]
        .sort((a, b) => cmpStr(a.id, b.id))
        .map(item => ({
          ...item,
          status: pendingSet.has(item.id) ? "needs_review" : "up_to_date",
        }));
    }

    function listDependencies() {
      return sortedLinks();
    }

    function reviewQueue() {
      const rows = pendingImpacts();
      const pendingIds = new Set(rows.map(r => r.affected_id));
      const grouped = new Map();
      for (const row of rows) {
        if (!grouped.has(row.affected_id)) {
          const item = getRawItem(row.affected_id);
          item.status = "needs_review";
          grouped.set(row.affected_id, {
            item,
            reasons: [],
            blocked_by: [],
            can_confirm: true,
          });
        }
        grouped.get(row.affected_id).reasons.push({
          impact_id: row.impact_id,
          change: row.change,
          paths: row.paths,
          more_paths: row.more_paths,
        });
      }
      for (const link of sortedLinks()) {
        const card = grouped.get(link.dependent_id);
        if (card && pendingIds.has(link.basis_id)) {
          card.blocked_by.push(link.basis_id);
        }
      }
      const cards = [...grouped.values()];
      for (const card of cards) {
        card.can_confirm = card.blocked_by.length === 0;
      }
      cards.sort((a, b) => {
        const readyDiff = Number(!a.can_confirm) - Number(!b.can_confirm);
        return readyDiff !== 0 ? readyDiff : cmpStr(a.item.id, b.item.id);
      });
      return cards;
    }

    function workspaceSnapshot() {
      return {
        items: listItems(),
        dependencies: listDependencies(),
        queue: reviewQueue(),
        workspace_version: workspaceVersion,
        is_demo: isDemo,
      };
    }

    function changeHistory(itemId) {
      getRawItem(itemId);
      return changes
        .filter(c => c.item_id === itemId)
        .sort((a, b) => a.new_revision - b.new_revision)
        .map(c => ({ ...c }));
    }

    function reviewHistory(itemId) {
      getRawItem(itemId);
      return reviews
        .filter(r => r.item_id === itemId)
        .sort((a, b) => cmpStr(a.created_at, b.created_at) || cmpStr(a.id, b.id))
        .map(r => ({
          id: r.id,
          comment: r.comment,
          item_revision: r.item_revision,
          created_at: r.created_at,
          impact_ids: [...r.impact_ids].sort(cmpStr),
        }));
    }

    function itemDetails(itemId) {
      return {
        item: getItem(itemId),
        changes: changeHistory(itemId),
        reviews: reviewHistory(itemId),
      };
    }

    function createItem(kind, title, content, { itemId = null } = {}) {
      if (typeof kind !== "string" || !KINDS.has(kind)) {
        throw new ValidationError("kind must be Source, Assumption, Decision or Task");
      }
      textCheck(title, "title", { limit: 200 });
      textCheck(content, "content", { limit: 20000 });
      const id = itemId === null || itemId === undefined
        ? randomHexId()
        : textCheck(itemId, "item_id", { limit: 100 });
      if (items.has(id)) {
        throw new ValidationError("Item id already exists");
      }
      if (items.size >= MAX_ITEMS) {
        throw new ValidationError(`Project limit: ${MAX_ITEMS} items`);
      }
      const now = nowIso();
      const created = {
        id,
        kind,
        title,
        content,
        revision: 1,
        created_at: now,
        updated_at: now,
      };
      items.set(id, created);
      bumpVersion();
      persist();
      return { ...created };
    }

    function updateItem(itemId, { title = null, content = null, expectedRevision } = {}) {
      if (title !== null && title !== undefined) textCheck(title, "title", { limit: 200 });
      if (content !== null && content !== undefined) textCheck(content, "content", { limit: 20000 });
      const oldItem = getRawItem(itemId);
      expectRevision(oldItem, expectedRevision);
      const newTitle = title === null || title === undefined ? oldItem.title : title;
      const newContent = content === null || content === undefined ? oldItem.content : content;
      if (newTitle === oldItem.title && newContent === oldItem.content) {
        return { item: oldItem, change: null, affected_ids: [] };
      }
      const updated = {
        ...oldItem,
        title: newTitle,
        content: newContent,
        revision: oldItem.revision + 1,
        updated_at: nowIso(),
      };
      items.set(itemId, updated);
      const event = recordChange(oldItem, updated, "content_updated");
      const affected = createImpacts(event, { includeRoot: false });
      bumpVersion();
      persist();
      return { item: { ...updated }, change: event, affected_ids: affected };
    }

    function addDependency(dependentId, basisId, { expectedRevision } = {}) {
      const oldItem = getRawItem(dependentId);
      getRawItem(basisId);
      expectRevision(oldItem, expectedRevision);
      if (dependentId === basisId) {
        throw new ValidationError("An item cannot depend on itself");
      }
      if (dependencies.some(l => l.dependent_id === dependentId && l.basis_id === basisId)) {
        throw new ValidationError("Dependency already exists");
      }
      if (dependencies.length >= MAX_LINKS) {
        throw new ValidationError(`Project limit: ${MAX_LINKS} dependencies`);
      }
      if (dependentsOf(dependentId).has(basisId)) {
        throw new ValidationError("Dependency would create a cycle");
      }
      dependencies.push({ dependent_id: dependentId, basis_id: basisId });
      const updated = {
        ...oldItem,
        revision: oldItem.revision + 1,
        updated_at: nowIso(),
      };
      items.set(dependentId, updated);
      const event = recordChange(oldItem, updated, "dependency_added", basisId);
      const affected = createImpacts(event, { includeRoot: true });
      bumpVersion();
      persist();
      return { item: { ...updated }, change: event, affected_ids: affected };
    }

    function confirmReview(itemId, impactIds, { comment, expectedRevision } = {}) {
      textCheck(comment, "comment", { limit: 4000 });
      if (
        !Array.isArray(impactIds) ||
        impactIds.length === 0 ||
        impactIds.some(i => typeof i !== "string" || !i) ||
        new Set(impactIds).size !== impactIds.length
      ) {
        throw new ValidationError("Select a nonempty list of unique impact ids");
      }
      const item = getRawItem(itemId);
      expectRevision(item, expectedRevision);
      const available = new Set(pendingImpacts(itemId).map(r => r.impact_id));
      if (!impactIds.every(id => available.has(id))) {
        throw new ConflictError("Some selected reasons are missing or already reviewed; reload");
      }
      const pendingIds = new Set(pendingImpacts().map(r => r.affected_id));
      const blocked = sortedLinks()
        .filter(l => l.dependent_id === itemId && pendingIds.has(l.basis_id))
        .map(l => l.basis_id);
      if (blocked.length > 0) {
        throw new ConflictError("Review immediate dependencies first: " + blocked.join(", "));
      }
      const review = {
        id: randomHexId(),
        item_id: itemId,
        comment: comment.trim(),
        item_revision: item.revision,
        created_at: nowIso(),
        impact_ids: [...impactIds],
      };
      reviews.push(review);
      const selected = new Set(impactIds);
      for (const imp of impacts) {
        if (selected.has(imp.id)) imp.status = "reviewed";
      }
      bumpVersion();
      persist();
      const remaining = [...available].filter(id => !selected.has(id));
      return {
        ...review,
        impact_ids: [...impactIds],
        status: remaining.length > 0 ? "needs_review" : "up_to_date",
      };
    }

    function previewImport(project) {
      const validated = validateProject(project, { maxItems: MAX_ITEMS, maxLinks: MAX_LINKS });
      const snapshot = workspaceSnapshot();
      const kinds = {};
      for (const kind of SORTED_KINDS) {
        kinds[kind] = validated.items.filter(i => i.kind === kind).length;
      }
      return {
        item_count: validated.items.length,
        dependency_count: validated.dependencies.length,
        kinds,
        current_item_count: snapshot.items.length,
        current_review_count: snapshot.queue.length,
        workspace_version: snapshot.workspace_version,
      };
    }

    function importProject(project, { expectedVersion, replace = false } = {}) {
      const validated = validateProject(project, { maxItems: MAX_ITEMS, maxLinks: MAX_LINKS });
      if (typeof replace !== "boolean") {
        throw new ValidationError("replace must be a boolean");
      }
      if (typeof expectedVersion !== "string" || !expectedVersion) {
        throw new ValidationError("expected_version is required; validate the file first");
      }
      if (expectedVersion !== workspaceVersion) {
        throw new ConflictError("The workspace changed since validation. Check the file again before importing.");
      }
      if (items.size > 0 && !replace) {
        throw new ConflictError("Explicit replacement confirmation is required for a nonempty workspace");
      }
      const now = nowIso();
      const nextItems = new Map();
      for (const item of validated.items) {
        nextItems.set(item.id, {
          id: item.id,
          kind: item.kind,
          title: item.title,
          content: item.content,
          revision: 1,
          created_at: now,
          updated_at: now,
        });
      }
      items = nextItems;
      dependencies = validated.dependencies.map(l => ({ ...l }));
      changes = [];
      impacts = [];
      reviews = [];
      isDemo = false;
      const version = bumpVersion();
      persist();
      return {
        item_count: validated.items.length,
        dependency_count: validated.dependencies.length,
        workspace_version: version,
      };
    }

    function exportProject() {
      const exported = {
        schema_version: 1,
        items: [...items.values()]
          .sort((a, b) => cmpStr(a.id, b.id))
          .map(item => ({
            id: item.id,
            kind: item.kind,
            title: item.title,
            content: item.content,
          })),
        dependencies: sortedLinks(),
      };
      return validateProject(exported, { maxItems: MAX_ITEMS, maxLinks: MAX_LINKS });
    }

    function seedDemo() {
      populateSeed({ replace: false });
      return workspaceSnapshot();
    }

    function resetDemo() {
      adapter.clear();
      populateSeed({ replace: true });
      return workspaceSnapshot();
    }

    return {
      get storageMode() {
        return adapter.mode;
      },
      getVersion: () => workspaceVersion,
      getItem,
      listItems,
      listDependencies,
      reviewQueue,
      workspaceSnapshot,
      changeHistory,
      reviewHistory,
      itemDetails,
      createItem,
      updateItem,
      addDependency,
      confirmReview,
      previewImport,
      importProject,
      exportProject,
      seedDemo,
      resetDemo,
    };
  }

  function getHeader(headers, name) {
    if (!headers) return undefined;
    const target = name.toLowerCase();
    for (const [k, v] of Object.entries(headers)) {
      if (k.toLowerCase() === target) return v;
    }
    return undefined;
  }

  function assertAllowedFields(obj, allowed, required = []) {
    if (!isPlainObject(obj)) throw new ValidationError("Request body must be a JSON object");
    const keys = Object.keys(obj);
    for (const k of keys) {
      if (!allowed.has(k)) throw new ValidationError(`Unknown field: ${k}`);
    }
    for (const req of required) {
      if (!Object.prototype.hasOwnProperty.call(obj, req)) {
        throw new ValidationError(`Missing required field: ${req}`);
      }
    }
  }

  function parseJsonBody(body) {
    if (typeof body !== "string") {
      if (isPlainObject(body)) return body;
      throw new ValidationError("Request body must be valid JSON");
    }
    try {
      return JSON.parse(body);
    } catch {
      throw new ValidationError("Invalid JSON request body");
    }
  }

  function createDemoTransport(store) {
    async function request(url, options = {}) {
      const method = (options.method || "GET").toUpperCase();
      const headers = options.headers || {};
      const path = String(url).split("?")[0];

      function checkVersionHeader() {
        const token = getHeader(headers, "X-Ripple-Workspace-Version");
        if (token !== undefined && token !== store.getVersion()) {
          throw new ConflictError("The workspace changed; reload the latest workspace before saving.");
        }
      }

      if (method === "GET" && path === "/api/health") {
        return { status: "ok" };
      }
      if (method === "GET" && path === "/api/workspace") {
        return store.workspaceSnapshot();
      }
      if (method === "GET" && path === "/api/reviews") {
        return store.reviewQueue();
      }
      if (method === "POST" && path === "/api/items") {
        checkVersionHeader();
        const body = parseJsonBody(options.body);
        assertAllowedFields(body, new Set(["kind", "title", "content"]), ["kind", "title", "content"]);
        return store.createItem(body.kind, body.title, body.content);
      }
      if (method === "POST" && path === "/api/dependencies") {
        checkVersionHeader();
        const body = parseJsonBody(options.body);
        assertAllowedFields(body, new Set(["dependent_id", "basis_id", "expected_revision"]), [
          "dependent_id",
          "basis_id",
          "expected_revision",
        ]);
        return store.addDependency(body.dependent_id, body.basis_id, {
          expectedRevision: body.expected_revision,
        });
      }
      if (method === "POST" && path === "/api/demo") {
        return store.seedDemo();
      }
      if (method === "POST" && path === "/api/demo/reset") {
        return store.resetDemo();
      }
      if (method === "POST" && path === "/api/import/validate") {
        const project = parseProject(options.body ?? "");
        return store.previewImport(project);
      }
      if (method === "POST" && path === "/api/import") {
        const expectedVersion = getHeader(headers, "X-Ripple-Workspace-Version");
        const replaceHeader = getHeader(headers, "X-Ripple-Replace") ?? "false";
        if (replaceHeader !== "true" && replaceHeader !== "false") {
          throw new ValidationError("X-Ripple-Replace must be 'true' or 'false'");
        }
        const project = parseProject(options.body ?? "");
        return store.importProject(project, {
          expectedVersion,
          replace: replaceHeader === "true",
        });
      }

      const reviewMatch = path.match(/^\/api\/items\/([^/]+)\/reviews$/);
      if (method === "POST" && reviewMatch) {
        checkVersionHeader();
        const itemId = decodeURIComponent(reviewMatch[1]);
        const body = parseJsonBody(options.body);
        assertAllowedFields(body, new Set(["impact_ids", "comment", "expected_revision"]), [
          "impact_ids",
          "comment",
          "expected_revision",
        ]);
        return store.confirmReview(itemId, body.impact_ids, {
          comment: body.comment,
          expectedRevision: body.expected_revision,
        });
      }

      const itemMatch = path.match(/^\/api\/items\/([^/]+)$/);
      if (itemMatch) {
        const itemId = decodeURIComponent(itemMatch[1]);
        if (method === "GET") {
          return store.itemDetails(itemId);
        }
        if (method === "PATCH") {
          checkVersionHeader();
          const body = parseJsonBody(options.body);
          assertAllowedFields(body, new Set(["title", "content", "expected_revision"]), ["expected_revision"]);
          return store.updateItem(itemId, {
            title: body.title,
            content: body.content,
            expectedRevision: body.expected_revision,
          });
        }
      }

      throw new NotFoundError(`Unsupported demo route: ${method} ${path}`);
    }

    return {
      isDemo: true,
      request,
      getStorageMode: () => store.storageMode,
      exportProject: () => store.exportProject(),
      resetDemo: () => store.resetDemo(),
      store,
    };
  }

  const exported = {
    MAX_ITEMS,
    MAX_LINKS,
    MAX_PATHS,
    MAX_IMPORT_BYTES,
    MAX_JSON_DEPTH,
    STORAGE_KEY,
    DemoError,
    ValidationError,
    ImportSizeError,
    NotFoundError,
    ConflictError,
    parseProject,
    validateProject,
    createMemoryStorage,
    createBrowserStorage,
    createDemoStore,
    createDemoTransport,
  };

  root.RippleDemoEngine = exported;
  if (typeof module === "object" && module && module.exports) {
    module.exports = exported;
  }

  // Auto-bootstrap browser transport when demo seed data is loaded on the page.
  if (root.RIPPLE_DEMO_SEED && !root.RippleDemoTransport) {
    const storage = createBrowserStorage(STORAGE_KEY);
    const store = createDemoStore({ seed: root.RIPPLE_DEMO_SEED, storage, autoSeed: true });
    root.RippleDemoTransport = createDemoTransport(store);
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
