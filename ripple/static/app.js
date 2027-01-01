/* Local UI: the server owns revisions, reason selection and all graph writes. */
"use strict";
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const esc = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[char]));
const icon = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const state = {items: [], dependencies: [], queue: [], selected: null, affectedOnly: false,
  busy: false, dirty: false, lastChanged: null, detailToken: 0, graphKey: "", trace: null};
let cy, toastTimer;
let pendingImport = null, importEpoch = 0;
const kinds = ["Source", "Assumption", "Decision", "Task"];
const demoTransport = window.RippleDemoTransport || null;
const prefersReducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
const scrollBehavior = () => (prefersReducedMotion() ? "auto" : "smooth");
const findItem = id => state.items.find(item => item.id === id);
const cardFor = id => state.queue.find(card => card.item.id === id);
const itemName = id => findItem(id)?.title || id;
const itemUrl = id => `/api/items/${encodeURIComponent(id)}`;

async function api(url, options = {}) {
  const writeHeaders = state.workspace_version && ["POST", "PATCH"].includes(options.method)
    ? {"X-Ripple-Workspace-Version": state.workspace_version} : {};
  const headers = {"Content-Type": "application/json", ...writeHeaders, ...options.headers};
  if (demoTransport) {
    return demoTransport.request(url, {...options, headers});
  }
  const response = await fetch(url, {cache: "no-store", ...options, headers});
  let result;
  try { result = await response.json(); } catch { throw new Error("The server returned an unreadable response. Try refreshing."); }
  if (!response.ok) {
    const error = new Error(result.error?.message || result.detail || "Could not complete the operation.");
    error.status = response.status;
    throw error;
  }
  return result;
}

function showError(message) {
  const banner = $("#error-banner");
  banner.innerHTML = `<span>${esc(message)}</span><button id="error-reload">Reload latest</button>`;
  banner.hidden = false;
}

function toast(message) {
  clearTimeout(toastTimer);
  $("#toast").textContent = message;
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => { $("#toast").hidden = true; }, 5500);
}

function setBusy(busy) {
  state.busy = busy;
  $("#import-file").disabled = busy;
  updateSaveIndicator();
  document.body.setAttribute("aria-busy", String(busy));
  $$("button").forEach(button => {
    if (busy) {
      button.dataset.wasDisabled = String(button.disabled);
      button.disabled = true;
    } else if (button.dataset.wasDisabled !== undefined) {
      button.disabled = button.dataset.wasDisabled === "true";
      delete button.dataset.wasDisabled;
    }
  });
  if (!busy && $("#export-project")) $("#export-project").disabled = state.items.length === 0;
}

function updateSaveIndicator() {
  const indicator = $(".local-indicator");
  const inMemory = Boolean(demoTransport && demoTransport.getStorageMode() === "memory");
  indicator.classList.toggle("is-dirty", state.dirty && !state.busy);
  indicator.classList.toggle("is-memory", inMemory && !state.dirty && !state.busy);
  const savedLabel = demoTransport
    ? (inMemory ? "In-memory demo (storage unavailable)" : "Saved in this browser")
    : "Saved on this device";
  indicator.innerHTML = '<span></span>' + (state.busy ? "Updating workspace…" : state.dirty ? "Unsaved changes" : savedLabel);
}

async function mutate(operation, success) {
  if (state.busy) return;
  $("#error-banner").hidden = true;
  let saved = false;
  setBusy(true);
  try {
    const result = await operation();
    saved = true;
    state.dirty = false;
    await refreshWorkspace();
    toast(typeof success === "function" ? success(result) : success);
  } catch (error) {
    showError((saved ? "Saved successfully, but the view could not refresh. " : "") + error.message);
  } finally { setBusy(false); }
}

function discardDraft() {
  return !state.dirty || window.confirm("Discard the unsaved changes in this item?");
}

async function refreshWorkspace() {
  const snapshot = await api("/api/workspace");
  Object.assign(state, snapshot);
  if (!findItem(state.selected)) state.selected = findItem("pricing")?.id || state.items[0]?.id || null;
  state.trace = null;
  state.dirty = false;
  updateSaveIndicator();
  render();
  loadHistory();
}

