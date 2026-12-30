let lesson = null;
let lessonHistory = [];
let activeHistoryId = "";
let allFiles = [];
let activeStepId = null;
let activeNodeIdx = -1;
let currentFile = "";
let currentDiff = "";
let currentRender = null;
let diffOutputFormat = "line-by-line";
let codeRequestSeq = 0;
let hasConnectedOnce = false;
const fileCache = new Map();

function normPath(p) {
  return String(p || "").replace(/\\/g, "/");
}

function esc(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function normalizeRange(raw) {
  if (!Array.isArray(raw) || raw.length === 0) return null;
  const start = parseInt(raw[0], 10);
  const end = raw.length >= 2 ? parseInt(raw[1], 10) : start;
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  return start <= end ? [start, end] : [end, start];
}

function renderFileStrip() {
  const strip = document.getElementById("file-strip");
  strip.innerHTML = "";
  const focused = (lesson && Array.isArray(lesson.focusedFiles)) ? lesson.focusedFiles : [];
  const activeNorm = normPath(currentFile);
  focused.forEach(f => {
    if (!f || !f.path) return;
    const fNorm = normPath(f.path);
    const btn = document.createElement("button");
    btn.className = "file-pill" + (!currentDiff && fNorm === activeNorm ? " active" : "");
    const label = f.label || fNorm.split("/").pop();
    const roleHtml = f.role ? `<span class="file-role">${esc(f.role)}</span>` : "";
    btn.innerHTML = `<span>${esc(label)}</span>${roleHtml}`;
    btn.onclick = () => {
      activeNodeIdx = -1;
      renderStepBody();
      showCode(f.path, null, "", "");
    };
    strip.appendChild(btn);
  });

  const focusedPaths = new Set(focused.map(f => normPath(f.path)));
  const wrap = document.createElement("div");
  wrap.className = "all-files-wrap";
  const sel = document.createElement("select");
  sel.className = "all-files-select";
  sel.setAttribute("aria-label", "All repository files");
  const placeholder = document.createElement("option");
  placeholder.value = "";
  const allLabel = (lesson && lesson.allFilesLabel) ? lesson.allFilesLabel : "All repo files";
  placeholder.textContent = `${allLabel} (${allFiles.length})...`;
  sel.appendChild(placeholder);
  allFiles.forEach(p => {
    const opt = document.createElement("option");
    opt.value = p;
    opt.textContent = p;
    if (!currentDiff && normPath(p) === activeNorm && !focusedPaths.has(normPath(p))) opt.selected = true;
    sel.appendChild(opt);
  });
  sel.onchange = () => {
    if (!sel.value) return;
    activeNodeIdx = -1;
    renderStepBody();
    showCode(sel.value, null, "", "");
  };
  wrap.appendChild(sel);
  strip.appendChild(wrap);
}

function renderSteps() {
  const tabs = document.getElementById("step-tabs");
  tabs.innerHTML = "";
  const steps = (lesson && Array.isArray(lesson.steps)) ? lesson.steps : [];
  steps.forEach(step => {
    const btn = document.createElement("button");
    btn.className = "step-tab" + (step.id === activeStepId ? " active" : "");
    btn.innerHTML = `<span class="step-tag">${esc(step.tag || "")}</span><span class="step-name">${esc(step.title || "")}</span>`;
    btn.onclick = () => selectStep(step.id);
    tabs.appendChild(btn);
  });
}

function renderStepBody() {
  const steps = (lesson && Array.isArray(lesson.steps)) ? lesson.steps : [];
  const step = steps.find(s => s.id === activeStepId);
  const summaryEl = document.getElementById("step-summary");
  const labelEl = document.getElementById("nodes-label");
  const list = document.getElementById("node-list");
  list.innerHTML = "";
  if (!step) {
    summaryEl.style.display = "none";
    labelEl.style.display = "none";
    return;
  }
  summaryEl.textContent = step.summary || "";
  summaryEl.style.display = step.summary ? "block" : "none";
  const nodes = Array.isArray(step.nodes) ? step.nodes : [];
  const nodesLabel = step.nodesLabel ?? (lesson && lesson.nodesLabel) ?? "Jump to";
  labelEl.textContent = nodesLabel;
  labelEl.style.display = (nodes.length && nodesLabel) ? "block" : "none";
  nodes.forEach((node, idx) => {
    const btn = document.createElement("button");
    btn.className = "node-card" + (idx === activeNodeIdx ? " active" : "");
    const nodeFile = node.file || step.file || "";
    const nodeDiff = (node.diff !== undefined ? node.diff : step.diff) || "";
    const shortFile = nodeFile ? normPath(nodeFile).split("/").pop() : (nodeDiff ? `diff:${nodeDiff}` : "");
    const lines = normalizeRange(node.lines);
    const locText = lines
      ? `${shortFile}:${lines[0] === lines[1] ? lines[0] : `${lines[0]}-${lines[1]}`}`
      : shortFile;
    btn.innerHTML = `
      <div class="node-top">
        <span class="node-title">${esc(node.label || "")}</span>
        <span class="node-loc">${esc(locText)}</span>
      </div>
      <div class="node-detail">${esc(node.detail || "")}</div>
    `;
    btn.onclick = () => {
      activeNodeIdx = idx;
      renderStepBody();
      const cue = node.detail ? `${node.label}: ${node.detail}` : (node.label || "");
      showCode(nodeFile, lines, cue, nodeDiff);
    };
    list.appendChild(btn);
  });
}

function clearCode(message) {
  currentFile = "";
  currentDiff = "";
  currentRender = null;
  document.getElementById("code-path").textContent = "";
  document.getElementById("range-badge").style.display = "none";
  document.getElementById("diff-format-btn").style.display = "none";
  document.getElementById("cue-strip").classList.remove("visible");
  const diffEl = document.getElementById("diff-view");
  diffEl.style.display = "none";
  diffEl.classList.remove("single-file-diff");
  diffEl.innerHTML = "";
  document.getElementById("code-table").style.display = "";
  const tbody = document.getElementById("code-body");
  tbody.innerHTML = message
    ? `<tr><td colspan="2" class="code-error">${esc(message)}</td></tr>`
    : "";
}

function renderCodeBody(state) {
  const { path, htmlLines, raw, range, cue, diff } = state;
  const pathEl = document.getElementById("code-path");
  const badge = document.getElementById("range-badge");
  const diffBtn = document.getElementById("diff-format-btn");
  const cueEl = document.getElementById("cue-strip");
  const tableEl = document.getElementById("code-table");
  const diffEl = document.getElementById("diff-view");
  const tbody = document.getElementById("code-body");

  if (cue) {
    cueEl.textContent = cue;
    cueEl.classList.add("visible");
  } else {
    cueEl.classList.remove("visible");
  }

  if (diff) {
    pathEl.textContent = `diff (${diff}) · ${path || "all files"}`;
    badge.style.display = "none";
    tableEl.style.display = "none";
    tbody.innerHTML = "";
    diffEl.style.display = "block";
    diffEl.classList.toggle("single-file-diff", Boolean(path));
    diffBtn.style.display = "inline-block";
    diffBtn.textContent = diffOutputFormat === "line-by-line" ? "Split" : "Unified";

    if (!raw || !raw.trim()) {
      diffEl.innerHTML = `<div class="code-error">No diff output.</div>`;
      return;
    }
    if (window.Diff2HtmlUI) {
      diffEl.innerHTML = "";
      const ui = new window.Diff2HtmlUI(diffEl, raw, {
        drawFileList: !path,
        fileContentToggle: false,
        matching: "lines",
        outputFormat: diffOutputFormat,
        colorScheme: "auto",
        highlight: true,
      });
      ui.draw();
      ui.highlightCode();
    } else {
      diffEl.innerHTML = `<div class="code-error">diff2html assets missing. Run: python3 install.py</div><pre class="code-error">${esc(raw)}</pre>`;
    }
    return;
  }

  diffEl.style.display = "none";
  diffEl.classList.remove("single-file-diff");
  diffEl.innerHTML = "";
  diffBtn.style.display = "none";
  tableEl.style.display = "";
  pathEl.textContent = `${path} · ${htmlLines.length}`;

  if (range) {
    badge.textContent = range[0] === range[1] ? `L${range[0]}` : `L${range[0]}-${range[1]}`;
    badge.style.display = "inline-block";
  } else {
    badge.style.display = "none";
  }

  if (!htmlLines.length) {
    tbody.innerHTML = "";
    return;
  }
  tbody.innerHTML = htmlLines.map((lineHtml, i) => {
    const ln = i + 1;
    const hl = range && ln >= range[0] && ln <= range[1];
    return `<tr class="code-row${hl ? " hl" : ""}" id="L${ln}">
      <td class="ln" data-ln="${ln}">${ln}</td>
      <td class="src">${lineHtml || " "}</td>
    </tr>`;
  }).join("");
}

async function showCode(relPath, rawRange, cue, diffSpec) {
  const seq = ++codeRequestSeq;
  const diff = diffSpec || "";
  const range = normalizeRange(rawRange);
  if (!relPath && !diff) {
    clearCode("");
    renderFileStrip();
    return;
  }

  const cacheKey = `${diff ? `diff:${diff}:` : "file:"}${normPath(relPath)}`;
  let data = fileCache.get(cacheKey);
  if (!data) {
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
        if (errBody && errBody.error) errMsg = errBody.error;
      } catch {}
      if (seq !== codeRequestSeq) return;
      clearCode(errMsg);
      renderFileStrip();
      return;
    }
    data = await res.json();
    if (seq !== codeRequestSeq) return;
    fileCache.set(cacheKey, data);
  }

  currentFile = data.path || relPath || "";
  currentDiff = diff;
  currentRender = {
    path: currentFile,
    htmlLines: Array.isArray(data.htmlLines) ? data.htmlLines : [],
    raw: typeof data.raw === "string" ? data.raw : "",
    range,
    cue,
    diff,
  };
  renderFileStrip();
  renderCodeBody(currentRender);

  requestAnimationFrame(() => {
    if (seq !== codeRequestSeq) return;
    if (!diff && range && currentRender.htmlLines.length > 0) {
      const mid = Math.min(
        currentRender.htmlLines.length,
        Math.max(1, Math.floor((range[0] + range[1]) / 2))
      );
      const row = document.getElementById(`L${mid}`);
      if (row) row.scrollIntoView({ behavior: "instant", block: "center" });
    } else {
      document.getElementById("code-scroll").scrollTop = 0;
    }
  });
}

