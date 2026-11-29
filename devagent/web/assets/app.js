const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const iconPaths = {
  home: "M3 10l9-7 9 7v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM9 21v-7h6v7",
  code: "m8 6-6 6 6 6m8-12 6 6-6 6m-2-15-4 18",
  scan: "M4 8V5a1 1 0 0 1 1-1h3m8 0h3a1 1 0 0 1 1 1v3m0 8v3a1 1 0 0 1-1 1h-3m-8 0H5a1 1 0 0 1-1-1v-3M8 12l3 3 5-6",
  settings: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zm0-6v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M5 19l2-2M17 7l2-2",
  logout: "M10 17l5-5-5-5m-6 5h11m-2-8h6a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-6",
  layers: "m12 3 9 5-9 5-9-5zm-9 9 9 5 9-5m-18 4 9 5 9-5",
  plus: "M12 5v14M5 12h14", flask: "M9 3h6m-5 0v6L4 18a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-6-9V3m-6 12h8",
  folder: "M3 6h7l2 3h9v11H3z", activity: "M2 12h5l3-7 4 14 3-7h5",
  lock: "M7 11V8a5 5 0 0 1 10 0v3M6 11h12v10H6z",
  search: "M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14zm5 12 5 5",
  play: "m8 4 13 8-13 8z", clock: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 4v5l3 2",
  refresh: "M20 8a8 8 0 1 0 0 8m0-13v5h-5", arrow: "M4 12h15m-6-6 6 6-6 6",
  close: "m6 6 12 12M6 18 18 6", file: "M6 3h8l4 4v14H6zm8 0v5h4m-9 5h6m-6 4h6",
  download: "M12 3v12m-4-4 4 4 4-4m-12 5v5h16v-5",
  branch: "M6 8v8m12-8a6 6 0 0 1-6 6H6m2-8a2 2 0 1 1-4 0 2 2 0 0 1 4 0zm12 0a2 2 0 1 1-4 0 2 2 0 0 1 4 0zM8 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0z",
};
const labels = { inicio: "Resumen", explorar: "Explorador", revisar: "Revisiones", ajustes: "Configuración" };
const states = { queued: "En cola", running: "En curso", completed: "Completa", partial: "Parcial",
  failed: "Falló", cancelled: "Cancelada", proposed: "Propuesta", approved: "Aprobada",
  rejected: "Rechazada", testing: "En prueba", validated: "Validada", indeterminate: "Indeterminada",
  ready: "Disponible", offline: "Desconectado", high: "Alta", medium: "Media", low: "Baja", info: "Informativa" };
const terminal = new Set(["completed", "partial", "failed", "cancelled"]);
const workspace = {
  authorized: false, view: "", snapshotId: null, repositories: [], history: [], status: null,
  files: [], file: null, selectedRun: null, events: null, reconnect: null, generation: 0,
};

function element(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter(child => child != null));
  return node;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", iconPaths[name]);
  svg.append(path);
  return svg;
}

for (const host of $$("[data-icon]")) host.replaceWith(icon(host.dataset.icon));

function button(label, style, action, symbol) {
  const node = element("button", "button " + style, symbol && icon(symbol), label);
  node.type = "button";
  if (action) node.addEventListener("click", () => perform(node, action));
  return node;
}

function badge(value, name = states[value] || value) {
  return element("span", "badge " + value, name);
}

function empty(symbol, title, hint, action) {
  return element("div", "empty", element("span", "empty-icon", icon(symbol)),
    element("h3", "", title), element("p", "", hint), action);
}

function row(symbol, title, caption, extra, click) {
  const node = element(click ? "button" : "div", "item", element("span", "row-icon", icon(symbol)),
    element("div", "", element("strong", "", title), element("small", "", caption)), extra);
  if (click) {
    node.type = "button";
    node.addEventListener("click", () => perform(node, click));
  }
  return node;
}

function issue(message, target = $("#banner")) {
  target.textContent = message || "";
  target.hidden = !message;
}

function setAuthorized(authorized) {
  workspace.authorized = authorized;
  $("#logout").hidden = !authorized;
  if (!authorized) {
    workspace.generation += 1;
    closeEvents();
    pick(null);
    workspace.repositories = [];
    workspace.history = [];
    for (const target of $$("#repo-list, #recent-list, #files, #code-panel, #all-symbols, #architecture-list, #search-results, #run-list, #run-detail, #timeline, #managed-list")) target.replaceChildren();
    delete $("#explorer-body").dataset.snapshot;
    renderDashboard();
    renderRepositoryRail();
    for (const dialog of $$("dialog[open]")) {
      if (dialog.id !== "login-dialog") dialog.close();
    }
    if (!$("#login-dialog").open) $("#login-dialog").showModal();
  } else if ($("#login-dialog").open) {
    $("#login-dialog").close();
  }
}