function render() {
  $("#item-count").textContent = state.items.length;
  $("#link-count").textContent = state.dependencies.length;
  $("#review-count").textContent = state.queue.length;
  $("#queue-count").textContent = state.queue.length;
  $("#list-count").textContent = state.items.length;
  $("#demo-hint").hidden = !state.is_demo || !findItem("pricing");
  if (!state.busy && $("#export-project")) $("#export-project").disabled = state.items.length === 0;
  renderItems();
  renderQueue();
  renderDetail();
  renderGraph();
}

function renderItems() {
  const query = $("#search").value.trim().toLowerCase();
  const items = state.items.filter(item => `${item.title} ${item.kind} ${item.content}`.toLowerCase().includes(query));
  $("#item-list").innerHTML = kinds.map(kind => {
    const group = items.filter(item => item.kind === kind);
    if (!group.length) return "";
    return `<div class="item-group-title">${kind === "Source" ? "Sources" : kind + "s"}<span>${group.length}</span></div>` +
      group.map(item => `<button class="item-row ${item.id === state.selected ? "selected" : ""}" data-select="${esc(item.id)}" aria-pressed="${item.id === state.selected}">
      <i class="type-dot ${kind.toLowerCase()}"></i><span class="item-name">${esc(item.title)}</span>
      ${item.status === "needs_review" ? '<span class="review-dot" title="Needs review" aria-label="Needs review"></span>' : ""}</button>`).join("");
  }).join("") || (state.items.length ? '<p class="empty-note">No items match your search.</p>' :
    '<div class="empty-note">Start with a source, assumption, decision or task.<br><button id="load-demo" class="text-button">Or load the example project →</button></div>');
}

function renderQueue() {
  $("#review-queue").innerHTML = state.queue.length ? state.queue.map(card =>
    `<button class="queue-row ${card.item.id === state.selected ? "selected" : ""}" data-select="${esc(card.item.id)}" data-scroll-detail="true">
      <span class="queue-status-icon">${icon("clock")}</span><span class="queue-row-copy"><b>${esc(card.item.title)}</b>
      <p>${card.reasons.length} ${card.reasons.length === 1 ? "reason" : "reasons"} to review · ${esc(card.item.kind)}</p></span>
      <span class="readiness ${card.can_confirm ? "ready" : ""}">${card.can_confirm ? "Ready to review" : "Review basis first"}</span>${icon("arrow")}</button>`).join("") :
    `<div class="empty-state"><span class="empty-check">✓</span><b>Everything is up to date</b><p>Changes to connected information will appear here.</p></div>`;
}

function reasonHtml(reason) {
  const change = reason.change;
  const dependencyChange = change.kind === "dependency_added";
  const titleChanged = change.old_title !== change.new_title;
  return `<article class="reason-card"><label class="reason-choice"><input type="checkbox" name="impact" value="${esc(reason.impact_id)}" checked>
      <span>${esc(change.new_title)} ${dependencyChange ? "has a new dependency" : "updated"}</span></label>
    <p class="reason-meta">Revision ${change.old_revision} → ${change.new_revision}${dependencyChange ? ` · Basis: ${esc(itemName(change.dependency_id))}` : ""}</p>
    ${dependencyChange ? `<p class="form-note">This item now depends on ${esc(itemName(change.dependency_id))}. Check it against the new basis.</p>` :
      `<div class="change-diff"><div><b>Before${titleChanged ? " · " + esc(change.old_title) : ""}</b><pre>${esc(change.old_content)}</pre></div>
      <div><b>After${titleChanged ? " · " + esc(change.new_title) : ""}</b><pre>${esc(change.new_content)}</pre></div></div>`}
    <div class="reason-path"><p class="path-caption">WHY THIS ITEM? · CLICK A PATH TO HIGHLIGHT</p>
    ${reason.paths.map((chain, index) => `<button class="trace-path" type="button" data-trace="${esc(reason.impact_id)}" data-path-index="${index}">${chain.map(node => esc(node.title)).join('<span>→</span>')}</button>`).join("")}
    ${reason.more_paths ? '<p class="path-caption">Showing 3 paths. Additional paths exist.</p>' : ""}</div></article>`;
}

