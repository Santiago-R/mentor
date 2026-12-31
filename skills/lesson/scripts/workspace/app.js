let lesson = null;
let lessonHistory = [];
let activeHistoryId = "";
let activeStepKey = null;
let activeNodeIdx = -1;
let currentFile = "";
let currentDiff = "";
let currentRender = null;
let diffOutputFormat = "line-by-line";
let codeRequestSeq = 0;
let lessonRequestSeq = 0;
let hasConnectedOnce = false;
let hljsInstance = null;

function getHljs() {
  if (!hljsInstance) {
    hljsInstance = new window.Diff2HtmlUI(document.createElement("div"), "", {}).hljs;
  }
  return hljsInstance;
}

function el(tag, props, ...children) {
  const node = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "className") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k === "hidden") node.hidden = Boolean(v);
      else if (k === "selected") node.selected = Boolean(v);
      else node.setAttribute(k, v === true ? "" : String(v));
    }
  }
  children.flat().forEach(c => {
    if (c === undefined || c === null || c === false) return;
    node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
  });
  return node;
}

function normPath(p) {
  return String(p || "").replace(/\\/g, "/").replace(/^(\.\/)+/, "");
}

function normalizeRange(raw) {
  if (!Array.isArray(raw) || raw.length === 0) return null;
  const start = parseInt(raw[0], 10);
  const end = raw.length >= 2 ? parseInt(raw[1], 10) : start;
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  return start <= end ? [start, end] : [end, start];
}

function countLines(text) {
  if (!text) return 0;
  const trimmed = text.endsWith("\n") ? text.slice(0, -1) : text;
  return trimmed.split("\n").length;
}

function computeStepEntries(rawSteps) {
  const steps = Array.isArray(rawSteps) ? rawSteps : [];
  const seen = new Set();
  return steps.map((step, idx) => {
    const safeStep = (step && typeof step === "object") ? step : {};
    const base = (safeStep.id !== undefined && safeStep.id !== null && String(safeStep.id) !== "")
      ? String(safeStep.id)
      : String(idx);
    let key = base;
    let suffix = 2;
    while (seen.has(key)) {
      key = `${base}-${suffix++}`;
    }
    seen.add(key);
    return { step: safeStep, key };
  });
}

function getSteps() {
  return computeStepEntries(lesson && lesson.steps);
}

function resolveNodeTarget(step, node) {
  const lines = normalizeRange(node.lines);
  const file = node.file || step.file || "";
  const diff = node.diff !== undefined ? (node.diff || "") : (lines ? "" : (step.diff || ""));
  const shortFile = file ? normPath(file).split("/").pop() : "";
  const locText = (!diff && lines)
    ? `${shortFile}:${lines[0] === lines[1] ? lines[0] : `${lines[0]}-${lines[1]}`}`
    : (shortFile || (diff ? `diff:${diff}` : ""));
  return { file, lines, diff, locText };
}

function detectLang(filePath, hljs = getHljs()) {
  const base = normPath(filePath).split("/").pop().toLowerCase();
  if (base && hljs.getLanguage(base)) return base;
  const dot = base.lastIndexOf(".");
  if (dot !== -1 && dot < base.length - 1) {
    const ext = base.slice(dot + 1);
    if (hljs.getLanguage(ext)) return ext;
  }
  return "plaintext";
}

function isEmptyLesson(data) {
  return !data || (!data.title && (!Array.isArray(data.steps) || data.steps.length === 0));
}

