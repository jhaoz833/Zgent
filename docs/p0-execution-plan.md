# Zgent P0 执行方案：项目生命周期与设置分层

> 用途：交给本地部署模型逐步改代码。一次只执行一个 Task，通过测试后再进入下一个。
> 适用范围：`d:\SL\Zgent`。不要修改仓库之外的文件。
> 上下文用法：每次只把「当前 Task」一节和对应源码发给模型，不要把整份文档一次性塞进上下文。

---

## 0. 给执行模型的总则

1. **先读后改**：修改任何文件前，先用 `read_file` 读取该文件；不要凭记忆写代码。
2. **只改任务卡列出的文件**：任务卡没有列出的文件一律不改；不要顺手重构、不要改视觉风格、不要新增依赖。
3. **一次一个 Task**：完成一个 Task 后立即运行该 Task 指定的测试；测试不通过就停下来修，不要继续下一个 Task。
4. **保持向后兼容**：现有 API 的字段、CLI 参数、设置文件的旧字段必须继续可用。
5. **不删除用户数据**：只有显式 `purge=1` 时才允许删除 `<项目>/.zgent`；永远不删除项目源码。
6. **失败就停**：连续两次修复仍失败时，停止并输出失败信息，不要扩大修改范围。
7. **输出失败信息时只给最小信号**：失败测试名、断言差异、对应函数当前代码、已改文件列表。
8. **不要新增前端框架**：继续使用原生 HTML/CSS/JS；不要引入 React/Vue/构建工具。
9. **不要修改评测、意图层、论文相关代码**：本方案只做产品基础设施。

固定验证命令：

```bash
python -m compileall -q zgent tests
python -m pytest tests/test_project_lifecycle.py -q
python -m pytest tests/test_project_defaults.py -q
python -m pytest tests/test_modes_projects.py -q
python -m pytest tests/test_server_context_settings.py -q
python -m pytest tests/test_web_assets.py -q
python -m pytest -q
```

如果本机没有 `node`，`test_web_assets.py` 里的 JS 语法检查会自动跳过，这是允许的；Python 测试不能跳过。

---

## 1. 本轮目标与边界

### 1.1 目标

本轮（P0）补齐三件事：

1. **项目生命周期**：新建目录、添加已有目录、重命名、重新定位、清理运行时数据。
2. **项目级默认设置**：默认推理档位、默认权限模式、默认 plan/act、默认联网开关，按项目保存。
3. **设置页最小闭环**：设置页增加「项目」分区，能改项目名和默认模式；原有模型服务、运行参数、界面偏好不退化。

### 1.2 本轮不做

- 不做 MCP、插件系统、子代理、定时任务。
- 不做 Docker/WSL 沙箱接入主链路（P1 单独做）。
- 不做应用级 provider 库的完整 CRUD（Phase B 再做）。
- 不做数据统计/清理接口（Phase C 再做）。
- 不改会话存储格式，不改 Agent 循环，不改验收逻辑。

### 1.3 完成标准

- UI 能在「新建目录 / 添加已有目录」之间切换；新建后目录和 `.zgent/` 真实存在。
- 项目可以重命名、重新定位；重启服务后仍然生效。
- 清理运行时数据只删除 `<项目>/.zgent`，项目源码不动。
- 每个项目可以保存自己的默认推理档位、权限模式、plan/act、联网开关。
- 切换项目后，输入区使用该项目的默认值；刷新页面后仍保留该项目的最近选择。
- 全量 `python -m pytest -q` 通过。

---

## 2. 数据模型与接口契约

### 2.1 项目注册表

文件：`zgent/projects.py`

现有 `ProjectRegistry` 只有 `add / remove / set_active`。新增：

```python
def create(self, parent: Path, name: str) -> Project:
    """在 parent 下创建名为 name 的目录，并登记为项目。"""

def rename(self, project_id: str, name: str) -> Project | None:
    """只改显示名，不改路径，不改 id。"""

def relocate(self, project_id: str, new_path: Path, migrate: bool = True) -> Project:
    """把项目路径改到 new_path；id 随路径重新计算；可选复制旧 .zgent。"""

def purge_state(self, project_id: str) -> bool:
    """只删除 <项目>/.zgent，不删除项目其他文件，也不改注册表。"""
```

