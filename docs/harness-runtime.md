# Zgent Harness 运行时说明

## 1. 设计目标

Zgent 的运行时目标不是让模型独自完成所有推理，而是把可靠性放进系统：

1. 用 `RunSpec` 明确任务契约与预算。
2. 用 `ToolGateway` 统一工具执行策略。
3. 用独立 `Verifier` 检查交付，而不是只依赖模型自评。
4. 用有界修复处理失败，避免无限重试。
5. 用证据记忆和技能复用降低对长上下文的依赖。

## 2. 通用 Agent 循环

```text
RunSpec
  ↓
技能选择 / 证据召回
  ↓
system prompt + session messages
  ↓
上下文预算裁剪（超预算则压缩历史 + 回灌摘要）
  ↓
Provider.stream
  ├─ text_delta
  └─ tool_calls
       ↓
ToolGateway.invoke_call
       ↓
tool_result → session + EvidenceStore
  ↓
无工具调用时进入验收
  ├─ 通过：verified = true
  └─ 失败：feedback → session → 再次调用模型
```

最大步数、最大时长和最大修复次数分别由 `RunSpec.max_steps`、`max_seconds`、`max_repairs` 控制。

## 3. 任务契约

`zgent/contracts.py` 定义：

- `RunSpec`：目标、约束、验收标准、预算、工具白名单、输出格式。
- `VerificationSpec`：确定性验收要求。

示例：

```python
spec = RunSpec(
    goal="输出部署清单",
    acceptance=["命令可执行", "不得编造链接"],
    max_steps=8,
    max_seconds=180,
    max_repairs=2,
    allowed_tools=["web_search", "fetch"],
    verification=VerificationSpec(
        min_chars=300,
        required_sections=["## 结论", "## 步骤"],
        forbidden_markers=["TODO", "待补充"],
    ),
)
```

## 4. 工具体系统

`ToolGateway` 负责：

- 工具是否存在；
- 是否在任务白名单；
- 参数是否完整、类型是否正确；
- 是否需要审批；
- 单次调用超时；
- 失败重试；
- 输出截断。

业务代码应优先通过网关调用工具，而不是直接执行工具函数。

## 5. 验收与修复

验收器实现 `Verifier` 协议：

```python
async def verify(text: str, context: dict) -> list[CheckResult]
```

内置两类：

- `RequirementsVerifier`：确定性检查，稳定、低成本。
- `ModelVerifier`：独立 Reviewer 调用，适合自然语言验收标准。

多个验收器可通过 `CompositeVerifier` 组合。验收失败时，只有失败项会回灌给模型，并受 `max_repairs` 限制。

## 6. 证据记忆

`EvidenceStore` 按会话写入 `.zgent/memory/<session_id>.jsonl`。

每条证据包含：

- `text`：证据正文；
- `source`：工具名或来源；
- `kind`：`tool`、`feedback`、`verified_answer` 等；
- `tags`：检索标签；
- `metadata`：工具调用 ID 等附加信息。

检索使用轻量中英文词面匹配，不依赖向量数据库。当前实现适合单会话、中小规模记忆；跨会话全局检索和语义检索是后续扩展点。

## 7. 技能选择

`skills/*/SKILL.md` 使用 front matter 描述技能。`select_skill` 根据名称、描述和正文与用户输入的词面重叠打分，低置信度时不强制选择。

手动指定技能优先于自动选择。

## 7.1 上下文预算与压缩

长任务最容易死在这里：会话每轮全量重发，历史一长就撑爆上下文。
`zgent/context.py` 负责把这件事收口。

**估算**：`estimate_tokens` 不依赖具体 tokenizer，中日韩字符按 1.5 字 / token、
其余按 4 字符 / token 估，宁可高估。

**整轮保留**：历史按"轮"切分——一条 user 消息开启一轮，其后的 assistant / tool
都算这一轮。裁剪点只落在轮与轮之间，因为把 assistant 的 `tool_calls` 和它对应的
`tool` 结果切散，OpenAI 兼容接口会直接报
`tool message without preceding assistant tool_calls`。

**压缩顺序**：

1. 旧轮次里的工具输出先被截断（`tool_output_limit`，最新一轮给 3 倍额度）；
2. 还是超预算，就从最老的轮次开始整轮丢弃；
3. 被丢弃的历史交给摘要器压成要点，塞回 system prompt。

**摘要**：`ModelSummarizer` 用同一个模型压缩历史；摘要失败或不可用时退回
`deterministic_summary`（抽取每条消息的一行要点）。摘要失败不阻断运行——
上下文必须永远收得回来。摘要是**增量**的：已经摘要过的前缀不会每步重摘要。

**兜底重试**：模型服务返回上下文超限错误时（`context length`、`maximum context`
等标记），运行时自动把预算砍半、压缩历史后**重试一次**；再失败才报错。

配置：

| 位置 | 字段 | 默认 | 说明 |
| --- | --- | --- | --- |
| 设置页「运行参数」 | `context_tokens` | 12000 | 单次请求的上下文预算（token） |
| CLI | `--context-tokens` | 12000 | 同上，单次覆盖 |
| 设置页「运行参数」 | `include_usage` | false | 是否显式向服务请求 usage |
| CLI | `--include-usage` | — | 同上 |

事件：`context_compacted`（`dropped_messages` / `dropped_tokens` / `kept_tokens` /
`truncated_outputs` / `summary_chars`），压缩原因可用 `reason` 字段区分。

