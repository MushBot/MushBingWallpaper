"""FastAPI 服务：图片/日历/标签/同步/下载接口与静态页面。"""

from __future__ import annotations

import re
import threading
from contextlib import asynccontextmanager
from datetime import date as date_type
from pathlib import Path
from typing import Any, AsyncIterator, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import collector, db
from .config import DEFAULT_DAYS, DESKTOP_MODE, FULL_DIR, MARKETS, STATIC_DIR, THUMBS_DIR

_MEDIA_NAME = re.compile(r"^[a-f0-9]{24}(_UHD)?\.jpg$")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    db.init_db()
    yield


app = FastAPI(title="Bing 全球壁纸归档", version="1.0.0", lifespan=lifespan)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class SyncRequest(BaseModel):
    days: int = Field(default=DEFAULT_DAYS, ge=1, le=collector.MAX_ARCHIVE_DAYS)
    markets: Optional[List[str]] = None
    date: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


def _serialize_image(row: dict[str, Any]) -> dict[str, Any]:
    row["download_url"] = f"/api/images/{row['id']}/download"
    return row


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "syncing": collector.is_syncing(), "desktop": DESKTOP_MODE}


@app.get("/api/desktop")
def desktop_info() -> dict[str, Any]:
    return {"desktop": DESKTOP_MODE}


@app.post("/api/shutdown")
def shutdown_desktop() -> dict[str, Any]:
    """仅桌面版可用：延迟触发退出事件，保证响应先返回。"""
    if not DESKTOP_MODE:
        raise HTTPException(status_code=403, detail="仅在桌面版可用")
    event = getattr(app.state, "shutdown_event", None)
    if event is None:
        raise HTTPException(status_code=404, detail="未注册桌面退出钩子")
    threading.Timer(0.3, event.set).start()
    return {"ok": True}


@app.get("/api/stats")
def get_stats() -> dict[str, Any]:
    return db.stats()


@app.get("/api/calendar")
def get_calendar(
    year: int = Query(default_factory=lambda: date_type.today().year, ge=1900, le=2100),
    month: int = Query(default_factory=lambda: date_type.today().month, ge=1, le=12),
) -> dict[str, Any]:
    return {"year": year, "month": month, "days": db.calendar_days(year, month)}


@app.get("/api/images")
def get_images(
    date: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    market: Optional[str] = None,
    tag: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=60, ge=1, le=120),
    sort: str = Query(default="date_desc", pattern=r"^(date_desc|id_desc)$"),
) -> dict[str, Any]:
    rows, total = db.list_images(
        date=date, market=market, tag=tag, q=q,
        page=page, page_size=page_size, sort=sort,
    )
    return {
        "items": [_serialize_image(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
    }


@app.get("/api/images/grouped")
def get_grouped_images(
    date: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    market: Optional[str] = None,
    tag: Optional[str] = None,
    q: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=60, ge=1, le=120),
    sort: str = Query(default="date_desc", pattern=r"^(date_desc|id_desc)$"),
) -> dict[str, Any]:
    """按独立图片分组返回：同一张图只出现一次，并附所有引用它的地区标签。"""
    rows, total = db.list_grouped_images(
        date=date, market=market, tag=tag, q=q,
        page=page, page_size=page_size, sort=sort,
    )
    return {
        "items": [_serialize_image(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
    }


@app.get("/api/images/{image_id}")
def get_image_detail(image_id: int) -> dict[str, Any]:
    row = db.get_image(image_id)
    if row is None:
        raise HTTPException(status_code=404, detail="图片不存在")
    return _serialize_image(row)


@app.get("/api/images/{image_id}/download")
def download_image(image_id: int, quality: str = Query(default="standard", pattern=r"^(standard|uhd)$")) -> FileResponse:
    row = db.get_image(image_id)
    if row is None:
        raise HTTPException(status_code=404, detail="图片不存在")

    group = db.get_group(int(row["group_id"])) if row.get("group_id") else None
    file_key = str(group["file_key"]) if group else str(row["image_key"])
    target: Optional[Path] = None
    suffix = ""
    if quality == "uhd":
        uhd_file = FULL_DIR / f"{file_key}_UHD.jpg"
        if uhd_file.is_file() and uhd_file.stat().st_size > 0:
            target = uhd_file
            suffix = "_UHD"
        else:
            result = collector.fetch_uhd(row)
            if result:
                target = Path(result)
                suffix = "_UHD"
    if target is None:
        target = FULL_DIR / f"{file_key}.jpg"

    if not target.is_file():
        raise HTTPException(status_code=404, detail="本地图片文件缺失，请重新同步")

    # 下载文件名只保留安全字符，并附市场与日期以便归档
    safe_title = re.sub(r"[\\/:*?\"<>|\s]+", "_", str(row["title"] or "bing")).strip("_")[:40]
    filename = f"bing_{row['startdate']}_{row['market']}_{safe_title}{suffix}.jpg"
    return FileResponse(
        target,
        media_type="image/jpeg",
        filename=filename,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/tags/hot")
def get_hot_tags(limit: int = Query(default=10, ge=1, le=50)) -> dict[str, Any]:
    return {"items": db.hot_tags(limit)}


@app.get("/api/tags/search")
def get_tag_matches(q: str = "", limit: int = Query(default=10, ge=1, le=50)) -> dict[str, Any]:
    return {"items": db.search_tags(q, limit)}


@app.get("/api/tags")
def get_all_tags() -> dict[str, Any]:
    return {"items": db.all_tags()}


@app.get("/api/markets")
def get_markets() -> dict[str, Any]:
    counts = {item["market"]: item["count"] for item in db.markets_with_counts()}
    return {
        "items": [
            {"market": code, "region": name, "count": counts.get(code, 0)}
            for code, name in MARKETS.items()
        ]
    }


@app.get("/api/sync/status")
def sync_status() -> dict[str, Any]:
    return {
        "syncing": collector.is_syncing(),
        "latest": db.latest_sync_run(),
        "window": collector.sync_window(),
    }


@app.post("/api/sync")
def trigger_sync(payload: SyncRequest) -> dict[str, Any]:
    markets = payload.markets
    if markets is not None:
        invalid = [m for m in markets if m not in MARKETS]
        if invalid or not markets:
            raise HTTPException(status_code=400, detail=f"无效市场代码: {invalid or '空列表'}")
    if collector.is_syncing():
        raise HTTPException(status_code=409, detail="已有同步任务正在运行")
    if payload.date is not None:
        try:
            collector.resolve_date_idx(payload.date)
        except (ValueError, collector.CollectorError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    thread = threading.Thread(
        target=collector.sync,
        args=(payload.days, markets),
        kwargs={"target_date": payload.date},
        daemon=True,
        name="bing-wallpaper-sync",
    )
    thread.start()
    return {
        "started": True, "date": payload.date, "days": payload.days,
        "markets": markets or "默认市场", "status": "running",
    }


@app.get("/media/thumbs/{filename}")
def serve_thumb(filename: str) -> FileResponse:
    if not _MEDIA_NAME.fullmatch(filename):
        raise HTTPException(status_code=400, detail="非法文件名")
    path = THUMBS_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="缩略图不存在")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/media/full/{filename}")
def serve_full(filename: str) -> FileResponse:
    if not _MEDIA_NAME.fullmatch(filename):
        raise HTTPException(status_code=400, detail="非法文件名")
    path = FULL_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="原图不存在")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})