约束：

- `create` 的 `name` 先经过 `sanitize_name`。
- `create` 目标目录如果已存在且非空，报 `ValueError`，不要覆盖。
- `create` 必须创建 `<目标>/.zgent/`。
- `relocate` 如果新路径已注册给别的项目，报 `ValueError`。
- `relocate` 迁移时只复制 `.zgent/`，不复制源码；复制失败要抛出异常，不能半途改注册表。
- `purge_state` 必须先确认目标路径结尾是 `.zgent`，避免误删。

### 2.2 项目配置新增字段

文件：`zgent/config.py`

在 `_SETTING_KEYS` 中新增：

```python
"default_effort",
"default_permission",
"default_run_mode",
"default_web",
```

在 `Config` 中新增字段：

```python
default_effort: str = "medium"
default_permission: str = "smart"
default_run_mode: str = "act"
default_web: bool = True
```

要求：

- `_coerce` 中 `default_web` 按布尔处理。
- `for_project` 在目标项目没有 `settings.json` 时，把这四个字段一起继承过去。
- `to_settings` 自动包含这四个字段。
- 旧 `settings.json` 没有这些字段时，读取后使用默认值，不报错。

### 2.3 HTTP API

#### `POST /api/projects`

请求体支持两种模式：

```json
{"mode": "attach", "path": "D:\\work\\demo", "name": "可选"}
```

```json
{"mode": "create", "parent": "D:\\work", "name": "demo"}
```

规则：

- 不传 `mode` 时默认 `attach`，保持旧行为。
- `attach`：目录必须已存在；沿用现有校验。
- `create`：`parent` 必须是已存在目录；`name` 必须非空；目标目录不存在或为空目录时创建。
- 返回：`{"project": {...}, "projects": [...], "active": "..."}`。
- 错误：400，`{"error": "人话原因"}`。

#### `PATCH /api/projects/{id}`

请求体：

```json
{"name": "新名字"}
{"path": "D:\\work\\new-location"}
```

规则：

- 只改名字时不动路径。
- 改路径时调用 `relocate`，默认迁移 `.zgent`。
- 返回同 `POST /api/projects`。
- 项目不存在返回 404。

#### `DELETE /api/projects/{id}?purge=1`

规则：

- 不带 `purge`：只从注册表移除，项目文件和 `.zgent` 都保留（旧行为）。
- `purge=1`：先删除 `<项目>/.zgent`，再从注册表移除。项目源码和其他文件必须保留。
- 返回：`{"removed": "...", "purged": true|false, "projects": [...], "active": "..."}`。

#### `GET /api/settings`

在现有返回中新增：

```json
{
  "project": {"id": "...", "name": "...", "path": "..."},
  "default_effort": "medium",
  "default_permission": "smart",
  "default_run_mode": "act",
  "default_web": true
}
```

#### `POST /api/settings`

在现有字段基础上接受：

```json
{
  "default_effort": "high",
  "default_permission": "smart",
  "default_run_mode": "plan",
  "default_web": false
}
```

校验：

- `default_effort` 必须在 `EFFORT_LEVELS` 中。
- `default_permission` 必须在 `PERMISSION_MODES` 中。
- `default_run_mode` 必须在 `RUN_MODES` 中。
- 非法值返回 400，不写文件。

#### `GET /api/modes?project=<id>`

`defaults` 从当前项目配置读取：

```json
{
  "defaults": {
    "effort": "medium",
    "permission": "smart",
    "run_mode": "act",
    "web": true
  }
}
```

#### `GET /api/bootstrap`

新增：

```json
{
  "defaults": {
    "effort": "medium",
    "permission": "smart",
    "run_mode": "act",
    "web": true
  }
}
```

### 2.4 前端默认值优先级

输入区四个标准件的取值顺序：

1. 当前项目 `.zgent/settings.json` 里的 `default_*`。
2. 当前项目作用域的 `localStorage` 最近选择：`zgent.effort.<projectId>`、`zgent.permission.<projectId>`、`zgent.runMode.<projectId>`、`zgent.web.<projectId>`。
3. 常量兜底：`medium / smart / act / 开`。