function selectStep(stepId) {
  const steps = (lesson && Array.isArray(lesson.steps)) ? lesson.steps : [];
  const step = steps.find(s => s.id === stepId) || steps[0];
  if (!step) return;
  activeStepId = step.id;
  activeNodeIdx = -1;
  renderSteps();
  renderStepBody();
  const range = step.startLine
    ? normalizeRange([step.startLine, step.endLine ?? step.startLine])
    : null;
  showCode(step.file || "", range, step.cue || "", step.diff || "");
}

function applyLesson(nextLesson, errorMsg) {
  lesson = nextLesson || {};
  fileCache.clear();
  if (lesson.lang) document.documentElement.lang = lesson.lang;
  document.title = lesson.title || "Lesson";
  const kickerEl = document.getElementById("lesson-kicker");
  if (kickerEl) kickerEl.textContent = lesson.kicker || "Lesson";
  document.getElementById("lesson-title").textContent = lesson.title || "Lesson";
  document.getElementById("lesson-sub").textContent = errorMsg || lesson.subtitle || "";
  if (errorMsg) {
    activeStepId = null;
    activeNodeIdx = -1;
    renderSteps();
    renderStepBody();
    renderFileStrip();
    clearCode(errorMsg);
    return;
  }
  const steps = Array.isArray(lesson.steps) ? lesson.steps : [];
  if (steps.length > 0) {
    const targetId = lesson.activeStepId
      || (steps.some(s => s.id === activeStepId) ? activeStepId : steps[0].id);
    selectStep(targetId);
  } else {
    activeStepId = null;
    activeNodeIdx = -1;
    renderSteps();
    renderStepBody();
    renderFileStrip();
    clearCode("");
  }
}