function renderFileStrip() {
  const strip = document.getElementById("file-strip");
  const rawFocused = (lesson && Array.isArray(lesson.focusedFiles)) ? lesson.focusedFiles : [];
  const activeNorm = normPath(currentFile);
  const pills = [];

  rawFocused.forEach(f => {
    if (!f || typeof f !== "object" || !f.path) return;
    const fNorm = normPath(f.path);
    const label = f.label || fNorm.split("/").pop();
    pills.push(
      el(
        "button",
        {
          type: "button",
          className: "file-pill" + (!currentDiff && fNorm === activeNorm ? " active" : ""),
          onClick: () => {
            activeNodeIdx = -1;
            renderStepBody();
            showCode(fNorm, null, "", "");
          },
        },
        el("span", { text: label }),
        f.role ? el("span", { className: "file-role", text: f.role }) : null,
      ),
    );
  });

  strip.replaceChildren(...pills);
  strip.hidden = pills.length === 0;
}

function renderSteps() {
  const tabs = document.getElementById("step-tabs");
  const buttons = getSteps().map(({ step, key }) =>
    el(
      "button",
      {
        type: "button",
        className: "step-tab" + (key === activeStepKey ? " active" : ""),
        onClick: () => selectStep(key),
      },
      el("span", { className: "step-tag", text: step.tag || "" }),
      el("span", { className: "step-name", text: step.title || "" }),
    ),
  );
  tabs.replaceChildren(...buttons);
}

function renderStepBody() {
  const found = getSteps().find(item => item.key === activeStepKey);
  const summaryEl = document.getElementById("step-summary");
  const labelEl = document.getElementById("nodes-label");
  const list = document.getElementById("node-list");
  if (!found) {
    summaryEl.hidden = true;
    labelEl.hidden = true;
    list.replaceChildren();
    return;
  }
  const { step } = found;
  summaryEl.textContent = step.summary || "";
  summaryEl.hidden = !step.summary;
  const nodes = Array.isArray(step.nodes) ? step.nodes : [];
  labelEl.hidden = nodes.length === 0;

  const cards = [];
  nodes.forEach((node, idx) => {
    if (!node || typeof node !== "object") return;
    const target = resolveNodeTarget(step, node);
    cards.push(
      el(
        "button",
        {
          type: "button",
          className: "node-card" + (idx === activeNodeIdx ? " active" : ""),
          onClick: () => {
            activeNodeIdx = idx;
            renderStepBody();
            const cue = node.detail ? `${node.label}: ${node.detail}` : (node.label || "");
            showCode(target.file, target.lines, cue, target.diff);
          },
        },
        el(
          "div",
          { className: "node-top" },
          el("span", { className: "node-title", text: node.label || "" }),
          el("span", { className: "node-loc", text: target.locText }),
        ),
        el("div", { className: "node-detail", text: node.detail || "" }),
      ),
    );
  });
  list.replaceChildren(...cards);
}

function updateHighlightOverlay(codeView, range, lineCount) {
  const hlEl = codeView.querySelector(".code-hl");
  codeView.querySelectorAll(".code-gutter .ln.hl").forEach(lnEl => lnEl.classList.remove("hl"));
  if (!hlEl || !range || lineCount <= 0) {
    if (hlEl) hlEl.hidden = true;
    return null;
  }
  const start = Math.max(1, Math.min(lineCount, range[0]));
  const end = Math.max(start, Math.min(lineCount, range[1]));
  hlEl.style.setProperty("--hl-start", String(start));
  hlEl.style.setProperty("--hl-count", String(end - start + 1));
  hlEl.hidden = false;
  for (let ln = start; ln <= end; ln++) {
    const lnEl = document.getElementById(`L${ln}`);
    if (lnEl) lnEl.classList.add("hl");
  }
  return [start, end];
}

function clearCode(message) {
  currentFile = "";
  currentDiff = "";
  currentRender = null;
  document.getElementById("code-path").textContent = "";
  document.getElementById("range-badge").hidden = true;
  document.getElementById("diff-format-btn").hidden = true;
  document.getElementById("cue-strip").hidden = true;
  const diffEl = document.getElementById("diff-view");
  diffEl.hidden = true;
  diffEl.classList.remove("single-file-diff");
  diffEl.replaceChildren();
  const codeView = document.getElementById("code-view");
  codeView.hidden = false;
  if (message) {
    codeView.replaceChildren(el("div", { className: "code-error", text: message }));
  } else {
    codeView.replaceChildren();
  }
}