保存设置页里的默认值后，前端要清掉该项目的四个 `localStorage` 键，确保新默认值立即生效。

---

## 3. 任务卡

### Task 1：ProjectRegistry 增加创建/改名/重定位/清理

**修改文件**

- `zgent/projects.py`

**实现**

1. 顶部增加 `import shutil`。
2. 新增 `create / rename / relocate / purge_state` 四个方法，签名见 2.1。
3. `create`：
   - `name` 去空白后为空时 `raise ValueError("项目名称不能为空")`。
   - `parent = Path(parent).expanduser().resolve()`
   - `parent` 不是目录时报 `NotADirectoryError`。
   - `clean = sanitize_name(name)`
   - `target = (parent / clean).resolve()`
   - 如果 `target.parent != parent`：`raise ValueError("项目名称不能包含路径分隔符")`。
   - 如果 `target` 存在且非空：`raise ValueError(f"目录已存在且非空：{target}")`
   - `target.mkdir(parents=True, exist_ok=True)`
   - `(target / ".zgent").mkdir(exist_ok=True)`
   - 调用现有 `add(target, clean)` 并返回。
4. `rename`：
   - 找不到返回 `None`。
   - `project.name = sanitize_name(name, project.name)`。
5. `relocate`：
   - 找不到抛 `KeyError`。
   - `new_path = Path(new_path).expanduser().resolve()`。
   - 新路径不是目录时报 `NotADirectoryError`。
   - `new_id = project_id_for(new_path)`。
   - 如果 `new_id != project_id` 且 `self.get(new_id)` 存在：`raise ValueError("目标目录已经被其他项目占用")`。
   - `migrate=True` 时，把旧 `<old>/.zgent` 复制到 `<new>/.zgent`；如果目标 `.zgent` 已存在则不覆盖，直接跳过。
   - 更新 `project.path`、`project.id`；如果 `active_id == 旧 id`，同步更新 `active_id`。
   - 返回项目。
6. `purge_state`：
   - 找到项目；找不到返回 `False`。
   - `state = Path(project.path) / ".zgent"`
   - 如果 `state.name != ".zgent"`，直接返回 `False`。
   - 存在则 `shutil.rmtree(state)`。
   - 返回 `True`。

**新增测试**

新建 `tests/test_project_lifecycle.py`，先只写单元测试：

- `test_registry_create_project_creates_dir_and_state`
- `test_registry_create_rejects_non_empty_target`
- `test_registry_rename_persists_after_reload`
- `test_registry_relocate_moves_state_and_updates_id`
- `test_registry_purge_removes_only_zgent`

**验证**

```bash
python -m pytest tests/test_project_lifecycle.py -q
```

**不做**

- 不改 `project_id_for` 的算法。
- 不改 `add` 的现有行为。

---

### Task 2：ProjectManager 与项目 HTTP API

**修改文件**

- `zgent/server.py`

**实现**

1. `ProjectManager` 新增：

```python
def create(self, parent: Path, name: str) -> dict[str, Any]
def update(self, project_id: str, name: str = "", path: str = "") -> dict[str, Any]
def purge(self, project_id: str) -> bool
```

2. `create`：
   - 调用 `registry.create(parent, name)`。
   - 新项目没有 `settings.json` 时，沿用 `add` 的逻辑：从当前项目复制一份 `settings.json`。
   - `registry.save()`，返回项目 dict。
3. `update`：
   - `name` 和 `path` 都为空时抛 `ValueError("没有要更新的字段")`。
   - 先 `rename`，再按需 `relocate`。
   - 如果路径变了：从 `_states` 删除旧 id；`registry.save()`；返回新项目 dict。
   - 如果只改名字：直接返回项目 dict。
4. `purge`：
   - `registry.purge_state(project_id)` 后 `registry.remove(project_id)`。
   - 从 `_states` 删除对应状态。
   - `registry.save()`。