function renderDetail() {
  const item = findItem(state.selected);
  state.detailToken += 1;
  if (!item) {
    $("#detail").innerHTML = '<div class="empty-state"><b>Your next decision starts here.</b><p>Add an item or load the example project to begin.</p></div>';
    return;
  }
  const card = cardFor(item.id);
  const bases = state.dependencies.filter(link => link.dependent_id === item.id).map(link => link.basis_id);
  const choices = state.items.filter(other => other.id !== item.id && !bases.includes(other.id));
  $("#detail").innerHTML = `
    <div class="detail-heading"><div class="detail-kicker"><span class="type-badge ${item.kind.toLowerCase()}"><i class="type-dot ${item.kind.toLowerCase()}"></i>${esc(item.kind)}</span><span class="version">REVISION ${item.revision}</span></div>
      <h2>${esc(item.title)}</h2><span class="status-badge ${card ? "pending" : ""}">${icon(card ? "clock" : "check")}${card ? "Needs a second look" : "Up to date"}</span></div>
    <section class="detail-section"><h3 class="section-label">The information <span>Editable</span></h3>
      <form id="edit-form" data-revision="${item.revision}"><label>Title<input name="title" value="${esc(item.title)}" required maxlength="200"></label>
      <label>Content<textarea name="content" required maxlength="20000">${esc(item.content)}</textarea></label>
      <button class="button primary" type="submit">Save change ${icon("arrow")}</button><p class="form-note">Changes flag dependent items for review. Nothing is automatically marked wrong.</p></form></section>
    <section class="detail-section"><h3 class="section-label">Depends on <span>${bases.length}</span></h3>
      ${bases.length ? bases.map(id => `<button class="dependency-chip" data-select="${esc(id)}">${icon("link")}${esc(itemName(id))}</button>`).join("") : '<p class="form-note">No dependencies yet. This is a starting point in the graph.</p>'}
      ${choices.length ? `<details class="add-link"><summary>Add a dependency</summary><form id="dependency-form" data-revision="${item.revision}"><label>Choose a basis<select name="basis_id">${choices.map(other => `<option value="${esc(other.id)}">${esc(other.title)}</option>`).join("")}</select></label><button class="button secondary" type="submit">${icon("plus")}Add dependency</button><p class="form-note">Adding a basis also requires a check of this item.</p></form></details>` : ""}</section>
    ${card ? `<section class="detail-section" id="review-details"><h3 class="section-label">Reasons to review <span>${card.reasons.length}</span></h3><p class="review-label">Check the changes and confirm only the reasons you’ve reviewed.</p>
      <form id="review-form" class="review-form" data-revision="${item.revision}">${card.reasons.map(reasonHtml).join("")}
      ${card.can_confirm ? "" : `<div class="blocked-note">Review these foundations first:<br>${card.blocked_by.map(id => `<button type="button" data-select="${esc(id)}">${esc(itemName(id))}</button>`).join(" · ")}</div>`}
      <label style="margin-top:14px">Your review note<textarea name="comment" required maxlength="4000" placeholder="Why does this item still hold, or what did you revise?" ${card.can_confirm ? "" : "disabled"}></textarea></label>
      <button id="confirm-review" type="submit" class="button primary" ${card.can_confirm ? "" : "disabled"}>${icon("check")}Confirm selected reasons</button>
      <p class="form-note">Other reasons stay open. A new change will request a fresh review.</p></form></section>` : ""}
    <section class="detail-section"><details class="history"><summary>Change & review history</summary><div id="history-content"><p class="form-note">Loading history…</p></div></details></section>`;
  if (card) {
    // A flagged item's main action is review. Keep editable information below
    // it, so queue clicks do not bury the explanation beneath two long forms.
    const review = $("#review-details");
    const label = $(".section-label", review);
    label.insertAdjacentHTML("afterend", `<details class="current-context"><summary>Current ${esc(item.kind.toLowerCase())} content</summary><p>${esc(item.content)}</p></details>`);
    $("#detail").insertBefore(review, $("#detail > .detail-section"));
  }
}

