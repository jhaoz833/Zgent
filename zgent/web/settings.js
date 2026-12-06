/* ==========================================================================
   Zgent Settings — form binding, connection test, persistence
   ========================================================================== */

const $ = (id) => document.getElementById(id);
const state = {
  data: null,
  base: null,
  presets: [],
  selectedPreset: "",
  toastTimer: 0,
  presetToken: 0,
};

/* 设置按项目保存：URL 里带 project 就改那个项目，否则改当前项目。 */
const PROJECT_KEY = "zgent.project";

function currentProject() {
  try {
    const fromQuery = new URLSearchParams(location.search).get("project");
    if (fromQuery) return fromQuery;
    return localStorage.getItem(PROJECT_KEY) || "";
  } catch (error) {
    return "";
  }
}

function projectUrl(path) {
  const url = new URL(path, location.origin);
  const project = currentProject();
  if (project) url.searchParams.set("project", project);
  return url.pathname + url.search;
}

function projectBody(values) {
  return { project: currentProject(), ...(values || {}) };
}

function toast(message, tone = "") {
  const box = $("toast");
  box.textContent = message;
  box.className = `toast ${tone}`;
  box.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { box.hidden = true; }, 3200);
}

function formValues() {
  return {
    provider: $("provider").value,
    base_url: $("baseUrl").value.trim(),
    model: $("model").value.trim(),
    api_key: $("apiKey").value,
    temperature: Number($("temperature").value),
    max_steps: Number($("maxSteps").value),
    max_tokens: $("maxTokens").value.trim() === "" ? null : Number($("maxTokens").value),
    timeout: Number($("timeout").value),
    context_tokens: Number($("contextTokens").value),
    include_usage: $("includeUsage").checked,
    send_reasoning_effort: $("sendReasoningEffort").checked,
    work_in_project: $("workInProject").checked,
  };
}

function comparable(values) {
  return JSON.stringify({ ...values, api_key: undefined });
}

function markDirty() {
  const dirty = state.base ? comparable(formValues()) !== state.base : false;
  $("dirtyHint").textContent = dirty ? "有未保存的改动" : "所有改动已保存";
  $("dirtyHint").classList.toggle("dirty", dirty);
  $("saveButton").disabled = !dirty;
  if ($("saveTop")) $("saveTop").disabled = !dirty;
  return dirty;
}

function bindDirty() {
  document.querySelectorAll("#model input, #model select, #runtime input").forEach((el) => {
    el.addEventListener("input", () => {
      if (el === $("temperature")) $("tempValue").textContent = Number(el.value).toFixed(2);
      if (el.id !== "apiKey") state.selectedPreset = matchPreset();
      renderPresets();
      clearTest();
      markDirty();
    });
    el.addEventListener("change", () => {
      if (el.id !== "apiKey") state.selectedPreset = matchPreset();
      renderPresets();
      markDirty();
    });
  });
}

function matchPreset() {
  const values = formValues();
  if (values.provider === "mock") return "mock";
  const found = state.presets.find((p) =>
    p.provider === values.provider && p.base_url === values.base_url && p.model === values.model
  );
  return found ? found.id : "";
}

function renderPresets() {
  const grid = $("presetGrid");
  if (!grid) return;
  grid.innerHTML = state.presets.map((preset) => `
    <button class="preset" type="button" data-preset="${preset.id}"
            data-group="${preset.group}" data-active="${state.selectedPreset === preset.id}">
      <span class="preset-top">
        <span class="preset-dot"></span>
        <span class="preset-name">${escapeHtml(preset.name)}</span>
        <span class="preset-group">${escapeHtml(preset.group)}</span>
      </span>
      <span class="preset-note">${escapeHtml(preset.note)}</span>
    </button>`).join("");
  grid.querySelectorAll("[data-preset]").forEach((button) => {
    button.addEventListener("click", () => applyPreset(button.dataset.preset));
  });
  const active = state.presets.find((p) => p.id === state.selectedPreset);
  $("presetTag").textContent = active ? `预设 · ${active.name}` : "自定义";
}

