"""标签抽取：从标题、版权说明与地区信息中提取可检索标签。"""

from __future__ import annotations

import re
from datetime import datetime

# 规范标签 -> 触发词（中英文，大小写不敏感）
KEYWORDS: dict[str, tuple[str, ...]] = {
    "日出": ("日出", "朝阳", "sunrise", "dawn"),
    "日落": ("日落", "夕阳", "黄昏", "sunset", "dusk"),
    "夜景": ("夜景", "夜晚", "午夜", "夜空", "night", "midnight"),
    "星空": ("星空", "银河", "星辰", "星轨", "starry", "milky way", "star"),
    "极光": ("极光", "aurora", "northern lights"),
    "月光": ("月光", "满月", "月亮", "moon", "moonlight"),
    "雪山": ("雪山", "雪峰", "山峰", "snowy mountain", "alps", "peak"),
    "山脉": ("山脉", "群山", "山谷", "山峦", "mountain", "ridge", "valley"),
    "森林": ("森林", "树林", "林地", "forest", "woodland", "woods"),
    "湖泊": ("湖泊", "湖畔", "湖水", "lake", "loch"),
    "河流": ("河流", "河畔", "两岸", "river", "fjord"),
    "瀑布": ("瀑布", "waterfall", "falls"),
    "海洋": ("海洋", "海岸", "海浪", "海面", "ocean", "coast", "sea"),
    "海滩": ("海滩", "沙滩", "海湾", "beach", "bay", "cove"),
    "沙漠": ("沙漠", "沙丘", "desert", "dune", "sahara"),
    "冰川": ("冰川", "冰原", "浮冰", "glacier", "iceberg", "ice"),
    "火山": ("火山", "volcano", "volcanic", "lava"),
    "草地": ("草原", "草地", "牧场", "meadow", "grassland", "pasture"),
    "花海": ("花海", "花田", "鲜花", "花朵", "flowers", "blossom", "bloom"),
    "樱花": ("樱花", "cherry blossom", "sakura"),
    "秋叶": ("秋叶", "红叶", "枫叶", "秋天", "autumn", "fall foliage", "maple"),
    "冬日": ("冬日", "冬季", "雪景", "降雪", "winter", "snow", "snowfall"),
    "春日": ("春日", "春天", "spring"),
    "夏日": ("夏日", "夏天", "summer"),
    "建筑": ("建筑", "城堡", "宫殿", "教堂", "寺庙", "塔楼", "castle", "cathedral", "palace", "temple", "architecture"),
    "城市": ("城市", "都市", "街景", "天际线", "city", "skyline", "urban", "street"),
    "桥梁": ("桥梁", "大桥", "桥", "bridge"),
    "灯塔": ("灯塔", "lighthouse"),
    "古镇": ("古镇", "村庄", "小镇", "老城", "village", "old town", "town"),
    "遗迹": ("遗迹", "遗址", "古迹", "ruins", "ancient", "archaeological"),
    "野生动物": ("野生动物", "鹿", "熊", "狐狸", "狼", "deer", "bear", "fox", "wildlife", "elk"),
    "鸟类": ("鸟", "飞鸟", "海鸥", "鹰", "企鹅", "bird", "eagle", "penguin", "seagull"),
    "海洋生物": ("鲸", "海豚", "海龟", "whale", "dolphin", "turtle"),
    "云海": ("云海", "云层", "云彩", "clouds", "cloudscape"),
    "雾气": ("雾", "薄雾", "晨雾", "fog", "mist"),
    "彩虹": ("彩虹", "rainbow"),
    "新年": ("新年", "跨年", "除夕", "元旦", "new year", "nye", "new year's eve"),
    "节日": ("节日", "圣诞", "庆典", "festival", "christmas", "holiday"),
    "文艺": ("博物馆", "艺术", "画廊", "museum", "art", "gallery"),
    "在地美食": ("美食", "咖啡", "市集", "market", "coffee", "food"),
}