## 7.2 用量统计

`Chunk` 携带 `usage`，`OpenAICompatProvider` 从流式帧里解析各家五花八门的
usage 字段并归一成 `prompt_tokens` / `completion_tokens` / `total_tokens`。

不少本地服务不认 `stream_options.include_usage`（会直接 400），所以默认**不发**
这个参数，只在服务主动回报时使用；服务沉默时按本地估算补上，并把
`estimated` 标记为 true。

事件：`usage`（每轮累计）与 `turn_end.usage`（本轮汇总）。
Web 端顶部徽标实时显示，服务端按会话累计在 `AppState.usage`。

## 7.3 推理档位、权限模式、计划 / 执行

界面输入区上的三个下拉，对应 `RunSpec` 的三个字段，由 `zgent/modes.py` 统一语义：

| 控件 | RunSpec 字段 | 取值 | 实际影响 |
| --- | --- | --- | --- |
| 推理档位 | `effort` | low / medium / high / xhigh / max | 按 `EFFORT_BUDGET`（0.5×–3×）缩放 `max_steps` 与 `max_repairs` |
| 权限模式 | `permission` | ask / smart / auto / readonly | 网关是否要打断用户、是否禁用有副作用的工具 |
| 计划 / 执行 | `run_mode` | plan / act | plan 模式下只给模型只读工具 |

**档位为什么在 harness 侧也生效**：很多 OpenAI 兼容服务不认 `reasoning_effort`，
直接透传会 400。所以档位先作用在 harness 自己的执行预算上——这一点在任何服务上
都有效。用户显式打开 `send_reasoning_effort` 之后，档位才会额外映射成
`reasoning_effort`（low/medium/high）发给模型服务。

**计划模式是双保险**：一是在 schema 层就不把有副作用的工具给模型看（不给它看，
它就不会先写文件再问能不能写），二是在网关层把 `read_only` 打开，直接禁用
`write_file` / `edit_file` / `run_command`。

**权限模式**由 `ToolGateway.needs_approval` 判定：`smart` 只对 `risk == "high"`
（跑命令）打断用户，中风险的写操作仍然要确认；`readonly` 直接禁用所有有副作用
的工具，连问都不问。

## 7.4 项目（工作区）

一个项目 = 一个工作区目录。运行时按项目分发状态：

```text
<项目目录>/.zgent/          会话、记忆、配置、Agent 沙箱
应用级目录/projects.json     项目注册表（不随项目切换而移动）
```

`zgent/projects.py` 负责注册表（增删改存、稳定 id、缺失标记），
`zgent/server.py` 的 `ProjectManager` 负责按项目建立独立的 `AppState`。
所有 HTTP 路由都按 `?project=<id>` 或请求体里的 `project` 字段分发到对应项目，
审批也挂在发起它的那套状态上。

**项目源码只读**：Agent 通过 `list_project` / `read_project_file` /
`search_project` 读项目源码，但写文件与命令执行仍然只落在
`<项目>/.zgent/workspace/`——不会污染用户的代码仓库。

## 8. 任务引擎

`TaskEngine` 在通用 Agent 之外提供持久化任务状态：

```text
created → planning → running → verifying → succeeded
                         ↘ repairing ↗
                         ↘ failed
```

每次验收结果写入 `verification_history`，每个执行步骤写入 `evidence`，任务目录保存 `task.json`、`trace.jsonl` 和交付物。

## 9. 代码任务

`CodeTaskEngine` 在任务引擎上增加：

- 仓库快照；
- 只读调查；
- 结构化修改计划；
- 精确补丁；
- 写入白名单；
- 沙箱验证；
- diff 与测试输出交付。

## 10. 桌面版与打包

`zgent/desktop.py` 是桌面入口：起一个本地 HTTP 服务，用系统 WebView（Windows 上
是 Edge WebView2）承载现有 Web 界面。

```bash
python build_windows.py            # 目录版
python build_windows.py --onefile  # 单文件 exe
```

`Zgent.spec` 里所有路径都相对 `SPECPATH` 解析，图标与 Windows 版本资源在构建
时生成，仓库里不需要预置任何二进制文件。

**自检**是这套流水线里最关键的一环：`Zgent.exe --selftest --report out.json`
会启动本地服务、打一遍静态页面与 API、把结果写进报告再退出，**不弹窗口**。
构建脚本据此判定成败——"打包成功但静态资源没带进去"这类事故会被当场拦下。

桌面端数据目录默认 `%LOCALAPPDATA%\Zgent`（macOS / Linux 对应标准位置），
首次启动会把内置能力包复制过去，并尽量沿用源码版的 `settings.json`；
运行日志写在 `logs\zgent.log`。

## 11. 测试入口

```bash
python -m pytest
python -m compileall -q zgent tests
```

核心回归测试位于：

- `tests/test_agent_runtime.py`
- `tests/test_verification.py`
- `tests/test_memory_skills.py`
- `tests/test_task_repair.py`
- `tests/test_gateway.py`
- `tests/test_code_template.py`
- `tests/test_context_budget.py`（上下文预算与压缩）
- `tests/test_usage_and_compaction.py`（用量统计与超限重试）
- `tests/test_modes_projects.py`（档位 / 权限 / 计划模式与多项目路由）
- `tests/test_web_assets.py`（前端 id 引用与脚本语法）
- `tests/test_desktop_packaging.py`（桌面自检与打包产物）