5. `_add_project` 支持 `mode`：
   - 读取 `mode = str(payload.get("mode") or "attach").strip().lower()`。
   - `create` 分支调用 `self.server.projects.create(...)`。
   - `attach` 分支保留现有逻辑。
   - 两种分支都返回 `{"project": ..., **self.server.projects.payload()}`。
6. 新增 `do_PATCH`：
   - 解析 JSON body。
   - 只匹配 `/api/projects/{id}`。
   - 调用 `projects.update`。
   - 404 / 400 按 2.3 返回。
7. `do_DELETE` 解析查询参数：
   - `purge` 为 `1/true/yes` 时调用 `projects.purge`。
   - 返回里增加 `"purged": bool`。

**新增测试**

在 `tests/test_project_lifecycle.py` 增加 API 测试：

- `test_api_create_project_creates_directory`
- `test_api_create_rejects_non_empty_target`
- `test_api_rename_project`
- `test_api_relocate_project`
- `test_api_delete_without_purge_keeps_state`
- `test_api_delete_with_purge_removes_only_zgent`

复用 `test_modes_projects.py` 里的 `_start / _post_json / _get_json / _delete` 写法；`PATCH` 用 `urllib.request.Request(method="PATCH")`。

**验证**

```bash
python -m pytest tests/test_project_lifecycle.py -q
python -m pytest tests/test_modes_projects.py -q
```

**不做**

- 不改 `/api/projects/activate` 的现有语义。
- 不改项目状态按 `project` 查询参数分发的机制。

---

### Task 3：项目默认模式进入 Config

**修改文件**

- `zgent/config.py`

**实现**

1. `_SETTING_KEYS` 增加四个字段（见 2.2）。
2. `Config` 增加四个字段，默认值见 2.2。
3. `_coerce`：
   - `default_web` 加入布尔集合。
   - 其他三个保持字符串。
4. `for_project` 在“目标项目没有 settings.json”的分支里，补充：

```python
derived.default_effort = self.default_effort
derived.default_permission = self.default_permission
derived.default_run_mode = self.default_run_mode
derived.default_web = self.default_web
```

5. 旧 settings 文件没有这些字段时，使用 dataclass 默认值。

**新增测试**

新建 `tests/test_project_defaults.py`：

- `test_project_defaults_survive_settings_roundtrip`
- `test_for_project_inherits_defaults_when_target_has_none`
- `test_old_settings_file_without_defaults_uses_fallbacks`

**验证**

```bash
python -m pytest tests/test_project_defaults.py -q
python -m pytest tests/test_modes_projects.py -q
```

---

### Task 4：设置 API 与 modes/bootstrap 使用项目默认值

**修改文件**

- `zgent/server.py`

**实现**

1. `AppState.settings_payload()` 增加：

```python
"project": self.project.to_dict() if self.project else {},
"default_effort": config.default_effort,
"default_permission": config.default_permission,
"default_run_mode": config.default_run_mode,
"default_web": config.default_web,
```

2. `_save_settings`：
   - 读取四个 `default_*` 字段。
   - 用 `EFFORT_LEVELS / PERMISSION_MODES / RUN_MODES` 做严格校验；非法直接 400。
   - `default_web` 按布尔解析。
   - 构造 `Config(...)` 时把四个字段传进去。
3. `GET /api/modes`：
   - 保持现有选项列表不变。
   - `defaults` 改为：

```python
{
    "effort": state.config.default_effort,
    "permission": state.config.default_permission,
    "run_mode": state.config.default_run_mode,
    "web": state.config.default_web,
}
```

4. `ZgentServer.bootstrap()` 返回增加：

```python
"defaults": {
    "effort": state.config.default_effort,
    "permission": state.config.default_permission,
    "run_mode": state.config.default_run_mode,
    "web": state.config.default_web,
},
```

**新增测试**

在 `tests/test_project_defaults.py` 增加：

- `test_api_settings_persist_project_defaults`
- `test_api_settings_reject_invalid_default_effort`
- `test_modes_endpoint_uses_project_defaults`
- `test_bootstrap_contains_defaults`

**验证**

```bash
python -m pytest tests/test_project_defaults.py -q
python -m pytest tests/test_server_context_settings.py -q
```

---

