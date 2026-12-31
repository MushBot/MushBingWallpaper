"""SQLite 持久化层：物理图片分组、各市场元数据、标签与同步日志。

使用 WAL 模式支持桌面端/服务器端多线程读写；所有 SQL 均参数化。
同一张壁纸只保留一份物理文件（image_groups），images 表按市场/日期保存各自的标题与说明并引用同一路径。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DB_PATH, FULL_DIR, THUMBS_DIR, ensure_dirs
from .identity import derive_group_key, file_key_of, market_priority

SCHEMA = """
CREATE TABLE IF NOT EXISTS image_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key TEXT NOT NULL UNIQUE,
    file_key TEXT NOT NULL,
    source_market TEXT NOT NULL,
    thumb_path TEXT NOT NULL,
    full_path TEXT NOT NULL,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL DEFAULT 0,
    uhd_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_groups_file_key ON image_groups(file_key);

CREATE TABLE IF NOT EXISTS images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    image_key TEXT NOT NULL UNIQUE,
    group_id INTEGER,
    group_key TEXT NOT NULL DEFAULT '',
    market TEXT NOT NULL,
    region TEXT NOT NULL,
    startdate TEXT NOT NULL,
    enddate TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    copyright TEXT NOT NULL DEFAULT '',
    copyright_link TEXT NOT NULL DEFAULT '',
    url_base TEXT NOT NULL,
    source_url TEXT NOT NULL,
    uhd_url TEXT NOT NULL DEFAULT '',
    thumb_url TEXT NOT NULL,
    full_url TEXT NOT NULL,
    thumb_path TEXT NOT NULL DEFAULT '',
    full_path TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL DEFAULT 0,
    hsh TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_images_startdate ON images(startdate DESC);
