"""测试隔离：使用临时目录作为 SQLite 与图片缓存根目录。"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Iterator

import pytest
from PIL import Image

from bing_wallpapers import app, collector, config, db


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "wallpapers.db")
    monkeypatch.setattr(config, "THUMBS_DIR", tmp_path / "thumbs")
    monkeypatch.setattr(config, "FULL_DIR", tmp_path / "full")
    monkeypatch.setattr(db, "DB_PATH", config.DB_PATH)
    monkeypatch.setattr(db, "THUMBS_DIR", config.THUMBS_DIR)
    monkeypatch.setattr(db, "FULL_DIR", config.FULL_DIR)
    monkeypatch.setattr(collector, "THUMBS_DIR", config.THUMBS_DIR)
    monkeypatch.setattr(collector, "FULL_DIR", config.FULL_DIR)
    monkeypatch.setattr(app, "THUMBS_DIR", config.THUMBS_DIR)
    monkeypatch.setattr(app, "FULL_DIR", config.FULL_DIR)
    config.ensure_dirs()
    db.init_db()
    yield tmp_path


@pytest.fixture
def sample_jpeg() -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (1920, 1080), (64, 128, 210))
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


@pytest.fixture
def sample_item() -> dict:
    return {
        "startdate": "20261230",
        "enddate": "20261231",
        "url": "/th?id=OHR.TestImage_ZH-CN1234567890_1920x1080.jpg&rf=LaDigue_1920x1080.jpg&pid=hp",
        "urlbase": "/th?id=OHR.TestImage_ZH-CN1234567890",
        "title": "云端城堡",
        "copyright": "意大利阿布鲁佐的城堡与雪山 (© Test/Adobe Stock)",
        "copyrightlink": "https://www.bing.com/search?q=castle",
        "desc": "",
    }
