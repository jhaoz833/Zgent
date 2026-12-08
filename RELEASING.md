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
# 1. 改版本号（两处要一致）
#    zgent/__init__.py 的 __version__
#    pyproject.toml 的 version
# 2. 提交
git add -A && git commit -m "release: v0.3.0"
# 3. 打标签并推送
git tag v0.3.0
git push origin master --tags
```

推送标签后 `release.yml` 会自动跑：

| Job | 产出 |
| --- | --- |
| `desktop-windows` | `Zgent-<版本>-win-x64.zip` + `latest.json`（PyInstaller 打包 + **自检通过**才产出） |
| `sdist-wheel` | `zgent-<版本>-tar.gz` 与 `zgent-<版本>-py3-none-any.whl` |
| `publish` | 把上面所有文件挂到 GitHub Release，并自动生成 Release Notes |

构建会自动生成两个更新文件：

- `dist/latest.json`：更新清单（版本、下载地址、SHA256），随 Release 一起上传；
- `dist/Zgent/update.default.json`：默认更新源，已打进 zip。用户第一次启动就会从
  `https://github.com/jhaoz833/Zgent/releases/latest/download/latest.json` 检查更新。

流水线会**先按标签同步版本号**再构建，所以打标签前忘了改 `__init__.py` 也不会出错。

发布完去 <https://github.com/jhaoz833/Zgent/releases> 确认 zip、`latest.json` 都能下载即可。
`latest.json` 必须和 zip 放在同一个 Release 里，否则客户端检查更新会失败。

## 本地先验一遍

不想等 CI 的话，本地跑同一条链路：

```bash
python build_windows.py --clean   # 打包 + 自检 + 产出 zip
python -m pytest                  # 169 项测试
```

自检失败会让构建以非零码退出——这是有意的：宁可不发版，也不要发一个一启动就崩的包。

## 下载的人怎么装快捷方式

分发包 `Zgent-<版本>-win-x64.zip` 里已经带好了：

| 文件 | 作用 |
| --- | --- |
| `install-shortcut.bat` | 双击后在桌面和开始菜单各建一个带图标的快捷方式 |
| `remove-shortcut.bat` | 双击后移除快捷方式（不删程序文件） |
| `install-shortcut.ps1` | 上面两个调用的实际实现 |

也就是说下载者的体验是：**解压 → 双击 `install-shortcut.bat` → 桌面出现图标**，
不需要装 Python，也不需要跑任何命令行。

如果想更接近传统安装器（控制面板里能卸载、能选安装目录），下一步可以换
Inno Setup 或 NSIS 做真正的安装包；当前的 zip + 快捷方式脚本方案零额外依赖，
先够用。

## 发到 PyPI

```bash
python -m pip install build twine
python -m build
python -m twine upload dist/*
```

需要先在 <https://pypi.org/manage/account/token/> 建 API Token。PyPI 上的包名
`zgent` 可能已被占用，被占用的话把 `pyproject.toml` 里的 `name` 改成别的。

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

**zip 里少东西**
`build_windows.py` 每次都先清 `dist/Zgent` 再重新收集，跑一次完整的构建即可。