### Task 5：前端默认模式按项目持久化

**修改文件**

- `zgent/web/app-core.js`
- `zgent/web/app-composer.js`
- `zgent/web/app-boot.js`

**实现**

1. `app-core.js` 增加：

```js
function modePrefKey(name, projectId) {
  return `zgent.${name}.${projectId || "default"}`;
}
```

2. `app-composer.js` 的 `loadModePrefs` 改为接受 `projectId`：

```js
function loadModePrefs(projectId) {
  const read = (name, fallback = "") => {
    try { return localStorage.getItem(modePrefKey(name, projectId)) || fallback; }
    catch (error) { return fallback; }
  };
  state.effort = read("effort");
  state.permission = read("permission");
  state.runMode = read("runMode");
  const web = read("web");
  state.web = web === "" ? null : web !== "off";
}
```

3. `setEffort / setPermission / setRunMode / setWeb` 改用 `modePrefKey(name, state.project)` 写入。

4. 新增：

```js
function applyModeDefaults(defaults) {
  defaults = defaults || {};
  state.effort = state.effort || defaults.effort || "medium";
  state.permission = state.permission || defaults.permission || "smart";
  state.runMode = state.runMode || defaults.run_mode || "act";
  if (state.web === null || state.web === undefined) state.web = defaults.web !== false;
  renderPickers();
}
```

5. `loadModes` 不再直接给 `state.effort/permission/runMode` 兜底；它只负责加载选项和 `state.modes.defaults`。兜底统一由 `applyModeDefaults` 做。

6. `app-boot.js`：
   - `boot()` 开头去掉 `loadModePrefs();`。
   - `applyBootstrap(data)` 在设置好 `state.project` 后调用：
     ```js
     loadModePrefs(state.project);
     applyModeDefaults(data.defaults || {});
     ```
   - 切换到项目时 `loadProject()` 最终也会走 `applyBootstrap`，所以项目默认值自动生效。

7. 避免加载时误写 `localStorage`：
   - 新增 `renderWeb()`，只更新联网按钮的 `aria-pressed` 和提示文案，不写存储。
   - `renderPickers()` 最后调用 `renderWeb()`，不要调用会写存储的 `setWeb()`。
   - `setWeb(enabled)` 负责更新状态、写 `localStorage`、再调用 `renderWeb()`。

**验证**

```bash
python -m pytest tests/test_web_assets.py -q
node --check zgent/web/app-core.js
node --check zgent/web/app-composer.js
node --check zgent/web/app-boot.js
```

没有 node 时只跑 Python 测试，并在汇报里说明。

**验收**

- 项目 A 设为 `high + plan + 关联网`，项目 B 设为 `low + act + 开联网`。
- 切换 A/B 后输入区显示各自的默认值。
- 刷新页面后仍保持。

---

### Task 6：项目创建 UI（新建目录 / 添加已有目录）

**修改文件**

- `zgent/web/index.html`
- `zgent/web/app-rail.js`
- `zgent/web/app-boot.js`
- `zgent/web/app.css`（只在必要时加少量样式，优先复用现有类）

**实现**

1. `index.html` 的 `projectAddPanel` 改为：

```html
<div class="project-add" id="projectAddPanel" hidden>
  <div class="seg" id="projectAddMode" role="group" aria-label="项目添加方式">
    <button type="button" data-add-mode="create" aria-pressed="true">新建目录</button>
    <button type="button" data-add-mode="attach" aria-pressed="false">已有目录</button>
  </div>
  <div id="projectCreateFields">
    <input class="project-input" id="projectParent" type="text" placeholder="父目录，如 D:\Projects" spellcheck="false">
    <input class="project-input" id="projectName" type="text" placeholder="项目名称" spellcheck="false">
  </div>
  <input class="project-input" id="projectPath" type="text" placeholder="项目目录，如 D:\SL\Zgent" spellcheck="false">
  <div class="project-add-row">
    <button class="btn primary" id="projectAddOk" type="button">添加</button>
    <button class="btn ghost" id="projectAddCancel" type="button">取消</button>
  </div>
</div>
```

