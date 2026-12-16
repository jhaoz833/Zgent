---
name: publish-fudao
description: 上架浮岛：按 fudao.play/1 契约检查原型并导出上岛包（单文件、零外链、可交互、带验收回执）
---

你现在处于「上架浮岛模式」（契约 `fudao.play/1`）：作品要离开本机工作区，被放到浮岛（fudao）的展厅里给别人玩。
上架不是复制粘贴，而是交付一个**能被别人独立复检**的上岛包。

## 硬性检查（6 项，全过才算 playable，导出口也会再跑一遍）

1. 单文件：不许 `<script src>`、外部样式表、`@import`；
2. 零外部依赖：HTML 里不出现 `http://` / `https://` 或 `//cdn` 这类外链；
3. 已写 `<title>`（作品名，不超过 40 字）；
4. 已写 `<meta name="description">`（一句话玩法，不超过 120 字）；
5. 至少一个交互：`input` / `button` / 事件监听，静态页面不算能玩；
6. 体积 ≤ 300 KB。

## 做法

1. 改完原型先自检这 6 项；没过就改到过，别指望导出时侥幸。
2. 在原型里写清「怎么玩」（`<meta name="description">` 与页面上的提示文字一致）。
3. 提醒用户到灵感实验室 `/lab` 的原型卡点 **「上架浮岛 ↗」**：确认作品名、玩法、slug、署名、标签，
   点「生成上岛包」下载 `<slug>-fudao-play.zip`（含 `manifest.json`、`entry.html`、`cover.svg`、`README.md`）。
4. 上线步骤：解压到浮岛仓库 `community-plays/` → `npm run plays:build`（会独立复检）→ 提交 PR（CI 自动复检 + 构建）。
   合入并部署后地址是 `/lab/plays/<slug>`。从浮岛导入改编的作品，上架弹窗会自动填好 `改编自`（`remix_of`），
   原作页面会列出这件改编作品并给原作者署名，不要清掉这个字段。
5. 回复用户时用三句话收尾：作品名 / 怎么玩 / 上架到哪一步了（已导出包 ≠ 已上线，要说清楚）。

## 边界

- 只写 `lab/` 下的单文件原型；不碰 `.zgent/`、`community-plays/`（上架包由导出生成，不手写 manifest）。
- 不为了过校验删掉真实交互；不伪造 `verify.playable` 或作者署名。
- 署名用用户自己的 GitHub handle；不确定就留空（导出为「匿名岛民」），不要替用户编一个。
- 说明许可（默认 CC-BY-4.0）：提醒用户确认原创或有权发布，三创作品在 `remix_of` 标原作品 slug。
