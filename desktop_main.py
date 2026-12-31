"""Windows 桌面版入口：内嵌本地服务 + 自动打开浏览器 + 数据放置于 exe 同级目录。

打包后双击 exe 即可使用；程序无控制台窗口，可在页面「关于」中点击「退出桌面程序」。
"""

from __future__ import annotations

import argparse
import io
import logging
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
import webbrowser

# 无控制台窗口（runw.exe）双击启动时 sys.stdout/stderr 可能为 None，
# uvicorn 的 DefaultFormatter 会调用 sys.stderr.isatty() 而崩溃，这里先兜底为安全流。
if sys.stdout is None:
    sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
if sys.stderr is None:
    sys.stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")

# 必须在导入 bing_wallpapers.app 之前设置，以启用桌面模式与冻结路径解析
os.environ["BING_WALLPAPER_DESKTOP"] = "1"

from bing_wallpapers import collector, config, db  # noqa: E402
from bing_wallpapers.app import app  # noqa: E402

logger = logging.getLogger("bing_desktop")


def _setup_logging() -> None:
    config.ensure_dirs()
    handler = logging.FileHandler(config.DATA_DIR / "desktop.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def _pick_port(preferred: int) -> int:
    """优先使用指定端口；被占用时自动选一个本机空闲端口。"""
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return int(sock.getsockname()[1])
            except OSError:
                continue
    raise OSError("无法绑定本地端口")


def _wait_ready(url: str, timeout: float = 15.0) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=1.0) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.25)
    return False


def _message_box(title: str, text: str) -> None:
    """无控制台窗口下用系统弹窗提示致命错误。"""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bing 全球壁纸桌面版")
    parser.add_argument("--port", type=int, default=int(os.getenv("BING_WALLPAPER_PORT", "8765")))
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--no-auto-sync", action="store_true", help="首次启动不自动抓取")
    parser.add_argument("--days", type=int, default=3, help="首次自动抓取天数（1~8，默认 3）")
    args = parser.parse_args(argv)

    _setup_logging()
    try:
        db.init_db()
        port = _pick_port(args.port)
        url = f"http://127.0.0.1:{port}"

        shutdown_event = threading.Event()
        app.state.shutdown_event = shutdown_event

        import uvicorn

        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_level="warning",
                access_log=False,
                log_config=None,  # 保留本程序的 desktop.log 文件日志，避免 dictConfig 改动根日志
            )
        )
        worker = threading.Thread(target=server.run, daemon=True, name="bing-desktop-server")
        worker.start()

        if not _wait_ready(url):
            raise RuntimeError("本地服务启动超时")

        logger.info("桌面版已启动: %s, 数据目录: %s", url, config.DATA_DIR)
        if not args.no_browser:
            webbrowser.open(url)

        if not args.no_auto_sync and db.stats()["total_images"] == 0:
            days = min(max(1, args.days), collector.MAX_ARCHIVE_DAYS)
            logger.info("首次启动，自动同步最近 %s 天壁纸", days)
            threading.Thread(
                target=collector.sync,
                args=(days,),
                daemon=True,
                name="bing-desktop-initial-sync",
            ).start()

        while not shutdown_event.wait(0.5):
            pass

        server.should_exit = True
        worker.join(timeout=5)
        logger.info("桌面版已退出")
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        logger.exception("桌面版启动失败: %s", exc)
        _message_box("Bing 全球壁纸", f"启动失败：{exc}\n详情见 data/desktop.log")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
