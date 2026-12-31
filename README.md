# MushBingWallpaper

Bing 全球每日壁纸归档与浏览程序。按地区抓取 Bing 每日壁纸，自动去重并缓存到本地，通过日历与标签检索欣赏、下载各国壁纸；支持 Windows 桌面版与 Linux 服务器部署。

## 项目简介

- **全球多地区采集**：覆盖中国大陆、中国香港、中国台湾、美国、英国、日本、韩国、德国、法国、西班牙、意大利、巴西、俄罗斯、澳大利亚、加拿大、印度、荷兰、波兰等 18 个市场，各自保存本地化标题、描述与版权信息。
- **同图去重**：同一张壁纸在不同国家重复出现时，只下载并保存一份物理文件（优先中国、美国、德国、俄罗斯、法国版本），其它地区独立保存各自的标题与说明并引用同一路径，显著节省磁盘空间。
- **本地缓存**：缩略图（640px）与原图均存于本地 `data/` 目录，浏览不再重复请求 Bing。
- **SQLite 存储**：`images` / `image_groups` / `tags` / `image_tags` / `sync_runs` 五张表，WAL 模式，数据目录整体拷贝即可迁移备份。
- **单日补抓与增量同步**：支持按最近 8 天窗口抓取、指定日期补抓、指定市场抓取，可配合系统定时任务每日自动归档。
- **零构建前端**：FastAPI 同时提供 API 与静态页面，无需 Node 构建、无需外部 CDN，单个 Python 进程即可运行。

技术栈：Python 3.9+ · FastAPI · SQLite · Pillow · 原生 HTML / CSS / JavaScript

```
.
├─ bing_wallpapers/
│  ├─ config.py       # 路径、市场列表与抓取参数（环境变量可覆盖）
│  ├─ db.py           # SQLite 表结构与数据访问
│  ├─ identity.py     # 跨市场同图识别与地区优先级
│  ├─ tags.py         # 标签抽取与权重
│  ├─ collector.py    # 采集、限频、去重下载与缩略图生成
│  ├─ app.py          # FastAPI 接口与静态页面服务
│  └─ sync_cli.py     # 命令行同步工具
├─ static/            # index.html / style.css / app.js
├─ tests/             # 自动化测试
├─ assets/            # 桌面版图标
├─ desktop_main.py    # Windows 桌面版入口
├─ server.py          # 服务器通用启动入口
├─ BingWallpaperDesktop.spec
└─ requirements.txt
```

## 界面

左侧为标题栏与导航区，自上而下依次是：

- **菜单**：今日壁纸、全部壁纸、同步设置、关于
- **月历**：有壁纸的日期带圆点标记，点击任意一天，右侧列出该日所有不相同的壁纸
- **标签搜索**：关键词联想与模糊检索
- **热门标签**：TOP 10 标签，点击即可筛选
- **统计信息**：已收录图片、覆盖天数、地区数与本地占用

右侧为壁纸列表，缩略图按窗口宽度自适应 **1~3 列**排列：

- 每张卡片显示缩略图、图片标题、共用该图的国家/地区标签、尺寸、文件大小与发布日期
- 同一张图只出现一次，共用国家以地区标签标注，悬停可查看对应国家的标题
- 点击卡片进入原尺寸详情页：展示高清大图、标题与描述、版权信息、各地区标题与说明、标签，并提供**下载原图**与**下载 4K UHD**按钮

## 安装方式

### 方式一：Windows 桌面版（exe）