function showModels(models) {
  const chips = $("modelChips");
  if (!chips) return;
  if (!models?.length) { chips.hidden = true; chips.innerHTML = ""; return; }
  chips.innerHTML = models.map((name) =>
    `<button class="model-chip" type="button" data-model="${escapeHtml(name)}" title="点击填入模型名">${escapeHtml(name)}</button>`
  ).join("");
  chips.hidden = false;
  chips.querySelectorAll("[data-model]").forEach((item) => {
    item.addEventListener("click", () => {
      $("model").value = item.dataset.model;
      state.selectedPreset = matchPreset();
      renderPresets();
      markDirty();
    });
  });
}

/* 预设里的 model 只是示例名。选中本地/云服务商后先探测 /models，
   用服务实际提供的模型填表，避免把可用的真实 ID 覆盖成占位符。 */
async function applyPreset(id) {
  const preset = state.presets.find((p) => p.id === id);
  if (!preset) return;
  const token = ++state.presetToken;
  state.selectedPreset = id;
  $("provider").value = preset.provider;
  $("baseUrl").value = preset.base_url;
  $("model").value = preset.model;
  $("apiKey").value = preset.api_key;
  const isMock = preset.provider === "mock" || preset.provider === "offline";
  $("baseUrl").disabled = isMock;
  $("model").disabled = isMock;
  renderPresets();
  clearTest();
  markDirty();
  if (isMock || !preset.base_url) return;

  const button = $("testButton");
  button.disabled = true;
  button.textContent = "识别模型中…";
  try {
    const candidate = formValues();
    if (!candidate.api_key) candidate.api_key = preset.api_key || "local";
    const response = await fetch("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(projectBody(candidate)),
    });
    const data = await response.json();
    if (token !== state.presetToken) return;
    if (!data.ok || !data.models?.length) {
      showModels([]);
      return;
    }
    const preferred = data.models.find((name) =>
      String(name) === preset.model
      || String(name).split("/").pop() === String(preset.model).split("/").pop()
    );
    $("model").value = preferred || data.models[0];
    showModels(data.models);
    const result = $("testResult");
    result.hidden = false;
    result.className = "test-result ok";
    result.textContent = `已识别 ${data.models.length} 个模型 · ${data.latency_ms} ms，已自动填入 ${$("model").value}`;
    state.selectedPreset = matchPreset();
    renderPresets();
    markDirty();
  } catch (error) {
    if (token !== state.presetToken) return;
    showModels([]);
  } finally {
    if (token === state.presetToken) {
      button.disabled = false;
      button.textContent = "测试连接";
    }
  }
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

/* ------------------------------------------------------------ connection test */
function clearTest() {
  $("testResult").hidden = true;
  $("modelChips").hidden = true;
}

async function testConnection() {
  const button = $("testButton");
  button.disabled = true;
  button.textContent = "测试中…";
  clearTest();
  try {
    const response = await fetch("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(projectBody(formValues())),
    });
    const data = await response.json();
    const result = $("testResult");
    result.hidden = false;
    if (!response.ok || !data.ok) {
      result.className = "test-result bad";
      result.textContent = data.error || "连接失败";
      return;
    }
    result.className = "test-result ok";
    result.textContent = `${data.message} · ${data.latency_ms} ms`;
    showModels(data.models);
  } catch (error) {
    const result = $("testResult");
    result.hidden = false;
    result.className = "test-result bad";
    result.textContent = `请求失败：${error.message}`;
  } finally {
    button.disabled = false;
    button.textContent = "测试连接";
  }
}

/* ---------------------------------------------------------------- persistence */
async function saveSettings() {
  const button = $("saveButton");
  const topButton = $("saveTop");
  button.disabled = true;
  button.textContent = "保存中…";
  if (topButton) {
    topButton.disabled = true;
    topButton.textContent = "保存中…";
  }
  try {
    const response = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(projectBody(formValues())),
    });
    const data = await response.json();
    if (!response.ok) {
      toast(data.error || "保存失败", "bad");
      button.disabled = false;
      button.textContent = "保存设置";
      if (topButton) {
        topButton.disabled = false;
        topButton.textContent = "保存设置";
      }
      return;
    }
    state.data = data;
    state.base = comparable(formValues());
    $("apiKey").value = "";
    renderStatus(data);
    markDirty();
    try { localStorage.setItem("zgent-settings-rev", String(Date.now())); } catch (error) { /* ignore */ }
    toast("已保存，新配置立即生效", "ok");
  } catch (error) {
    toast(`保存失败：${error.message}`, "bad");
  } finally {
    button.textContent = "保存设置";
    if (topButton) topButton.textContent = "保存设置";
  }
}