2. `app-rail.js`：
   - 增加 `state.projectAddMode = "create"`（可放在 `app-core.js` 的 state 里）。
   - `addProject()` 按模式取值：
     - `create`：`{mode:"create", parent: $("projectParent").value.trim(), name: $("projectName").value.trim()}`
     - `attach`：`{mode:"attach", path: $("projectPath").value.trim()}`
   - 请求成功后的逻辑沿用现有：更新项目列表、隐藏面板、激活新项目。
   - 错误信息用 `toast` 显示后端返回的 `error`。

3. `app-boot.js`：
   - `projectAdd` 点击时默认聚焦当前模式的第一个输入框。
   - `projectAddMode` 点击切换：
     - `create` 显示 `projectCreateFields`，隐藏 `projectPath`；
     - `attach` 相反。
   - `projectParent` 和 `projectName` 的 Enter 也触发 `addProject`。

4. 样式：
   - 复用 `.seg`、`.project-input`、`.project-add-row`。
   - 如果输入框挤在一起，只加最小 `display:grid; gap:6px;`，不要改整体视觉。

**验证**

```bash
python -m pytest tests/test_web_assets.py -q
```

手工验收：在父目录 `D:\work` 下新建 `demo-p0`，确认 `D:\work\demo-p0\.zgent` 存在，左侧出现项目。

---

### Task 7：项目重命名、重新定位、清理运行时数据

**修改文件**

- `zgent/web/index.html`
- `zgent/web/app-rail.js`
- `zgent/web/app-boot.js`

**实现**

1. `renderProjects()` 每个项目增加操作按钮：

```html
<button class="project-remove" type="button" data-act="rename" title="重命名">...</button>
<button class="project-remove" type="button" data-act="relocate" title="重新定位">...</button>
<button class="project-remove" type="button" data-act="purge" title="清理运行时数据">...</button>
<button class="project-remove" type="button" data-act="remove" title="从列表移除">...</button>
```

按钮图标可以复用现有 SVG；不要引入图标库。

2. `app-boot.js` 的项目列表点击事件增加分支：

```js
const act = event.target.closest("[data-act]")?.dataset.act;
if (act === "rename") { startProjectRename(row, id); return; }
if (act === "relocate") { relocateProject(id); return; }
if (act === "purge") { purgeProject(id); return; }
if (act === "remove") { removeProject(id); return; }
```

3. `app-rail.js` 新增：

```js
async function renameProject(id, name)
async function relocateProject(id)
async function purgeProject(id)
```

- `renameProject`：`PATCH /api/projects/{id}`，body `{name}`；成功后更新 `state.projects`，如果当前项目则更新 `projectChip`。
- `relocateProject`：用 `window.prompt("新的项目目录", 当前路径)` 取新路径；空值取消；调用 `PATCH /api/projects/{id}`，body `{path}`；成功后刷新项目列表并 `loadProject()`。
- `purgeProject`：`window.confirm("只删除该项目的 .zgent 运行时数据，项目源码不会动。继续？")`；确认后 `DELETE /api/projects/{id}?purge=1`；如果删除的是当前项目，切到剩余第一个项目或提示没有项目。
- `startProjectRename`：复用会话重命名的内联输入模式，输入框替换 `.project-name`，Enter 保存，Esc 取消。

4. 后端已由 Task 2 提供 PATCH 和 purge，前端不再需要额外接口。

**验证**

```bash
python -m pytest tests/test_project_lifecycle.py -q
python -m pytest tests/test_web_assets.py -q
```

手工验收：

- 重命名后刷新仍生效。
- 重新定位后会话仍在（`.zgent` 已迁移）。
- 清理后项目源码还在，`.zgent` 消失。

---

### Task 8：设置页增加「项目」分区

**修改文件**

- `zgent/web/settings.html`
- `zgent/web/settings.js`
- `zgent/web/settings.css`（只在必要时加样式）

**实现**

1. 左侧导航增加：

```html
<a href="#project" data-section="project">
  <span class="nav-icon">...</span><span>项目</span>
</a>
```

放在「模型服务」之后。

2. 新增 panel：

