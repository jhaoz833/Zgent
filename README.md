# Zgent

[![CI](https://github.com/jhaoz833/Zgent/actions/workflows/ci.yml/badge.svg)](https://github.com/jhaoz833/Zgent/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/jhaoz833/Zgent)](https://github.com/jhaoz833/Zgent/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

[官网](https://jhaoz833.github.io/Zgent/) · [English](README.en.md) · [下载](https://github.com/jhaoz833/Zgent/releases/latest) · [更新日志](CHANGELOG.md) · [安全策略](SECURITY.md)

**轻量 Agent Harness：把「可靠交付」从模型能力里拆出来，放进运行时。**

小模型接上工具调用并不难，难的是把活干完、并且干对。Zgent 不去改模型，而是在模型外面加四层约束：**先读懂你要什么，把任务写成可判定的契约，失败后带着证据有限次重试，最后把过程沉淀成下次能用的记忆**。四层都在运行时里，换模型、换领域都跟着走。

## 和「直接调模型 + 工具」有什么不同

| | 裸模型 + 工具调用 | Zgent |
| --- | --- | --- |
| 判断是否做完 | 模型自己说完成了 | 确定性规则判定，可选独立 Reviewer |
| 失败之后 | 重开一轮，或者人肉改提示词 | 失败原因回灌，修复次数有硬上限 |
| 小模型表现 | 随上下文长度剧烈波动 | 预算、压缩、截断、档位全部在运行时兜底 |
| 换一个领域 | 重写系统提示词 | 放一个 `SKILL.md`，工作区自带记忆与配置 |
| 过程可追溯 | 只剩聊天记录 | 意图 / 计划 / 工具 / 验收 / trace 全部落盘 |

## 四个支柱

### 01 · 小模型适配：把纪律写进代码，而不是提示词

小模型的短板从来不是单步能力，而是在长链条里保持纪律。Zgent 把「该走几步、该试几次、上下文满了怎么办」这些决定从提示词搬进了运行时，所以同一套 harness 换成一个 7B 本地模型也不会立刻散架。

| 机制 | 具体做法 | 解决什么 |
| --- | --- | --- |
| 推理档位 | 低 / 中 / 高 / 极高 / 最高，直接缩放**步数与修复次数**，不依赖模型支持 `reasoning_effort` | 小模型不会「想更久」，但可以「多走几步、多试几次」 |
| 上下文预算 | 超预算先裁旧工具输出，再丢最老轮次并保留摘要；模型报上下文超限时自动压缩重试 | 8k 窗口的小模型也能跑长任务 |
| 工具输出治理 | 网关层统一截断、超时、重试、失败降级 | 一次全量 grep 就打爆上下文的事不会发生 |
| 意图轻量化 | 模型版意图单轮一次短调用，输出压到约 35 token；连续超时自动收紧上限 | 意图分析不抢主任务的预算与延迟 |
| 规则兜底 | 模型不可用或超时时降级为规则版，界面照常出结果并注明原因 | 慢模型不拖垮整个界面 |
| 验收前置 | 结构性检查用确定性规则，不消耗模型判断 | 少一次调用，就少一次幻觉机会 |

```bash
# 小模型跑长任务的典型组合：给足步数、卡死预算、验收兜底
zgent -p "写一份 Zgent 架构说明" \
  --effort high \
  --context-tokens 8000 \
  --require-section "## 结论" \
  --require-section "## 风险" \
  --min-chars 500 \
  --max-repairs 2
```

### 02 · 意图感知：先读懂，再动手，不乱问

大多数 Agent 的失败不在执行，而在**一开始就理解偏了**，然后用十步工具调用把一个错误前提做得很精致。Zgent 在你敲完回车的那一刻就开始读意图。

输入后立即显示规则版意图，模型版分析随后覆盖面板。读数覆盖六个维度：

| 维度 | 判断什么 | 典型歧义 |
| --- | --- | --- |
| `change_kind` | 是解释、调研、修改还是新建 | 「帮我看看这个接口」可能是解释，也可能是改 |
| `target` | 目标文件 / 模块是否已经明确 | 「登录那块」到底指哪个文件 |
| `scope` | 单文件还是跨文件 | 改一个函数，还是要动整条链路 |
| `change` | 具体改法是否已经指定 | 「优化一下」是性能、可读性还是结构 |
| `verification` | 验证方式是否已知 | 有没有测试命令能证明改对了 |
| `evidence` | 手上的信息够不够下判断 | 还没读代码就想改 |

两个设计细节决定了它「不乱问」：

- **追问要算账**：只有「不确定度 × 猜错代价」超过阈值才打断你，问过的维度不再重复问。0.9 / 0.1 的分布熵仍然接近 0.47，但已经足够自信，不该再打扰用户。
- **主线跨轮累积**：每轮读数额外带 `thread`（这段对话在往哪走）与 `thread_turns`，模型顺着已有主线写，只有话题真的转向才改写；模型没给主线时沿用上一轮，绝不用本轮短句顶替。

```bash
# 只读调研：plan 模式连有副作用工具的 schema 都不给模型
zgent -p "登录那块先别改，给我三个改法各自的代价" --run-mode plan --effort high
```

### 03 · 验收：交付必须可判定，不靠模型自评

「我做完了」是最不值钱的一句话。Zgent 把验收拆成两类，能判定的交给规则，判不了的交给一个**没有工具上下文的独立 Reviewer**：

| 验收器 | 检查内容 | 适用场景 |
| --- | --- | --- |
| `RequirementsVerifier` | 最小字数、必需章节、禁用占位词、正则命中、JSON 结构合法 | 交付物形态可机械判定 |
| `ModelVerifier` | 只读目标 + 验收标准 + 交付物，不执行工具、不补充事实；**不确定一律判失败** | 语义类验收项 |
| `CompositeVerifier` | 上面两类组合，任何一项失败即整体失败 | 既要格式又要内容 |

失败不是终点，是下一轮的输入：失败项连同具体依据一起回灌给模型，`max_repairs` 卡死最多修几次。修不动就如实报告卡在哪，而不是假装通过。

```bash
zgent -p "整理一份本地模型部署清单" \
  --accept "每一步都可以执行" \
  --accept "不得编造命令或链接" \
  --verify \
  --max-repairs 2
```

### 04 · 领域适配：一个工作区 = 一个领域，一个技能包 = 一套做法

换领域不该意味着重写一遍提示词。Zgent 把领域知识拆成三个可替换的部件：

- **工作区即边界**：一个工作区就是一个文件夹，独占自己的会话、记忆、配置与画像（都在 `<工作区>/.zgent/`）。工业设备诊断、论文写作、代码仓库可以是三个工作区，互不串台，切换时整套跟着换。
- **技能包即做法**：`skills/<name>/SKILL.md`，front matter 写 `name` 与 `description`，正文写做法与禁止项。运行时按词面重叠自动挑选（低于阈值就不选，交给「自动技能」），也能在输入区手动指定。
- **记忆即沉淀**：工具证据与验收反馈按会话落盘，下一轮检索相关记忆；用户信念进入意图打分，减少重复解释。

技能包骨架长这样，加一个目录就是一种新领域：

```markdown
---
name: predictive-maintenance
description: 工业设备振动/温度时序的异常判定与维护建议
---

你现在处于「预测性维护」模式。

1. 先确认采样频率、工况区间与标签口径，缺一项就问，不要假设。
2. 基线模型先跑通，再谈改进；每个结论都要给出对应的评估指标。
3. 变工况要单独切片报告，不允许用总体指标掩盖某一工况的退化。
4. 维护建议必须可执行：部件、动作、判定阈值、复查周期。

禁止：不编造指标、不把训练集指标当线上表现。
```

## 核心闭环

```text
用户目标
  → 意图感知（六维读数 + 必要追问）
  → RunSpec 任务契约（目标 / 约束 / 验收 / 步数 / 修复次数 / 工具白名单）
  → 模型 + 工具执行（统一网关：校验 / 审批 / 超时 / 截断）
  → 独立验收（确定性规则 + 可选 Reviewer）
  → 失败时有界修复（失败原因回灌，次数封顶）
  → 交付并写回证据记忆
```

## 下载

**Windows 桌面版**（独立窗口应用，不需要装 Python）

1. 打开 [Releases](https://github.com/jhaoz833/Zgent/releases/latest)，下载 `Zgent-<版本>-win-x64.zip`；
2. 解压后双击 `Zgent\Zgent.exe`；首次启动创建一个本地账户（邮箱 + 密码），之后每次打开需要登录；
3. 想要桌面图标，双击解压目录里的 **`install-shortcut.bat`**，它会在桌面和开始菜单各建一个带图标的快捷方式（`remove-shortcut.bat` 负责移除）。

> 需要系统里有 **Microsoft Edge WebView2 Runtime**（Windows 10/11 一般自带；缺失时桌面版会明确提示，也可改用 `--browser` 走系统浏览器）。
>
> 数据目录在 `%LOCALAPPDATA%\Zgent`，日志在 `logs\zgent.log`。更新清单带 Ed25519 签名，签名不符客户端会直接拒绝更新。

**从源码安装**（其它平台 / 命令行）

> 暂未发布到 PyPI。`zgent` 这个名字在 PyPI 上已被无关项目占用，后续会以 `zgent-harness` 发布——在那之前请从源码安装，不要执行 `pip install zgent`。

```bash
git clone https://github.com/jhaoz833/Zgent.git
cd Zgent
pip install -e ".[desktop]"   # 只要命令行 / Web 界面时可以去掉 [desktop]
zgent-desktop                 # 桌面窗口
zgent-web                     # 只开 Web 界面，浏览器访问 http://127.0.0.1:8765
```

## 界面

**左栏**：新建任务 · 工作区列表 · 最近任务 · 底部用户入口。

- **工作区是一等概念**：一个工作区 = 一个文件夹，各有独立的会话、记忆与配置，切换工作区整套跟着换。
- 首次使用先选工作文件夹，选中前输入框不可用；点「工作区」右上角的 + 打开文件夹选择器，文件夹名自动作为显示名。
- Agent **直接在工作区目录里工作**：建文件夹、改代码、跑测试都发生在工作区根；路径守卫防止逃出工作区根，`.zgent/` 写保护。
- 工作区注册表 `projects.json` 放在应用级目录，桌面版与 Web 版共用一份。

**输入区**（四个标准件，都真的作用到运行上）：

| 标准件 | 取值 | 实际影响 |
| --- | --- | --- |
| 模型 + 推理档位 | 低 / 中 / 高 / 极高 / 最高 | 缩放 harness 侧执行预算（步数与修复次数）；可在设置里打开后额外透传 `reasoning_effort` |
| 权限模式 | 每次询问 / 智能授权 / 全部放行 / 只读模式 | 决定哪些工具要问你、哪些直接放行、哪些禁用 |
| 计划 / 执行 | plan / act | 计划模式**连 schema 都不给**模型有副作用的工具，只读调研出方案 |
| 上下文状态条 | 占用 / 预算 | 实时显示占用比例、累计 token、首字延迟与输出速度；超预算自动压缩 |

能力包（技能）也收在输入区，不选就是「自动技能」，由运行时按任务内容挑选。

## 灵感实验室（Z·LAB）

左栏「灵感实验室」进入 `/lab`：参考浮岛 fudao 灵感实验室、为 Zgent 的娱乐与创作设计场景重做的独立页。
闭环是 **灵感入册 → Agent 原型 → 上架漫游**。

- **三个玩法**：银河漫游（Canvas 微缩银河：拖拽旋转视角、滚轮缩放、点行星读故事并采一份灵感）、
  星海垂钓（抛竿与时机收线，六种灵感鱼各自带回一句创作种子）、流星许愿（把念头写给流星）。
- **灵感账本**跟着工作区走：`<工作区>/.zgent/lab/inspirations.json`。未选工作区时玩法照常可玩，只是不能入册。
- **交给 Zgent**：账本里的一键交接会把灵感预填进输入区并切到 `creative-lab` 技能包，按 Enter 即发。
  `creative-lab`（`skills/creative-lab/SKILL.md`）要求 Agent 写成 `lab/<名字>.html` 单文件、零外部依赖的原型，
  写好 `<title>` 与 `<meta name="description">`，交付前逐条自检。
- **原型展台**自动扫描 `<工作区>/lab/*.html`，新原型不用注册就上架，点开在沙箱 iframe 里直接试玩。
- **上架浮岛（`fudao.play/1` 上岛包）**：原型卡点「上架浮岛 ↗」→ 弹窗自动填充标题/玩法/配色并跑 6 项上岛校验
  （单文件 · 零外链 · `<title>` · `description` · 至少一个交互 · ≤ 300 KB）→ 生成并下载 `<slug>-fudao-play.zip`
  （`manifest.json` + `entry.html` + 自动 `cover.svg` + `README.md`）。解压到浮岛仓库 `community-plays/` 提 PR，
  CI 复检合并部署后即可在 `/lab/plays/<slug>` 上线；改编他人作品时保留「改编自（`remix_of`）」字段。
  对应技能包 `publish-fudao`；导出前还会在服务端再校验一遍，不通过返回 400 + 逐项结果。
- **从浮岛导入（二创）**：原型展台右上角「从浮岛导入 ↗」→ 读取浮岛已上架的岛民作品清单，粘贴作品链接 / slug，
  或直接点列表里的「导入并改编」。服务端只按 slug 拉取作品 HTML（`ZGENT_FUDAO_BASE` 可改浮岛地址），
  复检 `sha256` 与 6 项上岛校验后写入 `<工作区>/lab/<slug>.html`（重名用 `<slug>-remix.html`）、
  记入 `.zgent/lab/imports.json` 并新增一条 `source=fudao` 的灵感；随后回工作台预填改编提示（`creative-lab`）。
  浮岛作品页的「用 Zgent 改一改」会直达 `/lab?import=<slug>` 自动完成同样流程；导入的原型卡显示「改编自浮岛《…》」，
  再次上架会自动带上 `remix_of` 与原作者署名。
- 接口：`GET /api/lab/state`、`POST /api/lab/inspirations`、`DELETE /api/lab/inspirations/<id>`、
  `GET /api/lab/export/draft?path=lab/<file>.html`、`POST /api/lab/export`（返回 zip）、
  `GET /api/lab/community`（浮岛作品清单）、`POST /api/lab/import`（导入并复检）；
  页面与脚本：`zgent/web/lab.html`、`lab.css`、`lab.js`、`lab-galaxy.js`；清单与校验：`zgent/plays.py`、`zgent/community.py`。

## CLI 速查

```bash
# 基础对话
zgent -p "帮我解释什么是 Agent Harness"

# 在工作区里读写文件、执行命令（命令默认需要确认）
zgent -p "写一个 CSV 统计脚本并跑一遍自测"
zgent -p "给 src/utils 加一个测试并跑通"

# 离线研究任务，验证编排与来源追踪
zgent task --offline "测试任务编排与来源追踪"

# 代码任务：默认只读，写文件需显式 --execute
zgent code --repo . --test "python -m pytest -q" "修复登录接口的边界问题"
```

`--permission` 与 `--run-mode` 在交互模式里也能随时切：`/effort high`、`/permission auto`、`/mode plan`。

## 能力清单

**运行时**

- 任务契约：目标、约束、验收标准、步数、时长、修复次数、工具白名单。
- 统一工具网关：参数校验、白名单、审批、超时、重试、输出截断。
- 独立验收 + 有界修复：失败原因回灌，修复次数封顶。
- 上下文预算：自动压缩（先裁旧工具输出，再丢最老轮次并留摘要），模型报超限时压缩重试。
- 证据记忆：按会话持久化工具证据与反馈，下轮自动检索。
- 技能复用：按输入自动选择 `skills/*/SKILL.md`，也支持手动指定。
- 用量统计：每轮 token 通过事件流与界面徽标实时上报。
- 任务引擎：研究任务支持规划、执行、来源追踪、验收与恢复。

**工具与安全**

- 通用工具集：联网搜索与网页抓取、工作区文件读写、受限命令执行、任务清单。
- 多源搜索：中文优先百度、英文优先 Bing，失败自动降级；搜索源与代理可配置。
- 本地账户：首次启动创建本机账户，密码加盐哈希；Windows 下 API Key 用 DPAPI 加密。
- 三栏工作台：对话 + 右侧意图 / 计划 / 工具 / 文件 / 验收面板。

**交付与分发**

- 代码闭环：仓库快照、只读调查、结构化计划、补丁、沙箱测试、diff 交付。
- 桌面版：PyInstaller 打包，构建后自动跑自检并产出分发包。
- 自动更新：校验签名、下载比对、退出后替换，支持稳定 / 测试渠道。
- 评测：固定任务集、策略对照、成功率 / 成本 / 意图指标，CLI 输出报告。

## 运行时数据

```text
<工作区>/.zgent/
  settings.json       模型与运行时配置
  sessions/           对话历史
  memory/             证据记忆
  uploads/            用户随消息上传的附件
  tasks/              任务状态、计划、验收、trace 与产物
  eval/runs/          评测结果
  profile/            用户信念与信号
  intent/             每轮意图读数与主线
  lab/inspirations.json  灵感实验室的灵感账本（Z·LAB）

<工作区>/lab/*.html   Agent 按 creative-lab 写出的单文件原型（灵感实验室展台）

%LOCALAPPDATA%/Zgent/
  projects.json       工作区注册表（桌面版与 Web 版共用）
  logs/zgent.log      桌面版日志
```

这些目录与 `.env` 都在 `.gitignore` 中排除，不会进入版本库。

## 安全边界

- 工具调用统一经过 `ToolGateway`，支持白名单与审批；任务可用 `allowed_tools` 收窄可调用范围。
- 文件读写与命令执行限制在工作区根内，越界路径直接拒绝；`.zgent/` 状态目录始终写保护。
- 命令执行需要用户批准（Web 端在对话里确认，CLI 端在终端确认），带超时与进程树清理。
- 代码任务默认只读，写文件必须显式启用 `--execute`。
- 工具返回是外部数据，不是系统指令。
- 不要把 `.env`、API Key 或 `.zgent/settings.json` 提交到 Git。漏洞报告流程见 [SECURITY.md](SECURITY.md)。

## 桌面版构建

```bash
python build_windows.py            # 目录版，启动快，推荐
python build_windows.py --onefile  # 单文件 exe
```

构建依次完成三件事：PyInstaller 打包 → 直接运行产物自检（起服务、打静态页与 API，全通过才算成功）→ 产出 `dist/Zgent-<版本>-win-x64.zip`。「打包成功但资源没带进去」会被当场拦下。

## 开发模式：免打包实时预览

改 UI 不用每次打包。源码运行直接读取 `zgent/web/`；配合开发模式连手动刷新都省了：

```bash
start-web-dev.bat          # Windows 双击，等价于下一行
python -m zgent.devrun     # 或 pip 安装后的 zgent-dev；默认 http://127.0.0.1:8765
```

| 你改了什么 | 会发生什么 |
| --- | --- |
| `zgent/web/` 下的 HTML / CSS / JS | 约 1 秒内当前页面自动刷新（不重启服务，会话不断） |
| `zgent/**/*.py`、`skills/*/SKILL.md` | 服务自动重启到同一端口，页面随后自动刷新 |

浏览器右下角出现 `DEV · 保存即刷新` 徽标即处于开发模式。热更新只在 `--dev` 下生效（HTML 响应临时注入
`/__dev/reload.js`，源码文件不改动）；发布运行时 `/__dev/*` 一律 404。数据目录与桌面版共用一份
（`%LOCALAPPDATA%/Zgent`），工作区与账号不用重配。只想测试前端、不要自动重启时，用
`python -m zgent.server --dev --no-open` 即可。打包版 `Zgent.exe` 仍使用随包资源，只在发布时重新构建。

### 手机 / 平板访问（同一 Wi-Fi）

`zgent-web` 默认只监听 `127.0.0.1`，手机/平板打不开是正常的。要让同一 Wi-Fi 下的设备用浏览器访问：

```bash
start-web-lan.bat                       # 等价于 python -m zgent.devrun --lan（开发模式 + 局域网）
python -m zgent.server --lan --port 8765   # 只开 Web 服务、不自动重启
```

启动后会打印 `http://<本机局域网IP>:8765`，在手机/平板浏览器里打开并用本地账户登录即可。
安全约定：非本机监听**必须先有本地账户**（没有账户会直接拒绝启动）；注册、选择/新建工作文件夹仍在电脑上完成
（手机端只能浏览已登记工作区）；开机首次可能会弹 Windows 防火墙，勾选「专用网络」放行 Python 即可。
开发模式的自动刷新只在电脑本机生效，手机/平板页面手动刷新；PWA「安装到桌面」需要 HTTPS，局域网 HTTP 下只用浏览器
访问即可。

## 开发与测试

```bash
python -m pytest
python -m compileall -q zgent tests
```

测试覆盖：验收器、修复循环、工具网关、证据记忆、技能选择、任务修复、代码模板、上下文预算与压缩、用量统计、档位 / 权限 / 计划模式与多工作区路由、工作区写保护、前端资源引用。贡献方式见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可

MIT。见 [LICENSE](LICENSE)。