function renderCodeBody(state) {
  const { path, content, raw, range, cue, diff } = state;
  const pathEl = document.getElementById("code-path");
  const badge = document.getElementById("range-badge");
  const diffBtn = document.getElementById("diff-format-btn");
  const cueEl = document.getElementById("cue-strip");
  const codeView = document.getElementById("code-view");
  const diffEl = document.getElementById("diff-view");

  cueEl.textContent = cue || "";
  cueEl.hidden = !cue;

  if (diff) {
    pathEl.textContent = `diff (${diff}) · ${path || "all files"}`;
    badge.hidden = true;
    codeView.hidden = true;
    codeView.replaceChildren();
    diffEl.hidden = false;
    diffEl.classList.toggle("single-file-diff", Boolean(path));
    diffBtn.hidden = false;
    diffBtn.textContent = diffOutputFormat === "line-by-line" ? "Split" : "Unified";

    if (!raw || !raw.trim()) {
      diffEl.replaceChildren(el("div", { className: "code-error", text: "No diff output." }));
      return;
    }
    diffEl.replaceChildren();
    const ui = new window.Diff2HtmlUI(diffEl, raw, {
      drawFileList: !path,
      fileContentToggle: false,
      matching: "lines",
      outputFormat: diffOutputFormat,
      colorScheme: "auto",
      highlight: true,
    });
    ui.draw();
    return;
  }

  diffEl.hidden = true;
  diffEl.classList.remove("single-file-diff");
  diffEl.replaceChildren();
  diffBtn.hidden = true;
  codeView.hidden = false;

  const normalized = typeof content === "string" ? content : "";
  const trimmed = normalized.endsWith("\n") ? normalized.slice(0, -1) : normalized;
  const lineCount = countLines(normalized);
  pathEl.textContent = `${path} · ${lineCount}`;

  if (lineCount === 0) {
    badge.hidden = true;
    codeView.replaceChildren();
    return;
  }

  const gutter = el("div", { className: "code-gutter" });
  for (let i = 1; i <= lineCount; i++) {
    gutter.appendChild(el("span", { className: "ln", id: `L${i}`, "data-ln": i, text: String(i) }));
  }
  const lang = detectLang(path);
  let highlighted = getHljs().highlight(trimmed, { language: lang, ignoreIllegals: true }).value;
  if (trimmed.endsWith("\n")) highlighted += "\n";
  const codeEl = el("code");
  codeEl.innerHTML = highlighted;
  const body = el(
    "div",
    { className: "code-body" },
    el("div", { className: "code-hl", hidden: true }),
    el("pre", { className: "code-pre" }, codeEl),
  );
  codeView.replaceChildren(gutter, body);

  const clamped = updateHighlightOverlay(codeView, range, lineCount);
  if (clamped) {
    badge.textContent = clamped[0] === clamped[1] ? `L${clamped[0]}` : `L${clamped[0]}-${clamped[1]}`;
    badge.hidden = false;
  } else {
    badge.hidden = true;
  }
}

