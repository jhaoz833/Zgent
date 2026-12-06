# 更新日志

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [0.5.0] — 未发布

### 新增

- **在项目里工作**：新增 `work_in_project` 设置（默认关，按项目手动开启）。
  开启后 Agent 不再只写 `.zgent/workspace/` 沙箱，而是直接在项目根目录里
  建文件夹、读写文件、跑命令——参考主流 harness 的做法，但保留两条底线：
  - 路径守卫防止逃出项目根，越界直接拒绝；
  - `.zgent/` 状态目录（会话 / 记忆 / 配置）写保护，Agent 改不坏自己的运行时。
- **`create_directory` 工具**：在项目（或沙箱）里创建多级文件夹，幂等，
  权限策略与 `write_file` 同级（medium / 有副作用），只读模式与计划模式照常拦截。
- 设置页新增「允许 Agent 直接在项目目录里工作」开关；开启后顶部工作区标签与
  右侧文件面板跟随项目根目录。CLI 新增 `--work-in-project`。
- 新项目不会自动继承别的项目的开启状态——`for_project` 派生配置时该开关
  始终回到默认关闭，保持「不污染仓库」的默认体验。

## [0.4.0] — 2026-12-05

### 新增

- **项目工作区**：一个项目 = 一个工作区目录，各自拥有独立的会话、记忆、配置与
  Agent 沙箱（都在 `<项目>/.zgent/` 下），切换项目整套跟着换。新增
  `zgent/projects.py`（项目注册表 `projects.json`，放应用级目录，桌面版与 Web 版
  共用）、`GET/POST/DELETE /api/projects*`、`GET /api/modes`。
- **项目只读工具**：`list_project` / `read_project_file` / `search_project`——
  Agent 可以读项目源码，但产出物仍只写进自己的沙箱，不污染用户代码仓库。
- **推理档位 / 权限模式 / 计划执行**：新增 `zgent/modes.py` 作为这三个下拉的唯一
  语义来源（`EFFORT_*` / `PERMISSION_*` / `RUN_MODE_*`）。
  - 档位同时缩放 harness 侧执行预算（步数与修复次数），可在设置里显式打开后额外
    透传 `reasoning_effort`（`send_reasoning_effort`）；
  - 权限模式决定哪些工具要问人（`ask` / `smart` / `auto` / `readonly`）；
  - 计划模式**连 schema 都不给**模型有副作用的工具，只读调研出方案。
  - CLI 同步新增 `--effort` / `--permission` / `--run-mode`，交互模式可用
    `/effort`、`/permission`、`/mode` 随时切换。
- **界面重构**：左栏改为「新建任务 + 项目列表 + 最近任务 + 底部用户入口」；
  输入区补齐四个标准件——模型与推理档位、权限模式、计划/执行、上下文状态条
  （占用比例、累计 token、首字延迟与输出速度）。能力包选择也收进了输入区。

### 修复

- 档位 / 权限 / 模式此前没有进入 `RunSpec`，界面上的选择实际不生效（预算没缩放、
  计划模式没拦住写工具）。
- 切换项目时配置被 `Config.from_env` 重新派生，丢失运行时设置（例如离线 mock
  模式会变回真实模型服务）。
- 桌面版自检用临时目录时，会把临时目录写进用户真实的项目注册表。
- Service Worker 缓存优先导致改完前端刷新仍看到旧样式；改为 css/js 网络优先。

### 其它

- 设置项 `reasoning_effort` 更名为 `send_reasoning_effort`，避免与档位混淆。
- `usage` 事件补充上下文占用（`context_tokens` / `context_budget`）。

## [0.3.0] — 2026-12-05

### 新增

- **桌面快捷方式**：新增 `install_windows.py` / `install-shortcut.ps1` / `install-shortcut.bat`，
  在桌面和开始菜单创建带图标的快捷方式（`remove-shortcut.bat` 移除）；
  `build_windows.py --install` 可在构建后一步到位，分发包里也自带这两个脚本，
  下载者解压双击即可，无需命令行。
- **上下文预算与压缩**：新增 `zgent/context.py`。单次请求超出预算时自动压缩——
  先裁剪旧的工具输出，再整轮丢掉最老的历史并把要点压成摘要塞回 system prompt。
  模型返回上下文超限错误时自动压缩并重试一次。设置项 `context_tokens`、
  CLI 参数 `--context-tokens`。
- **用量统计**：`Chunk` 携带 usage，Provider 解析各家服务五花八门的 usage 字段并
  归一化；服务不回报时按本地估算补上并标记 `estimated`。新增 `usage` 与
  `context_compacted` 事件，Web 端顶部新增用量徽标。设置项 `include_usage`、
  CLI 参数 `--include-usage`。
- **桌面打包链路**：`Zgent.spec` 改为可移植（基于 `SPECPATH`），图标与 Windows
  版本资源在构建时生成；新增 `Zgent.exe --selftest` 自检模式（不弹窗口，跑一遍
  静态页、API 与 WebView 运行时）；`build_windows.py` 串起「打包 → 自检 → 分发 zip」。
- **CI / Release**：新增 GitHub Actions（每次推送跑测试，打 `v*` 标签自动构建并
  发布 Release）。

### 修复

- 桌面版产物因 `collect_all('webview')` 拖入 PyQt5 / MKL / numpy 等依赖而膨胀到
  1077 MB，改为只保留 Edge Chromium 后端后降到 40 MB。
- `Zgent.spec` 中写死的绝对路径导致换机器无法构建。
- 设置页的「最大输出 Token」从未传到模型（`make_provider` 漏传 `max_tokens`）。
- 摘要会被反复追加进 system prompt，多步之后把提示词自己撑爆。
- Provider 不回报 usage 时，事件流里完全没有用量。

### 其它

- 版本号统一到 `zgent.__version__`（0.1.0 → 0.3.0）。
- wheel 现在打包内置能力包（`zgent/_bundled/skills`），`pip install` 后也能用。
- 新增 MIT LICENSE。

## [0.2.0]

- 任务契约、工具网关、独立验收、有界修复、证据记忆、技能复用。
- 研究任务引擎、代码任务闭环、三栏工作台、评测框架。