1. 从 [Releases](https://github.com/MushBot/MushBingWallpaper/releases/latest) 下载 `BingWallpaperDesktop-1.0.0.zip` 并解压，得到 `BingWallpaperDesktop.exe` 与已预置壁纸数据的 `data/` 目录（建议保持两者同级，打开即有完整内容）。若只单独拷贝 exe，首次启动会自动在 exe 同级新建 `data/` 并抓取最近 3 天壁纸。
2. 双击 exe，程序自动启动本机服务并打开默认浏览器。
3. 退出方式：左侧「关于」→「退出桌面程序」。

默认监听 `127.0.0.1:8765`，端口被占用时自动选择空闲端口；运行日志位于 `data/desktop.log`。可用环境变量 `BING_WALLPAPER_PORT`、`BING_WALLPAPER_DATA_DIR` 覆盖默认值。

### 方式二：源码运行（Windows / Linux 通用）

需要 Python 3.9 及以上版本。

```bash
git clone https://github.com/MushBot/MushBingWallpaper.git
cd MushBingWallpaper

python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux:   source .venv/bin/activate
pip install -r requirements.txt

python -m bing_wallpapers.sync_cli --days 8
uvicorn bing_wallpapers.app:app --host 127.0.0.1 --port 8000
```

浏览器打开 `http://127.0.0.1:8000`。Linux 服务器需从外部访问时把 `--host` 改为 `0.0.0.0`，或使用下方反向代理方式。

同步命令示例：

```bash
python -m bing_wallpapers.sync_cli --days 8                       # 最近 8 天
python -m bing_wallpapers.sync_cli --date 2026-12-28              # 指定日期补抓
python -m bing_wallpapers.sync_cli --markets zh-CN,en-US,de-DE    # 指定地区
```

### 方式三：Linux 服务器 + aaPanel「Python 项目管理器」

1. 上传源码到 `/www/wwwroot/bing-wallpapers`（只含源码、`static/`、`server.py`、`requirements.txt`，无需上传 `data/`）。
2. aaPanel「网站」→「Python项目」→「Python环境管理」：安装 Python 3.11，创建虚拟环境 `bing_venv`。
3. 「添加项目」填写：
   - 项目名称：`bing-wallpapers`
   - Python 环境：选择 `bing_venv`
   - 启动方式：**命令行启动**
   - 启动命令：`python server.py`（旧版面板分「启动文件 / 启动参数」时，启动文件填 `server.py`）
   - 项目路径：`/www/wwwroot/bing-wallpapers`
   - 端口：`8765`，运行用户：`www`，绑定域名，开启开机自启
4. 设置数据目录权限：

```bash
mkdir -p /www/wwwroot/bing-wallpapers/data/{thumbs,full}
chown -R www:www /www/wwwroot/bing-wallpapers
```

5. 面板会自动生成 Nginx 反向代理；如未生成，可在「设置 → 域名管理 / 外网映射」添加域名指向 `http://127.0.0.1:8765`。在「SSL」申请证书并开启 HTTPS，安全组只放行 80/443。
6. 在 aaPanel「计划任务」→「Shell 脚本」添加每日增量同步（将路径替换为实际的虚拟环境路径）：

```bash
cd /www/wwwroot/bing-wallpapers && /www/server/pyporject_evn/bing_venv/bin/python -m bing_wallpapers.sync_cli --days 1 >> /www/wwwlogs/bing-sync.log 2>&1
```

### 环境变量

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `BING_WALLPAPER_DATA_DIR` | 数据目录（数据库与缓存图片） | 项目根目录 `data/`；桌面版为 exe 同级 `data/` |
| `BING_WALLPAPER_PORT` | 桌面版监听端口 | `8765` |
| `BING_WALLPAPER_DELAY` | 请求最小间隔（秒） | `0.6` |
| `BING_WALLPAPER_TIMEOUT` | 请求超时（秒） | `20` |
| `BING_WALLPAPER_UA` | 请求 User-Agent | `BingWallpaperArchive/1.0 (personal local use)` |
| `BING_WALLPAPER_DESKTOP` | 桌面模式（`1` 时启用页面退出功能） | `0` |
| `BING_WALLPAPER_RESPECT_ROBOTS` | `1` 开启 robots.txt 校验 | `0` |

### 合规说明

本程序使用明确标识身份的 User-Agent 与串行限频请求，不绕过反爬机制。壁纸版权归原作者及 Bing 所有，请仅用于个人合法归档，并自行评估相关服务条款与版权要求。
