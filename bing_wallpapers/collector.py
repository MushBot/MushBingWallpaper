"""Bing 全球壁纸采集器：拉取多市场每日壁纸、按图片去重下载、生成本地缩略图。

同一张壁纸（OHR 前缀相同）在多个国家重复出现时，只下载一份物理文件，
优先顺序为中国、美国、德国、俄罗斯、法国，其余地区仅保存各自的标题/说明并引用同一路径。

合规说明：
- 使用明确标识身份的 User-Agent，不伪造浏览器指纹、不绕过反爬；
- 串行请求并强制最小间隔（REQUEST_DELAY），失败指数退避重试；
- 可通过 BING_WALLPAPER_RESPECT_ROBOTS=1 或 --check-robots 开启 robots.txt 校验
  （注意：bing.com 的 robots.txt 对通用 UA 禁止 /HpImageArchive.aspx 与 /th?，
  请仅在个人合法用途下自行评估并使用本工具）。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import threading
from datetime import date as date_type, timedelta
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from typing import Any, Callable

from PIL import Image, ImageOps, UnidentifiedImageError

from . import db
from .config import (
    BING_BASE,
    DEFAULT_DAYS,
    DEFAULT_MARKETS,
    FULL_DIR,
    HPImage_ARCHIVE,
    MAX_RETRIES,
    MARKETS,
    REQUEST_DELAY,
    REQUEST_TIMEOUT,
    THUMB_QUALITY,
    THUMB_WIDTH,
    THUMBS_DIR,
    USER_AGENT,
    ensure_dirs,
)
from .identity import derive_group_key, file_key_of, is_locale_fallback, market_priority
from .tags import TAG_WEIGHTS, extract_tags, normalize_bing_date

logger = logging.getLogger(__name__)

MAX_ARCHIVE_DAYS = 8  # Bing HPImageArchive 单次最多返回 8 天
_SYNC_LOCK = threading.Lock()
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST_AT = 0.0
_ROBOTS_CACHE: dict[str, urllib.robotparser.RobotFileParser] = {}
RESPECT_ROBOTS = os.getenv("BING_WALLPAPER_RESPECT_ROBOTS", "0") == "1"


class CollectorError(RuntimeError):
    """采集过程中的可预期错误。"""


def is_syncing() -> bool:
    return _SYNC_LOCK.locked()


def _robots_allowed(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    parser = _ROBOTS_CACHE.get(origin)
    if parser is None:
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(f"{origin}/robots.txt")
        parser.read()
        _ROBOTS_CACHE[origin] = parser
    return parser.can_fetch(USER_AGENT, url)


def _throttle() -> None:
    """全局请求限频，保证任意两次网络请求之间至少间隔 REQUEST_DELAY 秒。"""
    global _LAST_REQUEST_AT
    with _REQUEST_LOCK:
        elapsed = time.monotonic() - _LAST_REQUEST_AT
        if elapsed < REQUEST_DELAY:
            time.sleep(REQUEST_DELAY - elapsed)
        _LAST_REQUEST_AT = time.monotonic()


def http_get(
    url: str,
    *,
    retries: int = MAX_RETRIES,
    check_robots: bool = False,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, str]:
    """带超时、退避重试与限频的 GET 请求，返回 (响应体, Content-Type)。"""
    if check_robots or RESPECT_ROBOTS:
        if not _robots_allowed(url):
            raise CollectorError(f"robots.txt 禁止抓取该地址: {url}")

    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json,image/*,*/*"}
    if headers:
        request_headers.update(headers)
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        _throttle()
        request = urllib.request.Request(url, headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                return response.read(), response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code in (400, 401, 403, 404) or attempt == retries:
                raise CollectorError(f"HTTP {exc.code} 请求失败: {url}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt == retries:
                raise CollectorError(f"网络请求失败({exc}): {url}") from exc
        time.sleep(min(2.0, 0.5 * (2 ** (attempt - 1))))
    raise CollectorError(f"请求失败: {url}") from last_error


def _fetch_market_once(
    market: str,
    idx: int,
    n: int,
    *,
    extra_params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    params = {
        "format": "js",
        "idx": max(0, int(idx)),
        "n": min(max(1, int(n)), MAX_ARCHIVE_DAYS),
        "mkt": market,
    }
    if extra_params:
        params.update(extra_params)
    url = f"{HPImage_ARCHIVE}?{urllib.parse.urlencode(params)}"
    body, _ = http_get(url, headers=headers)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CollectorError(f"解析 Bing 响应失败: {url}") from exc
    images = payload.get("images")
    if not isinstance(images, list):
        raise CollectorError(f"Bing 响应缺少 images 字段: {url}")
    return images


def fetch_market(
    market: str,
    idx: int = 0,
    n: int = MAX_ARCHIVE_DAYS,
    *,
    allow_locale_retry: bool = True,
) -> list[dict[str, Any]]:
    """拉取单个市场的 Bing 每日图片元数据。

    Bing 的 CDN 偶尔会对所有 mkt 返回同一地区（如 zh-CN）的回落内容；
    检测到回落时补一次带 cc 与 Accept-Language 的礼貌请求，尽量取回本地化版本。
    仍回落时由 sync 跳过该市场，避免覆盖已保存的各国标题。
    """
    if market not in MARKETS:
        raise ValueError(f"未知市场代码: {market}")

    def fallback_count(items: list[dict[str, Any]]) -> int:
        return sum(is_locale_fallback(market, str(i.get("urlbase") or "")) for i in items)

    items = _fetch_market_once(market, idx, n)
    if allow_locale_retry and items and fallback_count(items):
        country = market.split("-")[-1]
        retry = _fetch_market_once(
            market, idx, n,
            extra_params={"cc": country},
            headers={"Accept-Language": f"{market},en;q=0.5"},
        )
        if fallback_count(retry) < fallback_count(items):
            return retry
    return items


def make_image_key(market: str, item: dict[str, Any]) -> str:
    """基于市场与图片唯一标识生成稳定的 24 位十六进制键（用于数据库记录主键）。"""
    raw = f"{market}|{item.get('hsh') or item.get('urlbase') or item.get('url')}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _clean_description(item: dict[str, Any]) -> str:
    desc = str(item.get("desc") or "").strip()
    if desc:
        return desc
    caption = re.split(r"\(©|\(C\)|©", str(item.get("copyright") or ""), maxsplit=1)[0]
    return caption.strip()


_GENERIC_TITLES = frozenset({"info", "bing", "wallpaper", "bing wallpaper", "image"})


def _clean_title(item: dict[str, Any], description: str) -> str:
    """Bing 的 ROW 版本常把 title 置为 Info，此时用描述/版权首句作为可读标题。"""
    title = str(item.get("title") or "").strip()
    if title.lower() in _GENERIC_TITLES and description:
        caption = re.split(r"\(©|\(C\)|©", description, maxsplit=1)[0].strip()
        if caption:
            return caption[:80]
    return title


def _source_and_uhd(item: dict[str, Any]) -> tuple[str, str]:
    relative_url = str(item.get("url") or "")
    if not relative_url:
        raise CollectorError("Bing 返回项缺少 url 字段")
    url_base = str(item.get("urlbase") or "")
    source_url = urllib.parse.urljoin(BING_BASE + "/", relative_url.lstrip("/"))
    uhd_url = urllib.parse.urljoin(BING_BASE + "/", f"{url_base}_UHD.jpg") if url_base else ""
    return source_url, uhd_url


def _download_physical(group_key: str, source_url: str) -> tuple[int, int, int]:
    """下载一份物理图片并生成缩略图，返回 (width, height, file_size)。"""
    ensure_dirs()
    file_key = file_key_of(group_key)
    full_file = FULL_DIR / f"{file_key}.jpg"
    thumb_file = THUMBS_DIR / f"{file_key}.jpg"
    data, content_type = http_get(source_url)
    if not content_type.lower().startswith("image/"):
        raise CollectorError(f"返回内容不是图片({content_type}): {source_url}")
    try:
        with Image.open(io.BytesIO(data)) as opened:
            image = ImageOps.exif_transpose(opened)
            width, height = image.size
            thumb = image.copy()
            thumb.thumbnail((THUMB_WIDTH, THUMB_WIDTH), Image.Resampling.LANCZOS)
            if thumb.mode not in ("RGB", "L"):
                thumb = thumb.convert("RGB")
            thumb.save(thumb_file, format="JPEG", quality=THUMB_QUALITY, optimize=True)
    except (UnidentifiedImageError, OSError) as exc:
        raise CollectorError(f"图片解码失败: {source_url}") from exc
    full_file.write_bytes(data)
    return width, height, len(data)


def process_group(
    group_key: str, entries: list[tuple[str, dict[str, Any]]]
) -> tuple[list[tuple[int, bool]], bool]:
    """处理同一张图片的所有地区记录：只下载一次物理文件，各地区分别保存元数据。

    返回 ([(image_id, is_new), ...], 是否新下载了物理文件)。
    """
    ensure_dirs()
    if not entries:
        return [], False
    best_market, best_item = min(entries, key=lambda e: market_priority(e[0]))
    best_source_url, best_uhd_url = _source_and_uhd(best_item)
    existing = db.get_group_by_key(group_key)
    file_key = file_key_of(group_key)
    full_file = FULL_DIR / f"{file_key}.jpg"
    thumb_file = THUMBS_DIR / f"{file_key}.jpg"

    # 已有更高优先级地区的缓存时直接复用，不覆盖；否则按优先级下载一次
    keep_existing = (
        existing is not None
        and full_file.is_file()
        and thumb_file.is_file()
        and market_priority(existing["source_market"]) <= market_priority(best_market)
    )
    if keep_existing:
        assert existing is not None
        width, height, file_size = (
            int(existing["width"]), int(existing["height"]), int(existing["file_size"])
        )
        source_market = str(existing["source_market"])
        uhd_url = str(existing["uhd_url"] or best_uhd_url)
        downloaded = False
    else:
        width, height, file_size = _download_physical(group_key, best_source_url)
        source_market = best_market
        uhd_url = best_uhd_url
        db.upsert_group(
            group_key=group_key,
            file_key=file_key,
            source_market=source_market,
            width=width,
            height=height,
            file_size=file_size,
            uhd_url=uhd_url,
        )
        downloaded = True
        # 优先地区升级后，清理旧 file_key 的历史文件（若与当前键不同）
        if existing is not None and existing["file_key"] != file_key:
            for folder, rel in ((THUMBS_DIR, existing["thumb_path"]), (FULL_DIR, existing["full_path"])):
                old = folder / str(Path(rel).name)
                if old.is_file():
                    old.unlink(missing_ok=True)

    group_id = int(db.get_group_by_key(group_key)["id"])
    thumb_rel = f"thumbs/{file_key}.jpg"
    full_rel = f"full/{file_key}.jpg"
    results: list[tuple[int, bool]] = []

    for market, item in entries:
        image_key = make_image_key(market, item)
        title = _clean_title(item, _clean_description(item))
        copyright_text = str(item.get("copyright") or "").strip()
        description = _clean_description(item)
        region = MARKETS.get(market, market)
        startdate = normalize_bing_date(str(item["startdate"]))
        enddate = normalize_bing_date(str(item["enddate"]))
        url_base = str(item.get("urlbase") or "")
        source_url, _ = _source_and_uhd(item)
        tags = {
            tag: TAG_WEIGHTS.get(tag, 0)
            for tag in extract_tags(
                title=title,
                copyright=copyright_text,
                description=description,
                region=region,
                startdate=startdate,
            )
        }
        record = {
            "image_key": image_key,
            "group_id": group_id,
            "group_key": group_key,
            "market": market,
            "region": region,
            "startdate": startdate,
            "enddate": enddate,
            "title": title or description[:60],
            "description": description,
            "copyright": copyright_text,
            "copyright_link": str(item.get("copyrightlink") or ""),
            "url_base": url_base,
            "source_url": source_url,
            "uhd_url": uhd_url,
            "thumb_url": f"/media/{thumb_rel}",
            "full_url": f"/media/{full_rel}",
            "thumb_path": thumb_rel,
            "full_path": full_rel,
            "width": width,
            "height": height,
            "file_size": file_size,
            "hsh": str(item.get("hsh") or ""),
            "fetched_at": db.utc_now(),
        }
        results.append(db.upsert_image(record, tags))
    return results, downloaded


def _process_image(market: str, item: dict[str, Any]) -> tuple[int, bool]:
    """单条市场记录入口（兼容旧调用与测试）。"""
    group_key = derive_group_key(str(item.get("urlbase") or ""), str(item.get("hsh") or ""))
    results, _ = process_group(group_key, [(market, item)])
    return results[0]


def fetch_uhd(image: dict[str, Any]) -> str | None:
    """按需下载 4K UHD 原图并缓存到本地，失败时返回 None。"""
    uhd_url = str(image.get("uhd_url") or "")
    if not uhd_url:
        return None
    ensure_dirs()
    group = db.get_group(int(image["group_id"])) if image.get("group_id") else None
    key = str(group["file_key"]) if group else file_key_of(str(image.get("group_key") or ""))
    target = FULL_DIR / f"{key}_UHD.jpg"
    if target.is_file() and target.stat().st_size > 0:
        return str(target)
    try:
        data, content_type = http_get(uhd_url)
        if not content_type.lower().startswith("image/"):
            return None
        with Image.open(io.BytesIO(data)) as opened:
            opened.verify()
        target.write_bytes(data)
        return str(target)
    except (CollectorError, UnidentifiedImageError, OSError):
        logger.warning("UHD 下载失败，回退标准原图: %s", uhd_url)
        return None


_ANCHOR_CACHE: dict[str, tuple[float, date_type]] = {}
ANCHOR_TTL = 600.0  # Bing 当日壁纸切换可能滞后于本地时钟，缓存锚点 10 分钟


def bing_anchor_date(market: str = "zh-CN") -> date_type:
    """探测 Bing idx=0 实际对应的 startdate，避免本地时钟与 CDN 日期不一致导致 idx 算错。"""
    cached = _ANCHOR_CACHE.get(market)
    now = time.monotonic()
    if cached is not None and now - cached[0] < ANCHOR_TTL:
        return cached[1]
    items = fetch_market(market, idx=0, n=1, allow_locale_retry=False)
    if not items:
        raise CollectorError("Bing 接口暂未返回当日壁纸，无法定位日期")
    anchor = date_type.fromisoformat(normalize_bing_date(str(items[0]["startdate"])))
    _ANCHOR_CACHE[market] = (now, anchor)
    return anchor


def date_to_idx(target_date: str, *, anchor: date_type | None = None) -> int:
    """把 YYYY-MM-DD 转换为 Bing HPImageArchive 的 idx（0=最新一天，最多回溯 7 天）。"""
    try:
        parsed = date_type.fromisoformat(str(target_date))
    except ValueError as exc:
        raise ValueError(f"日期格式无效: {target_date}，应为 YYYY-MM-DD") from exc
    base = anchor or date_type.today()
    delta = (base - parsed).days
    if delta < 0:
        raise ValueError(f"无法同步未来日期 {target_date}（Bing 最新为 {base.isoformat()}）")
    if delta >= MAX_ARCHIVE_DAYS:
        raise ValueError(f"Bing 仅提供最近 {MAX_ARCHIVE_DAYS} 天的壁纸，{target_date} 已超出范围")
    return delta


def resolve_date_idx(target_date: str) -> int:
    """以 Bing 实际最新日期为基准计算目标日期的 idx。"""
    return date_to_idx(target_date, anchor=bing_anchor_date())


def sync_window() -> dict[str, str]:
    """返回当前可通过 Bing 接口抓取的日期范围（网络不可用时回退到本地日期）。"""
    try:
        anchor = bing_anchor_date()
    except (CollectorError, ValueError, OSError):
        anchor = date_type.today()
    return {
        "min_date": (anchor - timedelta(days=MAX_ARCHIVE_DAYS - 1)).isoformat(),
        "max_date": anchor.isoformat(),
        "today": date_type.today().isoformat(),
    }


def sync(
    days: int = DEFAULT_DAYS,
    markets: list[str] | None = None,
    *,
    progress: Callable[[str], None] | None = None,
    target_date: str | None = None,
) -> dict[str, Any]:
    """同步最近 N 天或指定单日的壁纸；同一张物理图片只下载一次。

    target_date 为 YYYY-MM-DD 时只抓取这一天（Bing 仅支持最近 8 天）。
    """
    if target_date is not None:
        idx = resolve_date_idx(target_date)
        target_date = date_type.fromisoformat(str(target_date)).isoformat()
        n = 1
        requested_days = 1
    else:
        idx = 0
        n = requested_days = min(max(1, int(days)), MAX_ARCHIVE_DAYS)
    selected = [m for m in (markets or DEFAULT_MARKETS) if m in MARKETS]
    if not selected:
        raise ValueError("没有有效的市场代码")

    if not _SYNC_LOCK.acquire(blocking=False):
        raise CollectorError("已有同步任务正在运行")

    run_id = db.create_sync_run(requested_days, len(selected))
    fetched = inserted = errors = downloaded = fallbacks = 0
    error_samples: list[str] = []
    entries_by_group: dict[str, list[tuple[str, dict[str, Any]]]] = {}

    def report(message: str) -> None:
        logger.info(message)
        if progress is not None:
            progress(message)

    try:
        scope = f"单日 {target_date}（idx={idx}）" if target_date else f"{n} 天"
        report(f"开始同步：{scope} × {len(selected)} 个市场")
        # 阶段一：先拉取全部市场的元数据，才能识别跨市场重复图片并决定优先下载源
        for market in selected:
            try:
                items = fetch_market(market, idx=idx, n=n)
            except (CollectorError, ValueError) as exc:
                errors += 1
                error_samples.append(f"{market}: {exc}")
                report(f"市场 {market} 元数据拉取失败: {exc}")
                continue
            if target_date:
                items = [i for i in items if normalize_bing_date(str(i.get("startdate") or "")) == target_date]
            for item in items:
                url_base = str(item.get("urlbase") or "")
                if is_locale_fallback(market, url_base):
                    fallbacks += 1
                    continue  # Bing 未按请求市场返回本地化版本，跳过以免污染已有各国标题
                group_key = derive_group_key(url_base, str(item.get("hsh") or ""))
                entries_by_group.setdefault(group_key, []).append((market, item))
            report(f"拉取 {market}（{MARKETS[market]}）：{len(items)} 条元数据")

        # 阶段二：按优先级顺序下载各独立图片，并为每个地区保存独立标题/说明
        ordered_groups = sorted(
            entries_by_group.items(),
            key=lambda kv: (min(market_priority(m) for m, _ in kv[1]), kv[0]),
        )
        for group_key, entries in ordered_groups:
            try:
                results, is_downloaded = process_group(group_key, entries)
                fetched += len(results)
                inserted += sum(1 for _, is_new in results if is_new)
                downloaded += int(is_downloaded)
            except (CollectorError, ValueError, KeyError, OSError) as exc:
                errors += len(entries)
                error_samples.append(f"{group_key}: {exc}")
                report(f"图片 {group_key} 处理失败: {exc}")
            db.update_sync_run(
                run_id, fetched=fetched, inserted=inserted, errors=errors,
                detail=f"已处理 {fetched} 条，独立图片 {len(ordered_groups)} 张，新下载 {downloaded} 张",
            )

        detail = (
            f"{scope}：{fetched} 条地区记录去重为 {len(ordered_groups)} 张独立图片，"
            f"新下载 {downloaded} 张，新增记录 {inserted} 条，跳过地区回落 {fallbacks} 条，失败 {errors} 次"
        )
        if error_samples:
            detail += "；首个错误：" + error_samples[0]
        db.update_sync_run(
            run_id, status="done", fetched=fetched, inserted=inserted,
            errors=errors, detail=detail,
        )
        report(detail)
        return {
            "run_id": run_id, "date": target_date, "idx": idx, "days": requested_days,
            "markets": selected, "fetched": fetched, "inserted": inserted,
            "downloaded": downloaded, "groups": len(ordered_groups),
            "fallbacks": fallbacks, "errors": errors,
            "error_samples": error_samples[:5], "detail": detail,
        }
    except Exception as exc:
        db.update_sync_run(
            run_id, status="failed", fetched=fetched, inserted=inserted,
            errors=errors + 1, detail=f"同步异常终止: {exc}",
        )
        raise
    finally:
        _SYNC_LOCK.release()


def sync_date(
    target_date: str,
    markets: list[str] | None = None,
    *,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """单独同步指定日期（YYYY-MM-DD）的壁纸。"""
    return sync(1, markets, progress=progress, target_date=target_date)
