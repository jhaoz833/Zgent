# 发布流程

Zgent 用 **Git 标签驱动**的发布：打一个 `v*` 标签，GitHub Actions 自动构建并把
产物挂到 Release 上。

## 一次性准备

1. **建仓库并推上去**

   ```bash
   git remote add origin https://github.com/jhaoz833/Zgent.git
   git add -A
   git commit -m "feat: 0.3.0 上下文预算、用量统计与桌面打包链路"
   git push -u origin master
   ```

2. **改 README 里的占位符**

   README 顶部徽章与「下载」一节的链接已经指向 `jhaoz833/Zgent`；换账号时同步替换
   （全文 4 处），否则徽章图和下载链接会指向别人的仓库。

3. **确认仓库设置**

   - Settings → Pages / Actions → 默认权限读即可（Release 流水线会自动申请
     `contents: write`，需要的是默认的 `GITHUB_TOKEN` 权限，私有仓库要确认
     Actions 允许写入）。
   - 想同时发到 PyPI，见下面「发到 PyPI」。

## 发一个版本

```bash
# 1. 改版本号（三处要一致）
#    zgent/__init__.py 的 __version__
#    pyproject.toml 的 version
#    CHANGELOG.md 新增 ## [<版本>] — <日期> 段落（会直接作为 Release 说明）
# 2. 提交
git add -A && git commit -m "release: v0.3.0"
# 3. 打标签并推送
git tag v0.3.0
git push origin master --tags
```

推送标签后 `release.yml` 会自动跑：

| Job | 产出 |
| --- | --- |
| `desktop-windows` | `Zgent-<版本>-win-x64-setup.exe`（安装包）+ `Zgent-<版本>-win-x64.zip` + `latest.json`（PyInstaller 打包 + **自检通过**才产出） |
| `sign-manifest` | `latest.json.sig`（Ed25519 签名，用环境 `release-signing` 里的私钥） |
| `sdist-wheel` | 构建 sdist / wheel，校验打包元数据（**不挂到 Release**，PyPI 尚未启用） |
| `publish` | 只把安装包、zip、`latest.json`、`latest.json.sig` 挂到 Release，并清掉旧版本遗留的其他资产 |
| `verify-release` | 回下载 Release 上的 `latest.json` / `.sig`，用客户端同款逻辑验签 |

构建会自动生成四个文件：

- `dist/Zgent-<版本>-win-x64-setup.exe`：Inno Setup 安装包，普通用户的下载入口；
- `dist/latest.json`：更新清单（版本、下载地址、SHA256、`key_id`），随 Release 一起上传；
- `latest.json.sig`：清单签名（流水线里由 `sign-manifest` 产出，必须和清单放在同一个 Release）；
- `dist/Zgent/update.default.json`：默认更新源，已打进 zip。用户第一次启动就会从
  `https://github.com/jhaoz833/Zgent/releases/latest/download/latest.json` 检查更新。

流水线会**先按标签同步版本号**再构建，所以打标签前忘了改 `__init__.py` 也不会出错。
Release 说明取自 `CHANGELOG.md` 里 `## [<版本>]` 那一段；打标签前把该段落写好，
否则说明里只剩一条提交链接。

发布完去 <https://github.com/jhaoz833/Zgent/releases> 确认安装包、zip、`latest.json` 都能下载即可。
`latest.json` 必须和 zip 放在同一个 Release 里，否则客户端检查更新会失败。
Release 资产只保留四样：安装包 `*-setup.exe`、Windows zip、`latest.json`、`latest.json.sig`；
后三个是自动更新用的，不要删，也不要让别的文件混进来（发布流水线会自动清掉多余资产）。

## 更新清单签名（一次性准备）

客户端只接受带 Ed25519 签名的清单：打包版缺少 `latest.json.sig`、签名不对或用了
未知密钥，都会直接拒绝更新。签名密钥只在本地生成一次：

```bash
# 口令至少 12 位；私钥写到 .keys/（已被 .gitignore 忽略）
python scripts/gen_update_key.py --install-public --key-id zgent-2026
```

脚本会打印一段 base64（加密后的整份私钥 PEM），把它和口令存成 GitHub secrets：

| 位置 | 名称 | 内容 |
| --- | --- | --- |
| Settings → Environments → `release-signing` | `UPDATE_SIGNING_KEY` | 脚本打印的 base64 私钥 |
| 同上 | `UPDATE_SIGNING_KEY_PASSPHRASE` | 生成密钥时输入的口令 |

然后提交 `zgent/update_keys.py`（只有公钥和 `ACTIVE_KEY_ID`，可以公开）并重新打包。
私钥、口令永远不要提交或发给别人。

发布时 `sign-manifest` job 会：

1. 校验 `latest.json` 的版本与标签一致、`schema=2`、有 `key_id`、SHA256 与 zip 一致；
2. 用 secret 里的私钥签 `latest.json` 的**原始字节**，产出 `latest.json.sig`；
3. 用 `zgent/update_keys.py` 的公钥自检（公钥没配或与私钥不匹配就失败）；
4. 把 `.sig` 一并挂到 Release，最后由 `verify-release` 回下载真实资产再验一次。

**线上已有、还没有 `.sig` 的旧版本**，可以本地补签后上传：

```bash
python scripts/sign_update_manifest.py latest.json --key-file .keys/zgent-2026.private.pem
gh release upload v0.4.1 latest.json.sig --clobber
```

补签必须用当初发布的那个 `latest.json` 原文件：客户端逐字节验签，重新生成一份
（哪怕内容一样、只是格式不同）签名就对不上。

源码调试时可以设置 `ZGENT_UPDATE_ALLOW_UNSIGNED=1` 跳过验签；打包后的客户端不认
这个开关，永远要求签名。