CREATE INDEX IF NOT EXISTS idx_images_market ON images(market);
CREATE INDEX IF NOT EXISTS idx_images_region ON images(region);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    weight INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS image_tags (
    image_id INTEGER NOT NULL REFERENCES images(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (image_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_image_tags_tag ON image_tags(tag_id);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    days INTEGER NOT NULL DEFAULT 0,
    markets INTEGER NOT NULL DEFAULT 0,
    fetched INTEGER NOT NULL DEFAULT 0,
    inserted INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'running',
    detail TEXT NOT NULL DEFAULT ''
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    """获取连接并确保关闭；异常时自动回滚。"""
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    """兼容旧版数据库：补齐分组字段、合并重复物理文件并清理冗余文件。"""
    image_columns = {row["name"] for row in conn.execute("PRAGMA table_info(images)").fetchall()}
    if "group_id" not in image_columns:
        conn.execute("ALTER TABLE images ADD COLUMN group_id INTEGER")
    if "group_key" not in image_columns:
        conn.execute("ALTER TABLE images ADD COLUMN group_key TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_images_group_id ON images(group_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_images_group_key ON images(group_key)")
    tag_columns = {row["name"] for row in conn.execute("PRAGMA table_info(tags)").fetchall()}
    if "weight" not in tag_columns:
        conn.execute("ALTER TABLE tags ADD COLUMN weight INTEGER NOT NULL DEFAULT 0")

    rows = [dict(r) for r in conn.execute("SELECT * FROM images").fetchall()]
    if not rows:
        return

    if any(not r["group_key"] for r in rows):
        for row in rows:
            if not row["group_key"]:
                group_key = derive_group_key(row["url_base"], row["hsh"], row["image_key"])
                conn.execute("UPDATE images SET group_key = ? WHERE id = ?", (group_key, row["id"]))
                row["group_key"] = group_key
        rows = [dict(r) for r in conn.execute("SELECT * FROM images").fetchall()]

    # 已存在分组时无需重复迁移，仅补齐缺失分组的记录
    existing_keys = {r["group_key"] for r in conn.execute("SELECT group_key FROM image_groups").fetchall()}
    by_group: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["group_key"] not in existing_keys or row["group_id"] is None:
            by_group.setdefault(row["group_key"], []).append(row)
    if not by_group:
        return

    for group_key, items in by_group.items():
        winner = min(items, key=lambda r: (market_priority(r["market"]), r["id"]))
        file_key = file_key_of(group_key)
        thumb_rel = f"thumbs/{file_key}.jpg"
        full_rel = f"full/{file_key}.jpg"
        cur = conn.execute(
            "SELECT id FROM image_groups WHERE group_key = ?", (group_key,)
        ).fetchone()
        if cur is None:
            conn.execute(
                "INSERT INTO image_groups "
                "(group_key, file_key, source_market, thumb_path, full_path, width, height, "
                "file_size, uhd_url, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    group_key, file_key, winner["market"], thumb_rel, full_rel,
                    winner["width"], winner["height"], winner["file_size"],
                    winner["uhd_url"], utc_now(),
                ),
            )
            group_id = int(conn.execute(
                "SELECT id FROM image_groups WHERE group_key = ?", (group_key,)
            ).fetchone()[0])
        else:
            group_id = int(cur["id"])
            conn.execute(
                "UPDATE image_groups SET source_market = ?, width = ?, height = ?, "
                "file_size = ?, uhd_url = ? WHERE id = ?",
                (winner["market"], winner["width"], winner["height"],
                 winner["file_size"], winner["uhd_url"], group_id),
            )

        # 统一所有地区记录指向同一物理文件
        for item in items:
            conn.execute(
                "UPDATE images SET group_id = ?, thumb_path = ?, full_path = ?, "
                "thumb_url = ?, full_url = ?, width = ?, height = ?, file_size = ?, "
                "uhd_url = ? WHERE id = ?",
                (
                    group_id, thumb_rel, full_rel, f"/media/{thumb_rel}", f"/media/{full_rel}",
                    winner["width"], winner["height"], winner["file_size"],
                    winner["uhd_url"], item["id"],
                ),
            )

        # 把优先地区的物理文件复制/改名为稳定 file_key，并删除其它地区的重复文件
        src_thumb = THUMBS_DIR / Path(winner["thumb_path"]).name
        src_full = FULL_DIR / Path(winner["full_path"]).name
        dst_thumb = THUMBS_DIR / f"{file_key}.jpg"
        dst_full = FULL_DIR / f"{file_key}.jpg"
        if src_thumb.is_file() and src_thumb != dst_thumb and not dst_thumb.is_file():
            src_thumb.rename(dst_thumb)
        if src_full.is_file() and src_full != dst_full and not dst_full.is_file():
            src_full.rename(dst_full)

        for item in items:
            if item["market"] == winner["market"]:
                continue
            for folder in (THUMBS_DIR, FULL_DIR):
                candidate = folder / f"{item['image_key']}.jpg"
                if candidate.is_file() and candidate.name not in (dst_thumb.name, dst_full.name):
                    candidate.unlink(missing_ok=True)


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def upsert_group(
    *,
    group_key: str,
    file_key: str,
    source_market: str,
    width: int,
    height: int,
    file_size: int,
    uhd_url: str,
) -> int:
    """写入或更新物理图片分组信息，返回 group_id。"""
    thumb_rel = f"thumbs/{file_key}.jpg"
    full_rel = f"full/{file_key}.jpg"
    with connection() as conn:
        existing = conn.execute("SELECT source_market FROM image_groups WHERE group_key = ?", (group_key,)).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO image_groups "
                "(group_key, file_key, source_market, thumb_path, full_path, width, height, "
                "file_size, uhd_url, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (group_key, file_key, source_market, thumb_rel, full_rel,
                 width, height, file_size, uhd_url, utc_now()),
            )
        else:
            conn.execute(
                "UPDATE image_groups SET source_market = ?, width = ?, height = ?, "
                "file_size = ?, uhd_url = ? WHERE group_key = ?",
                (source_market, width, height, file_size, uhd_url, group_key),
            )
        row = conn.execute("SELECT id FROM image_groups WHERE group_key = ?", (group_key,)).fetchone()
        assert row is not None
        return int(row["id"])


def get_group(group_id: int) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute("SELECT * FROM image_groups WHERE id = ?", (group_id,)).fetchone()
    return dict(row) if row is not None else None