async function api(path, method = "GET", body) {
  const response = await fetch("/v1" + path, {
    method,
    headers: method === "GET" || method === "DELETE" ? undefined : { "Content-Type": "application/json" },
    body: method === "GET" || method === "DELETE" ? undefined : JSON.stringify(body ?? {}),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    if (response.status === 401 && path !== "/session") setAuthorized(false);
    throw new Error(data.message || "No se pudo conectar con DevAgent.");
  }
  return response.json();
}

async function perform(control, action, errorTarget) {
  if (control?.disabled) return;
  if (control) {
    control.disabled = true;
    control.setAttribute("aria-busy", "true");
  }
  issue("", errorTarget);
  try {
    await action();
  } catch (error) {
    issue(error.message || "Ocurrió un error. Reintentá la operación.", errorTarget);
  } finally {
    if (control) {
      control.disabled = false;
      control.removeAttribute("aria-busy");
    }
  }
}

function snapshot() {
  return workspace.repositories.flatMap(repo => repo.snapshots).find(snap => snap.id === workspace.snapshotId);
}

function renderRepositoryRail() {
  const index = $("#rail-repositories");
  const focusedRepo = index.contains(document.activeElement) ? document.activeElement.dataset.repo : null;
  const entries = workspace.repositories.flatMap(repo => {
    const selected = repo.snapshots.find(snap => snap.id === workspace.snapshotId);
    const snap = selected || repo.snapshots[0];
    if (!snap) return [];
    const name = element("strong", "", repo.name);
    name.title = repo.name;
    const code = element("code", "", snap.sha.slice(0, 8));
    code.title = snap.sha;
    const choice = element("button", "rail-repo", icon("branch"), element("span", "", name, code));
    choice.type = "button";
    choice.dataset.repo = repo.id;
    choice.setAttribute("aria-pressed", String(Boolean(selected)));
    choice.addEventListener("click", () => openRepo(snap.id, currentView() === "revisar" ? "revisar" : "explorar"));
    return [choice];
  });
  index.replaceChildren(...(entries.length ? entries : [element("p", "rail-empty", "Sin repositorios")]));
  if (focusedRepo) entries.find(entry => entry.dataset.repo === focusedRepo)?.focus({ preventScroll: true });
  const activeRepo = workspace.repositories.find(repo => repo.snapshots.some(snap => snap.id === workspace.snapshotId));
  const current = activeRepo?.snapshots.find(snap => snap.id === workspace.snapshotId);
  $("#crumb").textContent = activeRepo?.name || labels[currentView()];
  const commit = $("#top-snapshot");
  commit.hidden = !current;
  commit.textContent = current?.sha.slice(0, 8) || "";
  commit.title = current?.sha || "";
  $(".graph-tag").textContent = current?.sha.slice(0, 8) || "commit";
}

function currentView() {
  const target = location.hash.slice(1);
  return Object.hasOwn(labels, target) ? target : "inicio";
}

function go(view) {
  if (currentView() !== view) {
    history.pushState(null, "", "#" + view);
    window.scrollTo(0, 0);
  }
  void perform(null, renderView);
}

function pick(snapshotId) {
  if (workspace.snapshotId === snapshotId) return;
  workspace.snapshotId = snapshotId;
  workspace.files = [];
  workspace.file = null;
  workspace.selectedRun = null;
  workspace.generation += 1;
  closeEvents();
}

function renderPickers() {
  $$("[data-picker]").forEach(host => {
    const picker = element("select", "");
    picker.append(new Option("Seleccionar snapshot", ""));
    for (const repo of workspace.repositories) {
      const group = element("optgroup", "");
      group.label = repo.name;
      repo.snapshots.forEach(snap => group.append(new Option(repo.name + " · " + snap.sha.slice(0, 8), snap.id)));
      picker.append(group);
    }
    picker.value = workspace.snapshotId || "";
    picker.addEventListener("change", () => {
      pick(picker.value || null);
      void perform(null, renderView);
    });
    const snap = snapshot();
    host.replaceChildren(element("label", "", "Snapshot", picker),
      ...(snap ? [element("code", "", snap.sha.slice(0, 12))] : []));
  });
}

function openRepo(id, view = "explorar") {
  pick(id);
  go(view);
}

function titleFor(run) {
  return run.mode === "static" ? "Análisis estático" : run.goal;
}

function renderDashboard() {
  const hasRepositories = workspace.repositories.length > 0;
  $("#workspace-onboarding").hidden = hasRepositories;
  $("#workspace-return").hidden = !hasRepositories;
  $("#workspace-hero").classList.toggle("workspace-active", hasRepositories);
  $("#workspace-intro").textContent = hasRepositories
    ? "Abrí un repositorio indexado o retomá una revisión."
    : "Explorá un commit, revisá hallazgos y prepará cambios con referencias a las líneas originales.";
  $("#repo-count").textContent = String(workspace.repositories.length);
  const repos = workspace.repositories.map(repo => {
    const newest = repo.snapshots[0];
    const count = repo.snapshots.length;
    return row("folder", repo.name, newest
      ? count + (count === 1 ? " snapshot · " : " snapshots · ") + newest.sha.slice(0, 8) + " · " + newest.files + " archivos"
      : "Sin snapshots", button("Explorar", "small secondary", () => openRepo(newest.id), "arrow"));
  });
  $("#repo-list").replaceChildren(...(repos.length ? repos : [
    empty("folder", "Todavía no hay repositorios", "Importá un commit o explorá la demo de asistencia."),
  ]));
  const recent = workspace.history.slice(0, 6).map(run => row(
    run.mode === "static" ? "scan" : "code", titleFor(run), run.name + " · " + run.sha.slice(0, 8), badge(run.status),
    () => {
      pick(run.snapshot_id);
      workspace.selectedRun = run.id;
      go("revisar");
    },
  ));
  $("#recent-list").replaceChildren(...(recent.length ? recent : [
    empty("activity", "Todavía no hay revisiones", "Las revisiones aparecen acá después de ponerlas en cola."),
  ]));
}

async function loadWorkspace() {
  const [repositories, runs] = await Promise.all([api("/repositories"), api("/agent-runs")]);
  workspace.repositories = repositories.items;
  workspace.history = runs.items;
  if (!snapshot()) pick(workspace.repositories[0]?.snapshots[0]?.id || null);
  await renderView();
}

async function loadStatus() {
  const value = await api("/status");
  workspace.status = value;
  const online = value.ollama.state === "ready";
  const status = $("#provider");
  status.replaceChildren(element("span", "signal " + (online ? "" : "neutral")),
    element("span", "", online ? "Ollama conectado" : value.ollama.state === "missing_model" ? "Ollama sin modelo" : "Ollama desconectado"));
  renderServices();
}

function closeEvents() {
  workspace.events?.close();
  workspace.events = null;
  window.clearTimeout(workspace.reconnect);
}

async function renderView() {
  const view = currentView();
  if (view !== workspace.view) {
    workspace.generation += 1;
    if (workspace.view === "revisar") closeEvents();
    workspace.view = view;
  }
  for (const section of $$(".screen")) section.hidden = section.id !== view;
  for (const link of $$("[data-nav]")) {
    if (link.dataset.nav === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  renderRepositoryRail();
  renderPickers();
  if (!workspace.authorized) return;
  if (view === "inicio") renderDashboard();
  if (view === "explorar") await renderExplorer();
  if (view === "revisar") await renderReview();
  if (view === "ajustes") {
    renderManagement();
    renderServices();
  }
}

function capture() {
  const generation = workspace.generation;
  return () => workspace.generation === generation && workspace.authorized;
}

async function ensureFiles() {
  if (workspace.files.length) return;
  const id = workspace.snapshotId;
  const result = await api("/snapshots/" + id + "/files");
  if (id === workspace.snapshotId) workspace.files = result.items;
}

function fileButton(path, line, display = path) {
  const reference = button(display, "", () => showFile(path, line, line, true));
  if (workspace.file?.path === path) reference.setAttribute("aria-pressed", "true");
  return reference;
}

async function renderExplorer() {
  const id = workspace.snapshotId;
  $("#explorer-empty").hidden = Boolean(id);
  $("#explorer-body").hidden = !id;
  if (!id) return;
  const valid = capture();
  if ($("#explorer-body").dataset.snapshot !== id) {
    $("#explorer-body").dataset.snapshot = id;
    $("#search-results").hidden = true;
    $("#query").value = "";
    $("#search-strategy").value = "text";
    updateSemantic(null);
    $("#files").replaceChildren();
    $("#symbol-details").open = false;
    $("#all-symbols").replaceChildren();
    $("#architecture-details").open = false;
    $("#architecture-list").replaceChildren();
    $("#code-panel").replaceChildren(empty("code", "Seleccioná un archivo", "El contenido aparece con sus números de línea."));
  }
  const [, semantic] = await Promise.all([ensureFiles(), api("/snapshots/" + id + "/semantic-index")]);
  if (!valid()) return;
  updateSemantic(semantic);
  $("#file-count").textContent = workspace.files.length + " archivos";
  $("#files").replaceChildren(...workspace.files.map(({ path }) => fileButton(path)));
  if (workspace.file) drawFile(workspace.file);
}

function updateSemantic(data) {
  const index = data?.index;
  const status = $("#semantic-status");
  const control = $("#build-semantic");
  for (const option of $("#search-strategy").options) {
    if (option.value !== "text") option.disabled = !index;
  }
  if (!index) $("#search-strategy").value = "text";
  control.hidden = !data?.configured;
  control.textContent = index ? "Actualizar índice semántico" : "Crear índice semántico";
  status.textContent = index ? String(index.chunks) + " fragmentos indexados" + (index.truncated ? " · límite alcanzado" : "")
    : data?.configured ? "La búsqueda semántica usa el modelo local." : "";
}

function codeText(line) {
  const fragment = document.createDocumentFragment();
  const style = /(#.*|\/\/.*)|(".*?"|'.*?')|\b(def|class|return|if|else|import|from|for|with|const|let|function|export|async|await|raise|try|except|None|True|False|null)\b/g;
  let offset = 0;
  for (const match of line.matchAll(style)) {
    fragment.append(line.slice(offset, match.index), element("span",
      match[1] ? "code-comment" : match[2] ? "code-text" : "code-key", match[0]));
    offset = match.index + match[0].length;
  }
  fragment.append(line.slice(offset));
  return fragment;
}

function drawFile(file, focus = false) {
  const start = Math.max(1, file.page || 1);
  const lines = file.text.split(/\r\n|\n|\r/);
  if (lines.at(-1) === "" && lines.length > 1) lines.pop();
  const length = 250;
  const controls = element("div", "code-controls");
  const selectPage = page => { file.page = page; drawFile(file, true); };
  if (start > 1) controls.append(button("Atrás", "small secondary", () => selectPage(Math.max(1, start - length))));
  if (start + length <= lines.length) controls.append(button("Más líneas", "small secondary", () => selectPage(start + length)));
  const view = element("div", "code-wrap");
  const pre = element("pre", "");
  for (const [index, line] of lines.slice(start - 1, start - 1 + length).entries()) {
    const number = start + index;
    pre.append(element("span", "code-line" + (number >= file.start && number <= file.end ? " marked" : ""),
      element("span", "line-number", String(number)), element("code", "", codeText(line))));
  }
  view.append(pre);
  const symbolStrip = element("div", "symbol-links",
    ...file.symbols.slice(0, 18).map(symbol => button(symbol.name + " :" + symbol.start_line, "small secondary",
      () => showFile(file.path, symbol.start_line, symbol.end_line, true))));
  $("#code-panel").replaceChildren(
    element("div", "panel-head", element("div", "", element("h2", "", file.path),
      element("p", "hash", file.sha.slice(0, 12) + " · Líneas " + start + "–" + Math.min(lines.length, start + length - 1))), controls),
    view,
    ...(file.symbols.length ? [symbolStrip] : []),
  );
  const selected = $(".marked", view);
  if (selected) view.scrollTop = Math.max(0, selected.offsetTop - view.offsetTop - 24);
  if (focus) $("#code-panel").focus();
}

async function showFile(path, start, end, focus) {
  const id = workspace.snapshotId;
  if (!id) return;
  const data = await api("/snapshots/" + id + "/file?" + new URLSearchParams({ path }));
  if (id !== workspace.snapshotId) return;
  workspace.file = { ...data, start, end, page: start ? Math.floor((start - 1) / 250) * 250 + 1 : 1 };
  if (currentView() !== "explorar") {
    go("explorar");
    return;
  }
  $("#files").replaceChildren(...workspace.files.map(file => fileButton(file.path)));
  drawFile(workspace.file, focus);
}

async function renderReview() {
  const id = workspace.snapshotId;
  $("#start-run").disabled = !id;
  if (!id) {
    $("#run-list").replaceChildren(empty("clock", "Elegí un snapshot", "La revisión necesita un commit indexado."));
    $("#run-detail").replaceChildren();
    $("#timeline-panel").hidden = true;
    return;
  }
  if ($("#run-detail").dataset.snapshot !== id) {
    $("#run-detail").dataset.snapshot = id;
    $("#run-detail").replaceChildren();
    $("#timeline-panel").hidden = true;
  }
  const valid = capture();
  const list = await api("/agent-runs?snapshot_id=" + id);
  if (!valid()) return;
  renderRunList(list.items);
  if (workspace.selectedRun) await showRun(workspace.selectedRun);
  else {
    $("#run-detail").replaceChildren();
    $("#timeline-panel").hidden = true;
  }
}

function renderRunList(items) {
  const nodes = items.map(run => {
    const node = row("scan", titleFor(run), run.created.slice(0, 16) + " UTC", badge(run.status), () => showRun(run.id));
    node.dataset.run = run.id;
    node.setAttribute("aria-pressed", String(workspace.selectedRun === run.id));
    return node;
  });
  $("#run-list").replaceChildren(...(nodes.length ? nodes : [empty("clock", "Sin revisiones", "Iniciá una revisión para registrar actividad.")]));
}

function eventItem(event) {
  return element("li", "", element("strong", "", toolLabels[event.tool] || event.tool), event.message);
}

const toolLabels = { run_static_checks: "Análisis estático", search_code: "Búsqueda", read_file: "Lectura",
  list_symbols: "Símbolos", ollama: "Ollama", model: "Modelo", queue: "Cola", worker: "Worker", result: "Resultado",
  cancel: "Cancelación", propose_edit: "Propuesta", draft_status: "Estado de la propuesta" };

function toolCallPanel(calls) {
  if (!calls.items.length) return null;
  const items = calls.items.map(call => element("li", "step-" + call.status,
    element("strong", "", "Paso " + call.step_number + "/" + calls.max_steps + " · " + (toolLabels[call.tool] || call.tool)
      + (call.attempt > 1 ? " · intento " + call.attempt : "")),
    element("span", "", call.summary),
    element("span", "hash", (call.status === "completed" ? "" : (states[call.status] || call.status) + " · ") + call.duration_ms + " ms")));
  return element("section", "panel",
    element("div", "panel-head", element("div", "", element("h2", "", "Pasos del agente"),
      element("p", "", "Cada llamada validada queda registrada con sus argumentos en el informe."))),
    element("ol", "timeline steps", ...items));
}

function renderLiveEvent(item) {
  if (item.tool !== "model_delta" && item.tool !== "model_reset") {
    $("#timeline").append(eventItem(item));
    return;
  }
  const preview = $("#model-preview");
  if (!preview) return;
  const text = $("p", preview);
  if (item.tool === "model_reset") {
    text.textContent = "";
    preview.hidden = true;
  } else {
    text.append(document.createTextNode(item.message));
    preview.hidden = false;
  }
}

function observeRun(id) {
  const events = new EventSource("/v1/agent-runs/" + id + "/events?stream=true");
  workspace.events = events;
  let highest = 0;
  events.onmessage = message => {
    const item = JSON.parse(message.data);
    if (item.seq > highest) {
      if (highest === 0) {
        $("#timeline").replaceChildren();
        renderLiveEvent({tool: "model_reset"});
      }
      renderLiveEvent(item);
      highest = item.seq;
    }
  };
  events.addEventListener("settled", () => {
    if (workspace.selectedRun === id) void perform(null, renderReview);
  });
  events.onerror = () => {
    events.close();
    workspace.reconnect = window.setTimeout(() => {
      if (workspace.view === "revisar" && workspace.selectedRun === id && workspace.authorized) {
        void perform(null, renderReview);
      }
    }, 1200);
  };
}

async function showRun(id, depth = 0) {
  closeEvents();
  workspace.selectedRun = id;
  const valid = capture();
  $$("[data-run]").forEach(item => item.setAttribute("aria-pressed", String(item.dataset.run === id)));
  const prefix = "/agent-runs/" + id;
  const [run, findings, patches, timeline, calls] = await Promise.all([
    api(prefix), api(prefix + "/findings"), api(prefix + "/patches"), api(prefix + "/events"), api(prefix + "/tool-calls"),
  ]);
  if (!valid() || workspace.selectedRun !== id) return;
  if (run.status !== timeline.status && terminal.has(timeline.status) && depth < 1) {
    await showRun(id, depth + 1);
    return;
  }
  $("#timeline").replaceChildren();
  $("#timeline-panel").hidden = false;
  renderRun(run, findings.items, patches.items, calls);
  timeline.items.forEach(renderLiveEvent);
  if (!terminal.has(run.status)) observeRun(id);
}

function findingCard(finding, sha) {
  return element("article", "finding",
    element("div", "button-row", badge(finding.severity),
      badge("classification", finding.classification === "evidence" ? "Evidencia estática" : "Hipótesis"),
      finding.rule && element("span", "hash", finding.rule)),
    element("h3", "", finding.claim),
    button(finding.path + ":" + finding.start_line + "–" + finding.end_line + " · " + sha.slice(0, 8),
      "citation", () => showFile(finding.path, finding.start_line, finding.end_line, true), "code"),
    element("pre", "", finding.evidence));
}

function renderRun(run, findings, patches, calls) {
  const report = element("a", "button small secondary", icon("download"), "Informe");
  report.href = "/v1/agent-runs/" + run.id + "/report";
  const summary = run.answer || run.error || (run.status === "cancelled" ? "La revisión se canceló." : "Esperando el resultado del worker.");
  const actions = [report];
  if (!terminal.has(run.status)) {
    actions.push(button("Cancelar", "small secondary", async () => {
      await api("/agent-runs/" + run.id + "/cancel", "POST");
      await renderReview();
    }));
  }
  const findingList = findings.map(finding => findingCard(finding, run.sha));
  const preview = run.mode === "chat" && !terminal.has(run.status)
    ? element("div", "live-preview", element("strong", "", "Respuesta en curso"), element("p", "prose")) : null;
  if (preview) {
    preview.id = "model-preview";
    preview.hidden = true;
  }
  const detail = element("section", "panel",
    element("div", "panel-head", element("div", "", element("h2", "", titleFor(run)),
      element("p", "hash", run.sha.slice(0, 12) + (run.model ? " · " + run.model : ""))), badge(run.status)),
    element("div", "run-content", element("p", "prose", summary),
      run.answer && run.error ? element("p", "prose muted", run.error) : null, preview, ...findingList,
      element("div", "button-row", ...actions)));
  const sections = [detail];
  const steps = calls && terminal.has(run.status) ? toolCallPanel(calls) : null;
  if (steps) sections.push(steps);
  if (["completed", "partial"].includes(run.status)) {
    const editActions = [button("Preparar diff", "secondary", () => openPatch(null), "plus")];
    if (run.status === "completed" && (run.kind === "demo" || run.suggestion)) {
      editActions.unshift(button(run.suggestion ? "Revisar sugerencia" : "Usar corrección demo", "primary", async () => {
        const data = await api("/agent-runs/" + run.id + "/suggestion");
        await openPatch(data.item);
      }, "flask"));
    }
    sections.push(element("section", "panel",
      element("div", "panel-head", element("div", "", element("h2", "", "Cambios propuestos"),
        element("p", "", "Diff contra el snapshot seleccionado."))),
      element("div", "patch-content", ...patches.map(patch => patchCard(run, patch)), element("div", "button-row", ...editActions))));
  }
  $("#run-detail").replaceChildren(...sections);
}

function patchCard(run, patch) {
  const decision = (next) => async () => {
    const approved = next === "approved";
    if (!await confirm(approved ? "Aprobar este diff" : "Rechazar este diff",
      "La decisión queda vinculada al commit " + patch.base_sha.slice(0, 12) + " y al hash del diff.", approved ? "Aprobar" : "Rechazar")) return;
    await api("/patches/" + patch.id + "/approve", "POST", { sha: patch.base_sha, hash: patch.hash, decision: next });
    await showRun(run.id);
  };
  const actions = [];
  if (patch.status === "proposed") {
    actions.push(button("Aprobar", "small primary", decision("approved")), button("Rechazar", "small secondary", decision("rejected")));
  }
  if (["approved", "failed"].includes(patch.status) && run.test_profile) {
    actions.push(button(run.test_profile === "fixture" ? "Validar demo" : "Ejecutar pruebas", "small secondary", async () => {
      await api("/patches/" + patch.id + "/test", "POST", { sha: patch.base_sha, hash: patch.hash });
      await showRun(run.id);
    }, "play"));
  }
  const diff = element("pre", "diff", ...patch.diff.trimEnd().split("\n").map(line =>
    element("span", line.startsWith("+") ? "diff-add" : line.startsWith("-") ? "diff-del" : "", line)));
  return element("article", "patches", element("h3", "", patch.path), badge(patch.status),
    element("p", "hash", patch.hash), diff,
    patch.test_summary && element("p", "hint", patch.test_summary + (patch.elapsed_ms != null ? " · " + patch.elapsed_ms + " ms" : "")),
    element("div", "button-row", ...actions));
}

async function openPatch(edit) {
  await ensureFiles();
  $("#patch-path").replaceChildren(...workspace.files.map(file => new Option(file.path, file.path)));
  $("#patch-path").value = edit?.path || workspace.file?.path || workspace.files[0]?.path || "";
  $("#patch-start").value = edit?.start_line || workspace.file?.start || 1;
  $("#patch-end").value = edit?.end_line || workspace.file?.end || 1;
  $("#patch-text").value = edit?.replacement || "";
  issue("", $("#patch-error"));
  $("#patch-dialog").showModal();
}

function confirm(title, note, action) {
  const dialog = $("#confirm-dialog");
  $("#confirm-title").textContent = title;
  $("#confirm-note").textContent = note;
  $("#confirm-action").textContent = action;
  dialog.returnValue = "cancel";
  return new Promise(resolve => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "confirm"), { once: true });
    dialog.showModal();
  });
}

function renderServices() {
  const value = workspace.status;
  const host = $("#service-list");
  if (!value) {
    host.replaceChildren(empty("settings", "Consultando servicios", "Verificando el estado local."));
    return;
  }
  host.replaceChildren(
    row("layers", "API y almacenamiento", "FastAPI · SQLite", badge("ready")),
    row("code", "Ollama", value.ollama.model, badge(value.ollama.state, value.ollama.state === "missing_model" ? "Falta descargar el modelo" : undefined)),
    row("folder", "Importación local", "DEVAGENT_REPO_ROOT", badge(value.local_import ? "ready" : "offline", value.local_import ? "Autorizada" : "Sin configurar")),
    row("folder", "Importación HTTPS", value.private_import ? "Credencial privada configurada" : "DEVAGENT_ALLOWED_REMOTES", badge(value.remote_import ? "ready" : "offline", value.remote_import ? "Autorizada" : "Sin configurar")),
    row("flask", "Pruebas aisladas", value.trusted_test_profiles?.join(" · ") || "Perfil de demostración", badge(value.sandbox ? "ready" : "offline", value.sandbox ? "Imagen configurada" : "Sin configurar")),
  );
}

function renderManagement() {
  $("#managed-list").replaceChildren(...(workspace.repositories.length ? workspace.repositories.map(repo => row(
    "folder", repo.name, String(repo.snapshots.length) + " snapshots",
    element("div", "button-row", button("Indexar HEAD", "small secondary", async () => {
      const snap = await api("/repositories/" + repo.id + "/snapshots", "POST");
      await loadWorkspace();
      openRepo(snap.id);
    }), button("Quitar índice", "small danger", async () => {
      if (!await confirm("Quitar índice local", "Se borrarán los snapshots, revisiones e informes guardados de " + repo.name + ".", "Quitar índice")) return;
      await api("/repositories/" + repo.id, "DELETE");
      await loadWorkspace();
    })),
  )) : [empty("folder", "Sin repositorios guardados", "Importá un repositorio desde el resumen.")]));
}

function refreshSourceHint() {
  const local = $("#import-kind").value === "local";
  $("#source-label").textContent = local ? "Ruta del repositorio" : "URL HTTPS de Git";
  $("#import-source").placeholder = local ? "mi-repositorio" : "https://github.com/equipo/repositorio.git";
  $("#source-help").textContent = local
    ? "Usá una ruta dentro de DEVAGENT_REPO_ROOT."
    : "La URL exacta debe estar en DEVAGENT_ALLOWED_REMOTES.";
}

async function enter() {
  setAuthorized(true);
  await loadWorkspace();
  void perform(null, loadStatus);
}

$("#login-dialog").addEventListener("cancel", event => event.preventDefault());
$("#login-form").addEventListener("submit", event => {
  event.preventDefault();
  void perform(event.submitter, async () => {
    await api("/session", "POST", { code: $("#access-code").value });
    $("#access-code").value = "";
    await enter();
  }, $("#login-error"));
});
$("#logout").addEventListener("click", () => perform($("#logout"), async () => {
  await api("/session", "DELETE");
  pick(null);
  setAuthorized(false);
}));
for (const control of $$("[data-open-import]")) control.addEventListener("click", () => {
  issue("", $("#import-error"));
  refreshSourceHint();
  $("#import-dialog").showModal();
});
for (const control of $$("[data-close]")) control.addEventListener("click", () => $("#" + control.dataset.close).close());
$("#import-kind").addEventListener("change", refreshSourceHint);
$("#import-form").addEventListener("submit", event => {
  event.preventDefault();
  void perform(event.submitter, async () => {
    const data = Object.fromEntries(new FormData(event.currentTarget));
    data.sha = data.sha || null;
    const snap = await api("/repositories", "POST", data);
    $("#import-dialog").close();
    await loadWorkspace();
    openRepo(snap.id);
  }, $("#import-error"));
});
$("#load-demo").addEventListener("click", () => perform($("#load-demo"), async () => {
  const snap = await api("/repositories", "POST", { kind: "demo" });
  await loadWorkspace();
  openRepo(snap.id);
}));
$("#build-semantic").addEventListener("click", event => perform(event.currentTarget, async () => {
  const valid = capture();
  const path = "/snapshots/" + workspace.snapshotId + "/semantic-index";
  $("#semantic-status").textContent = "Creando índice con Ollama…";
  try {
    await api(path, "POST");
  } finally {
    if (valid()) updateSemantic(await api(path));
  }
}));
$("#search-form").addEventListener("submit", event => {
  event.preventDefault();
  void perform(event.submitter, async () => {
    const valid = capture();
    const result = await api("/snapshots/" + workspace.snapshotId + "/search", "POST", { query: $("#query").value, strategy: $("#search-strategy").value });
    if (!valid()) return;
    $("#search-results").hidden = false;
    $("#search-results").replaceChildren(...(result.items.length ? result.items.map(hit =>
      row("search", hit.path + ":" + hit.line, hit.preview, icon("arrow"), () => showFile(hit.path, hit.line, hit.end_line ?? hit.line, true)))
      : [empty("search", "No hubo coincidencias", "Probá con un nombre de símbolo o un término más breve.")]));
  });
});
$("#symbol-details").addEventListener("toggle", async event => {
  if (!event.currentTarget.open || !workspace.snapshotId || $("#all-symbols").childElementCount) return;
  await perform(null, async () => {
    const valid = capture();
    const result = await api("/snapshots/" + workspace.snapshotId + "/symbols");
    if (!valid()) return;
    $("#all-symbols").replaceChildren(...(result.items.length ? result.items.map(symbol =>
      fileButton(symbol.path, symbol.start_line, symbol.name + " · " + symbol.path + ":" + symbol.start_line))
      : [element("p", "hint", "Sin símbolos reconocidos.")]));
  });
});
$("#architecture-details").addEventListener("toggle", async event => {
  if (!event.currentTarget.open || !workspace.snapshotId || $("#architecture-list").childElementCount) return;
  await perform(null, async () => {
    const valid = capture();
    const data = await api("/snapshots/" + workspace.snapshotId + "/architecture");
    if (!valid()) return;
    const entries = data.modules.map(module => element("section", "module-summary",
      element("h3", "", module.name === "." ? "Raíz del repositorio" : module.name),
      element("p", "muted", module.files + " archivos · " + module.symbols + " símbolos"),
      ...module.references.map(ref => fileButton(ref.path, ref.line, ref.symbol + " · " + ref.path + ":" + ref.line))
    ));
    if (data.truncated) entries.push(element("p", "muted", "Se muestran los primeros 100 módulos."));
    $("#architecture-list").replaceChildren(...entries);
  });
});
$("#run-form").addEventListener("change", () => {
  const chat = $("[name=mode]:checked").value === "chat";
  $("#goal-field").hidden = !chat;
  $("#goal").required = chat;
});
$("#run-form").addEventListener("submit", event => {
  event.preventDefault();
  void perform(event.submitter, async () => {
    const data = Object.fromEntries(new FormData(event.currentTarget));
    const result = await api("/agent-runs", "POST", { snapshot_id: workspace.snapshotId, mode: data.mode,
      goal: data.mode === "chat" ? data.goal : "", propose_fix: data.mode === "chat" && data.propose_fix === "on",
      deep_review: data.mode === "chat" && data.deep_review === "on" });
    workspace.selectedRun = result.run_id;
    await renderReview();
  });
});
$("#patch-form").addEventListener("submit", event => {
  event.preventDefault();
  void perform(event.submitter, async () => {
    const data = Object.fromEntries(new FormData(event.currentTarget));
    data.start_line = Number(data.start_line);
    data.end_line = Number(data.end_line);
    await api("/agent-runs/" + workspace.selectedRun + "/patches", "POST", data);
    $("#patch-dialog").close();
    await showRun(workspace.selectedRun);
  }, $("#patch-error"));
});
$("#refresh-status").addEventListener("click", () => perform($("#refresh-status"), loadStatus));
window.addEventListener("hashchange", () => void perform(null, async () => {
  await renderView();
  if (workspace.view === "inicio") {
    workspace.history = (await api("/agent-runs")).items;
    renderDashboard();
  }
}));
void perform(null, async () => {
  await renderView();
  if ((await api("/session")).authenticated) await enter();
  else setAuthorized(false);
});