async function restoreSettings() {
  if (!confirm("用上一版配置替换当前设置？当前配置会自动留作新的备份。")) return;
  try {
    const response = await fetch("/api/settings/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(projectBody()),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "恢复失败");
    state.data = data;
    fillForm(data);
    state.base = comparable(formValues());
    markDirty();
    $("restoreButton").disabled = !data.backup_available;
    try { localStorage.setItem("zgent-settings-rev", String(Date.now())); } catch (error) { /* ignore */ }
    toast(`已恢复上一版：${data.model}`, "ok");
  } catch (error) {
    toast(error.message, "bad");
  }
}

async function resetSettings() {
  if (!confirm("清除本页保存的设置，回退到 .env 的配置？此操作不会删除 .env 文件。")) return;
  try {
    const response = await fetch("/api/settings/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(projectBody()),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "恢复失败");
    fillForm(data);
    state.data = data;
    state.base = comparable(formValues());
    markDirty();
    try { localStorage.setItem("zgent-settings-rev", String(Date.now())); } catch (error) { /* ignore */ }
    toast("已清除设置，回退到 .env", "ok");
  } catch (error) {
    toast(error.message, "bad");
  }
}

function exportSettings() {
  if (!state.data) return;
  const payload = { ...state.data };
  delete payload.api_key_hint;
  delete payload.presets;
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "zgent-settings.json";
  link.click();
  URL.revokeObjectURL(url);
}

/* ------------------------------------------------------------------- rendering */
function renderStatus(data) {
  const isMock = data.provider === "mock" || data.provider === "offline";
  $("statusTitle").textContent = isMock ? "离线自测模式" : data.model;
  $("statusSub").textContent = isMock
    ? "不连模型服务，用于验证 Agent 内核闭环"
    : `${data.base_url} · Temperature ${Number(data.temperature).toFixed(2)}`;
  $("workspaceLabel").textContent = data.workspace;
  $("sourceValue").textContent = data.source;
  $("pathValue").textContent = `${data.workspace}/.zgent/settings.json`;
  $("workspaceValue").textContent = data.workspace;
  $("keyHint").textContent = data.api_key_set ? `当前：${data.api_key_hint}` : "尚未设置";
  if ($("restoreButton")) $("restoreButton").disabled = !data.backup_available;
  $("statusSide").innerHTML = `
    <span class="chip ${isMock ? "" : "ok"}">${isMock ? "离线" : "已配置"}</span>
    <span class="chip mono">来源 ${escapeHtml(data.source)}</span>`;
}

function fillForm(data) {
  $("provider").value = data.provider;
  $("baseUrl").value = data.base_url || "";
  $("model").value = data.model || "";
  $("apiKey").value = "";
  $("temperature").value = data.temperature;
  $("tempValue").textContent = Number(data.temperature).toFixed(2);
  $("maxSteps").value = data.max_steps;
  $("maxTokens").value = data.max_tokens ?? "";
  $("timeout").value = data.timeout;
  $("contextTokens").value = data.context_tokens ?? 12000;
  $("includeUsage").checked = Boolean(data.include_usage);
  $("sendReasoningEffort").checked = Boolean(data.send_reasoning_effort);
  $("workInProject").checked = Boolean(data.work_in_project);
  const isMock = data.provider === "mock" || data.provider === "offline";
  $("baseUrl").disabled = isMock;
  $("model").disabled = isMock;
  state.selectedPreset = matchPreset();
  renderPresets();
}

/* ------------------------------------------------------------ UI preferences */
function resolvedTheme(choice) {
  if (choice === "system") return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  return choice === "dark" ? "dark" : "light";
}

function setTheme(choice, persist = true) {
  document.documentElement.dataset.theme = resolvedTheme(choice);
  if (persist) {
    try { localStorage.setItem("zgent-theme", choice); } catch (error) { /* ignore */ }
  }
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.themeChoice === choice));
  });
}