# 高频地点词，提升「按标签搜索」的可用性
PLACES: tuple[str, ...] = (
    "中国", "中国大陆", "中国香港", "中国台湾", "日本", "韩国", "印度", "泰国", "越南",
    "意大利", "法国", "德国", "西班牙", "葡萄牙", "英国", "英格兰", "苏格兰", "爱尔兰",
    "冰岛", "挪威", "瑞典", "芬兰", "瑞士", "奥地利", "荷兰", "比利时", "波兰", "希腊",
    "土耳其", "俄罗斯", "加拿大", "美国", "墨西哥", "巴西", "阿根廷", "智利", "秘鲁",
    "澳大利亚", "新西兰", "南非", "埃及", "摩洛哥", "肯尼亚", "伦敦", "巴黎", "罗马",
    "东京", "纽约", "威尼斯", "布拉格", "维也纳", "悉尼", "首尔", "北京", "上海", "西藏",
    "Italy", "France", "Germany", "Spain", "Japan", "Norway", "Iceland", "Switzerland",
    "London", "Paris", "Rome", "Tokyo", "New York", "Scotland", "England", "Ireland",
)

STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "this", "that", "have", "were",
    "bing", "wallpaper", "image", "photo", "photograph", "getty", "stock",
    "images", "adobe", "copyright", "national", "geographic", "unesco",
    "world", "heritage", "site", "view", "located", "city", "town",
    "people", "person", "annual", "known", "also", "its", "his", "her",
    "info", "home", "default", "row", "region", "title", "description",
})

# 标签权重：热门榜优先展示主题关键词，其次地点，最后自由词
TAG_WEIGHTS: dict[str, int] = {
    **{canonical: 3 for canonical in KEYWORDS},
    **{place: 2 for place in PLACES if place not in KEYWORDS},
}

_SEGMENT_SPLIT = re.compile(r"[，,、;；/｜|·\-—]+")
_LATIN_WORD = re.compile(r"[A-Za-z]{4,}")


def normalize_bing_date(value: str) -> str:
    """把 Bing 的 YYYYMMDD 转为 YYYY-MM-DD，并校验合法性。"""
    raw = value.strip()
    if re.fullmatch(r"\d{8}", raw):
        parsed = datetime.strptime(raw, "%Y%m%d")
        return parsed.strftime("%Y-%m-%d")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        parsed = datetime.strptime(raw, "%Y-%m-%d")
        return parsed.strftime("%Y-%m-%d")
    raise ValueError(f"非法日期格式: {value!r}")


def extract_tags(
    *,
    title: str,
    copyright: str,
    description: str,
    region: str,
    startdate: str,
) -> list[str]:
    """提取内容标签、地点标签与地区标签（日期作为独立展示字段，不写入标签表）。"""
    text = f"{title} {copyright} {description}"
    lower_text = text.lower()
    tags: list[str] = []

    # 1) 主题关键词优先，保证热门标签语义明确
    for canonical, triggers in KEYWORDS.items():
        if any(trigger in lower_text for trigger in triggers):
            tags.append(canonical)

    # 1b) 地点标签
    for place in PLACES:
        if place.lower() in lower_text and place not in tags:
            tags.append(place)

    # 2) 从版权说明中提取地点片段："xxx，伦敦，英格兰 (© ...)"
    caption = re.split(r"\(©|\(C\)|©", copyright, maxsplit=1)[0].strip()
    for segment in _SEGMENT_SPLIT.split(caption):
        seg = segment.strip()
        if 2 <= len(seg) <= 10 and re.fullmatch(r"[\u4e00-\u9fff]{2,10}", seg):
            if seg not in tags:
                tags.append(seg)
        elif 4 <= len(seg) <= 20 and re.fullmatch(r"[A-Za-z][A-Za-z\s.\-]{3,19}", seg):
            words = [w.capitalize() for w in seg.split() if w.lower() not in STOPWORDS]
            candidate = " ".join(words)
            if 4 <= len(candidate) <= 20 and candidate not in tags:
                tags.append(candidate)

    # 3) 英文标题/描述中的实词补充
    for word in _LATIN_WORD.findall(f"{title} {description}"):
        w = word.capitalize()
        if w.lower() not in STOPWORDS and w not in tags:
            tags.append(w)
        if len(tags) >= 10:
            break

    if region and region not in tags:
        tags.append(region)

    # 去重并限制上限，避免单图标签膨胀
    return list(dict.fromkeys(tags))[:12]