async function loadHistory() {
  const id = state.selected, token = state.detailToken;
  if (!id) return;
  try {
    const detail = await api(itemUrl(id));
    if (state.selected !== id || token !== state.detailToken) return;
    const entries = [
      ...detail.changes.map(change => ({time: change.created_at, html: `<b>${change.kind === "dependency_added" ? "Dependency added" : "Information updated"}</b><p>Revision ${change.old_revision} → ${change.new_revision}</p>`})),
      ...detail.reviews.map(review => ({time: review.created_at, html: `<b>${review.impact_ids.length} ${review.impact_ids.length === 1 ? "reason" : "reasons"} reviewed · revision ${review.item_revision}</b><p>${esc(review.comment)}</p>`}))
    ].sort((a, b) => b.time.localeCompare(a.time));
    $("#history-content").innerHTML = entries.length ? entries.map(entry => `<div class="history-entry">${entry.html}<time>${esc(new Date(entry.time).toLocaleString())}</time></div>`).join("") : '<p class="form-note">No changes or reviews recorded yet.</p>';
  } catch {
    if (state.selected === id && token === state.detailToken && $("#history-content")) $("#history-content").textContent = "History could not load. Refresh to try again.";
  }
}

function renderGraph() {
  if (!window.cytoscape) { showError("The graph library did not load. Refresh to try again."); return; }
  if (!cy) {
    cy = cytoscape({container: $("#graph"), elements: [], minZoom: .2, maxZoom: 2,
      wheelSensitivity: .25, selectionType: "single", style: [
        {selector: "node", style: {"shape":"round-rectangle", "width":150, "height":57, "label":"data(label)",
          "text-wrap":"wrap", "text-max-width":127, "text-valign":"center", "text-halign":"center",
          "font-family":"Segoe UI, Arial, sans-serif", "font-size":12.2, "font-weight":500,
          "color":"#6c6883", "background-color":"#f1edfb", "border-color":"#d9d0ef", "border-width":1.2}},
        {selector: 'node[kind="Assumption"]', style:{"background-color":"#edf4fc", "border-color":"#c8dced", "color":"#5d7d9d"}},
        {selector: 'node[kind="Decision"]', style:{"background-color":"#edf6f0", "border-color":"#c2dfcf", "color":"#5d8972"}},
        {selector: 'node[kind="Task"]', style:{"background-color":"#f4f4f9", "border-color":"#dcdfea", "color":"#85899d"}},
        {selector: "edge", style: {"curve-style":"bezier", "target-arrow-shape":"triangle", "arrow-scale":.65,
          "line-color":"#d5d4e3", "target-arrow-color":"#c2bdd8", "width":1.1, "opacity":.85}},
        {selector:"node.pending", style:{"border-color":"#d7ac5f", "border-width":2.2,"background-color":"#fff6e6", "color":"#947745"}},
        {selector:"node.changed", style:{"underlay-color":"#a995ed", "underlay-opacity":.16,"underlay-padding":6}},
        {selector:"node.current", style:{"border-color":"#8a6ddd","border-width":2.5}},
        {selector:"node.traced", style:{"border-color":"#8a6ddd","border-width":2.5}},
        {selector:"edge.traced", style:{"line-color":"#9c85dc","target-arrow-color":"#9c85dc","width":2.5,"opacity":1}},
        {selector:".dimmed", style:{"opacity":.2}}
      ]});
    cy.on("tap", "node", event => selectItem(event.target.id()));
    new ResizeObserver(() => { cy.resize(); if (cy.nodes().length) cy.fit(undefined, 28); }).observe($("#graph"));
  }
  let visible = state.items;
  if (state.affectedOnly) {
    const ids = new Set(state.queue.map(card => card.item.id));
    state.queue.forEach(card => card.reasons.forEach(reason => ids.add(reason.change.item_id)));
    visible = visible.filter(item => ids.has(item.id));
  }
  const visibleIds = new Set(visible.map(item => item.id));
  const links = state.dependencies.filter(link => visibleIds.has(link.dependent_id) && visibleIds.has(link.basis_id));
  const key = JSON.stringify([visible.map(item => [item.id, item.title, item.kind]), links]);
  if (key !== state.graphKey) {
    state.graphKey = key;
    const groups = kinds.map(kind => visible.filter(item => item.kind === kind));
    const height = Math.max(1, ...groups.map(group => group.length)) * 80;
    const nodes = groups.flatMap((group, column) => group.map((item, index) => ({data:{id:item.id, label:item.title,kind:item.kind},
      position:{x:90 + column * 195, y:(index + .5) * height / Math.max(group.length, 1)}})));
    const edges = links.map((link, i) => ({data:{id:`__ripple_edge_${i}`,source:link.dependent_id,target:link.basis_id}}));
    cy.elements().remove();
    cy.add([...nodes, ...edges]);
    cy.layout({name:"preset", fit:true, padding:35, animate:false}).run();
  }
  cy.nodes().removeClass("pending current changed");
  state.queue.forEach(card => cy.getElementById(card.item.id).addClass("pending"));
  if (state.selected) cy.getElementById(state.selected).addClass("current");
  if (state.lastChanged) cy.getElementById(state.lastChanged).addClass("changed");
  $("#graph-empty").hidden = visible.length > 0;
  $("#graph-empty").textContent = state.items.length ? "No open reviews. Your connected context is up to date." : "Add items and dependencies to start your map.";
  $("#show-all").classList.toggle("active", !state.affectedOnly);
  $("#show-affected").classList.toggle("active", state.affectedOnly);
  $("#show-all").setAttribute("aria-pressed", String(!state.affectedOnly));
  $("#show-affected").setAttribute("aria-pressed", String(state.affectedOnly));
  if (!state.trace) cy.elements().removeClass("dimmed traced");
}