```html
<section class="panel" id="project">
  <header class="panel-head">
    <div>
      <h2>项目</h2>
      <p>项目名与默认运行模式，按项目保存。</p>
    </div>
  </header>
  <div class="form-grid">
    <div class="field">
      <label for="projectName">项目名称</label>
      <input id="projectName" type="text" spellcheck="false">
    </div>
    <div class="field wide">
      <label>项目目录</label>
      <input id="projectPath" type="text" readonly>
      <p class="help">目录不可在设置页直接修改；用左栏项目的「重新定位」。</p>
    </div>
    <div class="field">
      <label for="defaultEffort">默认推理档位</label>
      <select id="defaultEffort"></select>
    </div>
    <div class="field">
      <label for="defaultPermission">默认权限模式</label>
      <select id="defaultPermission"></select>
    </div>
    <div class="field">
      <label for="defaultRunMode">默认运行模式</label>
      <select id="defaultRunMode"></select>
    </div>
    <div class="field wide">
      <label class="check-line" for="defaultWeb">
        <input id="defaultWeb" type="checkbox">
        <span>默认开启联网搜索与网页抓取</span>
      </label>
    </div>
  </div>
</section>
```

注意：现有设置页可能已经有一个 `projectPath` id？检查后避免重复 id；如果有冲突，改用 `projectPathValue`。

3. `settings.js`：
   - `formValues()` 增加四个默认字段。
   - `fillForm(data)` 增加四个字段填充。
   - `renderStatus(data)` 或 `fillForm` 里填充 `projectName`、`projectPath`。
   - 选项列表来自 `/api/modes`：
     - 在 `boot()` 里 `fetch("/api/modes?project=...")`，用返回的 `efforts / permissions / run_modes` 填充三个 `select`。
     - 每个选项的 `value` 用 `value`，文本用 `label`。
   - 保存时：
     1. 如果项目名变了，先 `PATCH /api/projects/{id}` 保存名字。
     2. 再 `POST /api/settings` 保存默认值和其他设置。
     3. 保存成功后清掉该项目的 `localStorage` 模式键：
        ```js
        ["effort", "permission", "runMode", "web"].forEach((name) => {
          localStorage.removeItem(`zgent.${name}.${currentProject()}`);
        });
        ```
   - 不要删除现有模型服务、运行参数、界面偏好、高级分区。

4. 设置页顶部 `projectLabel` 已经显示项目路径；保留。

**验证**

```bash
python -m pytest tests/test_web_assets.py -q
python -m pytest tests/test_server_context_settings.py -q
```

手工验收：修改项目默认值为 `high / plan / 关联网`，保存后回对话页，新会话的输入区显示对应值。

---

### Task 9（Phase B）：应用级 provider 库

> 等 Task 1-8 全部通过后再做。不要和前面任务混在一次提交里。

**目标**

把“模型服务”从每个项目一份，提升为“应用级服务库 + 项目选择”。

**数据文件**

`default_app_dir() / "settings.json"`：

```json
{
  "version": 1,
  "providers": [
    {
      "id": "p-lmstudio",
      "name": "LM Studio",
      "provider": "openai",
      "base_url": "http://localhost:1234/v1",
      "api_key": "lm-studio"
    }
  ],
  "default_provider_id": "p-lmstudio"
}
```

**Config**

新增：

```python
provider_id: str = ""
```

`_SETTING_KEYS` 增加 `"provider_id"`。

新增函数：

```python
def app_settings_path(app_dir: Path) -> Path
def read_app_settings(app_dir: Path) -> dict[str, Any]
def write_app_settings(app_dir: Path, data: dict[str, Any]) -> Path
def resolve_provider(app_dir: Path, provider_id: str) -> dict[str, Any] | None
```

`Config.for_project` / `from_env` 在 `provider_id` 非空时，用服务库里的 `base_url`、`api_key` 覆盖；项目自己的 `model` 仍然优先。

**API**

- `GET /api/providers`：返回脱敏后的服务列表和 `default_provider_id`。
- `POST /api/providers`：新增/更新服务；`api_key` 为空表示保持原值。
- `DELETE /api/providers/{id}`：删除服务，并清空所有引用该服务的项目 `provider_id`。
- `POST /api/settings` 接受 `provider_id`。