def get_group_by_key(group_key: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute("SELECT * FROM image_groups WHERE group_key = ?", (group_key,)).fetchone()
    return dict(row) if row is not None else None


def upsert_image(record: dict[str, Any], tags: list[str] | dict[str, int]) -> tuple[int, bool]:
    """插入或更新单个市场记录及其标签，返回 (image_id, 是否为新插入)。

    tags 可以是标签列表，也可以是 {标签名: 权重} 映射（用于热门标签排序）。
    """
    fields = [
        "image_key", "group_id", "group_key", "market", "region", "startdate", "enddate",
        "title", "description", "copyright", "copyright_link", "url_base",
        "source_url", "uhd_url", "thumb_url", "full_url", "thumb_path",
        "full_path", "width", "height", "file_size", "hsh", "fetched_at",
    ]
    values = [record.get(field, "" if field not in ("width", "height", "file_size", "group_id") else 0) for field in fields]
    columns = ", ".join(fields)
    placeholders = ", ".join("?" for _ in fields)
    updates = ", ".join(f"{field}=excluded.{field}" for field in fields if field != "image_key")

    with connection() as conn:
        before = conn.execute(
            "SELECT id FROM images WHERE image_key = ?", (record["image_key"],)
        ).fetchone()
        conn.execute(
            f"INSERT INTO images ({columns}) VALUES ({placeholders}) "
            f"ON CONFLICT(image_key) DO UPDATE SET {updates}",
            values,
        )
        row = conn.execute(
            "SELECT id FROM images WHERE image_key = ?", (record["image_key"],)
        ).fetchone()
        assert row is not None
        image_id = int(row["id"])

        conn.execute("DELETE FROM image_tags WHERE image_id = ?", (image_id,))
        tag_items = (
            list(tags.items()) if isinstance(tags, dict)
            else [(tag, 0) for tag in tags]
        )
        for tag, weight in dict(tag_items).items():
            clean = tag.strip()
            if not clean:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO tags (name, weight) VALUES (?, ?)",
                (clean, int(weight)),
            )
            conn.execute(
                "UPDATE tags SET weight = MAX(weight, ?) WHERE name = ?",
                (int(weight), clean),
            )
            tag_row = conn.execute("SELECT id FROM tags WHERE name = ?", (clean,)).fetchone()
            if tag_row is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO image_tags (image_id, tag_id) VALUES (?, ?)",
                    (image_id, int(tag_row["id"])),
                )
    return image_id, before is None


