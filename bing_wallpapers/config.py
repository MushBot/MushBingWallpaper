"""全局配置：路径、市场列表与 polite 抓取参数。

所有可变项均可通过环境变量覆盖，便于 Windows 桌面与 Linux 服务器部署。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else None

if FROZEN:
    # PyInstaller 打包后：静态资源在临时解包目录，用户数据放在 exe 同级 data/
    EXE_DIR = Path(sys.executable).resolve().parent
    STATIC_DIR = (BUNDLE_DIR or EXE_DIR) / "static"
    DEFAULT_DATA_DIR = EXE_DIR / "data"
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent
    STATIC_DIR = PROJECT_ROOT / "static"
    DEFAULT_DATA_DIR = PROJECT_ROOT / "data"

DATA_DIR = Path(os.getenv("BING_WALLPAPER_DATA_DIR", str(DEFAULT_DATA_DIR))).expanduser().resolve()
DB_PATH = DATA_DIR / "wallpapers.db"
THUMBS_DIR = DATA_DIR / "thumbs"
FULL_DIR = DATA_DIR / "full"
DESKTOP_MODE = os.getenv("BING_WALLPAPER_DESKTOP", "0") == "1"

BING_BASE = "https://www.bing.com"
HPImage_ARCHIVE = f"{BING_BASE}/HPImageArchive.aspx"

# 明确标识身份与用途，遵守限频；请勿伪造浏览器指纹绕过反爬。
USER_AGENT = os.getenv(
    "BING_WALLPAPER_UA",
    "BingWallpaperArchive/1.0 (personal local use)",
)
REQUEST_TIMEOUT = float(os.getenv("BING_WALLPAPER_TIMEOUT", "20"))
REQUEST_DELAY = float(os.getenv("BING_WALLPAPER_DELAY", "0.6"))  # 每个请求之间的最小间隔（秒）
MAX_RETRIES = 3
THUMB_WIDTH = 640
THUMB_QUALITY = 85

# 全球市场（mkt -> 展示地区名；中国香港、中国台湾按规范命名）
MARKETS: dict[str, str] = {
    "zh-CN": "中国大陆",
    "zh-HK": "中国香港",
    "zh-TW": "中国台湾",
    "en-US": "美国",
    "en-GB": "英国",
    "ja-JP": "日本",
    "ko-KR": "韩国",
    "de-DE": "德国",
    "fr-FR": "法国",
    "es-ES": "西班牙",
    "it-IT": "意大利",
    "pt-BR": "巴西",
    "ru-RU": "俄罗斯",
    "en-AU": "澳大利亚",
    "en-CA": "加拿大",
    "en-IN": "印度",
    "nl-NL": "荷兰",
    "pl-PL": "波兰",
}

DEFAULT_MARKETS = [
    "zh-CN", "en-US", "en-GB", "ja-JP", "de-DE", "fr-FR",
    "es-ES", "it-IT", "pt-BR", "ru-RU", "ko-KR", "en-AU",
]
DEFAULT_DAYS = 8


def ensure_dirs() -> None:
    """确保数据目录存在。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    FULL_DIR.mkdir(parents=True, exist_ok=True)
