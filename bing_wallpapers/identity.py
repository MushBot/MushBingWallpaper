"""图片身份与地区优先级：跨市场识别同一张 Bing 壁纸。"""

from __future__ import annotations

import hashlib
import re

# 优先保存物理图片的地区顺序：中国、美国、德国、俄罗斯、法国，其余按市场代码排序
PRIORITY_MARKETS: tuple[str, ...] = ("zh-CN", "en-US", "de-DE", "ru-RU", "fr-FR")

_SLUG = re.compile(r"(?:id=)?(OHR\.[A-Za-z0-9]+)")
_MARKET_SUFFIX = re.compile(r"_([A-Z]{2}(?:-[A-Z]{2})?)\d+$")


def is_locale_fallback(market: str, url_base: str) -> bool:
    """检测 Bing 是否未按 mkt 返回对应地区版本（如请求 en-US 却返回 _ZH-CN...）。

    ROW 为多地区共用版本，不视为回落；命中回落时应跳过该市场，避免覆盖已保存的本地化标题。
    """
    match = _MARKET_SUFFIX.search(url_base or "")
    if not match:
        return False
    tag = match.group(1)
    if tag == "ROW":
        return False
    return not tag.startswith(market.split("-")[0].upper())


def derive_group_key(url_base: str, hsh: str = "", image_key: str = "") -> str:
    """从 urlbase 提取稳定的图片标识（如 OHR.LondonNYE）。

    同一张壁纸在不同市场的 urlbase 形如：
      /th?id=OHR.LondonNYE_ZH-CN5407461757
      /th?id=OHR.LondonNYE_EN-US8069987053
    hsh 会随市场变化，不能作为跨市场身份；OHR 前缀才是同一张图的标识。
    """
    match = _SLUG.search(url_base or "")
    if match:
        return match.group(1)
    if hsh:
        return f"hsh:{hsh}"
    return f"key:{image_key}"


def file_key_of(group_key: str) -> str:
    """由图片标识推导稳定的物理文件键（与优先地区无关）。"""
    return hashlib.sha1(group_key.encode("utf-8")).hexdigest()[:24]


def market_priority(market: str) -> int:
    """数值越小优先级越高。"""
    if market in PRIORITY_MARKETS:
        return PRIORITY_MARKETS.index(market)
    return 100 + sum(ord(ch) for ch in market)
