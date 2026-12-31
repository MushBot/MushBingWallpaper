"""单元测试与接口测试（不依赖外网）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from datetime import date as date_type, timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bing_wallpapers import app as app_module
from bing_wallpapers import collector, db
from bing_wallpapers.identity import is_locale_fallback
from bing_wallpapers.tags import extract_tags, normalize_bing_date


def test_locale_fallback_detection() -> None:
    assert is_locale_fallback("en-US", "/th?id=OHR.LondonNYE_ZH-CN5407461757") is True
    assert is_locale_fallback("de-DE", "/th?id=OHR.LondonNYE_EN-US8069987053") is True
    assert is_locale_fallback("zh-CN", "/th?id=OHR.LondonNYE_ZH-CN5407461757") is False
    assert is_locale_fallback("en-US", "/th?id=OHR.CastleCalascio_EN-US8069987053") is False
    assert is_locale_fallback("ko-KR", "/th?id=OHR.CastleCalascio_ROW5486259144") is False


def test_normalize_bing_date() -> None:
    assert normalize_bing_date("20261230") == "2026-12-30"
    assert normalize_bing_date("2026-12-30") == "2026-12-30"
    with pytest.raises(ValueError):
        normalize_bing_date("20261340")


def test_extract_tags() -> None:
    tags = extract_tags(
        title="云端城堡",
        copyright="意大利阿布鲁佐的城堡与雪山 (© Test/Adobe Stock)",
        description="",
        region="中国大陆",
        startdate="2026-12-30",
    )
    assert "建筑" in tags
    assert "雪山" in tags
    assert "意大利" in tags
    assert "中国大陆" in tags
    assert "2026-12-30" not in tags  # 日期单独展示，不混入标签


def test_process_image_creates_cache_and_skips_second_download(
    isolated: Path, sample_jpeg: bytes, sample_item: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"count": 0}

    def fake_http_get(url: str, **kwargs: Any) -> tuple[bytes, str]:
        calls["count"] += 1
        return sample_jpeg, "image/jpeg"

    monkeypatch.setattr(collector, "http_get", fake_http_get)
    image_id, is_new = collector._process_image("zh-CN", sample_item)
    assert is_new is True
    assert calls["count"] == 1

    row = db.get_image(image_id)
    assert row is not None
    assert (row["width"], row["height"], row["file_size"]) == (1920, 1080, len(sample_jpeg))
    assert row["startdate"] == "2026-12-30"
    assert row["region"] == "中国大陆"
    assert "建筑" in row["tags"]

    thumb = isolated / row["thumb_path"]
    full = isolated / row["full_path"]
    assert thumb.is_file() and full.is_file()
    with Image.open(thumb) as opened:
        assert opened.width <= 640 and opened.height <= 640

    _, is_new_again = collector._process_image("zh-CN", sample_item)
    assert is_new_again is False
    assert calls["count"] == 1  # 命中本地缓存，未重复下载


def test_api_endpoints(
    isolated: Path, sample_jpeg: bytes, sample_item: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(collector, "http_get", lambda url, **kwargs: (sample_jpeg, "image/jpeg"))
    image_id, _ = collector._process_image("zh-CN", sample_item)
    client = TestClient(app_module.app)

    assert client.get("/api/health").json()["status"] == "ok"
    assert 'Bing 全球壁纸' in client.get("/").text

    stats = client.get("/api/stats").json()
    assert stats["total_images"] == 1
    assert stats["total_markets"] == 1

    cal = client.get("/api/calendar?year=2026&month=12").json()
    assert cal["days"] == {"2026-12-30": 1}

    listing = client.get("/api/images?date=2026-12-30&tag=%E5%BB%BA%E7%AD%91").json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == image_id

    detail = client.get(f"/api/images/{image_id}").json()
    assert detail["title"] == "云端城堡"
    assert detail["description"] == "意大利阿布鲁佐的城堡与雪山"

    hot = client.get("/api/tags/hot?limit=10").json()["items"]
    assert 3 <= len(hot) <= 10
    assert all(item["count"] == 1 for item in hot)
    assert "建筑" in {item["name"] for item in hot}

    suggest = client.get("/api/tags/search?q=%E5%BB%BA%E7%AD%91").json()["items"]
    assert any(t["name"] == "建筑" for t in suggest)

    thumb_resp = client.get(detail["thumb_url"])
    assert thumb_resp.status_code == 200
    assert thumb_resp.headers["content-type"].startswith("image/jpeg")

    download = client.get(f"/api/images/{image_id}/download")
    assert download.status_code == 200
    assert "attachment" in download.headers["content-disposition"]
    assert len(download.content) == len(sample_jpeg)

    assert client.get("/media/thumbs/../../wallpapers.db").status_code in (400, 404)
    assert client.get("/api/images/99999").status_code == 404


def test_dedup_priority_and_grouped_api(
    isolated: Path, sample_jpeg: bytes, sample_item: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一张图多国复用：只下载优先地区一次，但各国标题说明全部保留。"""
    calls = {"count": 0}

    def fake_http_get(url: str, **kwargs: Any) -> tuple[bytes, str]:
        calls["count"] += 1
        return sample_jpeg, "image/jpeg"

    monkeypatch.setattr(collector, "http_get", fake_http_get)

    def make_item(market: str, title: str, copyright: str) -> dict[str, Any]:
        return {
            **sample_item,
            "urlbase": f"/th?id=OHR.TestImage_{market}1234567890",
            "url": f"/th?id=OHR.TestImage_{market}1234567890_1920x1080.jpg",
            "title": title,
            "copyright": copyright,
        }

    entries = [
        ("ja-JP", make_item("ja-JP", "空の城", "イタリアの城 (© Test)")),
        ("en-US", make_item("en-US", "A fortress in the sky", "Rocca Calascio, Italy (© Test)")),
        ("zh-CN", make_item("zh-CN", "云端城堡", "意大利阿布鲁佐的城堡 (© Test)")),
    ]
    results, downloaded = collector.process_group("OHR.TestImage", entries)
    assert downloaded is True
    assert calls["count"] == 1  # 仅下载一次物理文件
    assert len(results) == 3

    group = db.get_group_by_key("OHR.TestImage")
    assert group is not None and group["source_market"] == "zh-CN"  # 优先中国
    assert len(list((isolated / "thumbs").glob("*.jpg"))) == 1
    assert len(list((isolated / "full").glob("*.jpg"))) == 1

    rows, total = db.list_images(date="2026-12-30")
    assert total == 3
    assert len({r["thumb_path"] for r in rows}) == 1
    assert {r["title"] for r in rows} == {"空の城", "A fortress in the sky", "云端城堡"}

    client = TestClient(app_module.app)
    grouped = client.get("/api/images/grouped?date=2026-12-30").json()
    assert grouped["total"] == 1  # 只显示一张独立图片
    item = grouped["items"][0]
    assert item["title"] == "云端城堡"  # 优先地区标题
    assert item["market_count"] == 3
    assert {r["market"] for r in item["regions"]} == {"zh-CN", "en-US", "ja-JP"}

    detail = client.get(f"/api/images/{item['id']}").json()
    assert len(detail["variants"]) == 3
    assert detail["variants"][0]["market"] == "zh-CN"
    assert any(v["title"] == "空の城" for v in detail["variants"])

    download = client.get(f"/api/images/{item['id']}/download")
    assert download.status_code == 200
    assert download.content == sample_jpeg

    # 再同步低优先级地区时复用已有高优先级文件，不重复下载
    _, again = collector.process_group("OHR.TestImage", [entries[1]])
    assert again is False
    assert calls["count"] == 1


