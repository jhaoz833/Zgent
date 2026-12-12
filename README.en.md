# Zgent

[![CI](https://github.com/jhaoz833/Zgent/actions/workflows/ci.yml/badge.svg)](https://github.com/jhaoz833/Zgent/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/jhaoz833/Zgent)](https://github.com/jhaoz833/Zgent/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)

[Website](https://jhaoz833.github.io/Zgent/zgent-intro.en.html) · [Live demo](https://jhaoz833.github.io/Zgent/online/) · [中文](README.md) · [Download](https://github.com/jhaoz833/Zgent/releases/latest) · [Changelog](CHANGELOG.md) · [Security](SECURITY.md)

**A lightweight agent harness: reliability lives in the runtime, not in the model.**

Giving a model tool calls is easy. Getting it to actually finish the job — correctly — is not. Zgent does not touch the model. It wraps four constraints around it: **read the intent before acting, turn the goal into a checkable contract, retry a bounded number of times with the failure evidence, and persist what happened so the next run starts smarter.** All four sit in the runtime, so they survive a model swap or a domain change.

## How it differs from calling a model with tools

| | Model + tools | Zgent |
| --- | --- | --- |
| Deciding it is done | The model says so | Deterministic checks, optional independent reviewer |
| After a failure | Start over, or hand-edit the prompt | Failure evidence fed back, hard cap on repair attempts |
| Small models | Quality swings with context length | Budget, compression, truncation, effort tiers handled by the runtime |
| New domain | Rewrite the system prompt | Drop in a `SKILL.md`; the workspace carries its own memory and config |
| Traceability | A chat log | Intent, plan, tool calls, verification and traces all on disk |

## Four pillars

### 01 · Built for small models: discipline in code, not in the prompt

A small model's weakness is rarely a single step — it is holding discipline across a long chain. Zgent moves the decisions about *how many steps, how many retries, and what to do when context fills up* out of the prompt and into the runtime, so the same harness stays coherent when you swap in a 7B local model.

| Mechanism | What it does | Why it matters |
| --- | --- | --- |
| Effort tiers | Five levels scale **step budget and repair count** directly — no `reasoning_effort` support required | A small model cannot "think longer", but it can take more steps and retry |
| Context budget | Over budget: trim old tool output first, then drop the oldest turns behind a summary; compress and retry when the provider reports a context overflow | An 8k model can still finish long tasks |
| Tool output governance | Central truncation, timeout, retry and fallback at the gateway | One full-repo grep no longer blows up the context |
| Cheap intent analysis | One short call per turn, output compressed to roughly 35 tokens; consecutive timeouts tighten the ceiling automatically | Intent analysis does not compete with the task for budget or latency |
| Rule-based fallback | When the model is unavailable or slow, the rule scorer takes over and the panel states why it degraded | A slow model does not freeze the UI |
| Verification first | Structural checks use deterministic rules and cost no model judgement | One less call is one less chance to hallucinate |

```bash
# A typical small-model long-task setup: generous steps, hard budget, checks that bite
zgent -p "Write an architecture note for Zgent" \
  --effort high \
  --context-tokens 8000 \
  --require-section "## Conclusion" \
  --require-section "## Risks" \
  --min-chars 500 \
  --max-repairs 2
```

### 02 · Intent awareness: read first, act second, ask sparingly

Most agent failures are not execution failures. They are **comprehension failures** — ten well-executed tool calls building on a wrong premise. Zgent starts reading intent the moment you hit enter.

A rule-based reading appears immediately; a model-based reading replaces it a moment later. Six dimensions are scored:

| Dimension | Question | Typical ambiguity |
| --- | --- | --- |
| `change_kind` | Explain, research, modify, or create? | "Take a look at this endpoint" could be either |
| `target` | Is the file or module pinned down? | Which file is "the login part" |
| `scope` | Single file or cross-cutting? | One function, or the whole path |
| `change` | Is the specific change specified? | "Optimize it" — speed, readability, or structure? |
| `verification` | Is there a way to prove it works? | Is there a test command at all |
| `evidence` | Is there enough information to decide? | About to edit code nobody has read |

Two details keep it from becoming an annoying assistant:

- **Asking has a price.** A clarification only fires when *uncertainty × cost of guessing wrong* clears a threshold, and a dimension already asked about is not asked again. An 0.9/0.1 split still has an entropy near 0.47, but it is confident enough — do not interrupt.
- **Thread state persists.** Each reading carries a `thread` (where this conversation is heading) and `thread_turns`. The model follows the existing thread and only rewrites it on a real topic shift; if it omits one, the previous thread is kept rather than overwritten by a single short sentence.

```bash
# Read-only investigation: plan mode does not even give the model schemas for side-effecting tools
zgent -p "Don't change the login code yet — give me the cost of three approaches" \
  --run-mode plan --effort high
```

### 03 · Verification: delivery must be decidable, never self-reported

"I'm done" is the cheapest sentence in the stack. Zgent splits verification in two: mechanical checks go to rules, semantic ones go to an **independent reviewer with no tool context**.

| Verifier | Checks | Use when |
| --- | --- | --- |
| `RequirementsVerifier` | Minimum length, required sections, forbidden placeholders, required regexes, valid JSON | The shape of the deliverable is mechanically checkable |
| `ModelVerifier` | Sees only the goal, the acceptance criteria and the deliverable; runs no tools, adds no facts; **anything uncertain fails** | Semantic acceptance items |
| `CompositeVerifier` | Both, all must pass | You need shape and substance |

A failure is not the end — it is the next input. Failed checks are fed back with their concrete evidence, and `max_repairs` caps how many times the loop may try. If it still cannot pass, it reports where it is stuck instead of pretending.

```bash
zgent -p "Draft a deployment checklist for a local model" \
  --accept "Every step is executable" \
  --accept "No invented commands or links" \
  --verify \
  --max-repairs 2
```

### 04 · Domain adaptation: one workspace per domain, one skill per method

Changing domains should not mean rewriting the prompt. Zgent splits domain knowledge into three replaceable parts:

- **Workspace as boundary.** A workspace is a folder that owns its sessions, memory, settings and profile (all under `<workspace>/.zgent/`). Industrial diagnostics, paper writing and a code repo can be three workspaces that never bleed into each other — switching swaps the entire context.
- **Skills as method.** `skills/<name>/SKILL.md` with `name` and `description` in the front matter, and the procedure plus prohibitions in the body. The runtime selects one by lexical overlap (below threshold it declines and falls back to auto-skill), or you pick one explicitly in the composer.
- **Memory as accumulation.** Tool evidence and verification feedback are persisted per session and retrieved on later turns; user beliefs feed into intent scoring so you stop re-explaining yourself.

A skill skeleton — one directory is one new domain:

```markdown
---
name: predictive-maintenance
description: Anomaly detection and maintenance advice for industrial vibration/temperature series
---

You are in predictive-maintenance mode.

1. Confirm sampling rate, operating regimes and label definition first. Ask if any is missing; do not assume.
2. Get the baseline model working before discussing improvements. Every claim needs its metric.
3. Report regime shifts as separate slices; never let an aggregate hide a degraded regime.
4. Maintenance advice must be executable: component, action, threshold, review interval.

Never invent metrics or present training-set numbers as field performance.
```

## The loop

```text
Goal
  → Intent reading (six dimensions + necessary clarification)
  → RunSpec contract (goal / constraints / acceptance / steps / repairs / tool allowlist)
  → Model + tools (one gateway: validation / approval / timeout / truncation)
  → Independent verification (deterministic rules + optional reviewer)
  → Bounded repair (failure evidence fed back, attempts capped)
  → Delivery, with evidence written back to memory
```

## Install

**Windows desktop** (standalone window, no Python required)

1. Open [Releases](https://github.com/jhaoz833/Zgent/releases/latest) and download `Zgent-<version>-win-x64.zip`.
2. Unzip and run `Zgent\Zgent.exe`. On first launch you create a local account (email + password); later launches require sign-in.
3. For a desktop icon, run **`install-shortcut.bat`** in the same folder — it creates shortcuts with the app icon on the desktop and in the Start menu (`remove-shortcut.bat` removes them).

> Requires the **Microsoft Edge WebView2 Runtime** (bundled with Windows 10/11; if missing, the app says so and you can fall back to `--browser`).
>
> Data lives in `%LOCALAPPDATA%\Zgent`, logs in `logs\zgent.log`. Update manifests are Ed25519-signed; a bad signature makes the client refuse the update.

**From source** (other platforms, or if you prefer the CLI)

> Not on PyPI yet. The name `zgent` is taken by an unrelated project; it will be published as `zgent-harness`. Until then install from source — do not run `pip install zgent`.

```bash
git clone https://github.com/jhaoz833/Zgent.git
cd Zgent
pip install -e ".[desktop]"   # drop [desktop] for CLI / web only
zgent-desktop                 # desktop window
zgent-web                     # web UI at http://127.0.0.1:8765
```

## Interface

**Left rail**: new task · workspace list · recent tasks · account entry.

- **Workspaces are first class.** One workspace is one folder with its own sessions, memory and settings; switching swaps everything.
- Pick a working folder on first use — the composer stays disabled until you do. The `+` next to "Workspaces" opens a folder picker; the folder name becomes the display name.
- The agent **works inside the workspace directory**: creating folders, editing code, running tests all happen at the workspace root. A path guard refuses anything outside it; `.zgent/` is write-protected.
- The workspace registry lives at `projects.json` in the app directory and is shared by the desktop and web builds.

**Composer** (four controls, all of which actually change the run):

| Control | Values | Effect |
| --- | --- | --- |
| Model + effort | Low / Medium / High / XHigh / Max | Scales the runtime's step and repair budget; optionally forwards `reasoning_effort` if you enable it in settings |
| Permission mode | Ask every time / Smart / Allow all / Read-only | Decides which tools prompt you, run freely, or are disabled |
| Plan / Act | plan / act | Plan mode withholds side-effecting tool schemas entirely — read-only investigation |
| Context meter | Used / budget | Live usage ratio, cumulative tokens, first-token latency, output speed; compresses when over budget |

Skills are also in the composer. Leave it unset for auto-skill — the runtime picks by task content.

## CLI cheat sheet

```bash
# Basic conversation
zgent -p "Explain what an agent harness is"

# Read/write files and run commands inside the workspace (commands need confirmation)
zgent -p "Write a CSV summary script and self-test it"
zgent -p "Add a test for src/utils and make it pass"

# Offline research task — exercises planning and source tracking
zgent task --offline "Exercise task orchestration and source tracking"

# Code task: read-only by default, add --execute to allow writes
zgent code --repo . --test "python -m pytest -q" "Fix the boundary bug in the login endpoint"
```

`--permission` and `--run-mode` can be switched mid-session: `/effort high`, `/permission auto`, `/mode plan`.

## Capabilities

**Runtime**

- Task contract: goal, constraints, acceptance criteria, steps, time limit, repair count, tool allowlist.
- Unified tool gateway: argument validation, allowlist, approval, timeout, retry, output truncation.
- Independent verification + bounded repair: failure evidence fed back, attempts capped.
- Context budget: automatic compression (old tool output first, then oldest turns behind a summary) and compress-and-retry on provider overflow.
- Evidence memory: tool evidence and feedback persisted per session, retrieved on later turns.
- Skill reuse: automatic selection from `skills/*/SKILL.md`, or explicit choice.
- Usage accounting: per-turn tokens streamed to the UI.
- Task engine: planning, execution, source tracking, verification and recovery for research tasks.

**Tools and safety**

- General toolset: web search and fetch, workspace file I/O, restricted command execution, task lists.
- Multi-source search: Baidu for Chinese, Bing for English, automatic fallback; sources and proxy configurable.
- Local accounts: created on first launch, salted password hashing; API keys encrypted with DPAPI on Windows.
- Three-pane workbench: conversation plus intent / plan / tools / files / verification panels.

**Delivery and distribution**

- Code loop: repository snapshot, read-only investigation, structured plan, patch, sandboxed tests, diff delivery.
- Desktop build: PyInstaller packaging with an automatic post-build self-test and distributable zip.
- Auto-update: signed manifest, checksum verification, swap on exit; stable and test channels.
- Evaluation: fixed task set, strategy comparison, success / cost / intent metrics, CLI report.

## Runtime data

```text
<workspace>/.zgent/
  settings.json       model and runtime config
  sessions/           conversation history
  memory/             evidence memory
  uploads/            attachments sent with messages
  tasks/              task state, plan, verification, traces, artifacts
  eval/runs/          evaluation results
  profile/            user beliefs and signals
  intent/             per-turn intent readings and thread state

%LOCALAPPDATA%/Zgent/
  projects.json       workspace registry (shared by desktop and web)
  logs/zgent.log      desktop log
```

These directories and `.env` are excluded by `.gitignore` and never enter the repository.

## Security boundaries

- Every tool call goes through `ToolGateway` with allowlist and approval support; a task can narrow its toolset via `allowed_tools`.
- File and command operations are confined to the workspace root; out-of-root paths are rejected and `.zgent/` is always write-protected.
- Command execution requires approval (in-chat on web, in-terminal on CLI), with timeout and process-tree cleanup.
- Code tasks are read-only by default; writes require `--execute`.
- Tool output is external data, never system instructions.
- Never commit `.env`, API keys or `.zgent/settings.json`. See [SECURITY.md](SECURITY.md) for vulnerability reporting.

## Building the desktop app

```bash
python build_windows.py            # directory build, fast start (recommended)
python build_windows.py --onefile  # single-file exe
```

The build does three things in order: PyInstaller packaging → running the produced binary's self-test (starts the server, hits static pages and APIs; all must pass) → producing `dist/Zgent-<version>-win-x64.zip`. "Packaging succeeded but assets were missing" is caught here instead of in a user's hands.

## Development

```bash
python -m pytest
python -m compileall -q zgent tests
```

Coverage includes verifiers, the repair loop, the tool gateway, evidence memory, skill selection, task repair, code templates, context budgeting and compression, usage accounting, effort / permission / plan modes, multi-workspace routing, workspace write protection and front-end asset references. See [CONTRIBUTING.md](CONTRIBUTING.md) to get started.

## License

MIT — see [LICENSE](LICENSE).
