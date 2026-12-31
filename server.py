"""Linux / aaPanel 通用启动入口：python server.py

aaPanel「Python 项目管理器」的命令行启动模式直接执行该脚本，
无需依赖面板自动生成的 gunicorn/uwsgi 配置。
"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    host = os.getenv("BING_WALLPAPER_HOST", "127.0.0.1")
    port = int(os.getenv("BING_WALLPAPER_PORT", "8765"))
    uvicorn.run(
        "bing_wallpapers.app:app",
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    main()