function setBenchDefault(open, persist = true) {
  if (persist) {
    try { localStorage.setItem("zgent.bench", open ? "open" : "closed"); } catch (error) { /* ignore */ }
  }
  document.querySelectorAll("[data-bench-choice]").forEach((button) => {
    button.setAttribute("aria-pressed", String((button.dataset.benchChoice === "open") === open));
  });
}

function bindPreferences() {
  const override = new URLSearchParams(location.search).get("theme");
  let stored;
  try { stored = localStorage.getItem("zgent-theme") || "system"; } catch (error) { stored = "system"; }
  const choice = override === "dark" || override === "light" ? override : stored;
  setTheme(["light", "dark", "system"].includes(choice) ? choice : "system", false);
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    button.addEventListener("click", () => setTheme(button.dataset.themeChoice));
  });
  $("themeToggle").addEventListener("click", () => {
    setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  });

  let bench;
  try { bench = localStorage.getItem("zgent.bench") !== "closed"; } catch (error) { bench = true; }
  setBenchDefault(bench, false);
  document.querySelectorAll("[data-bench-choice]").forEach((button) => {
    button.addEventListener("click", () => setBenchDefault(button.dataset.benchChoice === "open"));
  });
}

/* ---------------------------------------------------------------------- boot */
function trackSection() {
  const links = [...document.querySelectorAll(".side-nav nav a")];
  const observer = new IntersectionObserver((entries) => {
    const visible = entries.filter((entry) => entry.isIntersecting)
      .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
    if (!visible) return;
    links.forEach((link) => link.classList.toggle("active", link.dataset.section === visible.target.id));
  }, { rootMargin: "-80px 0px -60% 0px", threshold: [0, 0.2, 0.6] });
  document.querySelectorAll(".panel[id]").forEach((panel) => observer.observe(panel));
}

async function boot() {
  bindPreferences();
  bindDirty();
  $("testButton").addEventListener("click", testConnection);
  $("saveButton").addEventListener("click", saveSettings);
  $("saveTop")?.addEventListener("click", saveSettings);
  $("resetButton").addEventListener("click", resetSettings);
  $("restoreButton").addEventListener("click", restoreSettings);
  $("exportButton").addEventListener("click", exportSettings);
  $("discardButton").addEventListener("click", () => {
    if (state.data) fillForm(state.data);
    state.base = comparable(formValues());
    markDirty();
    toast("已放弃未保存的改动");
  });
  $("revealKey").addEventListener("click", () => {
    const input = $("apiKey");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    $("revealKey").textContent = show ? "隐藏" : "显示";
  });
  window.addEventListener("storage", (event) => {
    if (event.key === "zgent-theme") {
      const value = event.newValue || "system";
      setTheme(["light", "dark", "system"].includes(value) ? value : "system", false);
    }
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    let choice;
    try { choice = localStorage.getItem("zgent-theme") || "system"; } catch (error) { choice = "system"; }

    if (choice === "system") setTheme("system", false);
  });
  trackSection();

  try {
    const response = await fetch(projectUrl("/api/settings"));
    if (!response.ok) throw new Error("无法读取配置");
    const data = await response.json();
    state.data = data;
    state.presets = data.presets || [];
    renderStatus(data);
    fillForm(data);
    state.base = comparable(formValues());
    markDirty();
    const projectLabel = $("projectLabel");
    if (projectLabel) {
      projectLabel.textContent = data.workspace ? `项目 ${data.workspace}` : "当前项目";
      projectLabel.title = data.workspace || "";
    }
    const wanted = new URLSearchParams(location.search).get("preset");
    if (wanted && state.presets.some((item) => item.id === wanted)) {
      const preset = state.presets.find((item) => item.id === wanted);
      applyPreset(wanted);
      toast(`已预选 ${preset.name}，确认后点保存`, "good");
    }
    $("navFoot").innerHTML = `<b>配置来源</b><br>${escapeHtml(data.source)}<br>修改后立即生效，无需重启。`;
  } catch (error) {
    toast(error.message, "bad");
    $("statusTitle").textContent = "配置读取失败";
    $("statusSub").textContent = error.message;
  }
}

boot();