async function showCode(rawPath, rawRange, cue, diffSpec) {
  const seq = ++codeRequestSeq;
  const relPath = normPath(rawPath);
  const diff = diffSpec || "";
  const range = normalizeRange(rawRange);
  if (!relPath && !diff) {
    clearCode("");
    renderFileStrip();
    return;
  }

  const url = diff
    ? `/api/diff?spec=${encodeURIComponent(diff)}${relPath ? `&path=${encodeURIComponent(relPath)}` : ""}`
    : `/api/file?path=${encodeURIComponent(relPath)}`;
  let res;
  try {
    res = await fetch(url);
  } catch {
    if (seq !== codeRequestSeq) return;
    clearCode("Failed to fetch from workspace server.");
    renderFileStrip();
    return;
  }
  if (seq !== codeRequestSeq) return;
  if (!res.ok) {
    let errMsg = `Unable to load (${res.status})`;
    try {
      const errBody = await res.json();
      if (errBody && errBody.detail) errMsg = errBody.detail;
    } catch {}
    if (seq !== codeRequestSeq) return;
    clearCode(errMsg);
    renderFileStrip();
    return;
  }
  const text = await res.text();
  if (seq !== codeRequestSeq) return;

  currentFile = relPath;
  currentDiff = diff;
  currentRender = {
    path: currentFile,
    content: diff ? "" : text,
    raw: diff ? text : "",
    range,
    cue,
    diff,
  };
  renderFileStrip();
  renderCodeBody(currentRender);

  requestAnimationFrame(() => {
    if (seq !== codeRequestSeq) return;
    if (!diff && range) {
      const lineCount = countLines(currentRender.content);
      const targetLn = Math.max(1, Math.min(lineCount, range[0]));
      const row = document.getElementById(`L${targetLn}`);
      if (row) {
        row.scrollIntoView({ behavior: "instant", block: "start" });
        return;
      }
    }
    document.getElementById("code-scroll").scrollTop = 0;
  });
}

function selectStep(stepKey) {
  const items = getSteps();
  const found = items.find(item => item.key === stepKey) || items[0];
  if (!found) return;
  activeStepKey = found.key;
  activeNodeIdx = -1;
  renderSteps();
  renderStepBody();
  const { step } = found;
  showCode(step.file || "", normalizeRange(step.lines), step.cue || "", step.diff || "");
}

function applyLesson(nextLesson, resetStep) {
  lesson = nextLesson || {};
  document.title = lesson.title || "Lesson";
  document.getElementById("lesson-title").textContent = lesson.title || "Lesson";
  document.getElementById("lesson-sub").textContent = lesson.subtitle || "";

  if (resetStep) activeStepKey = null;

  const items = getSteps();
  if (items.length > 0) {
    const byRequestedId = lesson.activeStepId !== undefined && lesson.activeStepId !== null
      ? items.find(item => item.step.id === lesson.activeStepId || item.key === String(lesson.activeStepId))
      : null;
    const byPrevious = items.find(item => item.key === activeStepKey);
    const target = byRequestedId || byPrevious || items[0];
    selectStep(target.key);
  } else {
    ++codeRequestSeq;
    activeStepKey = null;
    activeNodeIdx = -1;
    renderSteps();
    renderStepBody();
    renderFileStrip();
    const emptyMsg = (isEmptyLesson(lesson) && lessonHistory.length === 0)
      ? "No cached lessons for this repository yet."
      : "";
    clearCode(emptyMsg);
  }
}

function renderHistorySelect() {
  const sel = document.getElementById("history-select");
  if (!sel) return;
  if (lessonHistory.length <= 1) {
    sel.hidden = true;
    sel.replaceChildren();
    return;
  }
  sel.hidden = false;
  sel.replaceChildren(
    ...lessonHistory.map(entry =>
      el("option", { value: entry.id, text: entry.title, selected: entry.id === activeHistoryId }),
    ),
  );
}

function applyPayload(data) {
  const prevHistoryId = activeHistoryId;
  lessonHistory = Array.isArray(data.history) ? data.history : [];
  activeHistoryId = typeof data.active_id === "string" ? data.active_id : "";
  renderHistorySelect();
  applyLesson(data.state, activeHistoryId !== prevHistoryId);
}

function showLoadError(message) {
  document.getElementById("lesson-title").textContent = "Lesson";
  document.getElementById("lesson-sub").textContent = message;
  clearCode(message);
}

function latestHistoryId() {
  return lessonHistory.length > 0 ? lessonHistory[0].id : "";
}