def test_date_to_idx_and_sync_window(monkeypatch: pytest.MonkeyPatch) -> None:
    today = date_type.today()
    anchor = today - timedelta(days=1)  # 模拟 Bing CDN 日期滞后一天
    assert collector.date_to_idx(today.isoformat(), anchor=today) == 0
    assert collector.date_to_idx((today - timedelta(days=3)).isoformat(), anchor=today) == 3
    assert collector.date_to_idx((today - timedelta(days=7)).isoformat(), anchor=today) == 7
    assert collector.date_to_idx((anchor - timedelta(days=2)).isoformat(), anchor=anchor) == 2
    with pytest.raises(ValueError, match="未来日期"):
        collector.date_to_idx((today + timedelta(days=1)).isoformat(), anchor=today)
    with pytest.raises(ValueError, match="超出范围"):
        collector.date_to_idx((today - timedelta(days=8)).isoformat(), anchor=today)
    with pytest.raises(ValueError, match="日期格式无效"):
        collector.date_to_idx("2026/12/30", anchor=today)
    monkeypatch.setattr(collector, "bing_anchor_date", lambda market="zh-CN": anchor)
    window = collector.sync_window()
    assert window["max_date"] == anchor.isoformat()
    assert window["min_date"] == (anchor - timedelta(days=7)).isoformat()