**设置页**

- 「模型服务」分区增加“我的服务”列表：选择、删除、把当前配置保存为服务。
- 选择某个服务后，项目保存 `provider_id`。
- 响应里只能返回 `api_key_hint`，不能返回明文。

**测试**

新建 `tests/test_app_providers.py`：

- `test_provider_crud_masks_keys`
- `test_project_uses_provider_profile`
- `test_delete_provider_clears_project_reference`

**验证**

```bash
python -m pytest tests/test_app_providers.py -q
python -m pytest tests/test_project_defaults.py -q
```

---

### Task 10（Phase C）：数据与日志统计

> 最后做。只读统计优先，清理功能必须二次确认。

**目标**

设置页能看到项目运行时数据占用，并能安全清理。

**后端**

`GET /api/data/stats?project=<id>`：

```json
{
  "sessions": {"count": 12, "bytes": 12345},
  "memory": {"count": 3, "bytes": 4567},
  "workspace": {"count": 8, "bytes": 7890},
  "tasks": {"count": 2, "bytes": 3456},
  "logs": {"path": "..."}
}
```

`POST /api/data/clean`：

```json
{"targets": ["sessions", "memory", "workspace", "tasks"], "confirm": true}
```

规则：

- 只允许清理 `.zgent/` 下的 `sessions / memory / workspace / tasks`。
- `confirm` 必须为 `true`，否则 400。
- 清理 `sessions` 时同时删除 `*.title`。
- 不删除 `settings.json`，不删除项目源码。

**设置页**

- 「数据与日志」分区显示四项大小。
- 每项一个“清理”按钮，点击后 `confirm`。
- 提供“打开数据目录”的提示文字（浏览器不能直接打开资源管理器时，只显示路径）。

**测试**

- 新建 `tests/test_data_management.py`。
- 只测试后端统计与清理，不测试浏览器行为。

---

## 4. 推荐执行顺序

1. Task 1 → Task 2：先把项目后端打通。
2. Task 3 → Task 4：再把项目默认值打通。
3. Task 5：前端默认值按项目生效。
4. Task 6 → Task 7：项目创建、改名、重定位、清理。
5. Task 8：设置页项目分区。
6. 跑全量测试。
7. 确认 P0 稳定后，再开 Task 9（Phase B）和 Task 10（Phase C）。

---

## 5. 单 Task 提示词模板

每次把下面这段和对应 Task 一起发给本地模型：

```text
请只执行 docs/p0-execution-plan.md 中的 Task <编号>。
先读取任务卡列出的源码文件，再按任务卡实现；只改任务卡列出的文件。
完成后运行任务卡里的验证命令，并按文档第 5 节的格式汇报。
不要继续下一个 Task，不要顺手重构，不要修改未列出的文件。
```

---

## 6. 每个 Task 的交付格式

本地模型每完成一个 Task，按下面格式汇报，不要写长篇解释：

```text
Task: <编号和名称>
状态: 通过 / 失败
修改文件:
- ...
新增测试:
- ...
执行命令:
- python -m pytest ... -q
结果:
- 通过 / 失败（失败时附失败测试名与断言差异）
未完成项:
- 无 / ...
```

如果失败，只修当前 Task 的问题，不要跳到下一个 Task。

---

## 7. 常见坑

1. `project_id_for` 是由路径计算出来的；改路径必须同步改 `project.id` 和 `active_id`。
2. 复制 `.zgent` 时不要复制 `.zgent/workspace` 里可能很大的临时文件？本轮允许整体复制；如果太大，后续再排除 `workspace`。
3. `DELETE ?purge=1` 不能删除项目根目录，只能删除 `.zgent`。
4. 设置页新增 `id` 时先确认没有重复；`test_web_assets.py` 会检查 JS 引用的 id 是否存在。
5. 改前端后如果浏览器仍显示旧样式，检查 `zgent/web/sw.js` 的缓存版本；只有确认是缓存问题时才改版本号。
6. 不要为了让测试通过而删除断言；断言是行为契约。
7. 不要改 `tests/` 里已有测试的预期来“适配”错误实现。