async function selectItem(id, scroll = false) {
  if (id === state.selected) {
    if (scroll) $(".detail-panel").scrollIntoView({behavior: scrollBehavior(), block:"start"});
    return;
  }
  if (state.busy || (id !== state.selected && !discardDraft())) return;
  state.selected = id;
  state.dirty = false;
  updateSaveIndicator();
  state.trace = null;
  renderItems(); renderQueue(); renderDetail(); renderGraph(); loadHistory();
  if (scroll || window.innerWidth < 1000) $(".detail-panel").scrollIntoView({behavior: scrollBehavior(), block:"start"});
}

function tracePath(impactId, index) {
  const reason = cardFor(state.selected)?.reasons.find(reason => reason.impact_id === impactId);
  const path = reason?.paths[index];
  if (!path || !cy) return;
  state.trace = path;
  cy.elements().addClass("dimmed").removeClass("traced");
  let traced = cy.collection();
  path.forEach((node, index) => {
    traced = traced.union(cy.getElementById(node.id));
    if (index < path.length - 1) traced = traced.union(cy.edges().filter(edge => edge.source().id() === node.id && edge.target().id() === path[index + 1].id));
  });
  traced.removeClass("dimmed").addClass("traced");
  if (window.innerWidth < 1000) $(".graph-panel").scrollIntoView({behavior: scrollBehavior(), block:"start"});
  toast("Highlighted path · each arrow points to the item’s basis");
}

document.addEventListener("click", event => {
  const select = event.target.closest("[data-select]");
  if (select) selectItem(select.dataset.select, select.dataset.scrollDetail === "true");
  const trace = event.target.closest("[data-trace]");
  if (trace) tracePath(trace.dataset.trace, Number(trace.dataset.pathIndex));
  if (event.target.closest("#load-demo")) mutate(() => api("/api/demo", {method:"POST"}), "Example project loaded");
  if (event.target.closest("#error-reload")) $("#refresh").click();
});

