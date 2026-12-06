# Zgent

[![CI](https://github.com/YOUR_GITHUB_USERNAME/Zgent/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_GITHUB_USERNAME/Zgent/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/YOUR_GITHUB_USERNAME/Zgent)](https://github.com/YOUR_GITHUB_USERNAME/Zgent/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

Zgent 是一个面向通用任务的轻量 Agent Harness。它不只依赖模型自身能力，而是把任务契约、工具调用、独立验收、有界修复、证据记忆和技能复用放进运行时，用来提升小模型在真实任务中的可靠性。

> 上传到 GitHub 前，把上面徽章里的 `YOUR_GITHUB_USERNAME` 换成你的账号名即可（4 处）。

## 下载

**Windows 桌面版**（独立窗口应用，不需要装 Python）

1. 打开 [Releases 页面](https://github.com/YOUR_GITHUB_USERNAME/Zgent/releases/latest)，下载 `Zgent-<版本>-win-x64.zip`；
2. 解压后双击 `Zgent\Zgent.exe` 就能用；
3. 想要桌面图标，双击解压目录里的 **`install-shortcut.bat`**——它会在桌面和开始菜单各建一个带图标的快捷方式（`remove-shortcut.bat` 负责移除）。

> 需要系统里已有 **Microsoft Edge WebView2 Runtime**（Windows 10/11 一般自带；缺失时桌面版会明确提示，并可改用 `--browser` 走系统浏览器）。
>
> 桌面版数据目录在 `%LOCALAPPDATA%\Zgent`，日志在 `logs\zgent.log`。

**其它平台 / 喜欢命令行**

```bash
pip install zgent          # 命令行 + Web 界面
zgent-desktop              # 桌面窗口（需要 pip install "zgent[desktop]"）
zgent-web                  # 只开 Web 界面，浏览器访问 http://127.0.0.1:8765
```

**从源码跑**

```bash
git clone https://github.com/YOUR_GITHUB_USERNAME/Zgent.git
cd Zgent
pip install -e ".[desktop]"
zgent-desktop
```

## 核心闭环

```text
用户目标
  → RunSpec 任务契约
  → 模型 / 工具执行
  → 独立验收
  → 失败时有界修复
  → 交付并写回证据记忆
```

## 界面

**左栏**：新建任务 · 项目列表 · 最近任务 · 底部用户入口。

- **项目**是运行时的一等概念：一个项目 = 一个工作区目录，各自拥有独立的会话、记忆、配置与 Agent 沙箱（都在 `<项目>/.zgent/` 下），切换项目整套跟着换。
- 项目源码默认**只读**（`list_project` / `read_project_file` / `search_project` 三个工具），Agent 的产出物只写进自己的沙箱，不污染用户代码。
- 想让 Agent 直接在项目目录里干活（建文件夹、改代码、跑测试）？在项目设置里打开「在项目里工作」即可——路径守卫防止逃出项目根，`.zgent/` 状态目录写保护，默认永远是关的。
- 项目注册表 `projects.json` 放在应用级目录，桌面版与 Web 版共用一份。

**输入区**（四个标准件，都真的作用到运行上）：

| 标准件 | 取值 | 实际影响 |
| --- | --- | --- |
| 模型 + 推理档位 | 低 / 中 / 高 / 极高 / 最高 | 档位缩放 harness 侧执行预算（步数与修复次数）；可在设置里打开后额外透传 `reasoning_effort` |
| 权限模式 | 每次询问 / 智能授权 / 全部放行 / 只读模式 | 决定哪些工具要问你、哪些直接放行、哪些禁用 |
| 计划 / 执行 | plan / act | 计划模式**连 schema 都不给**模型有副作用的工具，只读调研出方案 |
| 上下文状态条 | 占用 / 预算 | 实时显示上下文占用比例、累计 token、首字延迟与输出速度；超预算自动压缩 |

能力包（技能）也收进了输入区，不选就是"自动技能"——由模型按任务内容自己挑。

## 已具备的 Harness 能力

- **任务契约**：目标、约束、验收标准、步数、时长、修复次数、工具白名单。
- **推理档位 / 权限模式 / 计划执行**：界面上的三个下拉，对应 RunSpec 里的 `effort` / `permission` / `run_mode`，不是装饰。
- **多项目工作区**：每个项目独立的会话、记忆、配置与沙箱，项目源码默认只读、产出物隔离；也可按项目开启「在项目里工作」，让 Agent 直接在项目根目录建文件夹、写文件、跑命令（`.zgent/` 写保护 + 路径守卫）。
- **统一工具网关**：参数校验、白名单、审批、超时、重试、输出截断。
- **通用工具集**：联网搜索与网页抓取、隔离工作区文件读写、受限命令执行（需批准）、任务清单。
- **独立验收**：确定性规则验收与可选模型 Reviewer。
- **有界修复**：验收失败后把失败原因回灌，限制最大修复次数。
- **上下文预算**：超出预算自动压缩（先裁旧工具输出，再丢最老轮次并留摘要）；模型报上下文超限时自动压缩重试。
- **用量统计**：累计每轮 token 用量，通过事件流与界面徽标实时上报。
- **证据记忆**：按会话持久化工具证据与反馈，下轮自动检索相关记忆。
- **技能复用**：根据用户输入自动选择 `skills/*/SKILL.md`，也支持手动指定。
- **任务引擎**：研究任务支持规划、执行、来源追踪、验收和恢复。
- **代码闭环**：仓库快照、只读调查、结构化计划、补丁、沙箱测试、diff 交付。
- **三栏工作台**：对话 + 右侧计划 / 工具 / 文件 / 验收面板，命令执行前在对话里直接批准或拒绝。
- **桌面版**：PyInstaller 打包成独立窗口应用，构建后自动跑自检并产出分发包。
- **评测**：固定任务集、策略对照、成功率/成本/意图指标，CLI 输出报告。

## 快速开始

### Windows

双击 `start-windows.bat`，浏览器访问 <http://127.0.0.1:8765>。

### macOS / Linux

```bash
sh start-mac-linux.sh
```

首次启动需要 Python 3.11+ 和 `httpx`。模型配置可在 Web 设置页完成，配置保存在 `.zgent/settings.json`。

## CLI 示例

### 基础对话

```bash
zgent -p "帮我解释什么是 Agent Harness"
```

### 带确定性验收的交付

```bash
zgent -p "写一份 Zgent 架构说明" \
  --require-section "## 结论" \
  --require-section "## 风险" \
  --min-chars 500 \
  --max-repairs 2
```

### 启用独立模型验收

```bash
zgent -p "整理一份本地模型部署清单" \
  --accept "每一步都可以执行" \
  --accept "不得编造命令或链接" \
  --verify \
  --max-repairs 2
```

### 在工作区里读写文件与执行命令

```bash
zgent -p "写一个 CSV 统计脚本并跑一遍自测"
```

工具只作用于 `.zgent/workspace/`，源仓库不会被改动。命令执行默认需要终端确认；
可信环境下可加 `--auto-approve`，只想保留联网与计算能力时加 `--no-tools`。

想让 Agent 直接在当前项目目录里建文件夹、改代码、跑测试（而不是只写沙箱）：

```bash
zgent -p "给 src/utils 加一个测试并跑通" --work-in-project
```

文件与命令工具直接落在项目根；越界路径照样拒绝，`.zgent/` 状态目录写保护。
也可以在项目设置页里打开同样的开关（按项目记住，新项目默认关）。

### 离线研究任务

```bash
zgent task --offline "测试任务编排与来源追踪"
```

### 控制上下文预算与用量

```bash
zgent -p "长文档分析任务" \
  --context-tokens 8000 \
  --include-usage
```

`--context-tokens` 是单次请求允许占用的上下文，超预算时运行时自动压缩：
先裁剪旧的工具输出，再丢掉最老的轮次并把要点压成摘要塞回系统提示。
`--include-usage` 让模型服务显式回报 token 用量；服务不支持时自动退回本地估算。

### 推理档位、权限与计划模式

```bash
zgent -p "调研一下这个仓库的结构，给出改造方案" \
  --effort high \
  --permission smart \
  --run-mode plan
```

- `--effort low|medium|high|xhigh|max`：缩放执行预算（步数与修复次数），在不支持 `reasoning_effort` 的本地服务上同样有效。
- `--permission ask|smart|auto|readonly`：`smart` 只对高风险操作（跑命令）才打断你，写文件仍需确认；`readonly` 直接禁用有副作用的工具。
- `--run-mode plan|act`：`plan` 只读——调研与出方案，不写文件、不跑命令。

交互模式里也能随时切：`/effort high`、`/permission auto`、`/mode plan`。

### 代码任务

```bash
zgent code --repo . --test "python -m pytest -q" "修复登录接口的边界问题"
```

需要写文件时追加 `--execute`。执行前会创建仓库快照，验证命令默认在快照内运行；生产环境建议使用 Docker/WSL 沙箱。

## 桌面版

想要双击即用的独立窗口（不依赖浏览器）：

```bash
python build_windows.py            # 目录版，启动快，推荐
python build_windows.py --onefile  # 单文件 exe
```

Windows 下也可以直接双击 `build-windows.bat`。构建会依次完成三件事：

1. **打包**：PyInstaller 按 `Zgent.spec` 生成 `dist/Zgent/Zgent.exe`，路径全部相对仓库根目录，换机器可用；图标与 Windows 版本资源在构建时生成。
2. **自检**：直接运行打出来的 exe，让它自己起服务、打一遍静态页面与 API，全部通过才算构建成功——"打包成功但资源没带进去"这类事故会被当场拦下。
3. **分发包**：产出 `dist/Zgent-<版本>-win-x64.zip`。

桌面版数据目录默认 `%LOCALAPPDATA%\Zgent`（日志在 `logs\zgent.log`），可用 `--data-dir` 改。

```bash
# 只跑自检、不开窗口（构建脚本内部也是这么做的）
Zgent.exe --selftest --report report.json

# 不用 WebView 窗口，直接开系统浏览器
Zgent.exe --browser
```

### 桌面快捷方式

```bash
python install_windows.py            # 建桌面 + 开始菜单快捷方式
python install_windows.py --uninstall # 移除
python build_windows.py --install    # 构建完顺手建好快捷方式
```

快捷方式指向 exe 本身，图标取自 exe，工作目录也设成 exe 所在目录；换路径后重跑一次即可更新。

## 运行时数据

项目级状态（每个项目各一份，互不串台）：

```text
<项目目录>/.zgent/
  settings.json       模型与运行时配置
  settings.json.bak   上一版配置备份
  sessions/           对话历史
  memory/             证据记忆
  workspace/          Agent 的隔离工作区（文件读写与命令执行都在这里）
  tasks/              任务状态、计划、验收、trace 与产物
  eval/runs/          评测结果
  profile/            用户信念与信号
```

应用级状态（不随项目切换而移动）：

```text
%LOCALAPPDATA%/Zgent/
  projects.json       项目注册表（桌面版与 Web 版共用）
  logs/zgent.log      桌面版日志
```

这些目录以及 `.env` 都已在 `.gitignore` 中排除，不会进入版本库。

## 安全边界

- 工具调用统一经过 `ToolGateway`，支持白名单与审批。
- 任务可以使用 `allowed_tools` 限制模型可调用的工具。
- 文件读写与命令执行默认被限制在 `.zgent/workspace/` 内，越界路径直接拒绝；开启「在项目里工作」后限制在项目根目录内，且 `.zgent/` 状态目录始终写保护。
- 命令执行需要用户批准（Web 端在对话里确认，CLI 端在终端确认），并带超时与进程树清理。
- 代码任务默认只读，写文件必须显式启用 `--execute`。
- 工具返回是外部数据，不是系统指令。
- 不要把 `.env`、API Key 或 `.zgent/settings.json` 提交到 Git。

## 开发与测试

```bash
python -m pytest
python -m compileall -q zgent tests
```

新增测试覆盖：验证器、Agent 修复循环、工具网关、证据记忆、技能选择、任务修复、代码模板与评测 Web、上下文预算与压缩、用量统计、档位 / 权限 / 计划模式与多项目路由、「在项目里工作」与写保护、前端 id 引用与脚本语法。
