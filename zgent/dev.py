"""开发模式（--dev）：监听前端源码改动，让浏览器免打包自动刷新。

只在使用 `zgent-web --dev` 或 `python -m zgent.devrun` 时启用：
- 所有 HTML 响应在 </body> 前注入 `/__dev/reload.js`（不改动源码文件）；
- `/__dev/version` 返回当前版本令牌 `boot:rev`，页面脚本每 700ms 轮询一次；
- `rev` 在 `zgent/web/` 文件改动后递增 → 浏览器自动刷新；
- 后端代码改动由 `zgent.devrun` 重启进程 → 新进程 `boot` 变化 → 同样自动刷新。
发布运行时 `ZgentServer(dev=False)` 不会创建本模块的 watcher，相关路由返回 404。
"""

from __future__ import annotations

import socket
import threading
import uuid
from pathlib import Path

RELOAD_SNIPPET = '<script src="/__dev/reload.js"></script>'


def lan_addresses() -> list[str]:
    """本机的局域网 IPv4（给手机/平板访问用；--host 0.0.0.0 时打印）。"""
    found: list[str] = []

    def add(ip: str) -> None:
        text = str(ip or "").strip()
        if not text or text.startswith("127.") or text.startswith("169.254.") or text in found:
            return
        found.append(text)

    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # 只查路由表选出口网卡，不会真的发包
            probe.connect(("10.255.255.255", 1))
            add(probe.getsockname()[0])
        finally:
            probe.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(str(info[4][0]))
    except OSError:
        pass
    return found

RELOAD_JS = r"""/* Zgent 开发模式：轮询 /__dev/version，前端改动或后端重启后自动刷新页面。 */
(function () {
  "use strict";
  if (window.__zgentDevReload) return;
  window.__zgentDevReload = true;
  var token = null;
  var busy = false;
  var badge = null;

  function ensureBadge() {
    if (badge || !document.body) return;
    badge = document.createElement("div");
    badge.id = "zgentDevBadge";
    badge.textContent = "DEV · 保存即刷新";
    badge.title = "Zgent 开发模式：改动自动生效，点击手动刷新";
    badge.style.cssText = [
      "position:fixed", "right:10px", "bottom:10px", "z-index:2147483647",
      "padding:4px 9px", "border-radius:999px", "border:1px solid rgba(142,162,255,.45)",
      "background:rgba(10,12,26,.86)", "color:#c9d3ff", "font:600 10px/1.4 system-ui,sans-serif",
      "letter-spacing:.06em", "cursor:pointer", "opacity:.78", "pointer-events:auto"
    ].join(";");
    badge.addEventListener("click", function () { location.reload(); });
    document.body.appendChild(badge);
  }

  function check() {
    if (busy) return;
    busy = true;
    /* 带时间戳：即使浏览器里还驻留着旧版 Service Worker（缓存优先），每次轮询也是新 URL */
    fetch("/__dev/version?t=" + Date.now(), { cache: "no-store" })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        busy = false;
        if (!data || !data.token) return;
        if (token === null) { token = data.token; ensureBadge(); return; }
        if (data.token !== token) {
          token = data.token;
          if (badge) badge.textContent = "DEV · 已更新，刷新中…";
          location.reload();
        }
      })
      .catch(function () { busy = false; /* 服务重启中：保留 token，新进程 boot 变化后会刷新 */ });
  }

  setInterval(check, 700);
  if (document.body) check();
  else document.addEventListener("DOMContentLoaded", check);
})();
"""


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """前端文件指纹：相对路径 → (mtime_ns, size)。目录很小，全量扫描即可。"""
    snap: dict[str, tuple[int, int]] = {}
    if not root.is_dir():
        return snap
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        snap[path.relative_to(root).as_posix()] = (stat.st_mtime_ns, stat.st_size)
    return snap


class DevWatcher:
    """轮询 `zgent/web/` 的文件指纹，变化时递增 rev；页面靠 token 变化触发刷新。"""

    def __init__(self, watch_dir: Path, interval: float = 0.35) -> None:
        self.watch_dir = Path(watch_dir)
        self.interval = max(0.05, float(interval))
        self.boot = uuid.uuid4().hex[:10]
        self.rev = 0
        self.changed: list[str] = []
        self._snapshot = _snapshot(self.watch_dir)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def token(self) -> str:
        with self._lock:
            return f"{self.boot}:{self.rev}"

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="zgent-dev-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            snap = _snapshot(self.watch_dir)
            with self._lock:
                if snap == self._snapshot:
                    continue
                old = self._snapshot
                self._snapshot = snap
                self.rev += 1
                self.changed = sorted(
                    key for key in set(old) | set(snap) if old.get(key) != snap.get(key)
                )
                names = "、".join(self.changed[:4]) + (" 等" if len(self.changed) > 4 else "")
            try:
                print(f"[dev] 前端已更新：{names} → 浏览器自动刷新", flush=True)
            except Exception:
                # 无控制台（windowed）模式下 print 不可用，但不能因此停掉热更新。
                pass

    def inject(self, html: str) -> str:
        """在 HTML 末尾注入热更新脚本；已注入过或非 HTML 时原样返回。"""
        if not html or "/__dev/reload.js" in html:
            return html
        lowered = html.lower()
        index = lowered.rfind("</body>")
        if index >= 0:
            return html[:index] + RELOAD_SNIPPET + "\n" + html[index:]
        return html + "\n" + RELOAD_SNIPPET + "\n"