def _attach_tags(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """批量补齐标签，避免逐行查询造成 N+1。"""
    if not rows:
        return rows
    ids = [row["id"] for row in rows]
    placeholders = ",".join("?" for _ in ids)
    tag_rows = conn.execute(
        f"SELECT it.image_id, t.name FROM image_tags it "
        f"JOIN tags t ON t.id = it.tag_id WHERE it.image_id IN ({placeholders}) "
        f"ORDER BY t.name",
        ids,
    ).fetchall()
    mapping: dict[int, list[str]] = {image_id: [] for image_id in ids}
    for item in tag_rows:
        mapping[int(item["image_id"])].append(str(item["name"]))
    for row in rows:
        row["tags"] = mapping[int(row["id"])]
    return rows


def get_image(image_id: int) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result = _attach_tags(conn, [result])[0]
        group_id = result.get("group_id")
        if group_id is not None:
            variants = conn.execute(
                "SELECT * FROM images WHERE group_id = ?", (group_id,)
            ).fetchall()
            result["variants"] = _attach_tags(conn, [dict(v) for v in variants])
        else:
            result["variants"] = [result]
        result["variants"].sort(
            key=lambda v: (market_priority(v["market"]), v["startdate"], v["id"])
        )
        return result


def get_image_by_key(image_key: str) -> dict[str, Any] | None:
    with connection() as conn:
        row = conn.execute("SELECT * FROM images WHERE image_key = ?", (image_key,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        return _attach_tags(conn, [result])[0]


def _build_where(
    *, date: str | None, market: str | None, tag: str | None, q: str | None
) -> tuple[str, list[Any]]:
    where: list[str] = []
    params: list[Any] = []
    if date:
        where.append("i.startdate = ?")
        params.append(date)
    if market:
        where.append("i.market = ?")
        params.append(market)
    if tag:
        where.append(
            "EXISTS (SELECT 1 FROM image_tags it JOIN tags t ON t.id = it.tag_id "
            "WHERE it.image_id = i.id AND t.name = ?)"
        )
        params.append(tag)
    if q:
        pattern = f"%{_escape_like(q.strip())}%"
        where.append(
            "(i.title LIKE ? ESCAPE '\\' OR i.copyright LIKE ? ESCAPE '\\' "
            "OR i.description LIKE ? ESCAPE '\\' OR i.region LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern] * 4)
    return (" WHERE " + " AND ".join(where) if where else ""), params


def list_images(
    *,
    date: str | None = None,
    market: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 60,
    sort: str = "date_desc",
) -> tuple[list[dict[str, Any]], int]:
    """按日期/地区/标签/关键词筛选原始市场记录，返回 (当前页列表, 总数)。"""
    page = max(1, page)
    page_size = min(max(1, page_size), 120)
    clause, params = _build_where(date=date, market=market, tag=tag, q=q)
    order_by = "i.startdate DESC, i.id ASC" if sort == "date_desc" else "i.id DESC"

    with connection() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) FROM images i{clause}", params).fetchone()[0])
        rows = conn.execute(
            f"SELECT i.* FROM images i{clause} ORDER BY {order_by} LIMIT ? OFFSET ?",
            [*params, page_size, (page - 1) * page_size],
        ).fetchall()
        results = _attach_tags(conn, [dict(r) for r in rows])
    return results, total


def list_grouped_images(
    *,
    date: str | None = None,
    market: str | None = None,
    tag: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 60,
    sort: str = "date_desc",
) -> tuple[list[dict[str, Any]], int]:
    """按独立图片分组返回：同一张图只出一条记录，并附上所有引用它的地区元数据。"""
    page = max(1, page)
    page_size = min(max(1, page_size), 120)
    clause, params = _build_where(date=date, market=market, tag=tag, q=q)

    with connection() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT i.* FROM images i{clause} ORDER BY i.startdate DESC, i.id ASC",
            params,
        ).fetchall()]
        _attach_tags(conn, rows)

    groups: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        key = row["group_id"] if row["group_id"] is not None else -row["id"]
        groups.setdefault(int(key), []).append(row)

    summaries: list[dict[str, Any]] = []
    for items in groups.values():
        items.sort(key=lambda r: (market_priority(r["market"]), r["startdate"], r["id"]))
        winner = items[0]
        regions = [
            {
                "market": v["market"],
                "region": v["region"],
                "title": v["title"],
                "description": v["description"],
                "copyright": v["copyright"],
                "copyright_link": v["copyright_link"],
                "startdate": v["startdate"],
            }
            for v in items
        ]
        merged_tags = list(dict.fromkeys(t for v in items for t in v["tags"]))[:12]
        summary = dict(winner)
        summary["regions"] = regions
        summary["market_count"] = len(regions)
        summary["tags"] = merged_tags
        summaries.append(summary)

    if sort == "date_desc":
        summaries.sort(key=lambda s: (s["startdate"], -market_priority(s["market"])), reverse=True)
    else:
        summaries.sort(key=lambda s: s["id"], reverse=True)

    total = len(summaries)
    start = (page - 1) * page_size
    return summaries[start:start + page_size], total


def calendar_days(year: int, month: int) -> dict[str, int]:
    """返回指定年月中每天独立图片数量，键为 YYYY-MM-DD。"""
    prefix = f"{year:04d}-{month:02d}-"
    end = f"{year + 1:04d}-01-" if month == 12 else f"{year:04d}-{month + 1:02d}-"
    with connection() as conn:
        rows = conn.execute(
            "SELECT startdate, COUNT(DISTINCT COALESCE(group_id, id)) AS cnt FROM images "
            "WHERE startdate >= ? AND startdate < ? GROUP BY startdate",
            (prefix, end),
        ).fetchall()
    return {str(r["startdate"]): int(r["cnt"]) for r in rows}


def hot_tags(limit: int = 10) -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT t.name, COUNT(it.image_id) AS count FROM tags t "
            "JOIN image_tags it ON it.tag_id = t.id "
            "GROUP BY t.id ORDER BY (COUNT(*) * (1 + t.weight)) DESC, t.name ASC LIMIT ?",
            (limit,),
        ).fetchall()
    return [{"name": str(r["name"]), "count": int(r["count"])} for r in rows]