function renderHistorySelect() {
  const sel = document.getElementById("history-select");
  if (!sel) return;
  if (lessonHistory.length <= 1) {
    sel.style.display = "none";
    sel.innerHTML = "";
    return;
  }
  sel.style.display = "inline-block";
  sel.innerHTML = "";
  lessonHistory.forEach(entry => {
    const opt = document.createElement("option");
    opt.value = entry.id;
    opt.textContent = entry.title;
    if (entry.id === activeHistoryId) opt.selected = true;
    sel.appendChild(opt);
  });
}

async function refreshHistory() {
  const res = await fetch("/api/history");
  if (!res.ok) return;
  const data = await res.json();
  lessonHistory = Array.isArray(data.history) ? data.history : [];
  if (typeof data.activeHistoryId === "string") activeHistoryId = data.activeHistoryId;
  renderHistorySelect();
}

async function loadHistoryLesson(entryId) {
  if (!entryId) return;
  const res = await fetch(`/api/lesson?id=${encodeURIComponent(entryId)}`);
  if (!res.ok) return;
  const data = await res.json();
  allFiles = Array.isArray(data.allFiles) ? data.allFiles : [];
  lessonHistory = Array.isArray(data.history) ? data.history : [];
  activeHistoryId = typeof data.activeHistoryId === "string" ? data.activeHistoryId : entryId;
  renderHistorySelect();
  applyLesson(data.lesson, data.error || "");
}

