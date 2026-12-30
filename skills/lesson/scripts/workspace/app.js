let lesson = null;
let allFiles = [];
let activeStepId = null;
let activeNodeIdx = -1;
let currentFile = "";
const fileCache = new Map();

function esc(s) {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function detectLanguage(relPath) {
  if (!window.hljs) return null;
  const base = relPath.split("/").pop().toLowerCase();
  const key = base.includes(".") ? base.split(".").pop() : base;
  return key && window.hljs.getLanguage(key) ? key : null;
}

function splitHighlightedLines(html) {
  const openTags = [];
  return html.split("\n").map(rawLine => {
    const prefix = openTags.join("");
    const tagRe = /<(\/?)span\b[^>]*>/g;
    let match;
    while ((match = tagRe.exec(rawLine)) !== null) {
      if (match[1] === "/") {
        openTags.pop();
      } else {
        openTags.push(match[0]);
      }
    }
    const suffix = "</span>".repeat(openTags.length);
    return prefix + rawLine + suffix;
  });
}

function highlightLines(lines, relPath) {
  const lang = detectLanguage(relPath);
  if (!lang) return lines.map(esc);
  try {
    const result = window.hljs.highlight(lines.join("\n"), {
      language: lang,
      ignoreIllegals: true,
    });
    return splitHighlightedLines(result.value);
  } catch {
    return lines.map(esc);
  }
}

function renderFileStrip() {
  const strip = document.getElementById("file-strip");
  strip.innerHTML = "";
  const focused = (lesson && Array.isArray(lesson.focusedFiles)) ? lesson.focusedFiles : [];
  focused.forEach(f => {
    if (!f || !f.path) return;
    const btn = document.createElement("button");
    btn.className = "file-pill" + (f.path === currentFile ? " active" : "");
    const label = f.label || f.path.split("/").pop();
    const roleHtml = f.role ? `<span class="file-role">${esc(f.role)}</span>` : "";
    btn.innerHTML = `<span>${esc(label)}</span>${roleHtml}`;
    btn.onclick = () => {
      activeNodeIdx = -1;
      renderStepBody();
      showCode(f.path, null, "");
    };
    strip.appendChild(btn);
  });

  const focusedPaths = new Set(focused.map(f => f.path));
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
    if (p === currentFile && !focusedPaths.has(p)) opt.selected = true;
    sel.appendChild(opt);
  });
  sel.onchange = () => {
    if (!sel.value) return;
    activeNodeIdx = -1;
    renderStepBody();
    showCode(sel.value, null, "");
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
  const nodesLabel = step.nodesLabel || (lesson && lesson.nodesLabel) || "";
  labelEl.textContent = nodesLabel;
  labelEl.style.display = (nodes.length && nodesLabel) ? "block" : "none";
  nodes.forEach((node, idx) => {
    const btn = document.createElement("button");
    btn.className = "node-card" + (idx === activeNodeIdx ? " active" : "");
    const nodeFile = node.file || step.file || "";
    const shortFile = nodeFile.split("/").pop();
    const lines = Array.isArray(node.lines) && node.lines.length >= 2 ? node.lines : null;
    const locText = lines ? `${shortFile}:${lines[0]}-${lines[1]}` : shortFile;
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
      showCode(nodeFile, lines, cue);
    };
    list.appendChild(btn);
  });
}

async function showCode(relPath, range, cue) {
  if (!relPath) return;
  let data = fileCache.get(relPath);
  if (!data) {
    const res = await fetch(`/api/file?path=${encodeURIComponent(relPath)}`);
    if (!res.ok) return;
    data = await res.json();
    fileCache.set(relPath, data);
  }
  currentFile = data.path;
  renderFileStrip();

  document.getElementById("code-path").textContent = `${data.path} · ${data.lines.length}`;
  const badge = document.getElementById("range-badge");
  if (range && range.length >= 2) {
    badge.textContent = range[0] === range[1] ? `L${range[0]}` : `L${range[0]}-${range[1]}`;
    badge.style.display = "inline-block";
  } else {
    badge.style.display = "none";
  }

  const cueEl = document.getElementById("cue-strip");
  if (cue) {
    cueEl.textContent = cue;
    cueEl.classList.add("visible");
  } else {
    cueEl.classList.remove("visible");
  }

  const renderedLines = highlightLines(data.lines, data.path);
  const tbody = document.getElementById("code-body");
  tbody.innerHTML = renderedLines.map((lineHtml, i) => {
    const ln = i + 1;
    const hl = range && ln >= range[0] && ln <= range[1];
    return `<tr class="code-row${hl ? " hl" : ""}" id="L${ln}">
      <td class="ln" data-ln="${ln}">${ln}</td>
      <td class="src">${lineHtml || " "}</td>
    </tr>`;
  }).join("");

  tbody.querySelectorAll(".ln").forEach(td => {
    td.onclick = () => {
      const n = parseInt(td.dataset.ln, 10);
      tbody.querySelectorAll(".code-row.hl").forEach(r => r.classList.remove("hl"));
      const row = document.getElementById(`L${n}`);
      if (row) row.classList.add("hl");
      badge.textContent = `L${n}`;
      badge.style.display = "inline-block";
      cueEl.classList.remove("visible");
    };
  });

  requestAnimationFrame(() => {
    if (range && range.length >= 2) {
      const mid = Math.max(1, Math.floor((range[0] + range[1]) / 2));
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
  const range = (step.startLine && step.endLine) ? [step.startLine, step.endLine] : null;
  showCode(step.file, range, step.cue || "");
}

function applyLesson(nextLesson) {
  lesson = nextLesson || {};
  fileCache.clear();
  if (lesson.lang) document.documentElement.lang = lesson.lang;
  document.title = lesson.title || "Lesson";
  const kickerEl = document.getElementById("lesson-kicker");
  if (kickerEl) kickerEl.textContent = lesson.kicker || "Lesson";
  document.getElementById("lesson-title").textContent = lesson.title || "Lesson";
  document.getElementById("lesson-sub").textContent = lesson.subtitle || "";
  const steps = Array.isArray(lesson.steps) ? lesson.steps : [];
  if (steps.length > 0) {
    const targetId = lesson.activeStepId
      || (steps.some(s => s.id === activeStepId) ? activeStepId : steps[0].id);
    selectStep(targetId);
  } else {
    activeStepId = null;
    activeNodeIdx = -1;
    document.getElementById("code-path").textContent = lesson.emptyFileLabel || "";
    renderSteps();
    renderStepBody();
    renderFileStrip();
  }
}

async function refreshLesson() {
  const res = await fetch("/api/lesson");
  if (!res.ok) return;
  const data = await res.json();
  allFiles = Array.isArray(data.allFiles) ? data.allFiles : [];
  document.getElementById("repo-name").textContent = data.repoName || "";
  applyLesson(data.lesson);
}

async function init() {
  await refreshLesson();

  const es = new EventSource("/events");
  es.addEventListener("lesson", () => {
    refreshLesson().catch(() => {});
  });
}

init();