def search_tags(q: str, limit: int = 10) -> list[dict[str, Any]]:
    pattern = f"%{_escape_like(q.strip())}%"
    with connection() as conn:
        rows = conn.execute(
            "SELECT t.name, COUNT(it.image_id) AS count FROM tags t "
            "JOIN image_tags it ON it.tag_id = t.id "
            "WHERE t.name LIKE ? ESCAPE '\\' "
            "GROUP BY t.id ORDER BY (COUNT(*) * (1 + t.weight)) DESC, t.name ASC LIMIT ?",
            (pattern, limit),
        ).fetchall()
    return [{"name": str(r["name"]), "count": int(r["count"])} for r in rows]


def all_tags() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT t.name, COUNT(it.image_id) AS count FROM tags t "
            "JOIN image_tags it ON it.tag_id = t.id "
            "GROUP BY t.id ORDER BY count DESC, t.name ASC"
        ).fetchall()
    return [{"name": str(r["name"]), "count": int(r["count"])} for r in rows]


def stats() -> dict[str, Any]:
    with connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total_records, COUNT(DISTINCT startdate) AS total_days, "
            "COUNT(DISTINCT market) AS total_markets, "
            "MIN(startdate) AS min_date, MAX(startdate) AS max_date FROM images"
        ).fetchone()
        group_row = conn.execute(
            "SELECT COUNT(*) AS total_images, COALESCE(SUM(file_size), 0) AS total_bytes "
            "FROM image_groups"
        ).fetchone()
        dup = conn.execute(
            "SELECT COALESCE(SUM((cnt - 1) * file_size), 0) AS saved FROM "
            "(SELECT COUNT(*) AS cnt, MAX(file_size) AS file_size FROM images "
            "GROUP BY COALESCE(group_id, id))"
        ).fetchone()[0]
        tag_count = conn.execute("SELECT COUNT(*) FROM tags").fetchone()[0]
    total_images = int(group_row["total_images"])
    total_records = int(row["total_records"])
    return {
        "total_images": total_images,          # 独立物理图片数
        "total_records": total_records,        # 各地区元数据记录数
        "total_days": int(row["total_days"]),
        "total_markets": int(row["total_markets"]),
        "total_bytes": int(group_row["total_bytes"]),  # 实际磁盘占用
        "saved_files": max(0, total_records - total_images),
        "saved_bytes": int(dup),
        "min_date": row["min_date"],
        "max_date": row["max_date"],
        "total_tags": int(tag_count),
    }


def markets_with_counts() -> list[dict[str, Any]]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT market, region, COUNT(*) AS count FROM images "
            "GROUP BY market ORDER BY count DESC, market ASC"
        ).fetchall()
    return [{"market": str(r["market"]), "region": str(r["region"]), "count": int(r["count"])} for r in rows]


def create_sync_run(days: int, markets: int) -> int:
    with connection() as conn:
        cur = conn.execute(
            "INSERT INTO sync_runs (started_at, days, markets, status) VALUES (?, ?, ?, 'running')",
            (utc_now(), days, markets),
        )
        return int(cur.lastrowid)


def update_sync_run(
    run_id: int,
    *,
    status: str = "running",
    fetched: int | None = None,
    inserted: int | None = None,
    errors: int | None = None,
    detail: str | None = None,
) -> None:
    sets = ["status = ?"]
    params: list[Any] = [status]
    if status == "done":
        sets.append("finished_at = ?")
        params.append(utc_now())
    for field, value in (("fetched", fetched), ("inserted", inserted), ("errors", errors), ("detail", detail)):
        if value is not None:
            sets.append(f"{field} = ?")
            params.append(value)
    params.append(run_id)
    with connection() as conn:
        conn.execute(f"UPDATE sync_runs SET {', '.join(sets)} WHERE id = ?", params)


def latest_sync_run() -> dict[str, Any]:
    with connection() as conn:
        row = conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row is not None else {"status": "idle", "detail": "尚未同步"}