$("#search").addEventListener("input", renderItems);
$("#refresh").addEventListener("click", async () => {
  if (state.busy || !discardDraft()) return;
  setBusy(true);
  try {
    await refreshWorkspace();
    $("#error-banner").hidden = true;
    toast("Workspace refreshed");
  } catch (error) { showError("Could not refresh the workspace. " + error.message); }
  finally { setBusy(false); }
});
$("#fit-graph").addEventListener("click", () => { state.trace = null; renderGraph(); cy?.fit(undefined, 35); });
$("#show-all").addEventListener("click", () => { state.affectedOnly = false; state.trace = null; renderGraph(); });
$("#show-affected").addEventListener("click", () => { state.affectedOnly = true; state.trace = null; renderGraph(); });
$("#queue-shortcut").addEventListener("click", () => $("#queue-section").scrollIntoView({behavior: scrollBehavior()}));
$("#try-change").addEventListener("click", async () => { await selectItem("pricing"); $("#edit-form textarea")?.focus(); });
$("#export-project")?.addEventListener("click", () => {
  if (state.busy || !state.items.length) return;
  try {
    const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
    const payload = demoTransport
      ? demoTransport.exportProject()
      : {
          schema_version: 1,
          items: [...state.items].sort((a, b) => cmp(a.id, b.id)).map(({id, kind, title, content}) => ({id, kind, title, content})),
          dependencies: [...state.dependencies]
            .map(({dependent_id, basis_id}) => ({dependent_id, basis_id}))
            .sort((a, b) => cmp(a.dependent_id, b.dependent_id) || cmp(a.basis_id, b.basis_id)),
        };
    const blob = new Blob([JSON.stringify(payload, null, 2) + "\n"], {type: "application/json"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "ripple-project.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("Project exported as ripple-project.json");
  } catch (error) {
    showError("Could not export the project. " + error.message);
  }
});
$("#reset-demo")?.addEventListener("click", () => {
  if (!demoTransport || state.busy || !discardDraft()) return;
  mutate(async () => {
    await api("/api/demo/reset", {method: "POST"});
    state.selected = null;
    state.lastChanged = null;
    state.affectedOnly = false;
    state.graphKey = "";
    $("#search").value = "";
  }, "Demo workspace reset to initial example");
});
if (demoTransport) {
  if ($("#reset-demo")) $("#reset-demo").hidden = false;
  if ($("#workspace-mode-label")) $("#workspace-mode-label").textContent = "Interactive browser demo";
  if ($("#runtime-footer")) $("#runtime-footer").textContent = "Browser demo · Zero-backend client engine";
}
$("#new-item").addEventListener("click", () => { $("#create-error").textContent = ""; $("#create-form").reset(); $("#create-dialog").showModal(); });
$("#close-dialog").addEventListener("click", () => $("#create-dialog").close());
$("#cancel-create").addEventListener("click", () => $("#create-dialog").close());

function updateImportControls() {
  const needsReplacement = pendingImport?.preview.current_item_count > 0;
  $("#commit-import").disabled = state.busy || !pendingImport || (needsReplacement && !$("#confirm-replace").checked);
  $("#validate-import").disabled = state.busy || !$("#import-file").files.length;
}

function clearImportPreview() {
  pendingImport = null;
  $("#import-preview").hidden = true;
  $("#replace-label").hidden = true;
  $("#confirm-replace").checked = false;
  updateImportControls();
}

$("#import-project").addEventListener("click", () => {
  importEpoch += 1;
  $("#import-form").reset();
  $("#import-error").textContent = "";
  $("#import-progress").hidden = true;
  clearImportPreview();
  $("#import-dialog").showModal();
});
for (const selector of ["#close-import", "#cancel-import"]) $(selector).addEventListener("click", () => $("#import-dialog").close());
$("#import-dialog").addEventListener("cancel", event => { if (state.busy) event.preventDefault(); });
$("#import-dialog").addEventListener("close", () => { importEpoch += 1; pendingImport = null; });
$("#confirm-replace").addEventListener("change", updateImportControls);

async function validateImportFile() {
  if (state.busy) return;
  const epoch = ++importEpoch;
  const file = $("#import-file").files[0];
  clearImportPreview();
  $("#import-error").textContent = "";
  if (!file) return;
  if (file.size > 1024 * 1024) {
    $("#import-error").textContent = "The JSON file must be at most 1 MiB. Your current workspace has not changed.";
    return;
  }
  setBusy(true);
  $("#import-progress").hidden = false;
  try {
    let source;
    try { source = new TextDecoder("utf-8", {fatal:true}).decode(await file.arrayBuffer()); }
    catch { throw new Error("Use a UTF-8 encoded JSON file."); }
    const preview = await api("/api/import/validate", {method:"POST", body:source});
    if (epoch !== importEpoch || !$("#import-dialog").open) return;
    pendingImport = {source, preview};
    $("#import-preview").innerHTML = `<b>File checked. Ready to import.</b><p>${preview.item_count} items · ${preview.dependency_count} dependencies</p><p>${Object.entries(preview.kinds).filter(([, count]) => count).map(([kind, count]) => `${count} ${esc(kind.toLowerCase())}${count === 1 ? "" : "s"}`).join(" · ")}</p><p class="import-replacement-note">${preview.current_item_count ? `This replaces ${preview.current_item_count} current items and their history, including ${preview.current_review_count} items awaiting review.` : "Your workspace is empty. No existing items will be replaced."}</p>`;
    $("#import-preview").hidden = false;
    $("#replace-label").hidden = !preview.current_item_count;
  } catch (error) {
    if (epoch === importEpoch) $("#import-error").textContent = error.message + " Your current workspace has not changed.";
  } finally {
    $("#import-progress").hidden = true;
    setBusy(false);
    updateImportControls();
  }
}
$("#import-file").addEventListener("change", validateImportFile);
$("#validate-import").addEventListener("click", validateImportFile);

$("#import-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (state.busy || !pendingImport || $("#commit-import").disabled || !discardDraft()) return;
  const selectedImport = pendingImport;
  const replace = selectedImport.preview.current_item_count > 0 && $("#confirm-replace").checked;
  setBusy(true);
  $("#import-error").textContent = "";
  let saved = false;
  try {
    const result = await api("/api/import", {method:"POST",body:selectedImport.source,
      headers:{"X-Ripple-Workspace-Version":selectedImport.preview.workspace_version,"X-Ripple-Replace":String(replace)}});
    saved = true;
    state.selected = null;
    state.lastChanged = null;
    state.affectedOnly = false;
    state.graphKey = "";
    state.dirty = false;
    $("#search").value = "";
    $("#import-dialog").close();
    await refreshWorkspace();
    $("#error-banner").hidden = true;
    toast(`Project imported · ${result.item_count} items and ${result.dependency_count} dependencies`);
  } catch (error) {
    if (saved) showError("Project imported, but the view could not refresh. " + error.message);
    else {
      $("#import-error").textContent = error.status
        ? error.message + " This import did not change your workspace."
        : "Could not confirm whether the import completed. Cancel and refresh the workspace before retrying. " + error.message;
      clearImportPreview();
    }
  } finally { setBusy(false); updateImportControls(); }
});

$("#create-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (state.busy || !discardDraft()) return;
  setBusy(true);
  let saved = false;
  try {
    const item = await api("/api/items", {method:"POST",body:JSON.stringify(Object.fromEntries(new FormData(event.target)))});
    saved = true;
    state.selected = item.id;
    $("#create-dialog").close();
    await refreshWorkspace();
    toast("Item added. Connect it to the context it depends on.");
  } catch (error) {
    if (saved) showError("Item created, but the view could not refresh. " + error.message);
    else $("#create-error").textContent = error.message;
  } finally { setBusy(false); }
});