## 本地先验一遍

不想等 CI 的话，本地跑同一条链路：

```bash
python build_windows.py --clean   # 打包 + 自检 + 产出 zip
python -m pytest                  # 全量测试
```

自检失败会让构建以非零码退出——这是有意的：宁可不发版，也不要发一个一启动就崩的包。

## 安装包怎么做的（Inno Setup）

`Zgent-<版本>-win-x64-setup.exe` 由 [Inno Setup](https://jrsoftware.org/isinfo.php) 6.6+ 编译，
脚本是 `installer/zgent.iss`，向导美术（164x314 与 55x58 的深色位图）在 `installer/assets/`：

```bash
python scripts/make_installer_art.py     # 只有换视觉时才需要跑，产物已提交
python build_windows.py --installer      # 打包 + 自检 + zip + latest.json + setup.exe
```

本机没装 Inno Setup 时 `--installer` 只打印一行提示，不影响其它产物；
CI 里用 `choco install innosetup` 现装，`ISCC.exe` 默认在
`C:\Program Files (x86)\Inno Setup 6`（`build_windows.py` 会自己去这几个位置找）。

改脚本前先看这几个刻意的选择：

| 设置 | 值 | 原因 |
| --- | --- | --- |
| `PrivilegesRequired` | `lowest` | 装到 `%LOCALAPPDATA%\Programs\Zgent`；自动更新要原地替换整个程序目录，Program Files 不可写会让更新失败 |
| `DefaultDirName` | `{autopf}\Zgent` | 仍然可以在向导里改目录，但默认不弹 UAC |
| `WizardStyle` | `modern dark` | 与桌面端深色界面同一套视觉 |
| `MinVersion` | `10.0.17763` | 依赖 WebView2，Win7/8 上装上也跑不起来 |
| 语言 | 中文 + 英文 | 官方 Inno 不自带中文，`installer/languages/ChineseSimplified.isl` 随仓库分发 |

安装包和自更新是配套的：更新时 `zgent/updater.py` 会把整个程序目录换掉，所以脚本会把旧目录
里的 `unins000.*` 搬进新目录（否则「卸载 Zgent」会指向已消失的文件），新版本启动成功后
再删掉 `Zgent.old-<时间戳>` 回滚目录。

## 下载的人怎么用

**方式一（推荐）**：下载 `Zgent-<版本>-win-x64-setup.exe` → 双击 → 选安装目录 → 装完直接启动。
桌面与开始菜单会有 Zgent，控制面板 / 设置里可以卸载。默认装在
`%LOCALAPPDATA%\Programs\Zgent`，不需要管理员权限；卸载只删程序，不动
`%LOCALAPPDATA%\Zgent` 里的账户、会话与工作区数据。

**方式二**：下载 zip 解压，目录里已经带好了：

| 文件 | 作用 |
| --- | --- |
| `install-shortcut.bat` | 双击后在桌面和开始菜单各建一个带图标的快捷方式 |
| `remove-shortcut.bat` | 双击后移除快捷方式（不删程序文件） |
| `install-shortcut.ps1` | 上面两个调用的实际实现 |

zip 主要用途是应用内自动更新（`latest.json` 的 `url` 指向它），普通用户不用管。

## 发到 PyPI

发行名是 **`zgent-harness`**：`zgent` 在 PyPI 上已被无关的 “Zen Agent SDK 0.1.0”
占用，不能再用。import 名和命令名都保持 `zgent` / `zgent-desktop` / `zgent-web`
不变，换的只是 `pyproject.toml` 里的 `[project] name`。

```bash
python -m pip install build twine
python -m build
python -m twine upload dist/*
```

需要先在 <https://pypi.org/manage/account/token/> 建 API Token；更推荐配
[Trusted Publishing](https://docs.pypi.org/trusted-publishers/)，以后流水线里免 token 发布。
注意：在真正上传成功之前，README 里不要写 `pip install zgent-harness`（会 404）。

## 之后加 macOS / Linux 桌面版

`release.yml` 里加两个 job 即可，`build_windows.py` 需要按平台分支处理图标
（Windows 用 `.ico` + 版本资源，macOS 用 `.icns`，Linux 用 PNG）和产物命名。
注意：本项目目前**只验证过 Windows 桌面版**——macOS / Linux 的打包脚本还没写，
加上之前建议先在本地跑通自检再合进流水线。

## 常见问题

**Release 流水线卡在自检**
`build_windows.py` 会跑一遍接口自检，包括 import `webview.platforms.edgechromium`。
GitHub 的 `windows-latest` 自带 WebView2 Runtime；如果是自建 runner，需要装
[WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

**Release 里没有桌面 zip**
说明 `desktop-windows` job 失败了，看 Actions 日志；最常见的是 PyInstaller 缺依赖
（`pip install -e ".[build]"` 那步没跑成功）。

**Release 卡在「签名更新清单」**
确认 `zgent/update_keys.py` 的 `ACTIVE_KEY_ID` 非空，并且 `release-signing`
environment 里配好了 `UPDATE_SIGNING_KEY` / `UPDATE_SIGNING_KEY_PASSPHRASE`。
base64 解出来的 PEM 必须是 `gen_update_key.py` 生成、且公钥已经写进仓库的那把密钥。

**客户端提示「更新清单签名校验失败」**
Release 上的 `latest.json` 和 `latest.json.sig` 不是同一份字节。重跑发布流水线，
或按「更新清单签名」里的补签流程重新上传；不要手动编辑已发布的 `latest.json`。

**zip 里少东西**
`build_windows.py` 每次都先清 `dist/Zgent` 再重新收集，跑一次完整的构建即可。
