"""桌面入口：用系统 WebView 承载现有 Web 界面，双击即用。

除了正常启动，还提供两种无人值守模式：

- ``--selftest``：启动本地服务、自检一批接口、把报告写到 ``--report`` 指定的
  文件后退出，不弹窗口。构建脚本用它验证打出来的 exe 真的能跑。
- ``--browser``：不开 WebView 窗口，直接用系统浏览器打开。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import sys
import threading
import traceback
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

from zgent import __version__
from zgent.config import Config, default_app_dir
from zgent.server import ZgentServer
from zgent.updater import cleanup_old_versions

APP_NAME = "Zgent"
APP_ID = "com.zgent.desktop"
_MUTEX = None

# 自检要打到的接口：静态页面 + 三个 API，覆盖"打包后资源有没有被带上"和
# "服务能不能起"这两类最常见的打包事故。
SELFTEST_PATHS: tuple[tuple[str, str], ...] = (
    ("index", "/"),
    ("app_css", "/app.css"),
    ("app_core", "/app-core.js"),
    ("app_composer", "/app-composer.js"),
    ("app_boot", "/app-boot.js"),
    ("workbench_css", "/workbench.css"),
    ("settings_page", "/settings"),
    ("api_bootstrap", "/api/bootstrap"),
    ("api_tools", "/api/tools"),
    ("api_settings", "/api/settings"),
    ("api_auth", "/api/auth/status"),
    ("api_update", "/api/update/status"),
)


def _alert(title: str, text: str) -> None:
    """无控制台打包模式下也能把错误显示给用户。"""
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)
            return
        except Exception:
            pass
    print(f"{title}: {text}", file=sys.stderr)


def _data_dir() -> Path:
    """数据目录：与 Web 版共用同一份项目注册表。"""
    return default_app_dir()


def _resource_root() -> Path:
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return Path(bundled)
    return Path(__file__).resolve().parent.parent


def _log(home: Path, message: str) -> None:
    """窗口化模式下 stdout 为 None，所有日志都落盘。"""
    try:
        path = home / "logs" / "zgent.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _bundled_update_source() -> str:
    """随包分发的默认更新源地址；没有就是空串。"""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "update.default.json")
    candidates.append(_resource_root() / "update.default.json")
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            url = str(data.get("manifest_url") or "").strip()
            if url:
                return url
    return ""


def _same_host(first: str, second: str) -> bool:
    """判断两个地址是不是同一个发布平台（例如都是 github.com）。"""
    try:
        a = urllib.parse.urlsplit(first).netloc.lower()
        b = urllib.parse.urlsplit(second).netloc.lower()
    except ValueError:
        return False
    return bool(a) and a == b


def _sync_update_source(config_path: Path, default_url: str, home: Path) -> None:
    """把随包默认更新源同步进用户目录。

    只在三种情况下写：文件不存在、地址是空的、旧地址与新默认源同域不同路径
    （仓库改名 / 转移后老用户能自动跟上）。用户自己填的镜像（域名不同）不动。
    """
    if not config_path.is_file():
        payload = {"manifest_url": default_url, "channel": "stable"}
        try:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            _log(home, f"已写入默认更新源：{default_url}")
        except OSError as exc:
            _log(home, f"写默认更新源失败：{exc}")
        return

    try:
        stored = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    current = str(stored.get("manifest_url") or "").strip()
    if current == default_url:
        return
    if current and not _same_host(current, default_url):
        return
    stored["manifest_url"] = default_url
    try:
        tmp = config_path.with_name(config_path.name + ".tmp")
        tmp.write_text(json.dumps(stored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, config_path)
        _log(home, f"更新源已同步为 {default_url}（原：{current or '空'}）")
    except OSError as exc:
        _log(home, f"同步更新源失败：{exc}")


def _prepare_home(home: Path) -> None:
    """首次启动准备可写目录：内置能力包、默认更新源，并尽量沿用源码版的模型设置。"""
    home.mkdir(parents=True, exist_ok=True)

    # 发布包可以带一份默认更新源，用户第一次启动就自动生效。
    default_url = _bundled_update_source()
    if default_url:
        _sync_update_source(home / "update.json", default_url, home)

    skills = home / "skills"
    bundled_skills = _resource_root() / "skills"
    if not skills.exists() and bundled_skills.is_dir():
        shutil.copytree(bundled_skills, skills)

    settings = home / ".zgent" / "settings.json"
    if settings.exists():
        return
    candidates = [Path.cwd() / ".zgent" / "settings.json"]
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / ".zgent" / "settings.json")
    for candidate in candidates:
        if candidate.is_file() and candidate.resolve() != settings.resolve():
            settings.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, settings)
            break


def _write_runtime(home: Path, port: int) -> None:
    """记录本次运行的端口与进程，方便第二个实例找到第一个。"""
    payload = {
        "pid": os.getpid(),
        "port": port,
        "url": f"http://127.0.0.1:{port}",
        "version": __version__,
        "started_at": datetime.now().isoformat(timespec="seconds"),
    }
    try:
        (home / "runtime.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def _read_runtime(home: Path) -> dict:
    path = home / "runtime.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _single_instance() -> bool:
    """Windows 命名互斥体，避免两个窗口同时写同一份会话。"""
    global _MUTEX
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    _MUTEX = kernel32.CreateMutexW(None, False, "Local\\ZgentDesktop")
    return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def _focus_existing_window() -> None:
    """第二次启动时把已有窗口拉到前台，而不是只弹一个提示。"""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, APP_NAME)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _set_app_id() -> None:
    """给进程一个显式的 AppUserModelID，任务栏才会用我们自己的图标。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def _selftest(home: Path, report_path: Path) -> int:
    """不弹窗口的自检：起服务、打接口、检查 WebView 运行时、写报告。

    构建脚本靠它判断"打出来的 exe 能不能真的跑起来"。
    """
    checks: list[dict] = []

    def probe(name: str, url: str) -> None:
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                body = response.read()
                checks.append({
                    "name": name,
                    "ok": response.status == 200,
                    "status": response.status,
                    "bytes": len(body),
                })
        except Exception as exc:
            checks.append({"name": name, "ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # WebView 运行时是打包最容易翻车的地方：静态资源能被当成"打包成功"，
    # 但 PyQt5 / pythonnet 这类依赖被裁掉时，窗口要到运行时才崩。
    try:
        import webview  # noqa: F401

        checks.append({"name": "webview", "ok": True})
    except Exception as exc:
        checks.append({"name": "webview", "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    try:
        import webview.platforms.edgechromium  # noqa: F401

        checks.append({"name": "webview_edgechromium", "ok": True})
    except Exception as exc:
        checks.append({
            "name": "webview_edgechromium",
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        })

    # 应用级根 = 数据目录本身：项目注册表放在 home 下。
    # 自检用临时目录时注册表也跟着走，不会污染用户真实的项目列表。
    config = Config.from_env(home, home)
    server = ZgentServer(("127.0.0.1", 0), config)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, name="zgent-selftest", daemon=True).start()

    base = f"http://127.0.0.1:{port}"
    for name, path in SELFTEST_PATHS:
        probe(name, base + path)

    skills = sorted((home / "skills").glob("*/SKILL.md"))
    checks.append({"name": "skills", "ok": bool(skills), "count": len(skills)})

    server.shutdown()
    server.server_close()

    report = {
        "ok": all(check.get("ok") for check in checks),
        "version": __version__,
        "data_dir": str(home),
        "checks": checks,
    }
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        report["ok"] = False
        report["error"] = f"报告写入失败：{exc}"
    return 0 if report["ok"] else 1


def main() -> None:
    parser = argparse.ArgumentParser(prog="zgent-desktop", description="Zgent 桌面版")
    parser.add_argument("--data-dir", help="数据目录，默认 %%LOCALAPPDATA%%\\Zgent")
    parser.add_argument("--debug", action="store_true", help="开启开发者工具")
    parser.add_argument("--browser", action="store_true", help="不用 WebView 窗口，直接用系统浏览器打开")
    parser.add_argument("--port", type=int, default=0, help="本地服务端口，0 表示随机")
    parser.add_argument("--selftest", action="store_true", help="自检模式：跑接口自检后退出，不开窗口")
    parser.add_argument("--report", help="自检报告输出路径（配合 --selftest）")
    args = parser.parse_args()

    home = Path(args.data_dir).expanduser().resolve() if args.data_dir else _data_dir()
    _prepare_home(home)
    _log(home, f"启动 v{__version__} args={vars(args)}")
    # 上次更新留下的 .old-* 目录：新版本成功启动后再清理，保留回滚余地。
    if getattr(sys, "frozen", False):
        cleanup_old_versions(Path(sys.executable).resolve().parent)

    if args.selftest:
        report_path = (
            Path(args.report).expanduser().resolve()
            if args.report
            else home / "selftest.json"
        )
        code = _selftest(home, report_path)
        _log(home, f"自检结束 code={code} report={report_path}")
        raise SystemExit(code)

    if not _single_instance():
        _focus_existing_window()
        running = _read_runtime(home)
        url = running.get("url", "")
        message = "Zgent 已经在运行。"
        if url:
            message += f"\n\n当前地址：{url}"
        _alert(APP_NAME, message)
        return

    _set_app_id()

    # 数据目录同时是应用级根：项目注册表跟着数据目录走，
    # 自检用临时目录时不会污染用户真实的项目列表。
    config = Config.from_env(home, home)
    server = ZgentServer(("127.0.0.1", args.port), config, auto_add_workspace=False)
    port = server.server_address[1]
    _write_runtime(home, port)
    threading.Thread(target=server.serve_forever, name="zgent-http", daemon=True).start()
    _log(home, f"服务已启动 http://127.0.0.1:{port}")
    # 配置过更新源时，后台静默检查一次；下载与安装仍由用户在设置里确认。
    if server.updater.configured():
        server.updater.start_check()
    threading.Thread(
        target=_update_loop,
        args=(server.updater,),
        name="zgent-update-loop",
        daemon=True,
    ).start()

    url = f"http://127.0.0.1:{port}"
    if args.browser:
        try:
            webbrowser.open(url)
        except Exception as exc:
            _alert(APP_NAME, f"打开浏览器失败：{exc}")
        _hold(server, home)
        return

    try:
        import webview
    except ImportError:
        _log(home, "缺少 pywebview，无法打开窗口")
        _alert(APP_NAME, "缺少 pywebview。\n\n请运行：\npip install pywebview")
        raise SystemExit(1)

    try:
        webview.create_window(
            APP_NAME,
            url,
            width=1280,
            height=860,
            min_size=(960, 640),
            background_color="#f6f7fb",
        )
        webview.start(debug=args.debug, private_mode=False, storage_path=str(home / "webview"))
    except Exception as exc:
        _log(home, f"窗口启动失败：{exc}\n{traceback.format_exc()}")
        _alert(
            APP_NAME,
            f"窗口启动失败：{exc}\n\n请确认已安装 Microsoft Edge WebView2 Runtime。\n\n"
            f"日志：{home / 'logs' / 'zgent.log'}",
        )
    finally:
        _log(home, "窗口关闭，服务停止")
        server.shutdown()
        server.server_close()


def _update_loop(updater) -> None:
    """每 6 小时静默检查一次更新；下载与安装仍由用户确认。"""
    while True:
        threading.Event().wait(6 * 3600)
        try:
            if updater.configured():
                updater.start_check()
        except Exception:
            continue


def _hold(server: ZgentServer, home: Path) -> None:
    """浏览器模式下没有窗口事件可等，就阻塞到用户结束进程。"""
    try:
        while True:
            threading.Event().wait(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