async function refreshLesson() {
  const res = await fetch("/api/lesson");
  if (!res.ok) return;
  const data = await res.json();
  allFiles = Array.isArray(data.allFiles) ? data.allFiles : [];
  lessonHistory = Array.isArray(data.history) ? data.history : [];
  activeHistoryId = typeof data.activeHistoryId === "string" ? data.activeHistoryId : "";
  renderHistorySelect();
  applyLesson(data.lesson, data.error || "");
}

async function init() {
  document.getElementById("history-select").addEventListener("change", ev => {
    loadHistoryLesson(ev.target.value).catch(() => {});
  });

  document.getElementById("diff-format-btn").addEventListener("click", () => {
    diffOutputFormat = diffOutputFormat === "line-by-line" ? "side-by-side" : "line-by-line";
    if (currentRender && currentRender.diff) renderCodeBody(currentRender);
  });

  document.getElementById("code-body").addEventListener("click", ev => {
    const td = ev.target.closest(".ln");
    if (!td) return;
    const n = parseInt(td.dataset.ln, 10);
    if (!Number.isFinite(n)) return;
    const tbody = document.getElementById("code-body");
    tbody.querySelectorAll(".code-row.hl").forEach(r => r.classList.remove("hl"));
    const row = document.getElementById(`L${n}`);
    if (row) row.classList.add("hl");
    const badge = document.getElementById("range-badge");
    badge.textContent = `L${n}`;
    badge.style.display = "inline-block";
    document.getElementById("cue-strip").classList.remove("visible");
    if (currentRender) currentRender = { ...currentRender, range: [n, n], cue: "" };
    if (activeNodeIdx !== -1) {
      activeNodeIdx = -1;
      renderStepBody();
    }
  });

  await refreshLesson();

  const dot = document.querySelector(".live-dot");
  const es = new EventSource("/events");
  es.addEventListener("open", () => {
    if (dot) dot.classList.remove("disconnected");
    if (hasConnectedOnce) refreshLesson().catch(() => {});
    hasConnectedOnce = true;
  });
  es.addEventListener("error", () => {
    if (dot) dot.classList.add("disconnected");
  });
  es.addEventListener("lesson", ev => {
    try {
      const parsed = JSON.parse(ev.data);
      applyLesson(parsed, "");
      refreshHistory().catch(() => {});
    } catch {
      refreshLesson().catch(() => {});
    }
  });
}

init();