$("#detail").addEventListener("input", event => {
  if (event.target.closest("#edit-form, #review-form")) { state.dirty = true; updateSaveIndicator(); }
});
$("#detail").addEventListener("change", event => {
  if (event.target.name === "impact") {
    state.dirty = true;
    updateSaveIndicator();
    const button = $("#confirm-review");
    if (button) button.disabled = !cardFor(state.selected)?.can_confirm || !$$("input[name=impact]:checked").length;
  }
});

$("#detail").addEventListener("submit", event => {
  event.preventDefault();
  const form = event.target, values = Object.fromEntries(new FormData(form));
  const expected_revision = Number(form.dataset.revision), id = state.selected;
  if (form.id === "edit-form") {
    mutate(async () => {
      const result = await api(itemUrl(id), {method:"PATCH",body:JSON.stringify({...values,expected_revision})});
      if (result.change) state.lastChanged = id;
      return result;
    }, result => result.change ? `Change saved · ${result.affected_ids.length} ${result.affected_ids.length === 1 ? "item needs" : "items need"} a second look` : "No changes to save");
  } else if (form.id === "dependency-form") {
    if (!discardDraft()) return;
    mutate(() => api("/api/dependencies", {method:"POST",body:JSON.stringify({dependent_id:id,basis_id:values.basis_id,expected_revision})}), "Dependency added. Review its effect on the connected items.");
  } else if (form.id === "review-form") {
    // Do not confirm a saved revision while visible content edits are unsaved.
    const edit = $("#edit-form"), current = findItem(id);
    if (edit.elements.title.value !== current.title || edit.elements.content.value !== current.content) {
      showError("Save your content changes before confirming a review."); return;
    }
    const impact_ids = new FormData(form).getAll("impact");
    mutate(() => api(`${itemUrl(id)}/reviews`, {method:"POST",body:JSON.stringify({impact_ids,comment:values.comment,expected_revision})}), result => result.status === "up_to_date" ? "Review saved. This item is up to date." : "Review saved. Other reasons still need a second look.");
  }
});

window.addEventListener("beforeunload", event => { if (state.dirty) { event.preventDefault(); event.returnValue = ""; } });
refreshWorkspace().catch(error => { showError("Could not load the workspace. " + error.message); $("#item-list").innerHTML = '<p class="empty-note">Workspace unavailable. Use Refresh to retry.</p>'; });
