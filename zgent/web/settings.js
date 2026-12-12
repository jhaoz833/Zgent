/* ==========================================================================
   Zgent Settings — form binding, connection test, persistence
   ========================================================================== */

const $ = (id) => document.getElementById(id);
const EMBED = new URLSearchParams(location.search).get("embed") === "1";
if (EMBED) document.documentElement.dataset.embed = "1";
const state = {
  data: null,
  base: null,
  presets: [],
  providers: [],
  selectedProviderId: "",
  dataStats: null,
  selectedPreset: "",
  toastTimer: 0,
  presetToken: 0,
};

/* 设置按工作区保存：URL 里带 project 就改那个工作区，否则改当前工作区。 */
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
    provider_id: state.selectedProviderId,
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
    intent_panel: $("intentPanel").checked,
    intent_timeout: Number($("intentTimeout").value),
    upload_max_mb: Number($("uploadMaxMb").value),
    default_effort: $("defaultEffort").value || "medium",
    default_permission: $("defaultPermission").value || "smart",
    default_run_mode: $("defaultRunMode").value || "act",
    default_web: $("defaultWeb").checked,
  };
}

function comparable(values) {
  return JSON.stringify({ ...values, api_key: undefined });
}

function markDirty() {
  const settingsDirty = state.base ? comparable(formValues()) !== state.base : false;
  const originalName = state.data?.project?.name || "";
  const nameDirty = Boolean(state.data?.project?.id) && $("projectName").value.trim() !== originalName;
  const dirty = settingsDirty || nameDirty;
  if ($("saveTop")) $("saveTop").disabled = !dirty;
  if (EMBED) {
    try { window.parent.postMessage({ type: "zgent-settings-dirty", dirty }, "*"); } catch (error) { /* ignore */ }
  }
  return dirty;
}

function clearProviderSelection() {
  if (!state.selectedProviderId) return;
  state.selectedProviderId = "";
  renderProviders();
}