async function loadHistoryLesson(entryId) {
  if (!entryId) return;
  const seq = ++lessonRequestSeq;
  let res;
  try {
    res = await fetch(`/api/state?id=${encodeURIComponent(entryId)}`);
  } catch {
    if (seq !== lessonRequestSeq) return;
    showLoadError("Failed to fetch lesson from workspace server.");
    return;
  }
  if (seq !== lessonRequestSeq) return;
  if (!res.ok) {
    showLoadError(`Unable to load lesson (${res.status}).`);
    return;
  }
  const data = await res.json();
  if (seq !== lessonRequestSeq) return;
  applyPayload(data);
}

async function refreshLesson(onlyIfChanged = false, metadataOnly = false) {
  const seq = ++lessonRequestSeq;
  let res;
  try {
    res = await fetch("/api/state");
  } catch {
    if (seq !== lessonRequestSeq) return;
    if (!onlyIfChanged && !metadataOnly) showLoadError("Failed to fetch lesson from workspace server.");
    return;
  }
  if (seq !== lessonRequestSeq) return;
  if (!res.ok) {
    if (!onlyIfChanged && !metadataOnly) showLoadError(`Unable to load lesson (${res.status}).`);
    return;
  }
  const data = await res.json();
  if (seq !== lessonRequestSeq) return;
  if (metadataOnly || (onlyIfChanged && lesson !== null && JSON.stringify(data.state || {}) === JSON.stringify(lesson))) {
    lessonHistory = Array.isArray(data.history) ? data.history : [];
    if (!metadataOnly) {
      activeHistoryId = typeof data.active_id === "string" ? data.active_id : "";
    }
    renderHistorySelect();
    return;
  }
  applyPayload(data);
}

function init() {
  document.getElementById("history-select").addEventListener("change", ev => {
    loadHistoryLesson(ev.target.value);
  });

  document.getElementById("diff-format-btn").addEventListener("click", () => {
    diffOutputFormat = diffOutputFormat === "line-by-line" ? "side-by-side" : "line-by-line";
    if (currentRender && currentRender.diff) renderCodeBody(currentRender);
  });

  document.getElementById("code-view").addEventListener("click", ev => {
    const lnEl = ev.target.closest(".code-gutter .ln");
    if (!lnEl || !currentRender || currentRender.diff) return;
    const n = parseInt(lnEl.dataset.ln, 10);
    if (!Number.isFinite(n)) return;
    const codeView = document.getElementById("code-view");
    updateHighlightOverlay(codeView, [n, n], countLines(currentRender.content));
    const badge = document.getElementById("range-badge");
    badge.textContent = `L${n}`;
    badge.hidden = false;
    document.getElementById("cue-strip").hidden = true;
    currentRender = { ...currentRender, range: [n, n], cue: "" };
    if (activeNodeIdx !== -1) {
      activeNodeIdx = -1;
      renderStepBody();
    }
  });

  // Subscribe to SSE before fetching initial state so no push can slip into the gap.
  const dot = document.querySelector(".live-dot");
  const es = new EventSource("/events");
  es.addEventListener("open", () => {
    if (dot) dot.classList.remove("disconnected");
    if (!hasConnectedOnce) {
      hasConnectedOnce = true;
      refreshLesson(true, false);
    } else if (!activeHistoryId || activeHistoryId === latestHistoryId()) {
      refreshLesson(true, false);
    } else {
      refreshLesson(true, true);
    }
  });
  es.addEventListener("error", () => {
    if (dot) dot.classList.add("disconnected");
  });
  es.addEventListener("state", ev => {
    try {
      const parsed = JSON.parse(ev.data);
      ++lessonRequestSeq;
      applyPayload(parsed);
    } catch {
      refreshLesson(false, false);
    }
  });
  refreshLesson(false, false);
}

if (typeof window !== "undefined" && typeof document !== "undefined") {
  init();
} else if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    normPath,
    normalizeRange,
    countLines,
    detectLang,
    computeStepEntries,
    resolveNodeTarget,
  };
}