def test_single_date_sync_uses_idx_and_filters_date(
    isolated: Path, sample_jpeg: bytes, sample_item: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    anchor = date_type.today() - timedelta(days=1)
    target = anchor - timedelta(days=2)
    compact = target.strftime("%Y%m%d")
    other = (anchor - timedelta(days=1)).strftime("%Y%m%d")
    seen: dict[str, Any] = {}

    monkeypatch.setattr(collector, "bing_anchor_date", lambda market="zh-CN": anchor)

    def fake_fetch_market(market: str, idx: int = 0, n: int = 8, **kwargs: Any) -> list[dict[str, Any]]:
        seen["idx"] = idx
        seen["n"] = n
        seen["market"] = market
        return [
            {**sample_item, "startdate": compact, "enddate": compact, "title": "单日同步图"},
            {**sample_item, "startdate": other, "enddate": other,
             "urlbase": "/th?id=OHR.OtherDay_ZH-CN9876543210", "url": "/th?id=OHR.OtherDay_ZH-CN9876543210_1920x1080.jpg"},
        ]

    monkeypatch.setattr(collector, "fetch_market", fake_fetch_market)
    monkeypatch.setattr(collector, "http_get", lambda url, **kwargs: (sample_jpeg, "image/jpeg"))

    result = collector.sync_date(target.isoformat(), ["zh-CN"])
    assert seen == {"idx": 2, "n": 1, "market": "zh-CN"}
    assert result["date"] == target.isoformat()
    assert result["inserted"] == 1
    rows, total = db.list_images(date=target.isoformat())
    assert total == 1
    assert rows[0]["title"] == "单日同步图"
    _, total_all = db.list_images()
    assert total_all == 1  # 非目标日期的条目已被过滤


def test_api_single_date_sync_route(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app_module.app)
    anchor = date_type.today() - timedelta(days=1)
    monkeypatch.setattr(collector, "bing_anchor_date", lambda market="zh-CN": anchor)
    status = client.get("/api/sync/status").json()
    assert "window" in status and status["window"]["max_date"] == anchor.isoformat()

    captured: dict[str, Any] = {}
    monkeypatch.setattr(collector, "sync", lambda *a, **kw: captured.update(args=a, kwargs=kw))
    monkeypatch.setattr(collector, "resolve_date_idx", lambda d: collector.date_to_idx(d, anchor=anchor))
    target = (anchor - timedelta(days=1)).isoformat()
    resp = client.post("/api/sync", json={"date": target})
    assert resp.status_code == 200
    assert resp.json()["date"] == target
    assert captured["kwargs"]["target_date"] == target

    too_old = (anchor - timedelta(days=30)).isoformat()
    assert client.post("/api/sync", json={"date": too_old}).status_code == 400
    assert client.post("/api/sync", json={"date": "not-a-date"}).status_code == 422