function bindDirty() {
  document.querySelectorAll("#defaultPermission, #model-panel input, #model-panel select, #runtime input, #project input, #project select").forEach((el) => {
    el.addEventListener("input", () => {
      if (el === $("temperature")) $("tempValue").textContent = Number(el.value).toFixed(2);
      if (el.id === "baseUrl" || el.id === "provider") clearProviderSelection();
      if (el.id !== "apiKey") state.selectedPreset = matchPreset();
      renderPresets();
      clearTest();
      markDirty();
    });
    el.addEventListener("change", () => {
      if (el.id === "baseUrl" || el.id === "provider") clearProviderSelection();
      // 关掉意图面板后，超时值不再生效，直接置灰避免误以为还能调。
      if (el.id === "intentPanel") $("intentTimeout").disabled = !el.checked;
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
  // 预设代表一份独立的直连配置，必须解除“我的服务”引用，
  // 否则保存时后端仍会用旧服务覆盖刚选中的地址与密钥。
  clearProviderSelection();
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

/* 模式选项来自 /api/modes：value 做选项值，label 做显示文本。 */
function fillSelect(select, items, selected) {
  if (!select) return;
  select.innerHTML = (items || []).map((item) =>
    `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`).join("");
  if (selected) select.value = selected;
}

async function loadModeOptions() {
  try {
    const response = await fetch(projectUrl("/api/modes"));
    if (!response.ok) return;
    const data = await response.json();
    fillSelect($("defaultEffort"), data.efforts, data.defaults?.effort);
    fillSelect($("defaultPermission"), data.permissions, data.defaults?.permission);
    fillSelect($("defaultRunMode"), data.run_modes, data.defaults?.run_mode);
  } catch (error) { /* 选项加载失败时保持为空，保存时后端有兜底默认值 */ }
}

/* ------------------------------------------------- 我的服务（应用级服务库） */
function renderProviders() {
  const box = $("providerList");
  if (!box) return;
  if (!state.providers.length) {
    box.innerHTML = `<p class="help">还没有保存的服务。配置好模型后，点「保存当前配置为服务」即可存下来。</p>`;
    return;
  }
  box.innerHTML = state.providers.map((item) => `
    <div class="provider-item${state.selectedProviderId === item.id ? " on" : ""}" data-id="${escapeHtml(item.id)}">
      <span class="provider-meta">
        <span class="provider-name">${escapeHtml(item.name)}</span>
        <span class="provider-note">${escapeHtml(item.base_url || item.provider)}${item.api_key_set ? ` · ${escapeHtml(item.api_key_hint)}` : " · 未设置密钥"}</span>
      </span>
      <button class="btn ghost" type="button" data-act="select">选择</button>
      <button class="btn ghost danger" type="button" data-act="delete">删除</button>
    </div>`).join("");
}

async function loadProviders() {
  try {
    const response = await fetch("/api/providers");
    if (!response.ok) return;
    const data = await response.json();
    state.providers = data.providers || [];
    renderProviders();
  } catch (error) { /* 服务列表加载失败不影响页面其他部分 */ }
}

function bindProviderActions() {
  const list = $("providerList");
  if (list) {
    list.addEventListener("click", (event) => {
      const row = event.target.closest(".provider-item");
      if (!row) return;
      const id = row.dataset.id;
      const act = event.target.closest("[data-act]")?.dataset.act;
      if (act === "select") {
        const item = (state.providers || []).find((provider) => provider.id === id);
        state.selectedProviderId = id;
        state.selectedPreset = "";
        if (item) {
          $("provider").value = item.provider || "openai";
          $("baseUrl").value = item.base_url || "";
          const isMock = item.provider === "mock" || item.provider === "offline";
          $("baseUrl").disabled = isMock;
          $("model").disabled = isMock;
        }
        renderProviders();
        renderPresets();
        clearTest();
        markDirty();
      } else if (act === "delete") {
        deleteProvider(id);
      }
    });
  }
  const saveButton = $("saveAsProvider");
  if (saveButton) saveButton.addEventListener("click", saveCurrentAsProvider);
}

async function deleteProvider(id) {
  if (!window.confirm("删除这个服务？引用它的工作区会回到自己保存的配置。")) return;
  try {
    const response = await fetch(`/api/providers/${encodeURIComponent(id)}`, { method: "DELETE" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "删除失败");
    state.providers = data.providers || [];
    if (state.selectedProviderId === id) state.selectedProviderId = "";
    renderProviders();
    markDirty();
    toast("服务已删除", "ok");
  } catch (error) {
    toast(`删除失败：${error.message}`, "bad");
  }
}

async function saveCurrentAsProvider() {
  const values = formValues();
  const name = (window.prompt("服务名称", values.model || "我的服务") || "").trim();
  if (!name) return;
  try {
    const response = await fetch("/api/providers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        provider: values.provider,
        base_url: values.base_url,
        api_key: $("apiKey").value,
        // 输入框为了安全不会回填已保存的密钥；留空时让后端沿用当前工作区密钥。
        use_current_key: !$("apiKey").value,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "保存失败");
    state.providers = data.providers || [];
    if (data.saved) state.selectedProviderId = data.saved;
    renderProviders();
    markDirty();
    toast("已保存为服务；点「保存设置」应用到当前工作区", "ok");
  } catch (error) {
    toast(`保存失败：${error.message}`, "bad");
  }
}

/* ------------------------------------------------- 数据与日志统计 */
const DATA_LABELS = { sessions: "会话记录", memory: "记忆库", tasks: "任务清单" };

function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

async function loadDataStats() {
  try {
    const response = await fetch(projectUrl("/api/data/stats"));
    if (!response.ok) return;
    const data = await response.json();
    state.dataStats = data;
    renderDataStats(data);
  } catch (error) { /* 统计加载失败不影响页面其他部分 */ }
}

function renderDataStats(data) {
  const box = $("dataStats");
  if (!box) return;
  box.innerHTML = Object.keys(DATA_LABELS).map((key) => {
    const item = data[key] || { count: 0, bytes: 0 };
    return `
      <div class="provider-item">
        <span class="provider-meta">
          <span class="provider-name">${DATA_LABELS[key]}</span>
          <span class="provider-note">${item.count} 个文件 · ${formatBytes(item.bytes)}</span>
        </span>
        <button class="btn ghost danger" type="button" data-clean="${key}">清理</button>
      </div>`;
  }).join("");
  const hint = $("dataDirHint");
  if (hint && data.logs?.path) hint.textContent = `日志文件：${data.logs.path}（手动打开这个路径即可查看）`;
}

function bindDataActions() {
  const box = $("dataStats");
  if (box) {
    box.addEventListener("click", (event) => {
      const button = event.target.closest("[data-clean]");
      if (button) cleanData([button.dataset.clean]);
    });
  }
}

async function cleanData(targets) {
  const label = targets.map((key) => DATA_LABELS[key] || key).join("、");
  if (!window.confirm(`确定清理${label}？此操作不可恢复。`)) return;
  try {
    const response = await fetch("/api/data/clean", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(projectBody({ targets, confirm: true })),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "清理失败");
    toast("已清理", "ok");
    loadDataStats();
  } catch (error) {
    toast(`清理失败：${error.message}`, "bad");
  }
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
  const topButton = $("saveTop");
  if (topButton) {
    topButton.disabled = true;
    topButton.textContent = "保存中…";
  }
  try {
    // 工作区名变了就先 PATCH 保存名字，再 POST 保存设置。
    const project = state.data?.project || {};
    const newName = $("projectName").value.trim();
    if (project.id && newName && newName !== (project.name || "")) {
      const renameResponse = await fetch(`/api/projects/${encodeURIComponent(project.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: newName }),
      });
      const renameData = await renameResponse.json();
      if (!renameResponse.ok) throw new Error(renameData.error || "工作区名保存失败");
    }
    const response = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(projectBody(formValues())),
    });
    const data = await response.json();
    if (!response.ok) {
      toast(data.error || "保存失败", "bad");
      if (topButton) {
        topButton.disabled = false;
        topButton.textContent = "保存设置";
      }
      markDirty();
      return;
    }
    state.data = data;
    state.base = comparable(formValues());
    $("apiKey").value = "";
    if (data.project) {
      $("projectName").value = data.project.name || "";
      $("projectPath").value = data.project.path || data.workspace || "";
    }
    renderStatus(data);
    markDirty();
    // 默认值保存后，清掉对话页为该工作区缓存的模式偏好，
    // 下次打开对话页才会用新默认值。
    try {
      const projectId = currentProject() || "default";
      ["effort", "permission", "runMode", "web"].forEach((name) => {
        localStorage.removeItem(`zgent.${name}.${projectId}`);
      });
    } catch (error) { /* ignore */ }
    try { localStorage.setItem("zgent-settings-rev", String(Date.now())); } catch (error) { /* ignore */ }
    toast("已保存，新配置立即生效", "ok");
  } catch (error) {
    toast(`保存失败：${error.message}`, "bad");
    markDirty();
  } finally {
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
  $("workspaceLabel").textContent = data.workspace || "未选择工作区";
  $("sourceValue").textContent = data.source;
  $("pathValue").textContent = data.workspace
    ? `${data.workspace}/.zgent/settings.json`
    : "尚未选择工作区";
  $("workspaceValue").textContent = data.workspace || "尚未选择工作区";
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
  $("intentPanel").checked = data.intent_panel !== false;
  $("intentTimeout").value = data.intent_timeout ?? 15;
  $("intentTimeout").disabled = !$("intentPanel").checked;
  $("uploadMaxMb").value = data.upload_max_mb ?? 25;
  $("defaultEffort").value = data.default_effort || "medium";
  $("defaultPermission").value = data.default_permission || "smart";
  $("defaultRunMode").value = data.default_run_mode || "act";
  $("defaultWeb").checked = data.default_web !== false;
  const project = data.project || {};
  $("projectName").value = project.name || "";
  $("projectPath").value = project.path || data.workspace || "";
  state.selectedProviderId = data.provider_id || "";
  renderProviders();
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

function setIntroDefault(on, persist = true) {
  if (persist) {
    try {
      localStorage.setItem("zgent.intro", on ? "on" : "off");
      // 重新打开时清掉「今天已播」的记录，下次启动就能再看一遍。
      if (on) localStorage.removeItem("zgent.intro.day");
    } catch (error) { /* ignore */ }
  }
  document.querySelectorAll("[data-intro-choice]").forEach((button) => {
    button.setAttribute("aria-pressed", String((button.dataset.introChoice === "on") === on));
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

  const language = $("language");
  if (language) {
    try { language.value = localStorage.getItem("zgent-language") || "zh-CN"; } catch (error) { /* ignore */ }
    language.addEventListener("change", () => {
      try { localStorage.setItem("zgent-language", language.value); } catch (error) { /* ignore */ }
    });
  }

  const fontSize = $("fontSize");
  if (fontSize) {
    let size = 15;
    try { size = Number(localStorage.getItem("zgent-font-size") || 15); } catch (error) { /* ignore */ }
    fontSize.value = Math.max(12, Math.min(24, size || 15));
    fontSize.addEventListener("change", () => {
      const value = Math.max(12, Math.min(24, Number(fontSize.value) || 15));
      fontSize.value = value;
      try { localStorage.setItem("zgent-font-size", String(value)); } catch (error) { /* ignore */ }
    });
  }

  let introOn;
  try { introOn = localStorage.getItem("zgent.intro") !== "off"; } catch (error) { introOn = true; }
  setIntroDefault(introOn, false);
  document.querySelectorAll("[data-intro-choice]").forEach((button) => {
    button.addEventListener("click", () => setIntroDefault(button.dataset.introChoice === "on"));
  });
}

/* -------------------------------------------------------------------- 账户 */
function formatAccountDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString("zh-CN");
}

async function loadAccount() {
  try {
    const response = await fetch("/api/auth/status");
    if (!response.ok) return;
    const data = await response.json();
    if (!data.authenticated && !EMBED) {
      location.href = "/";
      return;
    }
    const account = data.account;
    if (account) {
      const email = account.email || "";
      $("accountEmail").textContent = email || "本地账户";
      $("accountSince").textContent = account.created_at
        ? `创建于 ${formatAccountDate(account.created_at)}`
        : "本地账户";
      $("accountAvatar").textContent = (email[0] || "Z").toUpperCase();
    }
    $("logoutButton").disabled = !data.authenticated;
    $("changePasswordToggle").disabled = !data.authenticated;
  } catch (error) { /* 未登录或旧后端时静默 */ }
}

function bindAccountActions() {
  const form = $("passwordForm");
  const hint = $("passwordHint");
  const setHint = (text, kind) => {
    hint.hidden = !text;
    hint.textContent = text || "";
    hint.className = `help${kind ? ` ${kind}` : ""}`;
  };
  $("changePasswordToggle").addEventListener("click", () => {
    form.hidden = !form.hidden;
    setHint("");
    if (!form.hidden) $("currentPassword").focus();
  });
  $("passwordCancel").addEventListener("click", () => {
    form.hidden = true;
    setHint("");
    ["currentPassword", "newPassword", "confirmPassword"].forEach((id) => { $(id).value = ""; });
  });
  $("passwordSubmit").addEventListener("click", async () => {
    const current = $("currentPassword").value;
    const next = $("newPassword").value;
    if (!current) { setHint("请输入当前密码", "bad"); return; }
    if (next.length < 8) { setHint("新密码至少 8 位", "bad"); return; }
    if (next !== $("confirmPassword").value) { setHint("两次输入的新密码不一致", "bad"); return; }
    const button = $("passwordSubmit");
    button.disabled = true;
    button.textContent = "保存中…";
    try {
      const response = await fetch("/api/auth/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current, next }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "修改失败");
      ["currentPassword", "newPassword", "confirmPassword"].forEach((id) => { $(id).value = ""; });
      setHint("密码已更新，其他窗口需要重新登录。", "ok");
    } catch (error) {
      setHint(error.message, "bad");
    } finally {
      button.disabled = false;
      button.textContent = "保存新密码";
    }
  });
  $("logoutButton").addEventListener("click", async () => {
    if (!confirm("退出当前账户？")) return;
    try {
      await fetch("/api/auth/logout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
    } catch (error) { /* 网络失败也回登录页 */ }
    if (EMBED) {
      try { window.parent.postMessage({ type: "zgent-logged-out" }, "*"); } catch (error) { /* ignore */ }
    } else {
      location.href = "/";
    }
  });
}

/* -------------------------------------------------------------------- 搜索 */
async function loadSearchSettings() {
  try {
    const response = await fetch("/api/search/settings");
    if (!response.ok) return;
    const data = await response.json();
    const value = (data.providers || []).join(",");
    const select = $("searchProviders");
    if (select) {
      const exists = [...select.options].some((option) => option.value === value);
      select.value = exists ? value : "";
    }
    $("searchProxy").value = data.proxy || "";
    $("searchStatus").textContent = data.providers && data.providers.length ? "已配置" : "默认";
    $("searchHint").className = "help";
    $("searchHint").textContent = data.providers && data.providers.length
      ? `当前顺序：${data.providers.join(" → ")}`
      : "自动顺序：中文百度优先，英文 Bing 优先。";
  } catch (error) { /* ignore */ }
}

function renderSearchResults(results) {
  const box = $("searchResults");
  if (!box) return;
  if (!results || !results.length) {
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  box.hidden = false;
  box.innerHTML = results.map((item) => `
    <div class="search-result">
      <a href="${escapeHtml(item.url || "#")}" target="_blank" rel="noreferrer">${escapeHtml(item.title || item.url || "")}</a>
      <p>${escapeHtml(item.snippet || "")}</p>
      <span>${escapeHtml(item.source || "")}</span>
    </div>
  `).join("");
}

function bindSearchActions() {
  const hint = $("searchHint");
  $("searchSave").addEventListener("click", async () => {
    const providers = $("searchProviders").value ? $("searchProviders").value.split(",") : [];
    const proxy = $("searchProxy").value.trim();
    hint.className = "help";
    hint.textContent = "保存中…";
    try {
      const response = await fetch("/api/search/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ providers, proxy }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "保存失败");
      $("searchStatus").textContent = data.providers.length ? "已配置" : "默认";
      hint.className = "help ok";
      hint.textContent = "搜索设置已保存";
    } catch (error) {
      hint.className = "help bad";
      hint.textContent = error.message;
    }
  });
  $("searchTest").addEventListener("click", async () => {
    const query = $("searchTestQuery").value.trim() || "人工智能 市场规模";
    const button = $("searchTest");
    button.disabled = true;
    button.textContent = "搜索中…";
    hint.className = "help";
    hint.textContent = `正在搜索「${query}」…`;
    renderSearchResults([]);
    try {
      const response = await fetch("/api/search/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "搜索失败");
      renderSearchResults(data.results || []);
      hint.className = "help ok";
      hint.textContent = `返回 ${(data.results || []).length} 条结果`;
    } catch (error) {
      hint.className = "help bad";
      hint.textContent = error.message;
    } finally {
      button.disabled = false;
      button.textContent = "测试搜索";
    }
  });
}

/* -------------------------------------------------------------------- 更新 */
let updatePollTimer = 0;

function currentUpdateChannel() {
  const active = document.querySelector("#updateChannel [aria-pressed='true']");
  return active ? active.dataset.updateChannel : "stable";
}

function renderUpdate(data) {
  if (!data) return null;
  const state = data.state || {};
  const phase = state.phase || "idle";
  const supported = Boolean(data.supported);
  $("updateVersion").textContent = `v${data.current || "?"}`;
  $("updateVersion").title = "当前版本";
  if (document.activeElement !== $("updateUrl")) {
    $("updateUrl").value = (data.config && data.config.manifest_url) || "";
  }
  const channel = (data.config && data.config.channel) || "stable";
  document.querySelectorAll("#updateChannel [data-update-channel]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.updateChannel === channel));
  });
  const busy = ["checking", "downloading", "applying", "ready"].includes(phase);
  $("updateCheck").disabled = !supported || busy;
  $("updateDownload").hidden = phase !== "available";
  $("updateApply").hidden = phase !== "ready";
  const progress = $("updateProgress");
  progress.hidden = phase !== "downloading";
  if (phase === "downloading") {
    $("updateProgressBar").style.width = `${state.progress || 0}%`;
  }
  let text = state.message || "";
  if (!supported) {
    text = "当前是浏览器 / 源码模式，自动更新只在打包后的桌面版可用。";
  } else if (phase === "available" && state.available) {
    text = `发现新版本 ${state.available.version}${state.available.required ? "（必须更新）" : ""}`;
    if (state.available.notes) text += `：${state.available.notes}`;
  } else if (phase === "ready") {
    text = "新版本已下载，点击「重启并更新」完成安装。";
  } else if (phase === "idle" && !text) {
    text = "还没有检查更新。";
  }
  const hint = $("updateHint");
  hint.textContent = text || "—";
  hint.className = `help${phase === "error" ? " bad" : ""}`;
  notifyUpdateState(phase);
  return data;
}

/* 设置页在 iframe 里，主界面靠这条消息决定是否在设置入口挂「新版」标记 */
function notifyUpdateState(phase) {
  try {
    window.parent.postMessage({ type: "zgent-update-state", phase: phase || "idle" }, "*");
  } catch (error) { /* ignore */ }
}

/* 启动静默检查的开关是纯界面偏好，跟主题一样存在浏览器里 */
function initUpdateAutoCheck() {
  const box = $("updateAutoCheck");
  if (!box) return;
  let stored = "on";
  try { stored = localStorage.getItem("zgent.update.autocheck") || "on"; } catch (error) { stored = "on"; }
  box.checked = stored !== "off";
  box.addEventListener("change", () => {
    try { localStorage.setItem("zgent.update.autocheck", box.checked ? "on" : "off"); } catch (error) { /* ignore */ }
  });
}

async function loadUpdate() {
  try {
    const response = await fetch("/api/update/status");
    if (!response.ok) return null;
    return renderUpdate(await response.json());
  } catch (error) {
    return null;
  }
}

function pollUpdate() {
  clearTimeout(updatePollTimer);
  updatePollTimer = setTimeout(async () => {
    const data = await loadUpdate();
    const phase = data && data.state ? data.state.phase : "";
    if (["checking", "downloading", "applying"].includes(phase)) pollUpdate();
  }, 900);
}

async function postUpdate(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  let data = {};
  try { data = await response.json(); } catch (error) { data = {}; }
  if (!response.ok) throw new Error(data.error || "请求失败");
  return data;
}

function bindUpdateActions() {
  initUpdateAutoCheck();
  const hint = $("updateHint");
  const showError = (error) => {
    hint.className = "help bad";
    hint.textContent = error.message;
  };
  document.querySelectorAll("#updateChannel [data-update-channel]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll("#updateChannel [data-update-channel]").forEach((item) => {
        item.setAttribute("aria-pressed", String(item === button));
      });
      hint.className = "help";
      hint.textContent = "渠道已切换，点「检查更新」后生效。";
    });
  });
  $("updateCheck").addEventListener("click", async () => {
    hint.className = "help";
    hint.textContent = "正在检查更新…";
    try {
      const data = await postUpdate("/api/update/check", {
        manifest_url: $("updateUrl").value.trim(),
        channel: currentUpdateChannel(),
      });
      renderUpdate(data);
      pollUpdate();
    } catch (error) {
      showError(error);
    }
  });
  $("updateDownload").addEventListener("click", async () => {
    hint.className = "help";
    hint.textContent = "正在准备下载…";
    try {
      const data = await postUpdate("/api/update/download");
      renderUpdate(data);
      pollUpdate();
    } catch (error) {
      showError(error);
    }
  });
  $("updateApply").addEventListener("click", async () => {
    if (!confirm("现在重启并安装更新？窗口会自动关闭并重新打开。")) return;
    try {
      await postUpdate("/api/update/apply");
      $("updateApply").disabled = true;
      hint.className = "help";
      hint.textContent = "正在重启并更新，窗口会自动关闭…";
    } catch (error) {
      showError(error);
    }
  });
}

/* ---------------------------------------------------------------------- boot */
const SECTION_GROUPS = {
  account: ["account"],
  general: ["general"],
  model: ["model-panel", "runtime"],
  advanced: ["project", "advanced", "data"],
};

function showSection(name) {
  const group = SECTION_GROUPS[name] ? name : "account";
  const ids = new Set(SECTION_GROUPS[group]);
  document.querySelectorAll(".content .panel[id]").forEach((panel) => {
    panel.hidden = !ids.has(panel.id);
  });
  document.querySelectorAll(".side-nav nav a").forEach((link) => {
    const active = link.dataset.section === group;
    link.classList.toggle("active", active);
    // 读屏软件靠 aria-current 判断「当前页」，只有 class 是不够的。
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  const content = document.querySelector(".content");
  if (content) content.scrollTop = 0;
  window.scrollTo(0, 0);
}

function bindSectionNav() {
  document.querySelectorAll(".side-nav nav a").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      showSection(link.dataset.section);
    });
  });
  const hash = location.hash.replace("#", "");
  const wanted = new URLSearchParams(location.search).get("preset");
  if (hash === "model" || hash === "model-panel" || wanted) showSection("model");
  else if (hash === "account") showSection("account");
  else if (hash === "general" || hash === "appearance") showSection("general");
  else if (hash) showSection("advanced");
  else showSection("account");
}

async function boot() {
  bindPreferences();
  bindDirty();
  if (EMBED) {
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      try { window.parent.postMessage({ type: "zgent-close-settings" }, "*"); } catch (error) { /* ignore */ }
    });
    window.addEventListener("message", (event) => {
      if (event.data?.type === "zgent-save-settings") saveSettings();
    });
  }
  $("testButton").addEventListener("click", testConnection);
  $("saveTop")?.addEventListener("click", saveSettings);
  $("resetButton").addEventListener("click", resetSettings);
  $("restoreButton").addEventListener("click", restoreSettings);
  $("exportButton").addEventListener("click", exportSettings);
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
  bindSectionNav();
  bindProviderActions();
  bindDataActions();
  bindAccountActions();
  bindSearchActions();
  bindUpdateActions();
  await loadProviders();
  await loadDataStats();
  await loadAccount();
  await loadSearchSettings();
  await loadUpdate();

  try {
    await loadModeOptions();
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
      projectLabel.textContent = data.workspace ? `工作区 ${data.workspace}` : "未选择工作区";
      projectLabel.title = data.workspace || "";
    }
    const accountWorkspace = $("accountWorkspace");
    if (accountWorkspace) accountWorkspace.textContent = data.workspace || "—";
    const accountVersion = $("accountVersion");
    if (accountVersion) accountVersion.textContent = data.version || "—";
    const accountDataDir = $("accountDataDir");
    if (accountDataDir) accountDataDir.textContent = data.data_dir || "—";
    const wanted = new URLSearchParams(location.search).get("preset");
    if (wanted && state.presets.some((item) => item.id === wanted)) {
      const preset = state.presets.find((item) => item.id === wanted);
      applyPreset(wanted);
      toast(`已预选 ${preset.name}，确认后保存`, "good");
      showSection("model");
    }
    $("navFoot").innerHTML = `<b>配置来源</b><br>${escapeHtml(data.source)}<br>修改后立即生效，无需重启。`;
  } catch (error) {
    toast(error.message, "bad");
    $("statusTitle").textContent = "配置读取失败";
    $("statusSub").textContent = error.message;
  }
}

/* ---------------------------------------------------------------- selects
   原生 <select> 的弹层由系统绘制：浅色主题下是白底黑字，深色主题下是系统色，
   和界面里的扁平表面完全不是一套。这里保留原生控件（脚本照旧读写 .value 与
   .selectedIndex），只把它移出可视区，在它上面盖一个同款按钮与自绘菜单。 */
(function skinSelects() {
  const CARET =
    '<svg class="zg-select-caret" viewBox="0 0 16 16" fill="none" stroke="currentColor"' +
    ' stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="m4 6.5 4 4 4-4"/></svg>';
  const CHECK =
    '<svg class="zg-select-check" viewBox="0 0 16 16" fill="none" stroke="currentColor"' +
    ' stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="m3.5 8.5 3 3 6-6.5"/></svg>';
  const valueDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  const indexDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex");
  let current = null;

  function labelOf(select) {
    const option = select.selectedIndex >= 0 ? select.options[select.selectedIndex] : null;
    return option ? option.textContent.trim() : "";
  }

  function sync(select) {
    const skin = select.__zgSkin;
    if (!skin) return;
    const text = labelOf(select);
    if (skin.value.textContent !== text) skin.value.textContent = text;
    skin.root.dataset.empty = select.selectedIndex < 0 ? "true" : "false";
    skin.button.disabled = select.disabled;
  }

  function close() {
    if (!current) return;
    const { menu, root, button } = current;
    root.dataset.open = "false";
    button.setAttribute("aria-expanded", "false");
    menu.remove();
    current = null;
  }

  function choose(select, index) {
    close();
    select.selectedIndex = index;
    select.dispatchEvent(new Event("input", { bubbles: true }));
    select.dispatchEvent(new Event("change", { bubbles: true }));
    sync(select);
  }

  function open(select) {
    close();
    const skin = select.__zgSkin;
    if (!skin || select.disabled) return;

    const rect = skin.button.getBoundingClientRect();
    const menu = document.createElement("div");
    menu.className = "zg-select-menu";
    menu.setAttribute("role", "listbox");
    menu.style.left = rect.left + "px";
    menu.style.width = rect.width + "px";
    menu.style.minWidth = Math.min(Math.max(rect.width, 160), window.innerWidth - 16) + "px";

    Array.from(select.options).forEach((option, index) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "zg-select-option";
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", index === select.selectedIndex ? "true" : "false");
      item.disabled = option.disabled;
      const text = document.createElement("span");
      text.textContent = option.textContent.trim();
      item.appendChild(text);
      item.insertAdjacentHTML("beforeend", CHECK);
      item.addEventListener("click", () => choose(select, index));
      menu.appendChild(item);
    });

    document.body.appendChild(menu);
    const below = rect.bottom + 6;
    const above = rect.top - menu.offsetHeight - 6;
    const flip = below + menu.offsetHeight > window.innerHeight - 8 && above > 8;
    menu.style.top = (flip ? above : below) + "px";

    current = { menu, root: skin.root, button: skin.button };
    skin.root.dataset.open = "true";
    skin.button.setAttribute("aria-expanded", "true");

    const target =
      menu.querySelector('[aria-selected="true"]:not(:disabled)') ||
      menu.querySelector(".zg-select-option:not(:disabled)");
    if (target) target.focus({ preventScroll: true });
  }

  function enhance(select) {
    if (select.__zgSkin) return;

    const root = document.createElement("div");
    root.className = "zg-select";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "zg-select-btn";
    button.setAttribute("aria-haspopup", "listbox");
    button.setAttribute("aria-expanded", "false");
    button.innerHTML = '<span class="zg-select-value"></span>' + CARET;

    select.classList.add("zg-native-select");
    select.setAttribute("tabindex", "-1");
    select.setAttribute("aria-hidden", "true");
    select.parentNode.insertBefore(root, select);
    root.appendChild(select);
    root.appendChild(button);

    select.__zgSkin = { root, button, value: button.querySelector(".zg-select-value") };

    select.addEventListener("change", () => sync(select));
    button.addEventListener("click", () => {
      if (root.dataset.open === "true") close();
      else open(select);
    });
    button.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        open(select);
      }
    });

    // label[for] 原本指向被藏起来的原生控件，点标签会聚焦到不可见元素。
    const label = select.id ? document.querySelector(`label[for="${select.id}"]`) : null;
    if (label) {
      label.removeAttribute("for");
      label.addEventListener("click", (event) => {
        event.preventDefault();
        button.focus({ preventScroll: true });
        open(select);
      });
    }

    // 设置页大量直接赋值 .value，拦一层才能在赋值后立刻更新按钮文案。
    Object.defineProperty(select, "value", {
      configurable: true,
      get() { return valueDesc.get.call(this); },
      set(next) { valueDesc.set.call(this, next); sync(select); },
    });
    Object.defineProperty(select, "selectedIndex", {
      configurable: true,
      get() { return indexDesc.get.call(this); },
      set(next) { indexDesc.set.call(this, next); sync(select); },
    });

    new MutationObserver(() => sync(select)).observe(select, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["disabled"],
    });
    sync(select);
  }

  document.querySelectorAll("select").forEach(enhance);

  document.addEventListener("keydown", (event) => {
    if (!current) return;
    const items = Array.from(current.menu.querySelectorAll(".zg-select-option:not(:disabled)"));
    const at = items.indexOf(document.activeElement);
    if (event.key === "Escape") {
      event.preventDefault();
      const button = current.button;
      close();
      button.focus({ preventScroll: true });
      return;
    }
    if (event.key === "Tab") {
      close();
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!items.length) return;
      const next = event.key === "ArrowDown"
        ? items[(at + 1) % items.length]
        : items[at <= 0 ? items.length - 1 : at - 1];
      next.focus({ preventScroll: true });
      return;
    }
    if ((event.key === "Enter" || event.key === " ") && at >= 0) {
      event.preventDefault();
      items[at].click();
    }
  }, true);

  document.addEventListener("pointerdown", (event) => {
    if (!current) return;
    if (current.menu.contains(event.target) || current.button.contains(event.target)) return;
    close();
  }, true);

  window.addEventListener("resize", close);
  window.addEventListener("scroll", close, true);
})();

boot();
