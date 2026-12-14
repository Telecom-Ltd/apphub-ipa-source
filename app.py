#!/usr/bin/env python3
"""IPA collection site: public index/download + admin upload + inbox ingest.

Stdlib only (runs on a 512MB VPS). Telegram sync drops .ipa files (plus an
optional <name>.json sidecar with source metadata) into data/inbox/; a
background thread ingests them: parses Info.plist, extracts the icon,
dedupes by SHA-256 and publishes to the site.
"""
import hashlib
import hmac
import html
import json
import os
import plistlib
import random
import re
import shutil
import sqlite3
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
INBOX = DATA / "inbox"
FILES = DATA / "files"
ICONS = DATA / "icons"
DB_PATH = DATA / "site.db"
for d in (INBOX, FILES, ICONS):
    d.mkdir(parents=True, exist_ok=True)

SITE_NAME = os.environ.get("SITE_NAME", "IPA 收藏")
BASE_URL = os.environ.get("BASE_URL", "").rstrip("/")  # e.g. https://ipa.example.com
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
PORT = int(os.environ.get("PORT", "8080"))
CACHE_BUDGET = int(os.environ.get("CACHE_BUDGET_GB", "10")) * 1024 ** 3
HOST = os.environ.get("HOST", "127.0.0.1")
TURNSTILE_SITEKEY = os.environ.get("TURNSTILE_SITEKEY", "")
TURNSTILE_SECRET = os.environ.get("TURNSTILE_SECRET", "")

_lock = threading.Lock()


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS apps(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sha256 TEXT UNIQUE NOT NULL,
                name TEXT, bundle_id TEXT, version TEXT, build TEXT,
                min_os TEXT, size INTEGER, filename TEXT, stored TEXT,
                icon TEXT, description TEXT, source TEXT,
                downloads INTEGER DEFAULT 0,
                created_at INTEGER, updated_at INTEGER)"""
        )
        cols = {r[1] for r in c.execute("PRAGMA table_info(apps)")}
        for col, ddl in [
            ("tg_channel", "ALTER TABLE apps ADD COLUMN tg_channel TEXT"),
            ("tg_message_id", "ALTER TABLE apps ADD COLUMN tg_message_id INTEGER"),
            ("file_unique_id", "ALTER TABLE apps ADD COLUMN file_unique_id TEXT"),
            ("last_access", "ALTER TABLE apps ADD COLUMN last_access INTEGER DEFAULT 0"),
            ("category", "ALTER TABLE apps ADD COLUMN category TEXT"),
        ]:
            if col not in cols:
                c.execute(ddl)
        c.execute(
            """CREATE TABLE IF NOT EXISTS visits(
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER,
                ip TEXT, path TEXT, ua TEXT, referer TEXT)""")
        c.execute(
            """CREATE TABLE IF NOT EXISTS download_log(
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER,
                ip TEXT, app_id INTEGER, app_name TEXT, ua TEXT)""")
        c.execute(
            """CREATE TABLE IF NOT EXISTS banned_ips(
                ip TEXT PRIMARY KEY, created_at INTEGER, note TEXT)""")
        c.execute(
            """CREATE TABLE IF NOT EXISTS messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER,
                code TEXT, name TEXT, contact TEXT, body TEXT,
                reply TEXT, reply_ts INTEGER, ip TEXT, is_read INTEGER DEFAULT 0)""")
        c.execute(
            """CREATE TABLE IF NOT EXISTS download_requests(
                app_id INTEGER PRIMARY KEY, status TEXT, created_at INTEGER)"""
        )



try:
    with db() as _c:
        _c.execute("ALTER TABLE messages ADD COLUMN is_read INTEGER DEFAULT 0")
except Exception:
    pass

CATEGORY_RULES = [
    ("工具与巨魔", ["trollstore", "巨魔", "lcsign", "esign", "全能签", "feather",
                   "altstore", "sidestore", "签名", "证书", "livecontainer",
                   "sideload", "侧载", "安装器", "surge", "shadowrocket",
                   "quantumult", "loon", "stash", "vpn", "代理", "节点",
                   "抓包", "小火箭", "工具", "文件", "下载", "浏览器", "清理",
                   "电池", "定位", "改机", "分身", "多开", "助手", "管家",
                   "越狱", "插件", "tweak"]),
    ("影音娱乐", ["抖音", "快手", "tiktok", "西瓜视频", "微视", "哔哩哔哩",
                 "bilibili", "youtube", "netflix", "影视", "电影", "infuse",
                 "nplayer", "播放器", "番剧", "动漫", "直播", "tv", "网易云",
                 "qq音乐", "spotify", "音乐", "播客", "podcast", "酷狗",
                 "酷我", "apple music", "电台", "听书", "短剧", "红果"]),
    ("社交聊天", ["微信", "wechat", "wclab", "wcehance", "微商", "微信分身", "telegram", "discord", "instagram", "twitter", "whatsapp",
                 "qq", "微博", "贴吧", "社交"]),
    ("生活办公", ["阅读", "漫画", "小说", "kindle", "书城", "追书", "相机",
                 "修图", "lightroom", "photoshop", "醒图", "美图", "vsco",
                 "snapseed", "滤镜", "剪映", "淘宝", "京东", "拼多多", "美团",
                 "饿了么", "支付宝", "闲鱼", "得物", "小红书", "外卖", "打车",
                 "滴滴", "高德", "地图", "wps", "office", "notion", "翻译",
                 "词典", "学习", "笔记", "扫描", "pdf", "文档", "网盘"]),
]
CATEGORIES = [name for name, _ in CATEGORY_RULES] + ["其他"]
CATEGORY_SLUGS = {
    "工具与巨魔": "tools", "影音娱乐": "media",
    "社交聊天": "social", "生活办公": "life",
    "其他": "other",
}
SLUG_CATEGORIES = {v: k for k, v in CATEGORY_SLUGS.items()}
# old category slugs keep working, mapped to merged categories
SLUG_CATEGORIES.update({
    "trollstore": "工具与巨魔", "network": "工具与巨魔",
    "shortvideo": "影音娱乐", "video": "影音娱乐", "music": "影音娱乐",
    "reading": "生活办公", "photo": "生活办公", "shopping": "生活办公",
    "office": "生活办公", "wechat": "社交聊天",
})

# frontend news section (curated by hand from Jrr's screenshots)
NEWS = [
    {
        "tag": "工具更新", "date": "2026-12-14", "source": "ceoca",
        "title": "Vehicle v1.1 发布：不再需要 pairing / localdev",
        "points": [
            "新增状态栏调整与 hotd0g 支持",
            "多项与隔空投送相关的机制重新设计",
            "作者确认支持在 LiveContainer 中使用",
            "面向 iOS 26–27 的工具箱，iOS 27.0–27.3b1 体验最佳",
        ],
        "url": "https://github.com/794pn2s6fh-hub/Vehicle",
        "link": "GitHub · 794pn2s6fh-hub/Vehicle",
    },
    {
        "tag": "安全资讯", "date": "2026-12-13", "source": "MATH FOURNITY · lostfnm",
        "title": "hotd0g：iOS 沙箱逃逸零日漏洞被公开",
        "points": [
            "影响 iOS 15.0–27.3 RC，恶意 App 可读写其他应用数据与相册照片",
            "可达范围为 Containers / Media / Library，钥匙串、TCC 与实时健康数据不在范围内",
            "作者 2026 年 7 月已报告 Apple，五个月未修复后公开",
            "提醒：只安装可信来源的 IPA，苹果发布修复后及时更新系统",
        ],
        "url": "https://github.com/lostfnm/hotd0g",
        "link": "GitHub · lostfnm/hotd0g",
    },
    {
        "tag": "工具更新", "date": "2026-12-13", "source": "kolbicz",
        "title": "WQ Files 双逃逸通道：worse_query + hotd0g",
        "points": [
            "文件浏览、应用数据管理与缓存清理，覆盖 iOS 15–27，无需越狱",
            "iOS 26 / 27.0–27.3 beta 1 走 worse_query，其余版本自动切 hotd0g",
            "worse_query 已被 iOS 27.3 beta 2 修复，hotd0g 在 27.3 RC 仍可用",
            "hotd0g 无需特殊权限，免费证书已实测 iOS 15.8.8–18 与 iPadOS 27.0.1",
        ],
        "url": "https://github.com/kolbicz/WQFiles",
        "link": "GitHub · kolbicz/WQFiles",
    },
    {
        "tag": "工具更新", "date": "2026-12-13", "source": "huamidev",
        "title": "Facet：免越狱改状态栏、钱包卡面与图标",
        "points": [
            "基于 hotd0g，支持 iOS 16.0–27.3 RC，无需 App Group 与配对文件",
            "可改运营商、信号格、时钟文字、电量与 Wi-Fi 图标，钱包卡面可换图",
            "首发后快速迭代至 0.1.10，早期版本有状态栏恢复风险",
            "提醒：只装最新版，改系统文件前先备份",
        ],
        "url": "https://github.com/huami1314/Facet",
        "link": "GitHub · huami1314/Facet",
    },
    {
        "tag": "安全资讯", "date": "2026-12-12", "source": "rooootdev",
        "title": "blobswap：又一个 iOS 17.0–27.3 沙箱逃逸",
        "points": [
            "hotd0g 公开次日发布的同类逃逸工具，GPL-3.0 开源",
            "带文件浏览与 PosterBoard 等调试界面",
            "与 hotd0g 同源思路，系统修复前同类工具会持续出现",
        ],
        "url": "https://github.com/rooootdev/blobswap",
        "link": "GitHub · rooootdev/blobswap",
    },
    {
        "tag": "工具更新", "date": "2026-12-12", "source": "AirBeep",
        "title": "AirBeep 3.0 接入 hotd0g，免配对静音录音提示音",
        "points": [
            "通话录音提示音静音工具，新版改走 hotd0g 通道",
            "此前需要配对文件与额外设置，现在开箱可用",
            "hotd0g 公开后首批跟进的工具之一",
        ],
        "url": "https://onejailbreak.com/blog/hotd0g-zero-day-sandbox-escape-for-ios-15-0-27-3/",
        "link": "OneJailbreak 报道",
    },
    {
        "tag": "侧载动态", "date": "2026-12-10", "source": "jkcoxson · FrizzleM",
        "title": "LocalDevVPN 被 App Store 下架，改走 WireGuard 回环",
        "points": [
            "苹果以支持侧载等理由下架 LocalDevVPN，已安装的仍可继续用",
            "SideInstaller 2.5.0 新增 WireGuard Loopback，无需 LocalDevVPN",
            "iLoader X 1.7.0 同步跟进，Clash Mi 也可做回环",
            "提醒：只从官方渠道下载，谨防仿冒站点与带毒分支",
        ],
        "url": "https://onejailbreak.com/blog/localdevvpn-removed-form-app-store/",
        "link": "OneJailbreak 报道",
    },
    {
        "tag": "系统动态", "date": "2026-12-07", "source": "Apple · MacRumors",
        "title": "iOS 27.3 RC 发布，正式版预计 12 月 14 日前后",
        "points": [
            "RC 构建号 24C65，通常与正式版一致",
            "worse_query 已在 27.3 beta 2 被修复，hotd0g 在 RC 仍可用",
            "依赖逃逸的工具升级前先确认兼容，勿盲目更新",
        ],
        "url": "https://www.macrumors.com/2026/12/09/ios-27-3-whats-new/",
        "link": "MacRumors 报道",
    },
]


def classify(name="", filename="", description="", bundle_id=""):
    text = f"{name} {filename} {bundle_id}".lower()
    desc = (description or "").lower()
    for cat, keywords in CATEGORY_RULES:
        if any(k in text for k in keywords):
            return cat
    for cat, keywords in CATEGORY_RULES:
        if any(k in desc for k in keywords):
            return cat
    return "其他"


# Games are not collected (owner decision 2026-12-14): no games category or
# source, and game IPAs are rejected at ingest/register instead of indexed.
GAME_KEYWORDS = ["游戏", "王者荣耀", "原神", "和平精英", "暗黑", "台球",
                 "传奇", "手游", "街机", "gba模拟器", "nds模拟器",
                 "psp模拟器", "游戏模拟器"]


def is_game(name="", filename="", description="", bundle_id=""):
    text = f"{name} {filename} {bundle_id}".lower()
    if any(k in text for k in GAME_KEYWORDS):
        return True
    if re.search(r"(?<![a-z])game(?![a-z])|\.game\.", text):
        return True
    return "#游戏" in (description or "")

# ---------------------------------------------------------------- IPA parsing
def parse_ipa(path: Path):
    """Return metadata dict from an .ipa, or None if not a valid IPA."""
    try:
        zf = zipfile.ZipFile(path)
    except Exception:
        return None
    names = zf.namelist()
    info_name = None
    for n in names:
        if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", n):
            info_name = n
            break
    if not info_name:
        return None
    try:
        info = plistlib.loads(zf.read(info_name))
    except Exception:
        return None
    app_dir = info_name.rsplit("/", 1)[0]
    # pick the largest AppIcon png in the bundle
    icon_data = None
    candidates = [
        n for n in names
        if n.startswith(app_dir + "/") and n.lower().endswith(".png")
        and "appicon" in n.rsplit("/", 1)[-1].lower()
    ]
    if candidates:
        best = max(candidates, key=lambda n: zf.getinfo(n).file_size)
        try:
            icon_data = zf.read(best)
        except Exception:
            icon_data = None
    return {
        "name": info.get("CFBundleDisplayName") or info.get("CFBundleName") or path.stem,
        "bundle_id": info.get("CFBundleIdentifier") or "",
        "version": str(info.get("CFBundleShortVersionString") or ""),
        "build": str(info.get("CFBundleVersion") or ""),
        "min_os": str(info.get("MinimumOSVersion") or ""),
        "icon_data": icon_data,
    }


def sha256_of(path: Path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def version_key(version, build=""):
    """Comparable key from version/build strings like 8.0.61 / 1.5-2."""
    def parts(s):
        return tuple(int(x) for x in re.findall(r"\d+", str(s or ""))) or (0,)
    return (parts(version), parts(build))


def ingest_file(path: Path, meta_extra=None):
    """Move one .ipa into storage and index it. Returns status string.

    Policy: one entry per bundle_id, latest version only. A newer version
    replaces (and deletes) the old one; duplicates and older versions are
    discarded.
    """
    meta = parse_ipa(path)
    if meta is None:
        return "invalid"
    _extra = meta_extra or {}
    if is_game(meta["name"], _extra.get("filename") or path.name,
               _extra.get("description", ""), meta["bundle_id"]):
        path.unlink(missing_ok=True)
        return "blocked-game"
    digest = sha256_of(path)
    size = path.stat().st_size
    extra = meta_extra or {}
    with _lock, db() as c:
        row = c.execute("SELECT id FROM apps WHERE sha256=?", (digest,)).fetchone()
        if row:
            path.unlink(missing_ok=True)
            return "duplicate"
        if meta["bundle_id"]:
            olds = c.execute("SELECT * FROM apps WHERE bundle_id=?",
                             (meta["bundle_id"],)).fetchall()
            new_key = version_key(meta["version"], meta["build"])
            for old in olds:
                if version_key(old["version"], old["build"]) >= new_key:
                    path.unlink(missing_ok=True)
                    return "duplicate" if version_key(
                        old["version"], old["build"]) == new_key else "older"
            for old in olds:  # all older: delete files + rows
                old["stored"] and (FILES / old["stored"]).unlink(missing_ok=True)
                if old["icon"]:
                    old["icon"] and (ICONS / old["icon"]).unlink(missing_ok=True)
                c.execute("DELETE FROM apps WHERE id=?", (old["id"],))
        ext = path.suffix.lower() if path.suffix.lower() in (".ipa", ".tipa") else ".ipa"
        stored = f"{digest}{ext}"
        os.replace(path, FILES / stored)
        icon_name = ""
        if meta["icon_data"]:
            icon_name = f"{digest}.png"
            (ICONS / icon_name).write_bytes(meta["icon_data"])
        now = int(time.time())
        c.execute(
            """INSERT INTO apps(sha256,name,bundle_id,version,build,min_os,size,
               filename,stored,icon,description,source,created_at,updated_at,category)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (digest, extra.get("name") or meta["name"], meta["bundle_id"],
             meta["version"], meta["build"], meta["min_os"], size,
             extra.get("filename") or path.name, stored, icon_name,
             extra.get("description", ""), extra.get("source", ""), now, now,
             classify(meta["name"], path.name, extra.get("description", ""),
                      meta["bundle_id"])),
        )
    return "added"


def scan_inbox():
    added = 0
    for p in sorted([*INBOX.glob("*.ipa"), *INBOX.glob("*.tipa")]):
        sidecar = p.with_suffix(".json")
        extra = {}
        if sidecar.exists():
            try:
                extra = json.loads(sidecar.read_text("utf-8"))
            except Exception:
                extra = {}
        # skip files still being written (size changing)
        try:
            s1 = p.stat().st_size
            time.sleep(0.2)
            if p.stat().st_size != s1:
                continue
        except FileNotFoundError:
            continue
        try:
            if ingest_file(p, extra) == "added":
                added += 1
        except Exception as e:
            print(f"ingest failed {p.name}: {e}", flush=True)
            continue
        sidecar.unlink(missing_ok=True)
    return added


def inbox_watcher():
    while True:
        try:
            scan_inbox()
        except Exception as e:
            print(f"inbox scan error: {e}", flush=True)
        time.sleep(20)


# ------------------------------------------------------------------- helpers
def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def ios_ver(min_os):
    """Inline supported-iOS label for card info lines, e.g. iOS 15.0+ · ."""
    return (f'<span class="ios-ver">iOS {html.escape(str(min_os))}+</span><br>'
            if min_os else "")


def ios_short(min_os):
    """Compact supported-iOS label for mini cards, e.g. iOS 15+."""
    if not min_os:
        return ""
    v = str(min_os)
    if v.endswith(".0"):
        v = v[:-2]
    return f"iOS{v}+"


def fmt_date(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts or 0))


CSS = """
*{box-sizing:border-box}
:root{--bg:#f6f1e6;--card:rgba(255,255,255,.62);--line:rgba(150,135,110,.22);
--text:#2b2620;--muted:#7a6f5f;--accent:#b5382a;--accent2:#d98a76}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text',
'PingFang SC','Microsoft YaHei',sans-serif;background:
radial-gradient(900px 460px at 12% -80px,rgba(232,220,196,.75),transparent 62%),
radial-gradient(820px 430px at 92% -60px,rgba(240,232,216,.9),transparent 60%),
radial-gradient(700px 500px at 50% 115%,rgba(226,214,190,.55),transparent 65%),
linear-gradient(160deg,#f3ede2 0%,#ece4d4 38%,#e3d8c2 72%,#ddd2bc 100%) fixed;color:var(--text);min-height:100dvh;background-color:#ece4d4}
a{color:inherit;text-decoration:none}
header{position:sticky;top:0;z-index:20;backdrop-filter:blur(18px) saturate(1.4);
background:rgba(246,240,228,.66);border-bottom:1px solid var(--line)}
.hwrap{max-width:1120px;margin:0 auto;padding:12px 18px;display:flex;gap:18px;
align-items:center}
.logo{font-size:18px;font-weight:750;white-space:nowrap;letter-spacing:.2px}
.logo span{background:linear-gradient(90deg,#b5382a,#d98a76);
-webkit-background-clip:text;background-clip:text;color:transparent}
nav{display:flex;gap:4px;margin-left:auto}
nav a{padding:7px 12px;border-radius:999px;font-size:14px;color:#5c5347}
nav a:hover{background:rgba(255,255,255,.65);color:#9c2f22}
main{max-width:1120px;margin:0 auto;padding:26px 18px 70px}
.hero{padding:26px 4px 8px}
.hero h1{font-size:clamp(28px,5vw,42px);margin:0 0 8px;line-height:1.15}
.hero p{color:var(--muted);margin:0 0 20px;font-size:15.5px;line-height:1.6}
.search{display:flex;gap:10px;max-width:620px}
.search input{flex:1;background:rgba(255,255,255,.72);border:1px solid var(--line);
border-radius:14px;padding:13px 16px;color:var(--text);font-size:16px;outline:none}
.search input:focus{border-color:var(--accent)}
.stats{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0 4px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:14px;
padding:10px 16px;font-size:13px;color:var(--muted)}
.stat b{display:block;font-size:19px;color:#9c2f22;margin-bottom:1px}
.chips{display:grid;grid-template-rows:repeat(2,auto);grid-auto-flow:column;
grid-auto-columns:max-content;gap:8px;margin:14px 0 2px;overflow-x:auto;
padding:2px 2px 10px;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.chips::-webkit-scrollbar{display:none}
.chip{background:rgba(255,255,255,.55);border:1px solid var(--line);
border-radius:999px;padding:7px 14px;font-size:13.5px;color:#5c5347}
.chip:hover{background:rgba(255,255,255,.85)}
.chip.on{background:var(--accent);color:#fff;border-color:var(--accent)}
.sect{display:flex;align-items:baseline;gap:10px;margin:34px 0 14px;flex-wrap:wrap}
.sect h2{font-size:20px;margin:0}
.sect .meta a{color:#b5382a}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(252px,1fr));gap:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:18px;
padding:15px;display:flex;gap:13px;align-items:flex-start;transition:.15s}
.card:hover{background:rgba(255,255,255,.88);box-shadow:0 10px 28px rgba(231,84,140,.16);transform:translateY(-1px)}
.card img,.ph{width:57px;height:57px;border-radius:14px;flex:none;object-fit:cover;
background:linear-gradient(135deg,#ddd2bc,#d98a76);display:flex;align-items:center;
justify-content:center;font-size:24px;font-weight:700;color:#fff}
.card h3{margin:1px 0 5px;font-size:15.5px;word-break:break-all;line-height:1.35}
.meta{font-size:12.5px;color:var(--muted);line-height:1.6;word-break:break-all}
.tag{display:inline-block;background:rgba(231,84,140,.13);color:#9c2f22;
border-radius:6px;padding:1px 7px;font-size:11.5px;margin-right:5px}
.tag.ok{background:rgba(46,180,113,.14);color:#1e8a57}
.btn{display:inline-block;background:linear-gradient(90deg,var(--accent),var(--accent2));
color:#fff;border:none;border-radius:12px;padding:10px 20px;font-size:15px;
cursor:pointer;font-weight:600}
.btn.ghost{background:rgba(255,255,255,.68);color:#9c2f22;border:1px solid var(--line);font-weight:500}
.btn.danger{background:#c0392b}
.btn.small{padding:7px 14px;font-size:13.5px;border-radius:10px}
.empty{text-align:center;color:var(--muted);padding:80px 0;font-size:16px}
.detail{display:flex;gap:22px;flex-wrap:wrap;align-items:flex-start}
.detail img,.detail .ph{width:116px;height:116px;border-radius:26px;font-size:46px}
table{border-collapse:collapse;margin:20px 0;width:100%;max-width:640px}
td{padding:8px 22px 8px 0;color:#4a4238;font-size:14.5px;
border-bottom:1px solid rgba(150,135,110,.16)}
td:first-child{color:var(--muted);white-space:nowrap;width:110px}
.srcgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:13px}
.srccard{background:var(--card);border:1px solid var(--line);border-radius:18px;padding:18px}
.srccard h3{margin:0 0 4px;font-size:17px}
.srccard code{display:block;background:rgba(255,255,255,.72);border:1px solid var(--line);
border-radius:10px;padding:9px 11px;font-size:12px;color:#9c2f22;word-break:break-all;
margin:12px 0}
.row{display:flex;gap:9px;flex-wrap:wrap;align-items:center}
footer{text-align:center;color:#8a7d68;font-size:13px;padding:28px 18px;line-height:2}
footer a{color:#9c2f22}
.drop{border:2px dashed rgba(150,135,110,.45);border-radius:16px;padding:44px;
text-align:center;color:var(--muted)}
.pager{display:flex;gap:7px;flex-wrap:wrap;justify-content:center;margin:26px 0 4px}
.pager button{min-width:38px;height:38px;padding:0 12px;border-radius:12px;cursor:pointer;
font-size:14px;font-weight:600;color:#9c2f22;
background:linear-gradient(145deg,rgba(255,255,255,.72),rgba(255,255,255,.36));
border:1px solid rgba(255,255,255,.72);
box-shadow:inset 0 1px 1px rgba(255,255,255,.95),0 5px 14px rgba(156,47,34,.09);
transition:.18s}
.pager button:hover{transform:translateY(-1px)}
.pager button:active{transform:scale(.94)}
.pager button.on{color:#fff;border-color:rgba(255,255,255,.6);
background:linear-gradient(145deg,rgba(255,158,196,.96),rgba(231,84,140,.92));
box-shadow:0 7px 18px rgba(231,84,140,.36),inset 0 1px 1px rgba(255,255,255,.9)}
.pager button:disabled{opacity:.38;cursor:default;transform:none}
.pager .dots{align-self:center;color:#8a7d68;padding:0 2px}
.tools{max-width:1120px;margin:0 auto;padding:10px 18px 30px}
.toolgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:13px}
.tool{background:var(--card);border:1px solid var(--line);border-radius:18px;
padding:16px;display:block;transition:.15s}
.tool:hover{background:rgba(255,255,255,.88);transform:translateY(-1px);
box-shadow:0 10px 28px rgba(231,84,140,.16)}
.tool h3{margin:0 0 5px;font-size:16px}
.tool{display:flex;flex-direction:column;align-items:center;gap:9px;
padding:20px 12px 15px;text-align:center}
.tools{padding:4px 18px 8px;text-align:center}
.tools-title{font-size:12.5px;color:#8a7d68;margin-bottom:12px;letter-spacing:2px}
.toolgrid{display:flex;flex-direction:row;flex-wrap:wrap;justify-content:center;gap:26px}
.tool{background:transparent;border:none;box-shadow:none;padding:4px 2px;gap:6px}
.tool:hover{background:transparent;box-shadow:none;transform:translateY(-2px)}
.tool img{width:46px;height:46px;border-radius:12px;border-radius:18px;object-fit:cover;
box-shadow:0 8px 20px rgba(160,60,100,.22)}
.tool span{font-size:11.5px;font-weight:600;color:#5c5347}
.toolgrid{grid-template-columns:repeat(auto-fill,minmax(min(100%,150px),1fr))}
.tool .go{color:#b5382a;font-size:13px;font-weight:600;margin-top:9px;display:block}
.tabbar{position:fixed;left:50%;transform:translateX(-50%);
bottom:calc(10px + env(safe-area-inset-bottom));z-index:30;display:flex;gap:2px;
padding:5px;border-radius:24px;width:min(88vw,380px);
background:linear-gradient(135deg,rgba(255,255,255,.52),rgba(240,232,216,.30) 45%,rgba(255,255,255,.18));
backdrop-filter:blur(20px) saturate(190%) brightness(1.09);
-webkit-backdrop-filter:blur(20px) saturate(190%) brightness(1.09);
border:1px solid rgba(255,255,255,.72);
box-shadow:0 12px 32px rgba(156,47,34,.26),
inset 0 1px 1px rgba(255,255,255,.95),inset 0 -1px 1px rgba(255,255,255,.35),
inset 1px 0 1px rgba(255,255,255,.5),inset -1px 0 1px rgba(255,255,255,.5)}
.tabbar::before{content:"";position:absolute;inset:1px 8px auto;height:45%;
border-radius:20px 20px 50% 50%/20px 20px 100% 100%;pointer-events:none;
background:linear-gradient(180deg,rgba(255,255,255,.55),rgba(255,255,255,0))}
.tabbar a{position:relative;flex:1;display:flex;flex-direction:column;
align-items:center;gap:0;padding:5px 6px 4px;border-radius:19px;
font-size:10.5px;color:#7a6f5f;font-weight:600;line-height:1.25}
.tabbar a .ic{font-size:17px;line-height:1.2;filter:drop-shadow(0 1px 1px rgba(255,255,255,.8))}
.tabbar a.on{color:#fff;
background:linear-gradient(145deg,rgba(255,158,196,.92),rgba(231,84,140,.88));
box-shadow:0 5px 14px rgba(231,84,140,.38),
inset 0 1px 1px rgba(255,255,255,.85),inset 0 -1px 2px rgba(160,30,80,.28)}
body{padding-bottom:88px}
@media(max-width:640px){.tabbar a{padding:5px 4px 4px}}
@media(max-width:640px){nav a{padding:7px 8px;font-size:13px}.hero{padding-top:12px}}
/* ---- responsive: phone / tablet / desktop ---- */
:root{color-scheme:light dark}
html{-webkit-text-size-adjust:100%;background:#ece4d4}
body::before{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;
background:radial-gradient(900px 460px at 12% -80px,rgba(232,220,196,.75),transparent 62%),
radial-gradient(820px 430px at 92% -60px,rgba(240,232,216,.9),transparent 60%),
radial-gradient(700px 500px at 50% 115%,rgba(226,214,190,.55),transparent 65%),
linear-gradient(160deg,#f3ede2 0%,#ece4d4 38%,#e3d8c2 72%,#ddd2bc 100%)}
body{-webkit-tap-highlight-color:transparent}
img{max-width:100%}
.grid{grid-template-columns:repeat(auto-fill,minmax(min(100%,252px),1fr))}
.srcgrid,.toolgrid{grid-template-columns:repeat(auto-fill,minmax(min(100%,300px),1fr))}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr))}
.tabbar a{flex:1}
@media(min-width:901px){
  .hwrap,main,.tools{max-width:1180px}
  .grid{grid-template-columns:repeat(4,minmax(0,1fr))}
  .srcgrid{grid-template-columns:repeat(3,minmax(0,1fr))}
  .toolgrid{grid-template-columns:repeat(4,minmax(0,1fr))}
  .hero h1{font-size:44px}
}
@media(min-width:641px) and (max-width:900px){
  .grid{grid-template-columns:repeat(2,1fr)}
  .srcgrid,.toolgrid{grid-template-columns:repeat(2,1fr)}
  .hero h1{font-size:34px}
  main{padding:22px 20px 70px}
}
@media(max-width:640px){
  .hwrap{padding:10px 14px;gap:8px}
  .logo{font-size:16px}
  nav{margin-left:auto}
  nav a{padding:6px 7px;font-size:12.5px}
  main{padding:16px 14px 64px}
  .hero{padding:10px 2px 2px}
  .hero h1{font-size:27px}
  .hero p{font-size:14px}
  .search{flex-direction:column}
  .search .btn{width:100%;padding:13px}
  .stats{grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
  .stat{padding:9px 10px;font-size:11.5px}
  .stat b{font-size:16px}
  .chip{white-space:nowrap}
  .grid,.srcgrid,.toolgrid{grid-template-columns:1fr;gap:10px}
  .card{padding:13px;border-radius:16px}
  .card img,.ph{width:52px;height:52px;border-radius:13px}
  .sect{margin:26px 0 11px}
  .sect h2{font-size:18px}
  .detail{flex-direction:column;align-items:center;text-align:center}
  .detail .row{justify-content:center}
  .detail img,.detail .ph{width:104px;height:104px}
  table{font-size:13.5px}
  td{padding:7px 10px 7px 0}
  td:first-child{width:84px}
  .tools{padding:6px 14px 24px}
  footer{padding-bottom:20px}
}
@media(max-width:380px){
  .stats{grid-template-columns:repeat(2,1fr)}
  .tabbar a{padding:7px 6px;font-size:11px}
  .tabbar a .ic{font-size:18px}
}

/* ---- liquid glass everywhere ---- */
header{background:linear-gradient(180deg,rgba(248,243,233,.72),rgba(239,231,214,.52));
backdrop-filter:blur(14px) saturate(170%);
-webkit-backdrop-filter:blur(14px) saturate(170%);
border-bottom:1px solid rgba(255,255,255,.65);
box-shadow:0 8px 28px rgba(156,47,34,.10),inset 0 1px 0 rgba(255,255,255,.9);
transition:box-shadow .25s}
header.scrolled{box-shadow:0 14px 36px rgba(156,47,34,.20),inset 0 1px 0 rgba(255,255,255,.95)}
nav a{transition:.2s}nav a:hover{background:rgba(255,255,255,.62);
box-shadow:inset 0 1px 0 rgba(255,255,255,.9),0 4px 14px rgba(156,47,34,.12)}
.search input{background:linear-gradient(135deg,rgba(255,255,255,.78),rgba(255,255,255,.42));
backdrop-filter:blur(16px) saturate(180%);-webkit-backdrop-filter:blur(16px) saturate(180%);
border:1px solid rgba(255,255,255,.75);
box-shadow:inset 0 1px 2px rgba(255,255,255,.95),inset 0 -1px 2px rgba(150,135,110,.18),
0 10px 26px rgba(156,47,34,.12);transition:.25s}
.search input:focus{border-color:rgba(231,84,140,.65);
box-shadow:0 0 0 4px rgba(255,158,196,.28),0 14px 30px rgba(156,47,34,.18),
inset 0 1px 2px rgba(255,255,255,.95)}
.stat,.card,.srccard{position:relative;overflow:hidden;
background:linear-gradient(145deg,rgba(255,255,255,.72),rgba(255,255,255,.34) 55%,rgba(240,232,216,.30));
border:1px solid rgba(255,255,255,.72);
box-shadow:0 10px 28px rgba(156,47,34,.10),
inset 0 1px 1px rgba(255,255,255,.95),inset 0 -1px 1px rgba(150,135,110,.14);
transition:transform .22s cubic-bezier(.2,.8,.3,1.2),box-shadow .22s,background .22s}
.card::before,.srccard::before,.stat::before{content:"";position:absolute;
inset:0 0 auto;height:52%;pointer-events:none;
background:linear-gradient(180deg,rgba(255,255,255,.50),rgba(255,255,255,0));
border-radius:inherit}
.card:hover,.srccard:hover{transform:translateY(-3px) scale(1.012);
background:linear-gradient(145deg,rgba(255,255,255,.88),rgba(255,255,255,.48) 55%,rgba(240,232,216,.42));
box-shadow:0 18px 40px rgba(156,47,34,.18),
inset 0 1px 1px rgba(255,255,255,1),inset 0 -1px 1px rgba(150,135,110,.16)}
.card:active,.srccard:active{transform:scale(.985)}
.chip{background:linear-gradient(145deg,rgba(255,255,255,.68),rgba(255,255,255,.32));
border:1px solid rgba(255,255,255,.72);
box-shadow:inset 0 1px 1px rgba(255,255,255,.95),0 5px 14px rgba(156,47,34,.08);
transition:.2s}
.chip:hover{background:linear-gradient(145deg,rgba(255,255,255,.9),rgba(255,255,255,.5));
transform:translateY(-1px)}
.chip:active{transform:scale(.96)}
.chip.on{background:linear-gradient(145deg,rgba(255,158,196,.95),rgba(231,84,140,.9));
border-color:rgba(255,255,255,.6);
box-shadow:0 7px 18px rgba(231,84,140,.36),inset 0 1px 1px rgba(255,255,255,.9)}
.btn{position:relative;overflow:hidden;
background:linear-gradient(145deg,rgba(255,158,196,.96),rgba(231,84,140,.92));
border:1px solid rgba(255,255,255,.55);
box-shadow:0 9px 22px rgba(231,84,140,.34),
inset 0 1px 1px rgba(255,255,255,.9),inset 0 -1px 2px rgba(160,30,80,.25);
transition:transform .18s,box-shadow .18s,filter .18s}
.btn::before{content:"";position:absolute;inset:0 0 auto;height:52%;
background:linear-gradient(180deg,rgba(255,255,255,.45),rgba(255,255,255,0));
pointer-events:none}
.btn:hover{transform:translateY(-1px);filter:brightness(1.05);
box-shadow:0 13px 28px rgba(231,84,140,.42),inset 0 1px 1px rgba(255,255,255,.95)}
.btn:active{transform:scale(.965)}
.btn.ghost{background:linear-gradient(145deg,rgba(255,255,255,.78),rgba(255,255,255,.38));
backdrop-filter:blur(14px) saturate(180%);-webkit-backdrop-filter:blur(14px) saturate(180%)}
.btn.danger{background:linear-gradient(145deg,rgba(255,120,120,.95),rgba(192,57,43,.92))}
.tag{box-shadow:inset 0 1px 0 rgba(255,255,255,.8)}
.card img,.ph,.detail img,.tool img{box-shadow:0 8px 20px rgba(160,60,100,.20),
inset 0 1px 1px rgba(255,255,255,.7)}
.srccard code{background:linear-gradient(145deg,rgba(255,255,255,.82),rgba(255,255,255,.45));
border:1px solid rgba(255,255,255,.75);
box-shadow:inset 0 1px 2px rgba(255,255,255,.95)}
table{background:linear-gradient(145deg,rgba(255,255,255,.58),rgba(255,255,255,.30));
border:1px solid rgba(255,255,255,.68);border-radius:18px;overflow:hidden;
box-shadow:0 10px 28px rgba(156,47,34,.10),inset 0 1px 1px rgba(255,255,255,.95)}
td{padding-left:16px}
.tool img{transition:transform .22s cubic-bezier(.2,.8,.3,1.4)}
.tool:hover img{transform:translateY(-3px) scale(1.07)}
.tool:active img{transform:scale(.94)}
.ripple{position:absolute;border-radius:50%;pointer-events:none;
background:radial-gradient(circle,rgba(255,255,255,.85),rgba(255,255,255,0) 65%);
transform:translate(-50%,-50%) scale(0);animation:ripple .55s ease-out forwards}
@keyframes ripple{to{transform:translate(-50%,-50%) scale(1);opacity:0}}
.reveal{opacity:1}
.reveal.in{opacity:1;transform:none}
@media(prefers-reduced-motion:reduce){
*{transition:none!important;animation:none!important}
.reveal{opacity:1;transform:none}}
/* ---- splash ---- */
#splash{position:fixed;inset:0;z-index:100;display:flex;flex-direction:column;
align-items:center;justify-content:center;gap:14px;overflow:hidden;
background:radial-gradient(700px 420px at 50% 32%,rgba(255,255,255,.85),transparent 62%),
linear-gradient(160deg,#f8f3e9,#ece4d4 55%,#ddd2bc);
transition:opacity .65s ease,transform .65s ease,filter .65s ease;
animation:splash-failsafe .6s ease 3.2s forwards}
#splash.hide{opacity:0;transform:scale(1.06);filter:blur(6px);pointer-events:none}
@keyframes splash-failsafe{to{opacity:0;visibility:hidden;pointer-events:none}}
.splash-logo{width:92px;height:92px;border-radius:26px;display:flex;
align-items:center;justify-content:center;font-size:46px;
background:linear-gradient(145deg,rgba(255,255,255,.85),rgba(232,220,196,.55));
border:1px solid rgba(255,255,255,.85);
box-shadow:0 22px 48px rgba(156,47,34,.30),inset 0 1px 2px rgba(255,255,255,1);
animation:splash-pop .9s cubic-bezier(.2,1.4,.3,1) both,splash-float 2.4s ease-in-out .9s infinite}
@keyframes splash-pop{0%{opacity:0;transform:scale(.4) rotate(-14deg)}
60%{opacity:1;transform:scale(1.12) rotate(4deg)}100%{opacity:1;transform:scale(1)}}
@keyframes splash-float{0%,100%{transform:translateY(0)}50%{transform:translateY(-8px)}}
.splash-title{font-size:30px;font-weight:800;color:#9c2f22;letter-spacing:1px;
animation:splash-up .7s ease .25s both}
.splash-title span{background:linear-gradient(90deg,#b5382a,#d98a76);
-webkit-background-clip:text;background-clip:text;color:transparent}
.splash-sub{font-size:13.5px;color:#8a7d68;letter-spacing:4px;
animation:splash-up .7s ease .45s both}
@keyframes splash-up{from{opacity:0;transform:translateY(16px)}to{opacity:1;transform:none}}
.splash-bar{width:168px;height:6px;border-radius:99px;overflow:hidden;margin-top:8px;
background:rgba(255,255,255,.65);border:1px solid rgba(255,255,255,.8);
box-shadow:inset 0 1px 2px rgba(150,135,110,.25);animation:splash-up .7s ease .6s both}
.splash-bar i{display:block;height:100%;width:0;border-radius:99px;
background:linear-gradient(90deg,#d98a76,#b5382a);
box-shadow:0 0 12px rgba(231,84,140,.65);animation:splash-load 1.35s ease .35s forwards}
@keyframes splash-load{0%{width:0}55%{width:68%}100%{width:100%}}
.petal{position:absolute;top:-4vh;pointer-events:none;opacity:0;
background:radial-gradient(circle at 35% 35%,#fff,#e8dcc4 70%);
border-radius:90% 4px 90% 4px;box-shadow:0 3px 8px rgba(156,47,34,.18);
animation:petal-fall linear forwards}
@keyframes petal-fall{0%{opacity:0;transform:translate(0,-4vh) rotate(0)}
10%{opacity:.95}100%{opacity:.25;transform:translate(var(--sway,40px),108vh) rotate(560deg)}}
.splash-skip{position:absolute;bottom:calc(26px + env(safe-area-inset-bottom));
font-size:12px;color:#8a7d68;letter-spacing:2px;animation:splash-up .7s ease .9s both}
@media(prefers-reduced-motion:reduce){#splash{display:none}}
/* ---- immersive ---- */
@keyframes bg-drift{0%{transform:scale(1) translateY(0)}
100%{transform:scale(1.08) translateY(-18px)}}
.orb{display:none;position:fixed;border-radius:50%;pointer-events:none;z-index:-1;
filter:blur(46px);opacity:.55}
.orb.a{width:340px;height:340px;left:-110px;top:12%;
background:radial-gradient(circle,#ddd2bc,transparent 68%);
animation:orb-float 13s ease-in-out infinite alternate}
.orb.b{width:300px;height:300px;right:-100px;top:52%;
background:radial-gradient(circle,#d98a76,transparent 68%);
animation:orb-float 16s ease-in-out infinite alternate-reverse}
.orb.c{width:220px;height:220px;left:38%;bottom:-90px;
background:radial-gradient(circle,#ece4d4,transparent 68%);
animation:orb-float 11s ease-in-out infinite alternate}
@keyframes orb-float{from{transform:translateY(0) scale(1)}
to{transform:translateY(-46px) scale(1.12)}}
#petals{display:none;position:fixed;inset:0;overflow:hidden;pointer-events:none;z-index:1}
#petals i{position:absolute;top:-4vh;opacity:0;
background:radial-gradient(circle at 35% 35%,#fff,#e8dcc4 72%);
border-radius:90% 4px 90% 4px;animation:petal-fall linear infinite}
header{background:transparent;border-bottom:1px solid transparent;box-shadow:none;
backdrop-filter:none;-webkit-backdrop-filter:none}
header.scrolled{background:linear-gradient(180deg,rgba(248,243,233,.72),rgba(239,231,214,.52));
backdrop-filter:blur(14px) saturate(170%);
-webkit-backdrop-filter:blur(14px) saturate(170%);
border-bottom:1px solid rgba(255,255,255,.65)}
main{position:relative;z-index:2}
.hero{padding:34px 0 6px}
.scroll-hint{align-self:center;margin-top:30px;color:#8a7d68;font-size:12px;
letter-spacing:3px;animation:hint-bounce 1.9s ease-in-out infinite}
@keyframes hint-bounce{0%,100%{transform:translateY(0);opacity:.75}
50%{transform:translateY(7px);opacity:1}}
@media(max-width:640px){.hero{padding:16px 0 0}}
@media(prefers-reduced-motion:reduce){.orb,#petals{display:none}}
/* ---- deeper color ---- */
:root{--muted:#7a6f5f;--accent:#b5382a}
body{color:#2b2620}
.hero h1{color:#241f1a}
nav a{color:#5c5347;font-weight:600}
.chip{color:#5c5347;font-weight:650;
background:linear-gradient(145deg,rgba(255,255,255,.92),rgba(239,231,214,.78));
border:1px solid rgba(181,56,42,.38);
box-shadow:inset 0 1px 1px rgba(255,255,255,1),0 5px 14px rgba(156,47,34,.16)}
.chip:hover{background:linear-gradient(145deg,#fff,rgba(240,232,216,.9))}
.chip.on{background:linear-gradient(145deg,#c65a4a,#b5382a);color:#fff;
border-color:rgba(255,255,255,.7)}
.stat,.card,.srccard{
background:linear-gradient(145deg,rgba(255,255,255,.92),rgba(246,240,228,.72) 55%,rgba(240,232,216,.62));
border:1px solid rgba(181,56,42,.26);
box-shadow:0 10px 28px rgba(156,47,34,.16),
inset 0 1px 1px rgba(255,255,255,1)}
.stat b{color:#b5382a}
.card h3{color:#241f1a}
.meta{color:#7a6f5f}
.tag{background:#ece4d4;color:#9c2f22;font-weight:650}
.tag.ok{background:#c9f2d8;color:#146c3c}
.search input{border:1px solid rgba(181,56,42,.4);color:#2b2620}
.search input::placeholder{color:#8a7d68}
.sect h2{color:#241f1a}
.sect .meta a{color:#b5382a;font-weight:650}
.tabbar a{color:#5c5347}
.tabbar a.on{background:linear-gradient(145deg,#c65a4a,#b5382a)}
.btn{background:linear-gradient(145deg,#c65a4a,#b5382a)}
.pager button{color:#9c2f22;border:1px solid rgba(181,56,42,.35);
background:linear-gradient(145deg,rgba(255,255,255,.94),rgba(239,231,214,.8))}
.pager button.on{background:linear-gradient(145deg,#c65a4a,#b5382a);color:#fff}
/* ---- admin chrome off + tech login ---- */
body.no-chrome{padding-bottom:28px}
body.no-chrome header,body.no-chrome footer,body.no-chrome .tools,
body.no-chrome .tabbar{display:none!important}
.login-wrap{min-height:calc(100dvh - 90px);display:flex;align-items:center;
justify-content:center;padding:24px 4px;position:relative}
.login-wrap::before{content:"";position:absolute;inset:0;pointer-events:none;
background:linear-gradient(rgba(181,56,42,.07) 1px,transparent 1px),
linear-gradient(90deg,rgba(181,56,42,.07) 1px,transparent 1px);
background-size:34px 34px;
mask-image:radial-gradient(70% 60% at 50% 45%,#000,transparent)}
.login-card{position:relative;width:min(100%,420px);padding:34px 28px 28px;
border-radius:26px;color:#f5efe3;
background:linear-gradient(160deg,rgba(43,16,32,.94),rgba(74,20,48,.92) 60%,rgba(43,16,32,.96));
border:1px solid rgba(255,127,171,.45);
box-shadow:0 30px 70px rgba(87,31,56,.45),0 0 0 1px rgba(255,255,255,.06) inset,
0 0 42px rgba(181,56,42,.35)}
.login-card::before{content:"";position:absolute;inset:0 0 auto;height:1px;
background:linear-gradient(90deg,transparent,#c65a4a,#7d9b82,transparent)}
.login-badge{display:inline-flex;gap:7px;align-items:center;font-size:11px;
letter-spacing:3px;color:#7d9b82;font-family:ui-monospace,Menlo,monospace;
border:1px solid rgba(103,232,249,.4);border-radius:99px;padding:5px 12px;
background:rgba(103,232,249,.08)}
.login-badge i{width:7px;height:7px;border-radius:50%;background:#34d399;
box-shadow:0 0 10px #34d399}
.login-card h1{font-size:27px;margin:18px 0 6px;color:#fff;letter-spacing:.5px}
.login-card .sub{color:#d9c8a8;font-size:13.5px;margin:0 0 22px}
.login-card label{display:block;font-size:11.5px;letter-spacing:2.5px;
color:#d9c8a8;font-family:ui-monospace,Menlo,monospace;margin:16px 0 7px}
.login-card input{width:100%;box-sizing:border-box;padding:14px 16px;
border-radius:14px;font-size:16px;color:#fff;outline:none;
background:rgba(255,255,255,.07);border:1px solid rgba(255,127,171,.35);
transition:.2s}
.login-card input::placeholder{color:rgba(240,232,216,.45)}
.login-card input:focus{border-color:#c65a4a;background:rgba(255,255,255,.1);
box-shadow:0 0 0 3px rgba(255,127,171,.22),0 0 18px rgba(181,56,42,.35)}
.login-btn{width:100%;margin-top:24px;padding:15px;border:none;cursor:pointer;
border-radius:14px;font-size:16px;font-weight:700;color:#fff;letter-spacing:2px;
background:linear-gradient(90deg,#b5382a,#c65a4a 55%,#4a6b4e 130%);
box-shadow:0 12px 30px rgba(181,56,42,.45),inset 0 1px 0 rgba(255,255,255,.5);
transition:.18s}
.login-btn:hover{filter:brightness(1.08);transform:translateY(-1px)}
.login-btn:active{transform:scale(.98)}
.login-msg{color:#d98a76;font-size:13.5px;min-height:20px;margin:12px 0 0;
text-align:center}
.login-foot{margin-top:18px;text-align:center;font-size:11px;letter-spacing:2px;
color:rgba(249,168,201,.65);font-family:ui-monospace,Menlo,monospace}
/* ---- dark mode ---- */
#theme-toggle{margin-left:6px;width:36px;height:36px;border-radius:50%;cursor:pointer;
font-size:16px;line-height:1;color:#9c2f22;
background:linear-gradient(145deg,rgba(255,255,255,.85),rgba(239,231,214,.6));
border:1px solid rgba(181,56,42,.35);
box-shadow:inset 0 1px 1px rgba(255,255,255,.95),0 4px 12px rgba(156,47,34,.14);
transition:.2s}
#theme-toggle:active{transform:scale(.92)}
body.dark{color:#f5efe3;background-color:#121110}
body.dark::before{background:
radial-gradient(900px 460px at 12% -80px,rgba(181,56,42,.34),transparent 62%),
radial-gradient(820px 430px at 92% -60px,rgba(103,232,249,.14),transparent 60%),
radial-gradient(700px 500px at 50% 115%,rgba(181,56,42,.22),transparent 65%),
linear-gradient(160deg,#171512 0%,#121110 45%,#0d0c0b 100%)}
body.dark header.scrolled{
background:linear-gradient(180deg,rgba(24,22,20,.82),rgba(28,15,24,.72));
border-bottom:1px solid rgba(255,127,171,.28)}
body.dark .logo{color:#f5efe3}
body.dark nav a{color:#d9c8a8}
body.dark nav a:hover{background:rgba(255,127,171,.16)}
body.dark .hero h1,body.dark .sect h2,body.dark .card h3{color:#f7f2e7}
body.dark .meta,body.dark footer,body.dark .tools-title{color:#c2b299}
body.dark .stat,body.dark .card,body.dark .srccard{
background:linear-gradient(145deg,rgba(255,255,255,.10),rgba(255,255,255,.045) 55%,rgba(181,56,42,.10));
border:1px solid rgba(255,127,171,.30);
box-shadow:0 10px 28px rgba(0,0,0,.38),inset 0 1px 1px rgba(255,255,255,.14)}
body.dark .card::before,body.dark .srccard::before,body.dark .stat::before{
background:linear-gradient(180deg,rgba(255,255,255,.10),rgba(255,255,255,0))}
body.dark .card:hover,body.dark .srccard:hover{
background:linear-gradient(145deg,rgba(255,255,255,.15),rgba(255,255,255,.07) 55%,rgba(181,56,42,.16));
box-shadow:0 18px 40px rgba(0,0,0,.45),inset 0 1px 1px rgba(255,255,255,.18)}
body.dark .stat b{color:#d98a76}
body.dark .chip{color:#ece4d4;
background:linear-gradient(145deg,rgba(255,255,255,.12),rgba(255,255,255,.05));
border:1px solid rgba(255,127,171,.38);
box-shadow:inset 0 1px 1px rgba(255,255,255,.16),0 5px 14px rgba(0,0,0,.3)}
body.dark .chip:hover{background:linear-gradient(145deg,rgba(255,255,255,.18),rgba(255,255,255,.08))}
body.dark .chip.on{color:#fff;background:linear-gradient(145deg,#c65a4a,#b5382a)}
body.dark .search input{color:#fff;
background:linear-gradient(135deg,rgba(255,255,255,.12),rgba(255,255,255,.05));
border:1px solid rgba(255,127,171,.42)}
body.dark .search input::placeholder{color:rgba(240,232,216,.5)}
body.dark .tag{background:rgba(181,56,42,.32);color:#ddd2bc}
body.dark .tag.ok{background:rgba(52,211,153,.22);color:#6ee7b7}
body.dark .btn.ghost{color:#ece4d4;
background:linear-gradient(145deg,rgba(255,255,255,.14),rgba(255,255,255,.06));
border:1px solid rgba(255,127,171,.4)}
body.dark .tabbar{
background:linear-gradient(135deg,rgba(38,34,30,.72),rgba(24,22,20,.62));
border:1px solid rgba(255,127,171,.42);
box-shadow:0 12px 32px rgba(0,0,0,.5),inset 0 1px 1px rgba(255,255,255,.22)}
body.dark .tabbar a{color:#d9c8a8}
body.dark .tabbar a.on{color:#fff;background:linear-gradient(145deg,#c65a4a,#b5382a)}
body.dark table{background:linear-gradient(145deg,rgba(255,255,255,.09),rgba(255,255,255,.04));
border:1px solid rgba(255,127,171,.3)}
body.dark td{border-color:rgba(255,127,171,.18)}
body.dark .srccard code{background:rgba(255,255,255,.09);color:#ece4d4;
border:1px solid rgba(255,127,171,.3)}
body.dark .pager button{color:#ddd2bc;
background:linear-gradient(145deg,rgba(255,255,255,.12),rgba(255,255,255,.05));
border:1px solid rgba(255,127,171,.38)}
body.dark .pager button.on{color:#fff;background:linear-gradient(145deg,#c65a4a,#b5382a)}
body.dark .empty{color:#c2b299}
body.dark .drop{border-color:rgba(255,127,171,.45);color:#d9c8a8;
background:rgba(255,255,255,.05)}
body.dark #theme-toggle{color:#ece4d4;
background:linear-gradient(145deg,rgba(255,255,255,.16),rgba(255,255,255,.06));
border-color:rgba(255,127,171,.45)}
body.dark .splash-title{color:#ece4d4}
body.dark #splash{background:radial-gradient(700px 420px at 50% 32%,rgba(181,56,42,.35),transparent 62%),linear-gradient(160deg,#171512,#0d0c0b)}
body.dark .splash-sub{color:#c2b299}


/* tabbar fixes */
.tabbar a{flex:1 1 0;min-width:0;overflow:hidden;background:transparent;
-webkit-tap-highlight-color:transparent;outline:none}
.tabbar a:focus,.tabbar a:active{background:transparent}
.tabbar a.on{background:linear-gradient(145deg,#c65a4a,#b5382a)}

footer{color:#7a6f5f}

/* ---- dark mode polish v2 ---- */
html:has(body.dark){background:#0d0c0b}
body.dark{color:#f5efe3}
body.dark a{color:#d98a76}
body.dark .logo{color:#f7f2e7}
body.dark .hero h1{color:#ffffff}
body.dark .hero p{color:#d9c8a8}
body.dark .stat{color:#e3d8c2}
body.dark .stat b{color:#d98a76}
body.dark .stat a{color:#d98a76}
body.dark .card,body.dark .srccard,body.dark .stat{
background:linear-gradient(150deg,rgba(255,255,255,.13),rgba(255,255,255,.055) 55%,rgba(181,56,42,.13));
border-color:rgba(255,127,171,.36)}
body.dark .card h3,body.dark .srccard h3{color:#ffffff}
body.dark .card .meta,body.dark .srccard .meta,body.dark .meta{color:#c9bb9f}
body.dark .sect h2{color:#ffffff}
body.dark .sect .meta a{color:#d98a76}
body.dark .chip{color:#efe7d6}
body.dark .search input{color:#ffffff}
body.dark .btn{color:#ffffff}
body.dark .btn.ghost{color:#ece4d4}
body.dark .detail h1,body.dark h2,body.dark h3{color:#f7f2e7}
body.dark table{color:#f5efe3}
body.dark td:first-child{color:#c9bb9f}
body.dark .ph{background:linear-gradient(145deg,#c65a4a,#b5382a);color:#fff}
body.dark .tabbar::before{background:linear-gradient(180deg,rgba(255,255,255,.16),rgba(255,255,255,0))}
body.dark .tabbar a{color:#e3d8c2}
body.dark .tabbar a.on{color:#ffffff}
body.dark footer,body.dark footer a{color:#b8a98e}
body.dark .tools-title{color:#b8a98e}
body.dark .pager .dots{color:#b8a98e}
body.dark .empty{color:#c9bb9f}
body.dark select,body.dark textarea,body.dark input{
background:rgba(255,255,255,.09)!important;color:#ffffff!important;
border-color:rgba(255,127,171,.42)!important}
body.dark select option{color:#171512}
body.dark dialog{background:linear-gradient(160deg,#1d1a16,#2a251f)!important;color:#f5efe3}
body.dark dialog h3{color:#ffffff}
body.dark .drop{color:#e3d8c2}
body.dark #splash-logo,body.dark .splash-logo{
background:linear-gradient(145deg,rgba(255,255,255,.18),rgba(181,56,42,.4));
border-color:rgba(255,127,171,.5)}
body.dark .splash-bar{background:rgba(255,255,255,.14);border-color:rgba(255,127,171,.4)}
body.dark .splash-skip{color:#b8a98e}
body.dark .scroll-hint{color:#b8a98e}
body.dark .login-card{box-shadow:0 30px 70px rgba(0,0,0,.6),0 0 42px rgba(181,56,42,.4)}



@media (prefers-color-scheme: dark){
body:not(.light){color:#f5efe3;background-color:#121110}
body:not(.light)::before{background:
radial-gradient(900px 460px at 12% -80px,rgba(181,56,42,.34),transparent 62%),
radial-gradient(820px 430px at 92% -60px,rgba(103,232,249,.14),transparent 60%),
radial-gradient(700px 500px at 50% 115%,rgba(181,56,42,.22),transparent 65%),
linear-gradient(160deg,#171512 0%,#121110 45%,#0d0c0b 100%)}
body:not(.light) header.scrolled{
background:linear-gradient(180deg,rgba(24,22,20,.82),rgba(28,15,24,.72));
border-bottom:1px solid rgba(255,127,171,.28)}
body:not(.light) .logo{color:#f5efe3}
body:not(.light) nav a{color:#d9c8a8}
body:not(.light) nav a:hover{background:rgba(255,127,171,.16)}
body:not(.light) .hero h1,body:not(.light) .sect h2,body:not(.light) .card h3{color:#f7f2e7}
body:not(.light) .meta,body:not(.light) footer,body:not(.light) .tools-title{color:#c2b299}
body:not(.light) .stat,body:not(.light) .card,body:not(.light) .srccard{
background:linear-gradient(145deg,rgba(255,255,255,.10),rgba(255,255,255,.045) 55%,rgba(181,56,42,.10));
border:1px solid rgba(255,127,171,.30);
box-shadow:0 10px 28px rgba(0,0,0,.38),inset 0 1px 1px rgba(255,255,255,.14)}
body:not(.light) .card::before,body:not(.light) .srccard::before,body:not(.light) .stat::before{
background:linear-gradient(180deg,rgba(255,255,255,.10),rgba(255,255,255,0))}
body:not(.light) .card:hover,body:not(.light) .srccard:hover{
background:linear-gradient(145deg,rgba(255,255,255,.15),rgba(255,255,255,.07) 55%,rgba(181,56,42,.16));
box-shadow:0 18px 40px rgba(0,0,0,.45),inset 0 1px 1px rgba(255,255,255,.18)}
body:not(.light) .stat b{color:#d98a76}
body:not(.light) .chip{color:#ece4d4;
background:linear-gradient(145deg,rgba(255,255,255,.12),rgba(255,255,255,.05));
border:1px solid rgba(255,127,171,.38);
box-shadow:inset 0 1px 1px rgba(255,255,255,.16),0 5px 14px rgba(0,0,0,.3)}
body:not(.light) .chip:hover{background:linear-gradient(145deg,rgba(255,255,255,.18),rgba(255,255,255,.08))}
body:not(.light) .chip.on{color:#fff;background:linear-gradient(145deg,#c65a4a,#b5382a)}
body:not(.light) .search input{color:#fff;
background:linear-gradient(135deg,rgba(255,255,255,.12),rgba(255,255,255,.05));
border:1px solid rgba(255,127,171,.42)}
body:not(.light) .search input::placeholder{color:rgba(240,232,216,.5)}
body:not(.light) .tag{background:rgba(181,56,42,.32);color:#ddd2bc}
body:not(.light) .tag.ok{background:rgba(52,211,153,.22);color:#6ee7b7}
body:not(.light) .btn.ghost{color:#ece4d4;
background:linear-gradient(145deg,rgba(255,255,255,.14),rgba(255,255,255,.06));
border:1px solid rgba(255,127,171,.4)}
body:not(.light) .tabbar{
background:linear-gradient(135deg,rgba(38,34,30,.72),rgba(24,22,20,.62));
border:1px solid rgba(255,127,171,.42);
box-shadow:0 12px 32px rgba(0,0,0,.5),inset 0 1px 1px rgba(255,255,255,.22)}
body:not(.light) .tabbar a{color:#d9c8a8}
body:not(.light) .tabbar a.on{color:#fff;background:linear-gradient(145deg,#c65a4a,#b5382a)}
body:not(.light) table{background:linear-gradient(145deg,rgba(255,255,255,.09),rgba(255,255,255,.04));
border:1px solid rgba(255,127,171,.3)}
body:not(.light) td{border-color:rgba(255,127,171,.18)}
body:not(.light) .srccard code{background:rgba(255,255,255,.09);color:#ece4d4;
border:1px solid rgba(255,127,171,.3)}
body:not(.light) .pager button{color:#ddd2bc;
background:linear-gradient(145deg,rgba(255,255,255,.12),rgba(255,255,255,.05));
border:1px solid rgba(255,127,171,.38)}
body:not(.light) .pager button.on{color:#fff;background:linear-gradient(145deg,#c65a4a,#b5382a)}
body:not(.light) .empty{color:#c2b299}
body:not(.light) .drop{border-color:rgba(255,127,171,.45);color:#d9c8a8;
background:rgba(255,255,255,.05)}
body:not(.light) #theme-toggle{color:#ece4d4;
background:linear-gradient(145deg,rgba(255,255,255,.16),rgba(255,255,255,.06));
border-color:rgba(255,127,171,.45)}
body:not(.light) .splash-title{color:#ece4d4}

/* ---- dark mode polish v2 ---- */
html:has(body:not(.light)){background:#0d0c0b}
body:not(.light){color:#f5efe3}
body:not(.light) a{color:#d98a76}
body:not(.light) .logo{color:#f7f2e7}
body:not(.light) .hero h1{color:#ffffff}
body:not(.light) .hero p{color:#d9c8a8}
body:not(.light) .stat{color:#e3d8c2}
body:not(.light) .stat b{color:#d98a76}
body:not(.light) .stat a{color:#d98a76}
body:not(.light) .card,body:not(.light) .srccard,body:not(.light) .stat{
background:linear-gradient(150deg,rgba(255,255,255,.13),rgba(255,255,255,.055) 55%,rgba(181,56,42,.13));
border-color:rgba(255,127,171,.36)}
body:not(.light) .card h3,body:not(.light) .srccard h3{color:#ffffff}
body:not(.light) .card .meta,body:not(.light) .srccard .meta,body:not(.light) .meta{color:#c9bb9f}
body:not(.light) .sect h2{color:#ffffff}
body:not(.light) .sect .meta a{color:#d98a76}
body:not(.light) .chip{color:#efe7d6}
body:not(.light) .search input{color:#ffffff}
body:not(.light) .btn{color:#ffffff}
body:not(.light) .btn.ghost{color:#ece4d4}
body:not(.light) .detail h1,body:not(.light) h2,body:not(.light) h3{color:#f7f2e7}
body:not(.light) table{color:#f5efe3}
body:not(.light) td:first-child{color:#c9bb9f}
body:not(.light) .ph{background:linear-gradient(145deg,#c65a4a,#b5382a);color:#fff}
body:not(.light) .tabbar::before{background:linear-gradient(180deg,rgba(255,255,255,.16),rgba(255,255,255,0))}
body:not(.light) .tabbar a{color:#e3d8c2}
body:not(.light) .tabbar a.on{color:#ffffff}
body:not(.light) footer,body:not(.light) footer a{color:#b8a98e}
body:not(.light) .tools-title{color:#b8a98e}
body:not(.light) .pager .dots{color:#b8a98e}
body:not(.light) .empty{color:#c9bb9f}
body:not(.light) select,body:not(.light) textarea,body:not(.light) input{
background:rgba(255,255,255,.09)!important;color:#ffffff!important;
border-color:rgba(255,127,171,.42)!important}
body:not(.light) select option{color:#171512}
body:not(.light) dialog{background:linear-gradient(160deg,#1d1a16,#2a251f)!important;color:#f5efe3}
body:not(.light) dialog h3{color:#ffffff}
body:not(.light) .drop{color:#e3d8c2}
body:not(.light) #splash-logo,body:not(.light) .splash-logo{
background:linear-gradient(145deg,rgba(255,255,255,.18),rgba(181,56,42,.4));
border-color:rgba(255,127,171,.5)}
body:not(.light) .splash-bar{background:rgba(255,255,255,.14);border-color:rgba(255,127,171,.4)}
body:not(.light) .splash-skip{color:#b8a98e}
body:not(.light) .scroll-hint{color:#b8a98e}
body:not(.light) .login-card{box-shadow:0 30px 70px rgba(0,0,0,.6),0 0 42px rgba(181,56,42,.4)}
}

/* dark force solid surfaces */
body.dark,body:not(.light){background-color:#121110}
@media (prefers-color-scheme: dark){
body:not(.light){background:linear-gradient(160deg,#171512,#121110 45%,#0d0c0b)!important}
body:not(.light)::before{background:linear-gradient(160deg,#171512,#121110 45%,#0d0c0b)!important}
body:not(.light) .stat,body:not(.light) .card,body:not(.light) .srccard{
background:linear-gradient(150deg,rgba(38,34,30,.96),rgba(24,22,20,.96))!important}
body:not(.light) .chip{background:rgba(38,34,30,.92)!important}
body:not(.light) .search input{background:rgba(38,34,30,.92)!important}
}
body.dark{background:linear-gradient(160deg,#171512,#121110 45%,#0d0c0b)!important}
body.dark::before{background:linear-gradient(160deg,#171512,#121110 45%,#0d0c0b)!important}
body.dark .stat,body.dark .card,body.dark .srccard{
background:linear-gradient(150deg,rgba(38,34,30,.96),rgba(24,22,20,.96))!important}
body.dark .chip{background:rgba(38,34,30,.92)!important}
body.dark .search input{background:rgba(38,34,30,.92)!important}

/* mobile two-column app cards */
@media(max-width:640px){
.grid{grid-template-columns:repeat(2,1fr);gap:12px}
.card{flex-direction:column;align-items:flex-start;gap:10px;padding:14px}
.card img,.card .ph{width:52px;height:52px;border-radius:14px}
.card h3{font-size:15px;line-height:1.35;display:-webkit-box;
-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.card .meta{font-size:12px;line-height:1.65;word-break:break-all}
}

/* compact cards all devices */
.grid{grid-template-columns:repeat(auto-fill,minmax(172px,1fr));gap:12px}
.card{flex-direction:column;align-items:flex-start;gap:9px;padding:14px}
.card img,.card .ph{width:50px;height:50px;border-radius:13px}
.card h3{font-size:15px;line-height:1.35;display:-webkit-box;
-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.card .meta{font-size:12px;line-height:1.65;word-break:break-all}
@media(min-width:901px){.grid{grid-template-columns:repeat(6,1fr)}}
@media(min-width:641px) and (max-width:900px){
.grid{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:640px){.grid{grid-template-columns:repeat(2,1fr)}}

/* card: icon+name left, info right */
.card{display:grid;grid-template-columns:66px 1fr;gap:12px;align-items:center;
padding:13px 14px}
.card-left{display:flex;flex-direction:column;align-items:center;gap:7px;
text-align:center;min-width:0}
.card-left img,.card-left .ph{width:52px;height:52px;border-radius:14px}
.card-left h3{font-size:13.5px;line-height:1.3;margin:0;display:-webkit-box;
-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;word-break:break-all}
.card-info{font-size:12px;line-height:1.7;word-break:break-all;min-width:0}
.card-info .tag{margin-bottom:3px}

/* tighter cards */
.grid{gap:9px}
.card{grid-template-columns:56px 1fr;gap:9px;padding:9px 10px;border-radius:16px}
.card-left{gap:5px}
.card-left img,.card-left .ph{width:44px;height:44px;border-radius:11px}
.card-left h3{font-size:12.5px}
.card-info{font-size:11.5px;line-height:1.55}
.card-info .tag{font-size:10.5px;padding:1px 7px}
@media(min-width:901px){.grid{grid-template-columns:repeat(7,1fr)}}
@media(min-width:641px) and (max-width:900px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}}

/* live green dot top-right */
#live-dot{width:10px;height:10px;border-radius:50%;background:#22c55e;flex:none;
margin-left:10px;box-shadow:0 0 0 0 rgba(34,197,94,.55);
animation:live-pulse 1.8s ease-out infinite}
#live-dot.off{background:#b5382a;animation:none;box-shadow:0 0 8px rgba(244,63,94,.7)}
@keyframes live-pulse{0%{box-shadow:0 0 0 0 rgba(34,197,94,.55)}
70%{box-shadow:0 0 0 9px rgba(34,197,94,0)}100%{box-shadow:0 0 0 0 rgba(34,197,94,0)}}

/* no white line under header */
header{border-bottom:none!important;box-shadow:none}
header.scrolled{border-bottom:none!important}
body.dark header.scrolled,body:not(.light) header.scrolled{border-bottom:none!important}
main{padding-top:6px}

/* unify top colors */
header{background:transparent}
@media (prefers-color-scheme: dark){
body:not(.light) header{background:linear-gradient(180deg,#171512,rgba(24,22,20,.86))}
}
body.dark header{background:linear-gradient(180deg,#171512,rgba(24,22,20,.86))}

/* header solid match background */
header{background:#f3ede2;backdrop-filter:none;-webkit-backdrop-filter:none}
header.scrolled{background:#efe7d6;backdrop-filter:none;-webkit-backdrop-filter:none;
box-shadow:0 10px 28px rgba(156,47,34,.14)}
@media (prefers-color-scheme: dark){
body:not(.light) header{background:#171512}
body:not(.light) header.scrolled{background:#171512;
box-shadow:0 10px 28px rgba(0,0,0,.45)}}
body.dark header{background:#171512}
body.dark header.scrolled{background:#171512;box-shadow:0 10px 28px rgba(0,0,0,.45)}

@media (prefers-color-scheme: dark){html{background:#171512}}
html:has(body.dark){background:#171512}

/* auto-hide header on scroll down */
header{transition:transform .22s ease}
header.hide{transform:translateY(-110%)}

/* dark: softer search button */
@media (prefers-color-scheme: dark){
body:not(.light) .search .btn{
background:linear-gradient(180deg,#7a2a20,#5e2119)!important;
color:#f0e8d8!important;box-shadow:0 6px 18px rgba(0,0,0,.4)!important;
border:1px solid rgba(217,138,118,.28)}}
body.dark .search .btn{
background:linear-gradient(180deg,#7a2a20,#5e2119)!important;
color:#f0e8d8!important;box-shadow:0 6px 18px rgba(0,0,0,.4)!important;
border:1px solid rgba(217,138,118,.28)}

/* ink-wash scene backgrounds: random per open, light/dark sets */
body::before{
background-image:linear-gradient(rgba(255,248,242,.42),rgba(255,243,238,.58)),
var(--bg-img,none)!important;
background-size:cover!important;background-position:center!important;
background-repeat:no-repeat!important}
@media (prefers-color-scheme: dark){
body:not(.light)::before{
background-image:linear-gradient(rgba(8,6,8,.38),rgba(8,6,8,.55)),
var(--bg-img,none)!important}}
body.dark::before{
background-image:linear-gradient(rgba(8,6,8,.38),rgba(8,6,8,.55)),
var(--bg-img,none)!important}
header{background:rgba(255,248,242,.55)!important;
backdrop-filter:blur(16px) saturate(1.3);-webkit-backdrop-filter:blur(16px) saturate(1.3)}
@media (prefers-color-scheme: dark){
body:not(.light) header{background:rgba(16,12,14,.55)!important}}
body.dark header{background:rgba(16,12,14,.55)!important}
@media(max-width:640px){body::before{background-position:center top!important}}

/* default ink bg before JS picks random scene */
body{--bg-img:url('/static/bg/bamboo-light.jpg?v=2')}
@media (prefers-color-scheme: dark){body:not(.light){--bg-img:url('/static/bg/bamboo-dark.jpg')}}
html{background:#f3ede2}
@media (prefers-color-scheme: dark){html{background:#141114}}
#splash{display:none!important}

/* let ink image show through */
body,body.dark,body:not(.light){background:transparent!important}

/* winter-trio ink theme: serif headings, vermilion accent */
.hero h1,.logo,.sect h2,.tools-title,.card-left h3,.srccard h3{
font-family:'Songti SC','STSong','Noto Serif SC','SimSun',serif;
letter-spacing:.04em}
.logo span,.hero h1{color:#241f1a}
@media (prefers-color-scheme: dark){
body:not(.light) .logo span,body:not(.light) .hero h1{color:#f0e8d8}}
body.dark .logo span,body.dark .hero h1{color:#f0e8d8}

/* light only */
#theme-toggle{display:none!important}
:root{color-scheme:light}

/* no black block at bottom */
html{background-color:#f3ede2}
body::before{height:100lvh;min-height:100dvh}

/* kill black flash: no backdrop blur repaint, rice base under image */
*{backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
body::before{background-color:#f3ede2}
header{background:rgba(246,240,228,.88)!important}
.tabbar{background:rgba(246,240,228,.9)!important}

/* winter-trio original fonts */
:root{--serif:"Songti SC","STSong","Noto Serif SC","Source Han Serif SC","FangSong","SimSun",Georgia,serif;
--mono:ui-monospace,"SF Mono",Menlo,Consolas,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
.hero h1,.logo,.sect h2,.tools-title,.card-left h3,.srccard h3,nav a,.chip,.tabbar a,.btn{
font-family:var(--serif);letter-spacing:.06em}
.stats b,.card-info,.meta,code{font-family:var(--mono);font-variant-numeric:tabular-nums}

/* revert fonts to clean sans */
.hero h1,.logo,.sect h2,.tools-title,.card-left h3,.srccard h3,nav a,.chip,.tabbar a,.btn{
font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC','Microsoft YaHei',sans-serif;
letter-spacing:0}
.stats b,.card-info,.meta{font-family:inherit}

body::before{display:none!important}
html{background-color:#f3ede2}

/* header always visible: avoid pull-refresh overlap glitch */
header.hide{transform:none!important}

/* compact cards v2 */
.card{padding:8px 10px;gap:8px;align-items:center}
.card-info{line-height:1.5}
.card-left img,.card-left .ph{width:42px;height:42px}
.grid{gap:8px}

/* uniform card size */
.grid{align-items:stretch}
.card{height:104px;box-sizing:border-box;overflow:hidden}
.card-left h3{height:32px;display:-webkit-box;-webkit-line-clamp:2;
-webkit-box-orient:vertical;overflow:hidden;width:100%}
.card-info{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card-info .tag{white-space:nowrap}

/* detail page simplify */
.detail table{font-size:14px}
.desc{background:rgba(255,252,246,.72);border:1px solid rgba(181,56,42,.14);
border-radius:16px;padding:14px 16px;margin:14px 0}
.desc summary{cursor:pointer;font-weight:600;color:#b5382a;font-size:14px}
.desc p{white-space:pre-wrap;color:#4a4238;font-size:14px;line-height:1.75;margin:8px 0 0}

/* footer tight under attribution */
footer{padding:6px 18px 26px;line-height:1.9}
.tools{padding-bottom:2px}

.langsw{display:inline-flex;gap:2px;margin-left:10px}
.langsw a{font-size:12px;padding:3px 7px;border-radius:8px;color:#7a6f5f;text-decoration:none}
.langsw a:hover{background:rgba(181,56,42,.1);color:#b5382a}

/* header layout + language dropdown */
.hwrap{flex-wrap:nowrap;gap:10px}
.logo{white-space:nowrap;flex:none}
header nav{display:flex;flex-wrap:nowrap;gap:4px;margin-left:auto}
header nav a{white-space:nowrap}
.langsw{position:relative;flex:none;margin-left:4px}
#lang-btn{border:1px solid rgba(181,56,42,.25);background:rgba(255,252,246,.8);
color:#7a6f5f;border-radius:999px;padding:4px 10px;font-size:12.5px;cursor:pointer;
white-space:nowrap}
.langmenu{display:none;position:absolute;right:0;top:calc(100% + 8px);z-index:60;
background:#fffaf0;border:1px solid rgba(181,56,42,.18);border-radius:14px;
box-shadow:0 12px 32px rgba(60,40,20,.16);padding:6px;min-width:118px}
.langmenu.open{display:block}
.langmenu a{display:block;padding:8px 12px;border-radius:9px;color:#4a4238;
text-decoration:none;font-size:13.5px;white-space:nowrap}
.langmenu a:hover{background:rgba(181,56,42,.09);color:#b5382a}
@media(max-width:640px){
header nav a{font-size:13px;padding:6px 7px}
.logo{font-size:16px}
#lang-btn{padding:4px 8px;font-size:12px}
}

.hwrap{justify-content:flex-start}
.langsw{margin-left:auto}

#live-dot{display:inline-block;vertical-align:middle;margin-left:10px}

/* compact source cards + live dot */
.srccard{position:relative;padding:14px 16px!important;margin-bottom:10px!important}
.srccard h3{font-size:17px!important;margin:0 0 2px!important}
.srccard .meta{font-size:12.5px}
.srccard code,.srccard .url{font-size:12px;padding:7px 10px!important;margin:8px 0!important}
.srccard .btn{padding:7px 14px!important;font-size:13.5px}
.srccard::after{content:"";position:absolute;top:14px;right:14px;width:9px;height:9px;
border-radius:50%;background:#22c55e;box-shadow:0 0 0 3px rgba(34,197,94,.18);
animation:livepulse 2s infinite}
@keyframes livepulse{0%,100%{box-shadow:0 0 0 3px rgba(34,197,94,.18)}
50%{box-shadow:0 0 0 6px rgba(34,197,94,.05)}}

/* desktop layout fixes */
@media(min-width:901px){
.grid{grid-template-columns:repeat(5,1fr)}
.search{max-width:none}
.chips{grid-auto-flow:row;grid-template-rows:none;
grid-template-columns:repeat(auto-fit,minmax(150px,1fr));overflow:visible}
}

/* admin cards polish */
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}
.stat{padding:14px 16px;border-radius:16px}
.srccard{border-radius:18px;padding:16px 18px;margin-top:14px!important}
.srccard h3{font-size:15px;margin:0 0 8px}
.drop{border-radius:18px;padding:22px}
#app-list .card{height:auto}
.sect{margin:22px 0 12px}

.ios-badge{display:inline-block;vertical-align:middle;margin-left:12px;
font-size:13px;font-weight:700;color:#fff;background:#b5382a;
padding:3px 10px;border-radius:999px;letter-spacing:.04em}

.ios-badge{margin-left:2px;font-size:11.5px;padding:2px 8px}
#live-dot{margin-left:auto}
.langsw{margin-left:8px}

.langsw{margin-left:auto}
#live-dot{margin-left:8px;flex:none}

#live-dot{display:inline-block;vertical-align:middle;margin-left:10px}

.hero h1{position:relative;padding-bottom:14px}
.hero h1::after{content:"";position:absolute;left:2px;bottom:0;width:340px;height:4px;
border-radius:4px;background:linear-gradient(90deg,#b5382a,rgba(181,56,42,.15))}

/* ===== beautify pass ===== */
.sect h2{position:relative;padding-left:14px}
.sect h2::before{content:"";position:absolute;left:0;top:15%;height:70%;width:4px;
border-radius:4px;background:#b5382a}
.card{transition:transform .18s ease,box-shadow .18s ease}
.card:hover{transform:translateY(-3px);box-shadow:0 14px 30px rgba(90,50,20,.14)}
.stat{position:relative;overflow:hidden}
.stat::after{content:"";position:absolute;right:-14px;top:-14px;width:52px;height:52px;
border-radius:50%;background:radial-gradient(circle,rgba(181,56,42,.14),transparent 70%)}
.chip{transition:all .15s ease}
.chip:hover{border-color:rgba(181,56,42,.5);color:#b5382a}
.btn{transition:transform .15s ease,box-shadow .15s ease}
.btn:hover{transform:translateY(-1px);box-shadow:0 10px 22px rgba(181,56,42,.25)}
.hero{position:relative}
.hero::before{content:"源";position:absolute;right:6px;top:-18px;font-size:120px;
font-weight:800;color:rgba(181,56,42,.07);line-height:1;pointer-events:none;
font-family:"Songti SC","STSong",serif}
.tools-title{letter-spacing:.28em}
.tools-title::before,.tools-title::after{content:"—";opacity:.35;margin:0 10px}
footer{border-top:1px solid rgba(181,56,42,.14)}
.tabbar{box-shadow:0 16px 40px rgba(80,45,20,.18)}
.srccard{transition:transform .18s ease,box-shadow .18s ease}
.srccard:hover{transform:translateY(-2px);box-shadow:0 14px 30px rgba(90,50,20,.13)}
::selection{background:rgba(181,56,42,.22)}

/* faint page watermark */
body::after{content:"";position:fixed;inset:0;z-index:0;pointer-events:none;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='330' height='190'%3E%3Ctext x='8' y='95' font-size='19' font-weight='700' fill='rgba(181,56,42,0.22)' font-family='PingFang TC,PingFang SC,sans-serif' transform='rotate(-18 150 85)'%3E%E3%80%90%E6%9C%AC%E2%80%A2%E7%AB%99%E2%80%A2%E5%83%85%E2%80%A2%E6%94%B6%E2%80%A2%E9%9B%86%E2%80%A2%E4%B8%8D%E2%80%A2%E6%8F%90%E2%80%A2%E4%BE%9B%E2%80%A2%E6%94%AF%E2%80%A2%E6%8F%B4%E3%80%91%3C/text%3E%3C/svg%3E");background-repeat:repeat}
header,main,footer,.tools,.tabbar{position:relative;z-index:1}
.tabbar{position:fixed}
header{position:sticky}

header{position:sticky!important;top:0;z-index:50}

header{background:rgba(243,237,226,.92)!important}

@view-transition{navigation:auto}
::view-transition-old(root),::view-transition-new(root){animation-duration:.18s}

#to-top{position:fixed;right:16px;bottom:96px;z-index:55;width:44px;height:44px;
border-radius:50%;border:1px solid rgba(181,56,42,.3);background:rgba(255,250,240,.94);
color:#b5382a;font-size:20px;font-weight:700;cursor:pointer;
box-shadow:0 10px 26px rgba(80,45,20,.18);opacity:0;pointer-events:none;
transition:opacity .25s ease,transform .25s ease;transform:translateY(8px)}
#to-top.show{opacity:1;pointer-events:auto;transform:none}

#to-top{z-index:80}

#to-top{width:52px;height:52px;background:#b5382a!important;color:#fff!important;
border:none!important;font-size:24px;box-shadow:0 12px 30px rgba(181,56,42,.45)}
#to-top{width:42px;height:42px;font-size:19px}
#to-top{opacity:1!important;pointer-events:auto!important;transform:none!important}

body{background:linear-gradient(rgba(243,237,226,.55),rgba(243,237,226,.72))!important;
background-color:transparent!important}
.hero::before{content:none!important;display:none!important}

/* Liquid Glass */
header{background:linear-gradient(180deg,rgba(255,252,246,.55),rgba(255,248,238,.28))!important;
backdrop-filter:none!important;-webkit-backdrop-filter:none!important;
border-bottom:1px solid rgba(255,255,255,.65);
box-shadow:inset 0 1px 0 rgba(255,255,255,.9),inset 0 -1px 0 rgba(181,56,42,.08),
0 8px 28px rgba(90,55,25,.08)}
.card,.srccard,.stat,.searchbox,.detail-card,.desc-card{
background:linear-gradient(135deg,rgba(255,253,248,.72),rgba(255,250,240,.38) 55%,rgba(255,246,232,.55))!important;
border:1px solid rgba(255,255,255,.75)!important;
box-shadow:inset 0 1px 0 rgba(255,255,255,.95),inset 1px 0 0 rgba(255,255,255,.55),
inset 0 -1px 0 rgba(181,56,42,.07),0 10px 30px rgba(90,55,25,.10)!important;
backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
.tabbar{background:linear-gradient(180deg,rgba(255,253,248,.62),rgba(255,248,238,.34))!important;
border:1px solid rgba(255,255,255,.8)!important;
box-shadow:inset 0 1px 0 rgba(255,255,255,.95),0 16px 40px rgba(90,55,25,.16)!important;
backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
.chip,.btn,.langbtn{background:linear-gradient(180deg,rgba(255,253,248,.7),rgba(255,248,238,.4))!important;
border:1px solid rgba(255,255,255,.75)!important;
box-shadow:inset 0 1px 0 rgba(255,255,255,.95),0 4px 14px rgba(90,55,25,.08)!important}
.chip.active{background:linear-gradient(180deg,#c94a3a,#a92f21)!important;color:#fff!important;
box-shadow:inset 0 1px 0 rgba(255,255,255,.45),0 6px 18px rgba(181,56,42,.35)!important}

*{backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
@media (max-width:640px),(min-width:641px){
.card,.srccard,.stat,header,.tabbar{
background:linear-gradient(135deg,rgba(255,253,248,.72),rgba(255,250,240,.38) 55%,rgba(255,246,232,.55))!important}}

.btn,.search .btn{background:linear-gradient(180deg,#c94a3a,#a92f21)!important;color:#fff!important;
border:1px solid rgba(255,255,255,.35)!important;
box-shadow:inset 0 1px 0 rgba(255,255,255,.45),0 6px 18px rgba(181,56,42,.32)!important}
.chip.active{background:linear-gradient(180deg,#c94a3a,#a92f21)!important;color:#fff!important}
.btn.ghost,.btn.secondary{background:linear-gradient(180deg,rgba(255,253,248,.75),rgba(255,248,238,.45))!important;color:#9c2f22!important}
.chip.on{background:linear-gradient(180deg,#c94a3a,#a92f21)!important;color:#fff!important;border-color:rgba(255,255,255,.35)!important}

:root{color-scheme:light only!important}
html{background-color:#f3ede2!important}
@media (prefers-color-scheme:dark){html{background-color:#f3ede2!important}body{color:#2b2620}}

#splash{position:fixed;inset:0;z-index:200;background:#f3ede2;display:block;
transition:opacity .6s ease,transform .6s ease}
#splash img{width:100%;height:100%;object-fit:cover;display:block}
#splash.hide{opacity:0;transform:scale(1.04);pointer-events:none}
#splash .petal{display:none!important}
#splash{animation:splash-failsafe .6s ease 6s forwards}

#splash{display:block!important;position:fixed;inset:0;z-index:200;background:#f3ede2}
#splash img{width:100%;height:100%;object-fit:cover;display:block}

.tabbar{transition:opacity .35s ease,transform .35s ease}
.tabbar.hidebar{opacity:0;transform:translateY(16px);pointer-events:none}
body{padding-bottom:120px!important}
.tabbar{transition:none!important}.tabbar.hidebar{opacity:0;transform:none;visibility:hidden}

.tabbar{gap:8px;padding:8px;background:rgba(60,45,35,.18)!important}
.tabbar a{border-radius:99px;background:rgba(90,65,50,.28)!important;
box-shadow:inset 0 1px 0 rgba(255,255,255,.35)}
.tabbar a.on{background:linear-gradient(180deg,#c94a3a,#a92f21)!important;color:#fff!important}

.tabbar{background:transparent!important;border:none!important;box-shadow:none!important;
gap:10px;padding:0 14px}
.tabbar a{box-shadow:inset 0 1px 0 rgba(255,255,255,.4),0 10px 24px rgba(80,45,20,.22)}

.tabbar{background:transparent!important;border:none!important;box-shadow:none!important;
gap:14px!important;padding:0!important;width:min(94vw,520px)!important}
.tabbar::before{display:none!important;content:none!important}
.tabbar a{background:rgba(70,52,40,.42)!important;color:#fff!important;border-radius:99px!important;
padding:8px 4px!important;box-shadow:0 12px 28px rgba(60,35,15,.30),
inset 0 1px 0 rgba(255,255,255,.45)!important}
.tabbar a.on{background:linear-gradient(180deg,#c94a3a,#a92f21)!important}

.tabbar{gap:10px!important;width:min(88vw,400px)!important}
.tabbar a{padding:6px 2px 5px!important;font-size:10px!important;
background:linear-gradient(180deg,rgba(88,68,52,.52),rgba(62,46,34,.58))!important;
border:1px solid rgba(255,255,255,.35)!important;
box-shadow:0 8px 20px rgba(60,35,15,.24),inset 0 1px 0 rgba(255,255,255,.5)!important}
.tabbar a .ic{font-size:15px!important}
.tabbar a.on{background:linear-gradient(180deg,#cf5343,#a92f21)!important;
border-color:rgba(255,255,255,.45)!important}
.tabbar{bottom:calc(34px + env(safe-area-inset-bottom))!important}

header{background:rgba(243,237,226,.88)!important;border-bottom:1px solid rgba(181,56,42,.10)!important;
box-shadow:none!important}
header{background:rgba(243,237,226,.55)!important;border-bottom:1px solid rgba(181,56,42,.06)!important}

.langsw{position:relative;z-index:90}
.langmenu{z-index:95!important}
.langmenu a{display:block;cursor:pointer}

.mini-row{display:flex;gap:10px;overflow-x:auto;padding:4px 2px 10px;
scrollbar-width:none;-webkit-overflow-scrolling:touch}
.mini-row::-webkit-scrollbar{display:none}
.mini-card{flex:0 0 86px;display:flex;flex-direction:column;align-items:center;
gap:5px;padding:12px 6px;border-radius:16px;text-decoration:none;color:inherit;
background:linear-gradient(160deg,rgba(255,253,248,.75),rgba(255,248,238,.45));
border:1px solid rgba(255,255,255,.7);box-shadow:0 4px 14px rgba(90,60,30,.08)}
.mini-card img{width:44px;height:44px;border-radius:11px}
.mini-name{font-size:12px;font-weight:600;text-align:center;line-height:1.25;
display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.mini-sub{font-size:10.5px;color:#8a7a63}

@media(max-width:640px){.chips{display:grid!important;grid-auto-flow:row!important;
grid-template-rows:none!important;grid-template-columns:repeat(3,minmax(0,1fr))!important;
overflow:visible!important;gap:8px!important}
.chip{text-align:center;white-space:nowrap;padding:9px 4px!important;font-size:13.5px!important}}

@media(max-width:640px){.chips{gap:6px!important}
.chip{padding:6px 2px!important;font-size:12px!important;border-radius:999px!important}}

@media(max-width:640px){.chips{grid-template-columns:repeat(4,minmax(0,1fr))!important;gap:6px!important}
.chip{padding:7px 1px!important;font-size:11.5px!important}}
.mini-card{flex:0 0 92px!important;width:92px;height:118px;box-sizing:border-box;
justify-content:flex-start}
.mini-name{min-height:30px}

.mini-card{flex:0 0 84px!important;width:84px;height:102px;padding:9px 5px!important;gap:3px!important}
.mini-card img{width:38px!important;height:38px!important;border-radius:10px!important}
.mini-name{font-size:11px!important;min-height:26px}
.mini-sub{font-size:10px!important}
@media(max-width:640px){.chip{font-size:13px!important;padding:8px 1px!important}}

.mini-card{overflow:hidden}
.mini-sub{white-space:nowrap}
@media(min-width:641px){.mini-row{justify-content:space-between;overflow:visible}
.mini-card{flex:1 1 0!important;width:auto}}

@media(min-width:641px){.chips{display:flex!important;flex-wrap:wrap;justify-content:center;
gap:8px!important;overflow:visible!important}
.chip{padding:7px 16px!important;font-size:13.5px!important;text-align:center}}

@media(min-width:641px){.stats{gap:10px!important}
.stat{padding:14px 10px!important;text-align:center;font-size:13px!important}
.stat b{font-size:28px!important;margin-bottom:3px!important}}

@media(min-width:1025px){
main,.wrap{max-width:1240px!important}
.hero h1{font-size:42px!important}
.search input{padding:14px 18px!important;font-size:15px!important}
.search .btn{padding:0 28px!important;font-size:15px!important}
.stats{grid-template-columns:repeat(5,1fr)!important}
.stat{border-radius:16px!important}
.chips{margin:14px 0 6px!important}
.chip{font-size:14px!important;padding:8px 18px!important}
.mini-card{height:112px!important;padding:12px 6px!important}
.mini-card img{width:44px!important;height:44px!important}
.mini-name{font-size:12.5px!important}
.grid{gap:12px!important}
.card{height:112px!important;padding:14px!important}
.card h3{font-size:15px!important}
.sect h2{font-size:20px!important}
}

@media(min-width:641px){.stats{display:flex!important;justify-content:center;gap:0!important;
background:linear-gradient(160deg,rgba(255,253,248,.75),rgba(255,248,238,.45));
border:1px solid rgba(255,255,255,.7);border-radius:16px;padding:12px 6px!important;
box-shadow:0 4px 14px rgba(90,60,30,.08)}
.stat{background:none!important;border:none!important;box-shadow:none!important;
flex:1;padding:2px 6px!important}
.stat+.stat{border-left:1px solid rgba(181,56,42,.12)!important}
.stat b{font-size:24px!important}}
@media(min-width:641px){.stats{display:none!important}}
@media(min-width:1025px){.hero h1::after{width:560px!important}}

@media(max-width:640px){.search{flex-direction:row!important;gap:8px!important}
.search input{flex:1;min-width:0}
.search .btn{width:auto!important;padding:0 20px!important;flex:none}}
.stats{display:none!important}

.meta,.card-info{color:#4a3f30!important}
.mini-sub{color:#5a4c38!important}
footer{color:#4a3f30!important}
footer a{color:#9c2f22!important}
.tools-title{color:#3d3325!important;font-weight:700}
body.no-chrome #msg-fab,body.no-chrome #msg-modal{display:none!important}

#msg-modal>div{background:linear-gradient(165deg,#fdf9ef,#f3e8d5)!important;
border:1px solid rgba(181,56,42,.18)}
#msg-modal input,#msg-modal textarea{background:rgba(255,255,255,.85)!important;
outline:none;font-size:14px}
#msg-modal input:focus,#msg-modal textarea:focus{border-color:#b5382a!important;
box-shadow:0 0 0 3px rgba(181,56,42,.12)}
#messages-box>div{background:rgba(255,255,255,.55);border:1px solid rgba(181,56,42,.1)!important;
border-radius:12px;padding:12px 14px!important;margin-bottom:10px}
#messages-box .mini{background:linear-gradient(135deg,#c74334,#9c2f22);color:#fff;
border:none;border-radius:8px;padding:5px 14px;cursor:pointer;font-size:12.5px}
.msg-card::after{display:none!important}

#msg-dot{width:9px;height:9px;border-radius:50%;font-size:0!important;
background:#22c55e;box-shadow:0 0 0 3px rgba(34,197,94,.18);
animation:msgpulse 2s infinite}
@keyframes msgpulse{0%,100%{box-shadow:0 0 0 3px var(--dot-ring,rgba(34,197,94,.18))}
50%{box-shadow:0 0 0 6px rgba(34,197,94,.05)}}

#msg-fab.shake{animation:msgshake .6s ease-in-out infinite}
@keyframes msgshake{0%,100%{transform:translateX(0)}25%{transform:translateX(-3px) rotate(-2deg)}
75%{transform:translateX(3px) rotate(2deg)}}

#msg-modal>div{width:min(340px,92vw)!important;padding:14px!important;border-radius:14px!important}
#msg-modal h3{font-size:16px!important;margin-bottom:8px!important}
#msg-modal input,#msg-modal textarea{padding:7px 10px!important;font-size:13px!important;margin-bottom:6px!important}
#msg-modal textarea{height:56px}
#msg-history{max-height:180px;overflow-y:auto;margin-top:10px!important;padding-top:8px!important}
#msg-modal .btn{padding:7px 16px!important;font-size:13px!important}
@media(min-width:1025px){#msg-modal>div{width:380px!important}}
@media(min-width:641px) and (max-width:1024px){#msg-modal>div{width:360px!important}}
.mini-name{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;max-height:28px}
.mini-card{justify-content:flex-start}
.mini-sub{margin-top:auto}
@media(max-width:640px){.mini-card{height:118px!important}.mini-name{min-height:28px!important}}
.mini-sub{color:#3d3325!important;font-weight:600}
@media(max-width:640px){.mini-card{height:112px!important;padding:8px 5px!important}.mini-card img{width:36px!important;height:36px!important}}
.mini-card{justify-content:center!important}.mini-sub{margin-top:0!important}
@media(max-width:640px){.mini-card{flex:0 0 96px!important;width:96px!important;height:96px!important;padding:7px 4px!important;gap:2px!important}.mini-card img{width:34px!important;height:34px!important}.mini-name{min-height:24px!important;font-size:11px!important}}
.mini-row{overflow:hidden!important;justify-content:flex-start!important;animation:miniScroll 40s linear infinite;width:max-content;max-width:none}
#home-extra{overflow:hidden}
@keyframes miniScroll{from{transform:translateX(0)}to{transform:translateX(-50%)}}
.mini-row:hover{animation-play-state:paused}
.mini-row{animation:none!important;overflow-x:auto!important;width:auto;scrollbar-width:none}
.mini-row{overflow:visible!important;will-change:transform;touch-action:pan-y}
.mini-card{flex:0 0 96px!important;width:96px!important;height:96px!important;padding:7px 4px!important;gap:2px!important}
.mini-card img{width:34px!important;height:34px!important}
.mini-name{min-height:24px!important;font-size:11px!important}
.mini-row{justify-content:flex-start!important;overflow:visible!important}
.tag.ios{background:#dbe7f5;color:#1d4e79;font-weight:700}
.mini-sub{font-size:9.5px!important;letter-spacing:-.2px}
.ios-ver{color:#1d4e79;font-weight:700}
.card{height:124px!important}
.news-grid{display:flex;align-items:flex-start;gap:10px;overflow-x:auto;padding:2px 2px 12px;
scroll-snap-type:x mandatory;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.news-grid::-webkit-scrollbar{display:none}
.news-card{flex:0 0 262px;scroll-snap-align:start;display:flex;flex-direction:column;
background:linear-gradient(160deg,rgba(255,255,255,.85),rgba(255,255,255,.45));
border:1px solid rgba(255,255,255,.8);border-top:3px solid #b5382a;border-radius:14px;
padding:11px 13px 10px;box-shadow:0 4px 14px rgba(156,47,34,.10),inset 0 1px 0 rgba(255,255,255,.9)}
.news-meta{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px}
.news-tag{background:linear-gradient(90deg,#c65a4a,#b5382a);color:#fff;font-size:10.5px;
font-weight:700;border-radius:999px;padding:1px 8px;letter-spacing:.5px}
.news-date{font-size:11px;color:#6b5a44;font-weight:600}
.news-card h3{margin:0 0 6px;font-size:14.5px;line-height:1.38;color:#2e2620;
display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.news-card ul{margin:0 0 8px;padding-left:15px}
.news-card li{font-size:12px;line-height:1.55;color:#4a3f30;
display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.news-foot{margin-top:auto;display:flex;align-items:center;justify-content:space-between;gap:8px;
border-top:1px dashed rgba(181,56,42,.25);padding-top:7px}
.news-src{font-size:11px;color:#6b5a44;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.news-link{font-size:11.5px;font-weight:700;color:#9c2f22;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:64%}
@media(max-width:640px){.news-card{flex-basis:248px;padding:10px 12px 9px}
.news-card h3{font-size:14px}.news-card li{font-size:11.5px}}
@media(min-width:641px) and (max-width:1024px){.news-grid{display:block;columns:3;
column-gap:10px;overflow:visible;padding-bottom:4px}
.news-card{flex:none;min-width:0;break-inside:avoid;margin-bottom:10px}}
@media(min-width:1025px){.news-grid{display:block;columns:4;column-gap:10px;
overflow:visible;padding-bottom:4px}
.news-card{flex:none;min-width:0;break-inside:avoid;margin-bottom:10px}}
.tool-name{font-size:11.5px;font-weight:650;color:#3d3325;white-space:nowrap}
.toolgrid{gap:18px}
@media(max-width:640px){.toolgrid{gap:6px}.tool-name{font-size:10px;letter-spacing:-.3px}}

"""


def desc_html(desc):
    if not desc:
        return ""
    text = html.escape(desc.strip())
    if len(desc) > 500:
        return (f"<details class='desc'><summary>应用介绍（点击展开）</summary>"
                f"<p>{text}</p></details>")
    return f"<div class='desc'><p>{text}</p></div>"


# ---------------- i18n (zh-Hans / zh-Hant / en) ----------------
import threading as _threading
_lang_local = _threading.local()

I18N = {
    "hant": {
        "应用合集": "應用合集", "分类订阅源": "分類訂閱源", "全部源": "全部源",
        "发现好应用，订阅自动更新": "發現好應用，訂閱自動更新",
        "搜索应用名 / Bundle ID": "搜尋應用名 / Bundle ID", "搜索": "搜尋",
        "已索引应用": "已索引應用", "场景分类": "場景分類", "已缓存可直下": "已快取可直下",
        "累计下载": "累計下載", "分类源": "分類源", "复制导入侧载工具": "複製匯入側載工具",
        "全部": "全部", "查看全部": "查看全部", "订阅源": "訂閱源",
        "工具与巨魔": "工具與巨魔", "影音娱乐": "影音娛樂", "社交聊天": "社交聊天",
        "生活办公": "生活辦公", "其他": "其他",
        "已缓存": "已快取", "版本": "版本", "下载": "下載", "下载 IPA": "下載 IPA",
        "复制": "複製", "合集": "合集", "工具": "工具",
        "数据来源频道": "資料來源頻道", "侧载工具直达": "側載工具直達",
        "数据同步自 Telegram 频道": "資料同步自 Telegram 頻道",
        "只保留每应用最新版": "只保留每應用最新版",
        "本站仅供学习交流 · 内容来自网络，如有侵权请联系删除": "本站僅供學習交流 · 內容來自網絡，如有侵權請聯繫刪除",
        "全部订阅源": "全部訂閱源", "个应用": "個應用",
        "大小": "大小", "最低系统": "最低系統", "次下载": "次下載", "上架日期": "上架日期",
        "下载次数": "下載次數", "分类": "分類", "应用介绍（点击展开）": "應用介紹（點擊展開）",
        "同分类应用": "同分類應用", "最近更新": "最近更新", "下载排行": "下載排行", "查看": "查看",
        "资讯": "資訊", "工具更新": "工具更新", "安全资讯": "安全資訊", "来源：": "來源：",
        "iOS 工具与安全动态": "iOS 工具與安全動態",
        "Vehicle v1.1 发布：不再需要 pairing / localdev": "Vehicle v1.1 發布：不再需要 pairing / localdev",
        "新增状态栏调整与 hotd0g 支持": "新增狀態欄調整與 hotd0g 支援",
        "多项与隔空投送相关的机制重新设计": "多項與隔空投送相關的機制重新設計",
        "作者确认支持在 LiveContainer 中使用": "作者確認支援在 LiveContainer 中使用",
        "面向 iOS 26–27 的工具箱，iOS 27.0–27.3b1 体验最佳": "面向 iOS 26–27 的工具箱，iOS 27.0–27.3b1 體驗最佳",
        "hotd0g：iOS 沙箱逃逸零日漏洞被公开": "hotd0g：iOS 沙箱逃逸零日漏洞被公開",
        "影响 iOS 15.0–27.3 RC，恶意 App 可读写其他应用数据与相册照片": "影響 iOS 15.0–27.3 RC，惡意 App 可讀寫其他應用數據與相冊照片",
        "可达范围为 Containers / Media / Library，钥匙串、TCC 与实时健康数据不在范围内": "可達範圍為 Containers / Media / Library，鑰匙串、TCC 與實時健康數據不在範圍內",
        "作者 2026 年 7 月已报告 Apple，五个月未修复后公开": "作者 2026 年 7 月已報告 Apple，五個月未修復後公開",
        "提醒：只安装可信来源的 IPA，苹果发布修复后及时更新系统": "提醒：只安裝可信來源的 IPA，蘋果發布修復後及時更新系統",
        "侧载动态": "側載動態",
        "系统动态": "系統動態",
        "WQ Files 双逃逸通道：worse_query + hotd0g": "WQ Files 雙逃逸通道：worse_query + hotd0g",
        "文件浏览、应用数据管理与缓存清理，覆盖 iOS 15–27，无需越狱": "檔案瀏覽、應用數據管理與緩存清理，覆蓋 iOS 15–27，無需越獄",
        "iOS 26 / 27.0–27.3 beta 1 走 worse_query，其余版本自动切 hotd0g": "iOS 26 / 27.0–27.3 beta 1 走 worse_query，其餘版本自動切 hotd0g",
        "worse_query 已被 iOS 27.3 beta 2 修复，hotd0g 在 27.3 RC 仍可用": "worse_query 已被 iOS 27.3 beta 2 修復，hotd0g 在 27.3 RC 仍可用",
        "hotd0g 无需特殊权限，免费证书已实测 iOS 15.8.8–18 与 iPadOS 27.0.1": "hotd0g 無需特殊權限，免費證書已實測 iOS 15.8.8–18 與 iPadOS 27.0.1",
        "Facet：免越狱改状态栏、钱包卡面与图标": "Facet：免越獄改狀態欄、錢包卡面與圖標",
        "基于 hotd0g，支持 iOS 16.0–27.3 RC，无需 App Group 与配对文件": "基於 hotd0g，支援 iOS 16.0–27.3 RC，無需 App Group 與配對檔案",
        "可改运营商、信号格、时钟文字、电量与 Wi-Fi 图标，钱包卡面可换图": "可改運營商、信號格、時鐘文字、電量與 Wi-Fi 圖標，錢包卡面可換圖",
        "首发后快速迭代至 0.1.10，早期版本有状态栏恢复风险": "首發後快速迭代至 0.1.10，早期版本有狀態欄恢復風險",
        "提醒：只装最新版，改系统文件前先备份": "提醒：只裝最新版，改系統檔案前先備份",
        "blobswap：又一个 iOS 17.0–27.3 沙箱逃逸": "blobswap：又一個 iOS 17.0–27.3 沙箱逃逸",
        "hotd0g 公开次日发布的同类逃逸工具，GPL-3.0 开源": "hotd0g 公開次日發布的同類逃逸工具，GPL-3.0 開源",
        "带文件浏览与 PosterBoard 等调试界面": "帶檔案瀏覽與 PosterBoard 等調試介面",
        "与 hotd0g 同源思路，系统修复前同类工具会持续出现": "與 hotd0g 同源思路，系統修復前同類工具會持續出現",
        "AirBeep 3.0 接入 hotd0g，免配对静音录音提示音": "AirBeep 3.0 接入 hotd0g，免配對靜音錄音提示音",
        "通话录音提示音静音工具，新版改走 hotd0g 通道": "通話錄音提示音靜音工具，新版改走 hotd0g 通道",
        "此前需要配对文件与额外设置，现在开箱可用": "此前需要配對檔案與額外設定，現在開箱可用",
        "hotd0g 公开后首批跟进的工具之一": "hotd0g 公開後首批跟進的工具之一",
        "LocalDevVPN 被 App Store 下架，改走 WireGuard 回环": "LocalDevVPN 被 App Store 下架，改走 WireGuard 回環",
        "苹果以支持侧载等理由下架 LocalDevVPN，已安装的仍可继续用": "蘋果以支援側載等理由下架 LocalDevVPN，已安裝的仍可繼續用",
        "SideInstaller 2.5.0 新增 WireGuard Loopback，无需 LocalDevVPN": "SideInstaller 2.5.0 新增 WireGuard Loopback，無需 LocalDevVPN",
        "iLoader X 1.7.0 同步跟进，Clash Mi 也可做回环": "iLoader X 1.7.0 同步跟進，Clash Mi 也可做回環",
        "提醒：只从官方渠道下载，谨防仿冒站点与带毒分支": "提醒：只從官方渠道下載，謹防仿冒站點與帶毒分支",
        "iOS 27.3 RC 发布，正式版预计 12 月 14 日前后": "iOS 27.3 RC 發布，正式版預計 12 月 14 日前後",
        "RC 构建号 24C65，通常与正式版一致": "RC 構建號 24C65，通常與正式版一致",
        "依赖逃逸的工具升级前先确认兼容，勿盲目更新": "依賴逃逸的工具升級前先確認兼容，勿盲目更新",
        "OneJailbreak 报道": "OneJailbreak 報道",
        "MacRumors 报道": "MacRumors 報道",
        "暂无 IPA，等待同步或后台上传。": "暫無 IPA，等待同步或後台上傳。",
        "首页": "首頁", "详情": "詳情", "上一页": "上一頁", "下一页": "下一頁",
    },
    "en": {
        "应用合集": "Apps", "分类订阅源": "Category Sources", "全部源": "All Source",
        "发现好应用，订阅自动更新": "Discover great apps, auto-updated",
        "搜索应用名 / Bundle ID": "Search app name / Bundle ID", "搜索": "Search",
        "已索引应用": "Indexed apps", "场景分类": "Categories", "已缓存可直下": "Cached, direct download",
        "累计下载": "Downloads", "分类源": "Sources", "复制导入侧载工具": "Copy into sideload tools",
        "全部": "All", "查看全部": "View all", "订阅源": "Source",
        "工具与巨魔": "Tools & TrollStore", "影音娱乐": "Media", "社交聊天": "Social",
        "生活办公": "Life & Office", "其他": "Other",
        "已缓存": "Cached", "版本": "Version", "下载": "Downloads", "下载 IPA": "Download IPA",
        "复制": "Copy", "合集": "Home", "工具": "Tools",
        "数据来源频道": "Source Channels", "侧载工具直达": "Sideload Tools",
        "数据同步自 Telegram 频道": "Synced from Telegram channels",
        "只保留每应用最新版": "Latest version only",
        "本站仅供学习交流 · 内容来自网络，如有侵权请联系删除": "For study purposes only · Content from the web, contact us for removal",
        "全部订阅源": "All Sources", "个应用": "apps",
        "大小": "Size", "最低系统": "Min iOS", "及以上": "and later", "次下载": " downloads", "上架日期": "Added",
        "下载次数": "Downloads", "分类": "Category", "应用介绍（点击展开）": "About (tap to expand)",
        "同分类应用": "More in category", "最近更新": "Recently Updated", "下载排行": "Top Downloads", "查看": "View",
        "资讯": "News", "工具更新": "Tool Update", "安全资讯": "Security", "来源：": "Source: ", "侧载动态": "Sideloading", "系统动态": "iOS Update",
        "iOS 工具与安全动态": "iOS tools & security",
        "暂无 IPA，等待同步或后台上传。": "No IPA yet, waiting for sync.",
        "首页": "Home", "详情": "Details", "上一页": "Prev", "下一页": "Next", "已下载：": "Downloads: ", "次": "", "个": "", "语言": "Language", "iOS 专属": "iOS Only", "已快取": "Cached",
    },
}


def current_lang():
    return getattr(_lang_local, "lang", "zh")


def translate_page(text):
    lang = current_lang()
    table = I18N.get(lang)
    if not table:
        return text
    for zh in sorted(table, key=len, reverse=True):
        text = text.replace(zh, table[zh])
    return text

CATEGORY_ICONS = {}

JS = """
document.addEventListener('DOMContentLoaded',function(){
document.querySelectorAll('.mini-row').forEach(function(row){
  let x=0,down=false,startX=0,startOff=0,moved=false;
  function half(){return row.scrollWidth/2;}
  function apply(){row.style.transform='translateX('+x+'px)';}
  function tick(){if(!down){x-=0.5;if(-x>=half())x+=half();apply();}requestAnimationFrame(tick);}
  requestAnimationFrame(tick);
  row.addEventListener('pointerdown',function(e){down=true;moved=false;startX=e.clientX;startOff=x;});
  row.addEventListener('pointermove',function(e){if(down){const d=e.clientX-startX;if(Math.abs(d)>6)moved=true;x=startOff+d;while(-x>=half())x+=half();while(x>0)x-=half();apply();}});
  ['pointerup','pointercancel'].forEach(function(ev){row.addEventListener(ev,function(){down=false;});});
  row.addEventListener('click',function(e){if(moved){e.preventDefault();moved=false;}},true);
});
});


document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=async()=>{
  try{await navigator.clipboard.writeText(b.dataset.copy);
  const t=b.textContent;b.textContent='已复制 ✓';setTimeout(()=>b.textContent=t,1500);}
  catch(e){prompt('复制订阅源地址',b.dataset.copy)}});
const path=location.pathname;
let active=path==='/sources'?'sources':(path==='/'?'home':'');
if(location.hash==='#live-search'||new URLSearchParams(location.search).get('q'))active='search';
if(location.hash==='#tools')active='tools';
const tabs=[...document.querySelectorAll('.tabbar a')];
const setTab=t=>tabs.forEach(a=>a.classList.toggle('on',a.dataset.tab===t));
setTab(active);
tabs.forEach(a=>{a.onclick=e=>{
  const t=a.dataset.tab;
  if(t==='search'){
    const i=document.getElementById('live-search');
    if(i){e.preventDefault();setTab('search');
      i.scrollIntoView({behavior:'smooth',block:'center'});
      setTimeout(()=>i.focus({preventScroll:true}),380);}}
  else if(t==='tools'){
    if(document.getElementById('tools')){e.preventDefault();setTab('tools');
      const bar=document.querySelector('.tabbar');
      if(bar){bar.classList.remove('hidebar');bar.dataset.lock='1';
        setTimeout(()=>delete bar.dataset.lock,1200);}
      window.scrollTo({top:document.body.scrollHeight,behavior:'smooth'});}}
  else setTab(t);};});
if(location.hash==='#live-search'){
  const i=document.getElementById('live-search');
  if(i)setTimeout(()=>{i.scrollIntoView({block:'center'});
    i.focus({preventScroll:true});},450);}
(()=>{const sp=document.getElementById('splash');if(!sp)return;

sessionStorage.setItem('splash-seen','1');
for(let i=0;i<26;i++){const p=document.createElement('i');p.className='petal';
const sz=9+Math.random()*13;p.style.width=p.style.height=sz+'px';
p.style.left=Math.random()*100+'vw';
p.style.setProperty('--sway',(Math.random()*140-70)+'px');
p.style.animationDuration=(2.1+Math.random()*1.6)+'s';
p.style.animationDelay=(Math.random()*.9)+'s';sp.appendChild(p);}
const hide=()=>{sp.classList.add('hide');setTimeout(()=>sp.remove(),750);};
sp.onclick=hide;setTimeout(hide,6000);})();
(()=>{const box=document.getElementById('petals');if(!box)return;
for(let i=0;i<15;i++){const p=document.createElement('i');
const sz=8+Math.random()*11;p.style.width=p.style.height=sz+'px';
p.style.left=Math.random()*100+'vw';
p.style.setProperty('--sway',(Math.random()*160-80)+'px');
p.style.animationDuration=(9+Math.random()*8)+'s';
p.style.animationDelay=(-Math.random()*12)+'s';box.appendChild(p);}})();
let anchorY=scrollY;
addEventListener('scroll',()=>{
  const h=document.querySelector('header');if(!h)return;
  h.classList.toggle('scrolled',scrollY>10);
  if(scrollY<=70){h.classList.remove('hide');anchorY=scrollY;}
  else if(scrollY-anchorY>14){h.classList.add('hide');anchorY=scrollY;}
  else if(anchorY-scrollY>10){h.classList.remove('hide');anchorY=scrollY;}
},{passive:true});
document.querySelectorAll('.btn,.chip,.card').forEach(el=>{
  el.addEventListener('pointerdown',e=>{
    const r=el.getBoundingClientRect(),d=Math.max(r.width,r.height)*2.2;
    const sp=document.createElement('span');sp.className='ripple';
    sp.style.cssText=`left:${e.clientX-r.left}px;top:${e.clientY-r.top}px;width:${d}px;height:${d}px`;
    el.appendChild(sp);setTimeout(()=>sp.remove(),600);});});
const io=new IntersectionObserver(es=>es.forEach(e=>{
  if(e.isIntersecting){e.target.classList.add('in');io.unobserve(e.target);}}),
  {threshold:.06});
document.querySelectorAll('.card,.srccard,.stat,.sect,.tool').forEach(el=>{
  el.classList.add('reveal');io.observe(el);});

/* category filter without page refresh */
(()=>{const box=document.getElementById('app-content');
const chips=[...document.querySelectorAll('.chip[data-cat]')];
if(!box||!chips.length)return;
const homeHTML=box.innerHTML;
const esc=t=>String(t??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtSize=n=>{n=+n||0;const u=['B','KB','MB','GB'];let i=0;
while(n>=1024&&i<3){n/=1024;i++;}return (i?n.toFixed(1):n)+' '+u[i];};
const card=a=>`<a class="card reveal in" href="/app/${a.id}">
<div class="card-left">${a.icon_url?`<img src="${a.icon_url}" alt="">`:`<div class="ph">${esc((a.name||'?')[0].toUpperCase())}</div>`}
<h3>${esc(a.name)}</h3></div><div class="meta card-info">
<span class="tag">${esc(a.category)}</span>${a.cached?'<span class="tag ok">已缓存</span>':''}<br>
版本 ${esc(a.version||'-')}<br>${fmtSize(a.size)}<br>
${a.min_os?`<span class="ios-ver">iOS ${esc(a.min_os)}+</span><br>`:''}已下载：${a.downloads}次</div></a>`;
let page=1,currentCat=null,currentQ='',total=0;
const perPage=()=>innerWidth>=901?24:(innerWidth>=641?20:12);
function pagerHTML(pages){
  if(pages<=1)return '';
  const nums=[];const push=n=>{if(!nums.includes(n))nums.push(n);};
  push(1);for(let n=page-2;n<=page+2;n++)if(n>=1&&n<=pages)push(n);push(pages);
  nums.sort((a,b)=>a-b);
  let h=`<button data-pg="prev" ${page<=1?'disabled':''}>‹</button>`,last=0;
  for(const n of nums){if(n-last>1)h+='<span class="dots">…</span>';
    h+=`<button data-pg="${n}" class="${n===page?'on':''}">${n}</button>`;last=n;}
  h+=`<button data-pg="next" ${page>=pages?'disabled':''}>›</button>`;
  return `<div class="pager">${h}</div>`;
}
async function load(){
  const per=perPage();
  const params=new URLSearchParams({page,per_page:per});
  if(currentCat)params.set('cat',currentCat);
  if(currentQ)params.set('q',currentQ);
  const r=await fetch('/api/apps?'+params);
  const d=await r.json();total=d.total;
  const pages=Math.max(1,Math.ceil(total/per));
  const title=currentQ?`搜索：${currentQ}`:currentCat;
  const src=d.apps[0]?.category_source_url;
  box.innerHTML=`<div class="sect"><h2>${esc(title)}</h2>
  <span class="meta">${total} 个应用 · 第 ${page}/${pages} 页</span>
  ${currentCat&&src?`<span class="meta"><a href="${src}">本分类订阅源</a></span>`:''}</div>
  <div class="grid">${d.apps.map(card).join('')||'<div class="empty">暂无应用</div>'}</div>
  ${pagerHTML(pages)}`;
  box.querySelectorAll('[data-pg]').forEach(b=>b.onclick=()=>{
    const v=b.dataset.pg;
    page=v==='prev'?page-1:(v==='next'?page+1:+v);
    const ex2=document.getElementById('home-extra');if(ex2)ex2.style.display=cat?'none':'';
  box.innerHTML='<div class="empty">加载中…</div>';
    load().then(()=>box.scrollIntoView({behavior:'smooth',block:'start'}))
      .catch(()=>{box.innerHTML='<div class="empty">加载失败，请重试</div>';});});
  bindFx(box);
}
function bindFx(root){
  root.querySelectorAll('.card').forEach(el=>{
    el.addEventListener('pointerdown',e=>{
      const r=el.getBoundingClientRect(),d=Math.max(r.width,r.height)*2.2;
      const sp=document.createElement('span');sp.className='ripple';
      sp.style.cssText=`left:${e.clientX-r.left}px;top:${e.clientY-r.top}px;width:${d}px;height:${d}px`;
      el.appendChild(sp);setTimeout(()=>sp.remove(),600);});});
}
chips.forEach(ch=>ch.onclick=e=>{
  e.preventDefault();
  chips.forEach(c=>c.classList.toggle('on',c===ch));
  const cat=ch.dataset.cat;currentCat=cat;currentQ='';page=1;
  history.pushState({cat},'',cat?`/?cat=${encodeURIComponent(cat)}`:'/');
  if(!cat){box.innerHTML=homeHTML;bindFx(box);
    box.querySelectorAll('.reveal').forEach(el=>el.classList.add('in'));return;}
  box.innerHTML='<div class="empty">加载中…</div>';
  load().catch(()=>{box.innerHTML='<div class="empty">加载失败，请重试</div>';});
});
const searchForm=document.querySelector('.search');
if(searchForm)searchForm.addEventListener('submit',e=>{
  e.preventDefault();
  const q=document.getElementById('live-search').value.trim();
  if(!q)return;
  chips.forEach(c=>c.classList.remove('on'));
  currentCat='';currentQ=q;page=1;
  history.pushState({},'',`/?q=${encodeURIComponent(q)}`);
  const ex=document.getElementById('home-extra');if(ex)ex.style.display='none';
  box.innerHTML='<div class="empty">搜索中…</div>';
  box.scrollIntoView({behavior:'smooth',block:'start'});
  load().catch(()=>{box.innerHTML='<div class="empty">加载失败，请重试</div>';});});
addEventListener('popstate',e=>{
  const cat=new URLSearchParams(location.search).get('cat')||'';
  const ch=chips.find(c=>c.dataset.cat===cat);if(ch)ch.click();});
})();

(()=>{const bar=document.querySelector('.tabbar');if(!bar)return;
let lastY=scrollY;addEventListener('scroll',()=>{const y=scrollY;if(bar.dataset.lock){lastY=y;return;}
 if(y>lastY+6&&y>120&&innerHeight+y<document.body.scrollHeight-80)bar.classList.add('hidebar');
 else if(y<lastY-6||y<=120||innerHeight+y>=document.body.scrollHeight-80)bar.classList.remove('hidebar');
 lastY=y;},{passive:true});})();
document.addEventListener('click',e=>{const m=document.getElementById('lang-menu');
 if(m&&!e.target.closest('.langsw'))m.classList.remove('open');});
const si=document.getElementById('live-search');
if(si){let _st;si.addEventListener('input',()=>{clearTimeout(_st);
  _st=setTimeout(()=>{const f=document.querySelector('.search');
    if(f&&si.value.trim())f.requestSubmit();
    else if(f&&!si.value.trim())location.href='/';},450);});}
function msgCodes(){try{return JSON.parse(localStorage.getItem('ipa-msg-codes')||'[]');}catch(e){return[];}}
async function loadMsgHistory(){const codes=msgCodes();const box=document.getElementById('msg-history');
 if(!box)return;if(!codes.length){box.innerHTML='';return;}
 let html='<b>我的留言</b>';
 for(const c of codes.slice(-5).reverse()){
  try{const r=await fetch('/message/check',{method:'POST',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({code:c})});
   const d=await r.json();if(!r.ok)continue;
   html+='<div style="padding:7px 0;border-bottom:1px solid rgba(181,56,42,.08)">'+
    '<div>'+d.body.replace(/</g,'&lt;')+'</div>'+
    (d.reply?'<div style="color:#9c2f22;margin-top:3px">↩️ 站长回复：'+
     d.reply.replace(/</g,'&lt;')+'</div>'+
     '<div style="margin-top:6px;display:flex;gap:6px">'+
     '<input id="fu-'+c+'" placeholder="继续回复站长…" style="flex:1;padding:7px 10px;border-radius:8px;border:1px solid rgba(181,56,42,.3)">'+
     '<button class="btn" style="padding:7px 14px" data-code="'+c+'" onclick="followMsg(this.dataset.code)">回复</button></div>'
     :'<div style="opacity:.6;margin-top:3px">暂未回复</div>')+'</div>';
  }catch(e){}}
 box.innerHTML=html;
 try{const seen=JSON.parse(localStorage.getItem('ipa-msg-seen')||'[]');
 for(const c of codes){const r=await fetch('/message/check',{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify({code:c})});
  const d=await r.json();if(r.ok&&d.reply)seen.push(c+':'+d.reply_ts);}
 localStorage.setItem('ipa-msg-seen',JSON.stringify([...new Set(seen)]));
 /* badge cleared on fab click only */}catch(e){}}
async function followMsg(code){const inp=document.getElementById('fu-'+code);
 const t=inp.value.trim();if(!t)return;
 const r=await fetch('/message/followup',{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify({code,body:t})});
 if(r.ok){inp.value='';loadMsgHistory();}else alert('发送失败');}
async function sendMsg(){const b=document.getElementById('msg-body').value.trim();
 if(!b){alert('留言不能为空');return;}
 const r=await fetch('/message',{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify({name:document.getElementById('msg-name').value,
 contact:document.getElementById('msg-contact').value,body:b})});
 const d=await r.json().catch(()=>({}));
 document.getElementById('msg-result').textContent=r.ok?
  '已发送 ✅ 站长回复后，打开私信即可看到':(d.error||'发送失败');
 if(r.ok){const codes=msgCodes();codes.push(d.code);
  localStorage.setItem('ipa-msg-codes',JSON.stringify(codes.slice(-10)));
  document.getElementById('msg-body').value='';loadMsgHistory();}}
async function checkMsgBadge(){const codes=msgCodes();if(!codes.length)return;
 let seen=[];try{seen=JSON.parse(localStorage.getItem('ipa-msg-seen')||'[]');}catch(e){}
 let n=0;for(const c of codes){try{
  const r=await fetch('/message/check',{method:'POST',
   headers:{'Content-Type':'application/json'},body:JSON.stringify({code:c})});
  const d=await r.json();if(r.ok&&d.reply&&!seen.includes(c+':'+d.reply_ts))n++;
 }catch(e){}}
 const b=document.getElementById('msg-badge');
 if(b){b.style.display=n?'block':'none';b.textContent=n;}
 const fab=document.getElementById('msg-fab');
 if(fab)fab.classList.toggle('shake',n>0);}
document.addEventListener('DOMContentLoaded',()=>{loadMsgHistory();checkMsgBadge();
 setInterval(checkMsgBadge,10000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)checkMsgBadge();});});
"""



_prev_net = {"t": 0.0, "rx": 0, "tx": 0}
_prev_cpu = {"idle": 0, "total": 0}


def vps_stats():
    """CPU %, memory, network up/down MB/s, load, uptime from /proc."""
    out = {}
    try:
        parts = open("/proc/stat").readline().split()[1:]
        vals = [int(x) for x in parts]
        idle, total = vals[3] + vals[4], sum(vals)
        d_idle = idle - _prev_cpu["idle"]
        d_total = total - _prev_cpu["total"]
        out["cpu_pct"] = round(100 * (1 - d_idle / d_total), 1) if d_total > 0 else 0.0
        _prev_cpu.update(idle=idle, total=total)
    except Exception:
        out["cpu_pct"] = None
    try:
        mem = {}
        for line in open("/proc/meminfo"):
            k, _, v = line.partition(":")
            mem[k] = int(v.split()[0]) * 1024
        out["mem_total"] = mem.get("MemTotal", 0)
        out["mem_used"] = out["mem_total"] - mem.get("MemAvailable", 0)
    except Exception:
        out["mem_total"] = out["mem_used"] = 0
    try:
        rx = tx = 0
        for line in open("/proc/net/dev").readlines()[2:]:
            name, _, rest = line.partition(":")
            if name.strip() == "lo":
                continue
            f = rest.split()
            rx += int(f[0]); tx += int(f[8])
        now = time.time()
        dt = now - _prev_net["t"]
        if dt > 0.2 and _prev_net["t"]:
            out["down_mbs"] = round(max(0, rx - _prev_net["rx"]) / dt / 1048576, 3)
            out["up_mbs"] = round(max(0, tx - _prev_net["tx"]) / dt / 1048576, 3)
        else:
            out["down_mbs"] = out["up_mbs"] = 0.0
        _prev_net.update(t=now, rx=rx, tx=tx)
        out["rx_total"] = rx; out["tx_total"] = tx
    except Exception:
        out["down_mbs"] = out["up_mbs"] = None
    try:
        out["load"] = [round(x, 2) for x in os.getloadavg()]
        out["uptime"] = int(float(open("/proc/uptime").read().split()[0]))
    except Exception:
        pass
    return out



def turnstile_ok(token):
    """Cloudflare Turnstile server-side verification (admin login)."""
    if not TURNSTILE_SECRET:
        return True
    if not token:
        return False
    try:
        import urllib.parse
        import urllib.request
        data = urllib.parse.urlencode(
            {"secret": TURNSTILE_SECRET, "response": token}).encode()
        req = urllib.request.Request(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data=data)
        with urllib.request.urlopen(req, timeout=10) as r:
            return bool(json.loads(r.read()).get("success"))
    except Exception:
        return False


def news_html():
    if not NEWS:
        return ""
    cards = "".join(
        '<article class="news-card"><div class="news-meta">'
        f'<span class="news-tag">{html.escape(n["tag"])}</span>'
        f'<span class="news-date">{html.escape(n["date"])}</span></div>'
        f'<h3>{html.escape(n["title"])}</h3><ul>'
        + "".join(f'<li>{html.escape(pt)}</li>' for pt in n["points"])
        + '</ul><div class="news-foot">'
        f'<span class="news-src">来源：{html.escape(n["source"])}</span>'
        f'<a class="news-link" href="{html.escape(n["url"])}" '
        f'target="_blank" rel="noopener">{html.escape(n["link"])} →</a>'
        '</div></article>'
        for n in NEWS)
    return ('<main style="padding-top:0;padding-bottom:6px">'
            '<div class="sect"><h2>📰 资讯</h2>'
            '<span class="meta">iOS 工具与安全动态</span></div>'
            f'<div class="news-grid">{cards}</div></main>')


def page(title, body, splash=True, chrome=True, news=False):
    splash_html = ""  # sakura splash removed
    scene = random.choice(["bamboo", "plum", "pine"])
    return f"""<!doctype html><html lang="zh-CN"
style="background:#f3ede2 url('/static/bg/{scene}-light.jpg?v=2') center top/cover no-repeat"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#f3ede2">
<meta name="color-scheme" content="light">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='14' fill='%23b5382a'/%3E%3Ctext x='32' y='45' text-anchor='middle' font-size='36' font-weight='700' fill='%23f7f1e5'%3E%E6%BA%90%3C/text%3E%3C/svg%3E">
<style>html{{background-color:#f3ede2}}</style>
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<title>{html.escape(title)} · {html.escape(SITE_NAME)}</title>
<meta name="description" content="{html.escape(SITE_NAME)}：按场景分类的 IPA 订阅源">
<link rel="preload" as="image" href="/static/bg/{scene}-light.jpg?v=2">
<script>(function(){{try{{
var m=document.cookie.match(/(?:^|; )ipa-scene=(bamboo|plum|pine)/);
if(m){{document.documentElement.style.backgroundImage=
 "url('/static/bg/"+m[1]+"-light.jpg?v=2')";window._scene=m[1];}}
else{{document.cookie='ipa-scene={scene};path=/;SameSite=Lax';
window._scene='{scene}';}}
}}catch(e){{}}}})();</script>
<style>{CSS}</style></head><body class="{"chrome" if chrome else "no-chrome"}"><script>
window.toggleTheme=function(){{paintTheme();}};
var scene=window._scene||'{scene}';
window.paintTheme=function(){{
 document.body.classList.add('light');
 document.body.classList.remove('dark');
 document.body.style.setProperty('--bg-img',
  "url('/static/bg/"+scene+"-light.jpg?v=2')");
}};
(function(){{try{{localStorage.removeItem('ipa-theme');}}catch(e){{}}
 var mq=matchMedia('(prefers-color-scheme: dark)');
 if(mq.addEventListener)mq.addEventListener('change',function(){{paintTheme();}});
 document.addEventListener('DOMContentLoaded',paintTheme);
var checkLive=function(){{fetch('/api/stats').then(function(r){{
 var d=document.getElementById('live-dot');if(!d)return;
 d.classList.toggle('off',!r.ok);
 d.title=r.ok?'实时同步中':'连接异常';}}).catch(function(){{
 var d=document.getElementById('live-dot');
 if(d){{d.classList.add('off');d.title='连接异常';}}}});}};
checkLive();setInterval(checkLive,30000);
document.addEventListener('visibilitychange',paintTheme);
addEventListener('scroll',function(){{paintTheme();}},{{passive:true,once:true}});}})();
</script>

{splash_html}
<div class="orb a"></div><div class="orb b"></div><div class="orb c"></div><div id="petals"></div>
<header><div class="hwrap"><a class="logo" href="/"><svg width="30" height="30" viewBox="0 0 64 64" style="vertical-align:-8px;margin-right:8px"><rect width="64" height="64" rx="14" fill="#b5382a"/><text x="32" y="45" text-anchor="middle" font-size="36" font-weight="700" fill="#f7f1e5" font-family="PingFang SC,Microsoft YaHei,sans-serif">源</text></svg>应用源 <span>AppHub</span></a><span class="ios-badge">iOS 专属</span>
<span class="langsw"><button type="button" id="lang-btn" onclick="document.getElementById('lang-menu').classList.toggle('open');event.stopPropagation()">🌐 Language</button>
<span class="langmenu" id="lang-menu"><a href="/lang/zh">简体中文</a>
<a href="/lang/hant">繁體中文</a><a href="/lang/en">English</a></span></span><button id="theme-toggle" title="切换深色/普通模式" onclick="toggleTheme()">🌙</button></div></header>
<main>{body}</main>
{news_html() if news else ""}
<section class="tools" id="tools">
<div class="tools-title" id="sideload-tools" style="scroll-margin-top:80px">侧载工具直达</div>
<div class="toolgrid">
<a class="tool" href="https://github.com/opa334/TrollStore" target="_blank" rel="noopener" title="TrollStore 巨魔">
<img src="/static/tools/trollstore.jpg" alt="TrollStore"><span class="tool-name">TrollStore</span></a>
<a class="tool" href="https://altstore.io" target="_blank" rel="noopener" title="AltStore">
<img src="/static/tools/altstore.png" alt="AltStore"><span class="tool-name">AltStore</span></a>
<a class="tool" href="https://sideinstaller.net" target="_blank" rel="noopener" title="SideInstaller">
<img src="/static/tools/sideinstaller.png" alt="SideInstaller"><span class="tool-name">SideInstaller</span></a>
<a class="tool" href="https://sidestore.io" target="_blank" rel="noopener" title="SideStore">
<img src="/static/tools/sidestore.jpg" alt="SideStore"><span class="tool-name">SideStore</span></a>
<a class="tool" href="https://github.com/LiveContainer/LiveContainer" target="_blank" rel="noopener" title="LiveContainer">
<img src="/static/tools/livecontainer.png" alt="LiveContainer"><span class="tool-name">LiveContainer</span></a>
</div>
<div class="tools-title" style="margin-top:22px">数据来源频道</div>
<div class="toolgrid" style="gap:10px">
<a class="chip" href="https://t.me/iOS_TrollStore" target="_blank" rel="noopener"><svg width="17" height="17" style="vertical-align:-3px" fill="#229ED9" role="img" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z"/></svg> @iOS_TrollStore</a>
<a class="chip" href="https://t.me/ae86_ios" target="_blank" rel="noopener"><svg width="17" height="17" style="vertical-align:-3px" fill="#229ED9" role="img" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z"/></svg> @ae86_ios</a>
<a class="chip" href="https://t.me/huamidev" target="_blank" rel="noopener"><svg width="17" height="17" style="vertical-align:-3px" fill="#229ED9" role="img" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z"/></svg> @huamidev</a>
</div>
<div style="text-align:center;margin-top:16px;font-size:12.5px;color:#3d3325;font-weight:600">
🎋 水墨背景灵感 · 岁寒三友 Winter Trio by @LxinDev
<a href="https://t.me/LxinDev/841" target="_blank" rel="noopener"
title="@LxinDev 原帖" style="display:inline-block;vertical-align:-3px;margin-left:2px"><svg width="17" height="17" style="vertical-align:-3px" fill="#229ED9" role="img" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z"/></svg></a>
</div>
</section>
<footer>{html.escape(SITE_NAME)} · 数据同步自 Telegram 频道 · 只保留每应用最新版<br>本站仅供学习交流 · 内容来自网络，如有侵权请联系删除</footer>

<button id="msg-fab" title="私信站长" onclick="document.getElementById('msg-modal').style.display='flex';this.classList.remove('shake');const bb=document.getElementById('msg-badge');if(bb)bb.style.display='none';loadMsgHistory()"
style="position:fixed;right:0;top:46%;z-index:90;writing-mode:vertical-rl;
background:linear-gradient(180deg,#c74334,#9c2f22);color:#fff;border:none;cursor:pointer;
padding:14px 7px;border-radius:12px 0 0 12px;font-size:13px;font-weight:700;
box-shadow:-3px 4px 14px rgba(120,40,25,.35)">💬 私信
<span id="msg-badge" style="display:none;position:absolute;top:-6px;left:-6px;
background:#e0392b;color:#fff;border-radius:50%;width:18px;height:18px;
font-size:11px;line-height:18px;text-align:center;font-weight:700;writing-mode:horizontal-tb"></span></button>
<div id="msg-modal" style="display:none;position:fixed;inset:0;z-index:120;
background:rgba(40,30,20,.45);align-items:center;justify-content:center;padding:18px">
<div style="background:#f7f1e5;border-radius:18px;padding:20px;width:min(420px,100%);
box-shadow:0 18px 50px rgba(0,0,0,.25)">
<h3 style="margin:0 0 12px">💬 私信站长</h3>
<input id="msg-name" placeholder="昵称（选填）" style="width:100%;box-sizing:border-box;padding:10px 12px;margin-bottom:8px;border-radius:10px;border:1px solid rgba(181,56,42,.3)">
<input id="msg-contact" placeholder="联系方式（选填，Telegram/邮箱）" style="width:100%;box-sizing:border-box;padding:10px 12px;margin-bottom:8px;border-radius:10px;border:1px solid rgba(181,56,42,.3)">
<textarea id="msg-body" rows="4" placeholder="想说什么…" style="width:100%;box-sizing:border-box;padding:10px 12px;border-radius:10px;border:1px solid rgba(181,56,42,.3)"></textarea>
<div id="msg-result" style="font-size:13px;margin:8px 0;color:#4a3f30"></div>
<div style="display:flex;gap:8px;justify-content:flex-end">
<button class="btn ghost" onclick="document.getElementById('msg-modal').style.display='none'">关闭</button>
<button class="btn" onclick="sendMsg()">发送</button></div>
<div id="msg-history" style="margin-top:14px;border-top:1px solid rgba(181,56,42,.15);
padding-top:12px;font-size:13px;color:#4a3f30"></div>
</div></div>

<button id="to-top" title="回到顶部" onclick="window.scrollTo({{top:0,behavior:'smooth'}})">↑</button>
<nav class="tabbar">
<a href="/" data-tab="home"><span class="ic">🏠</span>合集</a>
<a href="/sources" data-tab="sources"><span class="ic">📂</span>分类源</a>
<a href="/#live-search" data-tab="search"><span class="ic">🔍</span>搜索</a>
<a href="/#sideload-tools" data-tab="tools"><span class="ic">🧰</span>工具</a>
</nav>
<script>{JS}</script><script type="speculationrules">{{"prerender":[{{"where":{{"href_matches":"/*"}},
"eagerness":"moderate"}}]}}</script>
<script>document.addEventListener('touchstart',function(e){{
 var a=e.target.closest('a[href^="/"]');if(!a)return;
 var l=document.createElement('link');l.rel='prefetch';l.href=a.href;
 document.head.appendChild(l);}},{{passive:true}});</script>
</body></html>"""


def icon_html(row, cls=""):
    if row["icon"]:
        return f'<img class="{cls}" src="/icon/{row["id"]}" alt="">'
    letter = html.escape((row["name"] or "?")[:1].upper())
    return f'<div class="ph {cls}">{letter}</div>'


def base_url(handler):
    if BASE_URL:
        return BASE_URL
    host = handler.headers.get("Host", "localhost")
    proto = handler.headers.get("X-Forwarded-Proto", "http")
    return f"{proto}://{host}"



# ---- admin account (username/password) ----
import hashlib as _hashlib
AUTH_FILE = DATA / "admin-auth.json"

def _pw_hash(password, salt):
    return _hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000).hex()

def load_auth():
    try:
        return json.loads(AUTH_FILE.read_text())
    except Exception:
        return None


def load_accounts():
    auth = load_auth()
    if not auth:
        return []
    if isinstance(auth.get("accounts"), list):
        return auth["accounts"]
    if auth.get("username"):
        return [{"username": auth["username"], "salt": auth["salt"],
                 "hash": auth["hash"], "created_at": auth.get("created_at", 0)}]
    return []


def save_accounts(accounts):
    AUTH_FILE.write_text(json.dumps({"accounts": accounts}))
    os.chmod(AUTH_FILE, 0o600)

def make_session(username):
    exp = int(time.time()) + 7 * 86400
    payload = f"{username}|{exp}"
    sig = hmac.new(ADMIN_TOKEN.encode(), payload.encode(),
                   _hashlib.sha256).hexdigest()
    import base64 as _b64
    return _b64.urlsafe_b64encode(payload.encode()).decode() + "." + sig

def check_session(cookie_header):
    if not cookie_header or not ADMIN_TOKEN:
        return False
    m = re.search(r"ipa_admin=([^;]+)", cookie_header)
    if not m:
        return False
    try:
        import base64 as _b64
        payload_b64, sig = m.group(1).rsplit(".", 1)
        payload = _b64.urlsafe_b64decode(payload_b64.encode()).decode()
        expect = hmac.new(ADMIN_TOKEN.encode(), payload.encode(),
                          _hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expect):
            return False
        username, exp = payload.rsplit("|", 1)
        return (any(a["username"] == username for a in load_accounts())
                and int(exp) > time.time())
    except Exception:
        return False

_geo_cache = {}


def geo_lookup(ip):
    if not ip or ip.startswith(("127.", "10.", "192.168.", "172.16.",
                                 "172.17.", "172.18.", "172.19.", "172.2",
                                 "172.30.", "172.31.", "::1")):
        return "本地"
    if ip in _geo_cache:
        return _geo_cache[ip]
    geo = ""
    try:
        import urllib.request as _u
        req = _u.Request(
            f"http://ip-api.com/json/{ip}?lang=zh-CN&fields=status,country,regionName,city",
            headers={"User-Agent": "ipa-site"})
        with _u.urlopen(req, timeout=3) as resp:
            d = json.loads(resp.read().decode())
        if d.get("status") == "success":
            geo = " ".join(x for x in (d.get("country"), d.get("regionName"),
                                       d.get("city")) if x)
    except Exception:
        geo = ""
    _geo_cache[ip] = geo
    return geo


class Handler(BaseHTTPRequestHandler):
    server_version = "IPASite/1.0"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)

    # -- response helpers
    def send_bytes(self, data, ctype="text/html; charset=utf-8", code=200, extra=None):
        if isinstance(data, str) and ctype.startswith("text/html"):
            data = translate_page(data)
        if ctype.startswith("text/html"):
            extra = {"Cache-Control": "no-store", **(extra or {})}
        if isinstance(data, str):
            data = data.encode()
        if (len(data) > 2048 and "gzip" in
                (self.headers.get("Accept-Encoding") or "")):
            import gzip as _gz
            data = _gz.compress(data, 6)
            extra = {"Content-Encoding": "gzip", **(extra or {})}
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_json(self, obj, code=200, extra=None):
        self.send_bytes(json.dumps(obj, ensure_ascii=False, indent=2),
                        "application/json; charset=utf-8", code, extra=extra)

    def not_found(self):
        self.send_bytes(page("404", '<div class="empty">页面不存在</div>'), code=404)

    def session_user(self):
        cookie = self.headers.get("Cookie") or ""
        m = re.search(r"ipa_admin=([^;]+)", cookie)
        if not m:
            return None
        try:
            import base64 as _b64
            payload = _b64.urlsafe_b64decode(
                m.group(1).rsplit(".", 1)[0].encode()).decode()
            return payload.rsplit("|", 1)[0]
        except Exception:
            return None

    def is_super(self, qs):
        token = self.headers.get("X-Admin-Token") or qs.get("token", [""])[0]
        if ADMIN_TOKEN and hmac.compare_digest(token, ADMIN_TOKEN):
            return True
        return self.session_user() == "Admin" and check_session(
            self.headers.get("Cookie"))

    def is_admin(self, qs):
        token = self.headers.get("X-Admin-Token") or qs.get("token", [""])[0]
        if ADMIN_TOKEN and hmac.compare_digest(token, ADMIN_TOKEN):
            return True
        return check_session(self.headers.get("Cookie"))

    # -- routing
    def _detect_lang(self):
        cookie = self.headers.get("Cookie", "")
        m = re.search(r"ipa-lang=(zh|hant|en)", cookie)
        if m:
            _lang_local.lang = m.group(1)
            return
        _lang_local.lang = "hant"  # 首选繁体

    def _admin_host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        return host.startswith("panel-") or host in ("127.0.0.1", "localhost")

    def do_GET(self):
        _p = urlparse(self.path).path
        if _p.startswith("/admin") and not self._admin_host_ok():
            return self.send_bytes(b"404 Not Found", "text/plain", 404)
        if (self._admin_host_ok() and not _p.startswith("/admin")
                and _p not in ("/favicon.ico",)
                # admin app list loads via the public API same-origin
                and not (_p.startswith("/api/")
                         and self.is_admin(parse_qs(urlparse(self.path).query)))):
            self.send_response(302)
            self.send_header("Location", "/admin")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._detect_lang()
        try:
            _bp = urlparse(self.path).path
            if not _bp.startswith("/admin"):
                _bip = ((self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For")) or
                        self.client_address[0]).split(",")[0].strip()
                with db() as _bc:
                    _banned = _bc.execute(
                        "SELECT 1 FROM banned_ips WHERE ip=?",
                        (_bip,)).fetchone()
                if _banned:
                    return self.send_bytes(
                        "403 Forbidden", "text/plain; charset=utf-8", code=403)
        except Exception:
            pass
        try:
            _p = urlparse(self.path).path
            if _p in ("/", "/sources") or _p.startswith("/app/"):
                _ip = ((self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For")) or
                       self.client_address[0]).split(",")[0].strip()
                with db() as _c:
                    _c.execute(
                        "INSERT INTO visits(ts,ip,path,ua,referer) VALUES(?,?,?,?,?)",
                        (int(time.time()), _ip, _p,
                         (self.headers.get("User-Agent") or "")[:200],
                         (self.headers.get("Referer") or "")[:200]))
                    _c.execute("DELETE FROM visits WHERE ts < ?",
                               (int(time.time()) - 30 * 86400,))
        except Exception:
            pass
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        path = unquote(u.path)
        if path == "/":
            return self.index(qs)
        m = re.fullmatch(r"/app/(\d+)", path)
        if m:
            return self.detail(int(m.group(1)))
        m = re.fullmatch(r"/download/(\d+)", path)
        if m:
            return self.download(int(m.group(1)))
        m = re.fullmatch(r"/icon/(\d+)", path)
        if m:
            return self.icon(int(m.group(1)))
        m = re.fullmatch(r"/manifest/(\d+)\.plist", path)
        if m:
            return self.manifest(int(m.group(1)))
        m = re.fullmatch(r"/static/(.+)", path)
        if m:
            return self.static_file(m.group(1))
        if path == "/sources":
            return self.sources_page()
        if path == "/api/apps":
            return self.api_apps(qs)
        if path == "/api/categories":
            return self.api_categories()
        if path == "/api/stats":
            return self.api_stats()
        m = re.fullmatch(r"/api/apps/(\d+)", path)
        if m:
            return self.api_app(int(m.group(1)))
        if path == "/source.json":
            return self.source_json()
        m = re.fullmatch(r"/source/(.+)\.json", path)
        if m:
            name = SLUG_CATEGORIES.get(m.group(1).lower(), m.group(1))
            if name in CATEGORIES:
                return self.source_json(name)
            return self.not_found()
        if path == "/admin/stats":
            if not self.is_admin(qs):
                return self.send_json({"error": "unauthorized"}, 401)
            import shutil
            with db() as c:
                row = c.execute("SELECT COUNT(*) n, COALESCE(SUM(size),0) s FROM apps").fetchone()
            free = shutil.disk_usage(DATA).free
            with db() as c:
                cached = c.execute(
                    "SELECT COUNT(*) n, COALESCE(SUM(size),0) s FROM apps "
                    "WHERE stored IS NOT NULL AND stored != ''").fetchone()
            return self.send_json({"count": row["n"], "total_size": row["s"],
                                   "cached_count": cached["n"],
                                   "cached_size": cached["s"],
                                   "cache_budget": CACHE_BUDGET,
                                   "disk_free": free})
        if path == "/robots.txt":
            return self.send_bytes(
                "User-agent: *\nAllow: /\nDisallow: /admin\n"
                f"Sitemap: {base_url(self)}/sitemap.xml\n",
                "text/plain; charset=utf-8")
        if path == "/sitemap.xml":
            base = base_url(self)
            with db() as c:
                ids = [r["id"] for r in c.execute(
                    "SELECT id FROM apps ORDER BY updated_at DESC")]
            urls = ["/", "/sources"] + [f"/app/{i}" for i in ids]
            body = ('<?xml version="1.0" encoding="UTF-8"?>'
                    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    + "".join(f"<url><loc>{base}{u}</loc></url>" for u in urls)
                    + "</urlset>")
            return self.send_bytes(body, "application/xml; charset=utf-8")
        if path == "/admin/probe":
            if not self.is_super(qs):
                return self.send_json({"error": "unauthorized"}, 401)
            now = int(time.time())
            day_start = now - (now + 8 * 3600) % 86400
            with db() as c:
                today = c.execute(
                    "SELECT COUNT(*) pv, COUNT(DISTINCT ip) uv FROM visits "
                    "WHERE ts>=?", (day_start,)).fetchone()
                week = c.execute(
                    "SELECT COUNT(*) pv, COUNT(DISTINCT ip) uv FROM visits "
                    "WHERE ts>=?", (now - 7 * 86400,)).fetchone()
                total = c.execute(
                    "SELECT COUNT(*) pv, COUNT(DISTINCT ip) uv FROM visits").fetchone()
                pages = c.execute(
                    "SELECT path, COUNT(*) n FROM visits WHERE ts>=? "
                    "GROUP BY path ORDER BY n DESC LIMIT 8",
                    (now - 7 * 86400,)).fetchall()
                recent = c.execute(
                    "SELECT ts,ip,path,ua FROM visits WHERE ts>=? ORDER BY id DESC LIMIT 8",
                    (now - 300,)).fetchall()
                ips = c.execute(
                    "SELECT ip, COUNT(*) n, MAX(ts) last FROM visits "
                    "GROUP BY ip ORDER BY n DESC, last DESC LIMIT 5").fetchall()
                hourly = c.execute(
                    "SELECT CAST((ts+28800)%86400/3600 AS INTEGER) h, COUNT(*) n "
                    "FROM visits WHERE ts>=? GROUP BY h", (day_start,)).fetchall()
            with db() as c:
                pv5 = c.execute("SELECT COUNT(*) n FROM visits WHERE ts>=?",
                                (now - 300,)).fetchone()["n"]
                pv60 = c.execute("SELECT COUNT(*) n FROM visits WHERE ts>=?",
                                 (now - 3600,)).fetchone()["n"]
                top_ip = c.execute(
                    "SELECT ip, COUNT(*) n FROM visits WHERE ts>=? "
                    "GROUP BY ip ORDER BY n DESC LIMIT 1",
                    (now - 300,)).fetchone()
            alerts = []
            if pv5 >= 100:
                alerts.append(f"5分钟访问量异常：{pv5} PV")
            elif pv60 >= 60 and pv5 > pv60 / 12 * 4 and pv5 >= 30:
                alerts.append(f"访问量突增：近5分钟 {pv5} PV（近1小时 {pv60}）")
            if top_ip and top_ip["n"] >= 50:
                alerts.append(f"单IP高频访问：{top_ip['ip']} 5分钟 {top_ip['n']} 次")
            with db() as c:
                dlog = [dict(r) for r in c.execute(
                    "SELECT ts,ip,app_name,ua FROM download_log "
                    "ORDER BY id DESC LIMIT 15")]
            for _d in dlog:
                _d["geo"] = geo_lookup(_d["ip"])
            with db() as c:
                banned = [dict(r) for r in c.execute(
                    "SELECT ip, created_at FROM banned_ips "
                    "ORDER BY created_at DESC")]
            return self.send_json({
                "alerts": alerts, "pv5": pv5, "banned": banned, "downloads_log": dlog,
                "today": dict(today), "week": dict(week), "total": dict(total),
                "pages": [dict(r) for r in pages],
                "recent": [dict(r) for r in recent],
                "ips": [dict(r) for r in ips],
                "hourly": {r["h"]: r["n"] for r in hourly}})
        if path == "/admin/overview":
            if not self.is_admin(qs):
                return self.send_json({"error": "unauthorized"}, 401)
            import shutil
            with db() as c:
                agg = c.execute(
                    """SELECT COUNT(*) n, COALESCE(SUM(size),0) s,
                       COALESCE(SUM(downloads),0) d, MAX(updated_at) last
                       FROM apps""").fetchone()
                cached = c.execute(
                    """SELECT COUNT(*) n, COALESCE(SUM(size),0) s FROM apps
                       WHERE stored IS NOT NULL AND stored != ''""").fetchone()
                cats = c.execute(
                    """SELECT category, COUNT(*) n FROM apps
                       GROUP BY category ORDER BY n DESC""").fetchall()
                top = c.execute(
                    """SELECT id,name,downloads,size,category FROM apps
                       ORDER BY downloads DESC, updated_at DESC LIMIT 10""").fetchall()
                queue_n = c.execute(
                    "SELECT COUNT(*) n FROM download_requests WHERE status='pending'"
                ).fetchone()["n"]
            sync = {}
            try:
                sync = json.loads((DATA / "sync-status.json").read_text())
            except Exception:
                pass
            def _dir_size(p):
                total = 0; count = 0
                try:
                    for f in p.iterdir():
                        if f.is_file():
                            total += f.stat().st_size; count += 1
                except Exception:
                    pass
                return {"size": total, "count": count}
            usage = shutil.disk_usage(DATA)
            storage = {
                "root": str(DATA),
                "db": {"path": str(DATA / "site.db"),
                       "size": (DATA / "site.db").stat().st_size
                       if (DATA / "site.db").exists() else 0},
                "files": {"path": str(FILES), **_dir_size(FILES)},
                "icons": {"path": str(ICONS), **_dir_size(ICONS)},
                "inbox": {"path": str(INBOX), **_dir_size(INBOX)},
                "disk_total": usage.total, "disk_used": usage.used,
                "disk_free": usage.free}
            return self.send_json({
                "storage": storage,
                "apps": agg["n"], "total_size": agg["s"],
                "downloads": agg["d"], "last_indexed": agg["last"],
                "cached_count": cached["n"], "cached_size": cached["s"],
                "cache_budget": CACHE_BUDGET,
                "disk_free": shutil.disk_usage(DATA).free,
                "queue_pending": queue_n, "sync": sync,
                "categories": [dict(r) for r in cats],
                "top_downloads": [dict(r) for r in top],
                "all_categories": CATEGORIES})
        if path == "/admin/vps":
            if not self.is_admin(qs):
                return self.send_json({"error": "unauthorized"}, 401)
            return self.send_json(vps_stats())
        if path == "/admin/queue":
            if not self.is_admin(qs):
                return self.send_json({"error": "unauthorized"}, 401)
            with db() as c:
                rows = c.execute(
                    """SELECT a.id, a.tg_channel, a.tg_message_id, a.filename, a.size
                       FROM download_requests q JOIN apps a ON a.id=q.app_id
                       WHERE q.status='pending' ORDER BY q.created_at""").fetchall()
            return self.send_json({"queue": [dict(r) for r in rows]})
        if path.startswith("/lang/"):
            lang = path.split("/")[2]
            if lang not in ("zh", "hant", "en"):
                lang = "zh"
            self.send_response(302)
            self.send_header("Location", self.headers.get("Referer") or "/")
            self.send_header("Set-Cookie",
                             f"ipa-lang={lang}; Path=/; Max-Age=31536000; SameSite=Lax")
            self.end_headers()
            return
        if path == "/admin":
            return self.admin(qs)
        if path == "/healthz":
            return self.send_bytes("ok", "text/plain")
        return self.not_found()

    do_HEAD = do_GET

    def do_PUT(self):
        if shutil.disk_usage(DATA).free < 5 * 1024 ** 3:
            return self.send_json(
                {"error": "服务器剩余空间低于 5GB，已停止抓取/上传"}, 507)
        u0 = urlparse(self.path)
        m0 = re.fullmatch(r"/admin/cache/(\d+)", u0.path)
        if m0:
            return self.cache_upload(int(m0.group(1)), parse_qs(u0.query))
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        m = re.fullmatch(r"/admin/upload/(.+)", unquote(u.path))
        if not m:
            return self.not_found()
        if not self.is_admin(qs):
            return self.send_json({"error": "unauthorized"}, 401)
        filename = Path(m.group(1)).name
        if not filename.lower().endswith((".ipa", ".tipa")):
            return self.send_json({"error": "only .ipa/.tipa"}, 400)
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return self.send_json({"error": "empty body"}, 400)
        tmp = INBOX / f".upload-{int(time.time()*1000)}-{filename}"
        remaining = length
        with open(tmp, "wb") as f:
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        final = INBOX / filename
        os.replace(tmp, final)
        from urllib.parse import unquote as _uq
        extra = {
            "source": _uq(self.headers.get("X-IPA-Source", ""))[:200],
            "description": _uq(self.headers.get("X-IPA-Description", ""))[:2000],
            "filename": filename,
        }
        status = ingest_file(final, extra)
        code = 200 if status in ("added", "duplicate") else 422
        return self.send_json({"status": status, "filename": filename}, code)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path.startswith("/admin") and not self._admin_host_ok() and not self.is_admin(parse_qs(u.query)):
            return self.send_json({"error": "not found"}, 404)
        qs = parse_qs(u.query)
        if u.path in ("/admin/login", "/admin/setup", "/admin/logout"):
            return self.admin_auth_post(u.path)
        if u.path == "/message":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                data = {}
            body = str(data.get("body") or "").strip()[:2000]
            if not body:
                return self.send_json({"error": "留言不能为空"}, 400)
            ip = ((self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For")) or
                  self.client_address[0]).split(",")[0].strip()
            with db() as c:
                recent = c.execute(
                    "SELECT COUNT(*) n FROM messages WHERE ip=? AND ts>?",
                    (ip, int(time.time()) - 3600)).fetchone()["n"]
                if recent >= 5:
                    return self.send_json(
                        {"error": "发送太频繁，请稍后再试"}, 429)
                import secrets as _sec
                code = _sec.token_hex(4)
                c.execute(
                    "INSERT INTO messages(ts,code,name,contact,body,ip) "
                    "VALUES(?,?,?,?,?,?)",
                    (int(time.time()), code,
                     str(data.get("name") or "访客")[:40],
                     str(data.get("contact") or "")[:100], body, ip))
            return self.send_json({"ok": True, "code": code})
        if u.path == "/message/followup":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                data = {}
            code = str(data.get("code") or "").strip()[:16]
            text = str(data.get("body") or "").strip()[:2000]
            if not code or not text:
                return self.send_json({"error": "内容不能为空"}, 400)
            with db() as c:
                r = c.execute("SELECT id,body FROM messages WHERE code=?",
                              (code,)).fetchone()
                if not r:
                    return self.send_json({"error": "未找到留言"}, 404)
                c.execute(
                    "UPDATE messages SET body=?, is_read=0 WHERE id=?",
                    (r["body"] + "\n↪️ 追问：" + text, r["id"]))
            return self.send_json({"ok": True})
        if u.path == "/message/check":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                data = {}
            code = str(data.get("code") or "").strip()[:16]
            with db() as c:
                r = c.execute("SELECT body,reply,reply_ts FROM messages "
                              "WHERE code=?", (code,)).fetchone()
            if not r:
                return self.send_json({"error": "未找到留言"}, 404)
            return self.send_json({"body": r["body"], "reply": r["reply"],
                                   "reply_ts": r["reply_ts"]})
        if not self.is_admin(qs):
            return self.send_json({"error": "unauthorized"}, 401)
        if u.path in ("/admin/ban-ip", "/admin/unban-ip"):
            if not self.is_super(qs):
                return self.send_json(
                    {"error": "仅总管理可封禁 IP"}, 403)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                data = {}
            ip = str(data.get("ip") or "").strip()[:64]
            if not ip:
                return self.send_json({"error": "ip required"}, 400)
            with db() as c:
                if u.path == "/admin/ban-ip":
                    c.execute(
                        "INSERT OR REPLACE INTO banned_ips(ip,created_at,note) "
                        "VALUES(?,?,?)", (ip, int(time.time()), "manual"))
                else:
                    c.execute("DELETE FROM banned_ips WHERE ip=?", (ip,))
            return self.send_json({"ok": True, "ip": ip})
        if u.path in ("/admin/messages", "/admin/messages/reply",
                      "/admin/messages/delete", "/admin/messages/mark-read"):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}") if length else {}
            except Exception:
                data = {}
            with db() as c:
                if u.path == "/admin/messages":
                    rows = c.execute(
                        "SELECT * FROM messages ORDER BY id DESC LIMIT 50"
                    ).fetchall()
                    return self.send_json({"messages": [dict(r) for r in rows]})
                mid = int(data.get("id") or 0)
                if u.path == "/admin/messages/reply":
                    c.execute(
                        "UPDATE messages SET reply=?,reply_ts=? WHERE id=?",
                        (str(data.get("reply") or "")[:2000],
                         int(time.time()), mid))
                elif u.path == "/admin/messages/mark-read":
                    c.execute("UPDATE messages SET is_read=1")
                else:
                    c.execute("DELETE FROM messages WHERE id=?", (mid,))
            return self.send_json({"ok": True})
        if u.path in ("/admin/accounts", "/admin/accounts/add",
                      "/admin/accounts/delete", "/admin/accounts/password"):
            if not self.is_super(qs):
                return self.send_json(
                    {"error": "仅总管理可管理账号"}, 403)
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}") if length else {}
            except Exception:
                data = {}
            accounts = load_accounts()
            if u.path == "/admin/accounts":
                return self.send_json({"accounts": [
                    {"username": a["username"],
                     "role": "总管理" if a["username"] == "Admin" else "子管理",
                     "created_at": a.get("created_at", 0)} for a in accounts]})
            uname = str(data.get("username") or "").strip()[:64]
            if u.path == "/admin/accounts/add":
                pw = str(data.get("password") or "")
                if not uname or len(pw) < 8:
                    return self.send_json(
                        {"error": "用户名必填，密码至少 8 位"}, 400)
                if any(a["username"] == uname for a in accounts):
                    return self.send_json({"error": "账号已存在"}, 409)
                salt = os.urandom(16)
                accounts.append({"username": uname, "salt": salt.hex(),
                                 "hash": _pw_hash(pw, salt),
                                 "created_at": int(time.time())})
            elif u.path == "/admin/accounts/delete":
                if uname == "Admin":
                    return self.send_json(
                        {"error": "Admin 是总管理账号，不可删除"}, 403)
                if len(accounts) <= 1:
                    return self.send_json(
                        {"error": "至少保留一个管理员账号"}, 400)
                accounts = [a for a in accounts if a["username"] != uname]
            else:  # password
                pw = str(data.get("password") or "")
                if len(pw) < 8:
                    return self.send_json({"error": "密码至少 8 位"}, 400)
                found = False
                for a in accounts:
                    if a["username"] == uname:
                        salt = os.urandom(16)
                        a["salt"] = salt.hex()
                        a["hash"] = _pw_hash(pw, salt)
                        found = True
                if not found:
                    return self.send_json({"error": "账号不存在"}, 404)
            save_accounts(accounts)
            return self.send_json({"ok": True, "accounts": [
                {"username": a["username"]} for a in accounts]})
        m = re.fullmatch(r"/admin/delete/(\d+)", u.path)
        if m:
            if not self.is_super(qs):
                return self.send_json(
                    {"error": "子管理不可删除应用"}, 403)
            with _lock, db() as c:
                row = c.execute("SELECT * FROM apps WHERE id=?", (m.group(1),)).fetchone()
                if not row:
                    return self.send_json({"error": "not found"}, 404)
                row["stored"] and (FILES / row["stored"]).unlink(missing_ok=True)
                if row["icon"]:
                    row["icon"] and (ICONS / row["icon"]).unlink(missing_ok=True)
                c.execute("DELETE FROM apps WHERE id=?", (m.group(1),))
            return self.send_json({"status": "deleted"})
        m = re.fullmatch(r"/admin/update/(\d+)", u.path)
        if m:
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                return self.send_json({"error": "bad json"}, 400)
            name = str(data.get("name") or "").strip()[:120]
            category = str(data.get("category") or "").strip()
            description = str(data.get("description") or "")[:4000]
            if category and category not in CATEGORIES:
                return self.send_json({"error": "bad category"}, 400)
            with _lock, db() as c:
                row = c.execute("SELECT id FROM apps WHERE id=?",
                                (m.group(1),)).fetchone()
                if not row:
                    return self.send_json({"error": "not found"}, 404)
                c.execute(
                    """UPDATE apps SET name=COALESCE(NULLIF(?,''),name),
                       category=COALESCE(NULLIF(?,''),category),
                       description=?, updated_at=? WHERE id=?""",
                    (name, category, description, int(time.time()), m.group(1)))
            return self.send_json({"status": "updated"})
        m = re.fullmatch(r"/admin/uncache/(\d+)", u.path)
        if m:
            with _lock, db() as c:
                row = c.execute("SELECT stored FROM apps WHERE id=?",
                                (m.group(1),)).fetchone()
                if not row:
                    return self.send_json({"error": "not found"}, 404)
                if row["stored"]:
                    row["stored"] and (FILES / row["stored"]).unlink(missing_ok=True)
                c.execute("UPDATE apps SET stored='' WHERE id=?", (m.group(1),))
            return self.send_json({"status": "uncached"})
        if u.path == "/admin/sync-status":
            length = int(self.headers.get("Content-Length") or 0)
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                return self.send_json({"error": "bad json"}, 400)
            data["reported_at"] = int(time.time())
            (DATA / "sync-status.json").write_text(json.dumps(data))
            return self.send_json({"status": "ok"})
        if u.path == "/admin/register":
            if shutil.disk_usage(DATA).free < 5 * 1024 ** 3:
                return self.send_json(
                    {"error": "服务器剩余空间低于 5GB，已停止抓取"}, 507)
            return self.register()
        if u.path == "/admin/rescan":
            return self.send_json({"status": "ok", "added": scan_inbox()})
        return self.not_found()


    # -- index-only registration / on-demand cache
    def register(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self.send_json({"error": "bad json"}, 400)
        bundle = data.get("bundle_id") or ""
        if not bundle:
            return self.send_json({"error": "bundle_id required"}, 400)
        if data.get("category") == "游戏" or is_game(
                data.get("name"), data.get("filename"),
                data.get("description"), bundle):
            return self.send_json({"status": "blocked-game"})
        import base64 as _b64
        now = int(time.time())
        with _lock, db() as c:
            olds = c.execute("SELECT * FROM apps WHERE bundle_id=?",
                             (bundle,)).fetchall()
            new_key = version_key(data.get("version"), data.get("build"))
            for old in olds:
                if version_key(old["version"], old["build"]) >= new_key:
                    return self.send_json(
                        {"status": "duplicate" if version_key(
                            old["version"], old["build"]) == new_key else "older",
                         "id": old["id"]})
            for old in olds:
                if old["stored"]:
                    old["stored"] and (FILES / old["stored"]).unlink(missing_ok=True)
                if old["icon"]:
                    old["icon"] and (ICONS / old["icon"]).unlink(missing_ok=True)
                c.execute("DELETE FROM download_requests WHERE app_id=?",
                          (old["id"],))
                c.execute("DELETE FROM apps WHERE id=?", (old["id"],))
            uid = data.get("file_unique_id") or f"reg-{now}-{bundle}"
            icon_name = ""
            if data.get("icon_base64"):
                try:
                    icon_name = f"{uid}.png"
                    (ICONS / icon_name).write_bytes(
                        _b64.b64decode(data["icon_base64"]))
                except Exception:
                    icon_name = ""
            cur = c.execute(
                """INSERT INTO apps(sha256,name,bundle_id,version,build,min_os,
                   size,filename,stored,icon,description,source,created_at,
                   updated_at,tg_channel,tg_message_id,file_unique_id,last_access,category)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uid, data.get("name") or "App", bundle, data.get("version") or "",
                 data.get("build") or "", data.get("min_os") or "",
                 int(data.get("size") or 0), data.get("filename") or "",
                 "", icon_name, (data.get("description") or "")[:2000],
                 data.get("source") or "", now, now,
                 data.get("tg_channel") or "",
                 int(data.get("tg_message_id") or 0), uid, now,
                 data.get("category") or classify(
                     data.get("name"), data.get("filename"),
                     data.get("description"), bundle)))
            app_id = cur.lastrowid
        return self.send_json({"status": "added", "id": app_id})

    def cache_upload(self, app_id, qs):
        if not self.is_admin(qs):
            return self.send_json({"error": "unauthorized"}, 401)
        with db() as c:
            r = c.execute("SELECT * FROM apps WHERE id=?", (app_id,)).fetchone()
        if not r:
            return self.send_json({"error": "not found"}, 404)
        length = int(self.headers.get("Content-Length") or 0)
        ext = Path(r["filename"] or "app.ipa").suffix.lower()
        if ext not in (".ipa", ".tipa"):
            ext = ".ipa"
        stored = f"{r['file_unique_id'] or app_id}{ext}"
        tmp = FILES / f".tmp-{app_id}"
        remaining = length
        with open(tmp, "wb") as f:
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        os.replace(tmp, FILES / stored)
        now = int(time.time())
        with _lock, db() as c:
            c.execute("UPDATE apps SET stored=?, last_access=? WHERE id=?",
                      (stored, now, app_id))
            c.execute("DELETE FROM download_requests WHERE app_id=?", (app_id,))
            # LRU eviction beyond budget (never evict the just-added file)
            while True:
                row = c.execute(
                    "SELECT COALESCE(SUM(size),0) s FROM apps "
                    "WHERE stored IS NOT NULL AND stored != ''").fetchone()
                if row["s"] <= CACHE_BUDGET:
                    break
                victim = c.execute(
                    "SELECT * FROM apps WHERE stored IS NOT NULL AND stored != '' "
                    "AND id != ? ORDER BY last_access ASC LIMIT 1",
                    (app_id,)).fetchone()
                if not victim:
                    break
                victim["stored"] and (FILES / victim["stored"]).unlink(missing_ok=True)
                c.execute("UPDATE apps SET stored='' WHERE id=?",
                          (victim["id"],))
        return self.send_json({"status": "cached", "id": app_id})

    # -- pages
    def index(self, qs):
        q = qs.get("q", [""])[0].strip()
        cat = qs.get("cat", [""])[0].strip()
        cat = {"工具與巨魔": "工具与巨魔", "影音娛樂": "影音娱乐",
               "生活辦公": "生活办公", "Tools & TrollStore": "工具与巨魔",
               "Media": "影音娱乐", "Social": "社交聊天",
               "Life & Office": "生活办公",
               "Other": "其他"}.get(cat, cat)
        with db() as c:
            counts = {r["category"] or "其他": r["n"] for r in c.execute(
                "SELECT category, COUNT(*) n FROM apps GROUP BY category")}
            if q:
                rows = c.execute(
                    "SELECT * FROM apps WHERE name LIKE ? OR bundle_id LIKE ? "
                    "ORDER BY created_at DESC", (f"%{q}%", f"%{q}%")).fetchall()
            elif cat:
                rows = c.execute(
                    "SELECT * FROM apps WHERE COALESCE(category,'其他')=? "
                    "ORDER BY created_at DESC", (cat,)).fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM apps ORDER BY created_at DESC").fetchall()
        total = sum(counts.values())
        with db() as c:
            cached_n = c.execute("SELECT COUNT(*) n FROM apps WHERE stored IS NOT NULL AND stored != ''").fetchone()["n"]
            downloads_n = c.execute("SELECT COALESCE(SUM(downloads),0) d FROM apps").fetchone()["d"]
        base = base_url(self)
        hero = f"""<div class="hero"><h1>发现好应用，订阅自动更新<span id="live-dot" title="实时同步中"></span><span style="display:block;font-size:.42em;font-weight:600;opacity:.65;margin-top:8px">iOS IPA 订阅源 · Discover great apps · Sources auto-updated</span></h1>
<form class="search" action="/" method="get">
<input id="live-search" name="q" value="{html.escape(q)}" placeholder="搜索应用名 / Bundle ID">
<button class="btn" type="submit">搜索</button></form>
<div class="stats">
<div class="stat"><b>{total}</b>已索引应用</div>
<div class="stat"><b>{len([k for k,v in counts.items() if v])}</b>场景分类</div>
<div class="stat"><b>{cached_n}</b>已缓存可直下</div>
<div class="stat"><b>{downloads_n}</b>累计下载</div>
<div class="stat"><b><a href="/sources">分类源 →</a></b>复制导入侧载工具</div>
</div></div>"""
        chips = [f'<a class="chip{" on" if not cat and not q else ""}" href="/" data-cat="">全部 {total}</a>']
        for name in CATEGORIES:
            if counts.get(name):
                chips.append(
                    f'<a class="chip{" on" if cat == name else ""}" '
                    f'href="/?cat={quote(name)}" data-cat="{html.escape(name)}">{CATEGORY_ICONS.get(name,"")} {name} {counts[name]}</a>')
        body = hero + f'<div class="chips">{"".join(chips)}</div>'
        if not q and not cat:
            with db() as c:
                recent = c.execute(
                    "SELECT * FROM apps ORDER BY created_at DESC LIMIT 10").fetchall()
                hot = c.execute(
                    "SELECT * FROM apps WHERE downloads > 0 "
                    "ORDER BY downloads DESC LIMIT 10").fetchall()
            def mini(r, sub):
                return (f'<a class="mini-card" href="/app/{r["id"]}">'
                        f'{icon_html(r)}<span class="mini-name">'
                        f'{html.escape(r["name"] or "")}</span>'
                        f'<span class="mini-sub">{sub}</span></a>')
            body += '<div id="home-extra">'
            if recent:
                body += ('<div class="sect"><h2>🆕 最近更新</h2></div>'
                         '<div class="mini-row">' + "".join(
                             mini(r, "v" + html.escape(r["version"] or "-") + ("·" + ios_short(r["min_os"]) if r["min_os"] else ""))
                             for r in recent * 2) + '</div>')
            if hot:
                body += ('<div class="sect"><h2>🔥 下载排行</h2></div>'
                         '<div class="mini-row">' + "".join(
                             mini(r, f'{r["downloads"]}次下载' + ("·" + ios_short(r["min_os"]) if r["min_os"] else ""))
                             for r in hot * 2) + '</div>')
            body += '</div>'
        body += '<div id="app-content">'
        if not rows:
            body += '<div class="empty">暂无 IPA，等待同步或后台上传。</div></div>'
            return self.send_bytes(page("首页", body, news=not q and not cat))

        def card(r):
            return f"""<a class="card" href="/app/{r['id']}">
<div class="card-left">{icon_html(r)}<h3>{html.escape(r['name'] or '')}</h3></div>
<div class="meta card-info">
<span class="tag">{html.escape(r['category'] or '其他')}</span>{'<span class="tag ok">已缓存</span>' if r['stored'] else ''}<br>
版本 {html.escape(r['version'] or '-')}<br>{fmt_size(r['size'])}<br>
{ios_ver(r['min_os'])}已下载：{r['downloads']}次</div></a>"""

        if q or cat:
            title = f"搜索：{q}" if q else cat
            src_link = (f'<span class="meta"><a href="/source/{CATEGORY_SLUGS[cat]}.json">'
                        f'本分类订阅源：/source/{CATEGORY_SLUGS[cat]}.json</a></span>'
                        if cat in CATEGORY_SLUGS else '')
            body += (f'<div class="sect"><h2>{html.escape(title)}</h2>'
                     f'<span class="meta">{len(rows)} 个应用</span>{src_link}</div>'
                     f'<div class="grid">{"".join(card(r) for r in rows)}</div>')
        else:
            # grouped collections by scenario category
            by_cat = {}
            for r in rows:
                by_cat.setdefault(r["category"] or "其他", []).append(r)
            for name in CATEGORIES:
                group = by_cat.get(name)
                if not group:
                    continue
                shown = group[:12]
                more = (f'<span class="meta"><a href="/?cat={quote(name)}">'
                        f'查看全部 {len(group)} 个 →</a></span>'
                        if len(group) > len(shown) else
                        f'<span class="meta">{len(group)} 个应用</span>')
                body += (f'<div class="sect"><h2>{CATEGORY_ICONS.get(name,"")} {name}</h2>{more}'
                         f'<span class="meta"><a href="/source/{CATEGORY_SLUGS[name]}.json">'
                         f'订阅源</a></span></div>'
                         f'<div class="grid">{"".join(card(r) for r in shown)}</div>')
        body += '</div>'
        self.send_bytes(page("首页", body, news=not q and not cat))

    def detail(self, app_id):
        with db() as c:
            r = c.execute("SELECT * FROM apps WHERE id=?", (app_id,)).fetchone()
        if not r:
            return self.not_found()
        base = base_url(self)
        manifest_url = quote(f"{base}/manifest/{r['id']}.plist", safe="")
        cat = r["category"] or "其他"
        cat_source = f"{base}/source/{CATEGORY_SLUGS.get(cat, 'other')}.json"
        tg_link = (f"https://t.me/{r['tg_channel']}/{r['tg_message_id']}"
                   if r["tg_channel"] and r["tg_message_id"] else "")
        with db() as c:
            related = c.execute(
                "SELECT * FROM apps WHERE COALESCE(category,'其他')=? AND id!=? "
                "ORDER BY created_at DESC LIMIT 8", (cat, app_id)).fetchall()
        body = f"""<div class="detail">{icon_html(r)}<div>
<h2 style="margin:4px 0">{html.escape(r['name'] or '')}</h2>
<div class="meta">{html.escape(r['bundle_id'] or '')}</div>
<p class="row"><a class="btn" href="{os.environ.get("DL_BASE", BASE_URL)}/download/{r['id']}">下载 IPA</a>
<button class="btn ghost" data-copy="{cat_source}">复制订阅源</button>
</p>
</div></div>
<table>
<tr><td>版本</td><td>{html.escape(r['version'] or '-')} ({html.escape(r['build'] or '-')})</td></tr>
<tr><td>大小</td><td>{fmt_size(r['size'])}</td></tr>
<tr><td>最低系统</td><td>{'iOS ' + html.escape(r['min_os']) + ' 及以上' if r['min_os'] else '-'}</td></tr>
<tr><td>上架日期</td><td>{fmt_date(r['created_at'])}</td></tr>
<tr><td>下载次数</td><td>{r['downloads']}</td></tr>
<tr><td>分类</td><td><a href="/?cat={quote(r['category'] or '其他')}">{html.escape(r['category'] or '其他')}</a></td></tr>
</table>
{desc_html(r['description'])}
{f'<div class="sect"><h2>同分类应用</h2><span class="meta"><a href="/?cat={quote(cat)}">查看{cat}全部 →</a></span></div><div class="grid">' + ''.join(
    f'<a class="card" href="/app/{x["id"]}"><div class="card-left">{icon_html(x)}<h3>{html.escape(x["name"] or "")}</h3></div><div class="meta card-info">版本 {html.escape(x["version"] or "-")}<br>{fmt_size(x["size"])}<br>{ios_ver(x["min_os"])}已下载：{x["downloads"]}次</div></a>'
    for x in related) + '</div>' if related else ''}"""
        self.send_bytes(page(r["name"] or "详情", body))

    def download(self, app_id):
        with db() as c:
            r = c.execute("SELECT * FROM apps WHERE id=?", (app_id,)).fetchone()
        if not r:
            return self.not_found()
        if not r["stored"] or not (FILES / r["stored"]).exists():
            if r["tg_channel"] and r["tg_message_id"]:
                with db() as c:
                    c.execute(
                        "INSERT OR IGNORE INTO download_requests VALUES(?,?,?)",
                        (app_id, "pending", int(time.time())))
                body = page("正在拉取", f"""<div class="empty">
                <p>《{html.escape(r['name'] or '')}》未缓存，正在从 Telegram 拉取…</p>
                <p class="meta">大文件可能需要几分钟，本页会自动重试。</p></div>
                <script>setTimeout(()=>location.href='/download/{app_id}',15000)</script>""")
                return self.send_bytes(body, code=503,
                                       extra={"Retry-After": "15"})
            return self.not_found()
        path = FILES / r["stored"]
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        range_hdr = self.headers.get("Range", "")
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", range_hdr.strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            end = min(end, size - 1)
            if start > end:
                return self.send_bytes("bad range", "text/plain", 416)
            code = 206
        if self.command == "GET" and start == 0:
            with db() as c:
                c.execute("UPDATE apps SET downloads=downloads+1, last_access=? WHERE id=?",
                          (int(time.time()), app_id))
                _dip = ((self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For")) or
                        self.client_address[0]).split(",")[0].strip()
                c.execute(
                    "INSERT INTO download_log(ts,ip,app_id,app_name,ua) "
                    "VALUES(?,?,?,?,?)",
                    (int(time.time()), _dip, app_id, r["name"],
                     (self.headers.get("User-Agent") or "")[:200]))
                c.execute("DELETE FROM download_log WHERE ts < ?",
                          (int(time.time()) - 30 * 86400,))
        self.send_response(code)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        fname = quote(r["filename"] or f"{r['name']}.ipa")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{fname}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = f.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    break
                remaining -= len(chunk)

    def icon(self, app_id):
        with db() as c:
            r = c.execute("SELECT icon FROM apps WHERE id=?", (app_id,)).fetchone()
        if not r or not r["icon"] or not (ICONS / r["icon"]).exists():
            return self.not_found()
        data = (ICONS / r["icon"]).read_bytes()
        self.send_bytes(data, "image/png", extra={"Cache-Control": "public,max-age=86400"})

    def manifest(self, app_id):
        with db() as c:
            r = c.execute("SELECT * FROM apps WHERE id=?", (app_id,)).fetchone()
        if not r:
            return self.not_found()
        base = base_url(self)
        assets = [{"kind": "software-package", "url": f"{os.environ.get('DL_BASE', base)}/download/{r['id']}"}]
        if r["icon"]:
            assets.append({"kind": "display-image", "url": f"{base}/icon/{r['id']}"})
            assets.append({"kind": "full-size-image", "url": f"{base}/icon/{r['id']}"})
        doc = {"items": [{"assets": assets, "metadata": {
            "bundle-identifier": r["bundle_id"] or "",
            "bundle-version": r["version"] or "1.0",
            "kind": "software", "title": r["name"] or "App"}}]}
        self.send_bytes(plistlib.dumps(doc), "application/xml")


    def static_file(self, rel):
        target = (ROOT / "static" / rel).resolve()
        if (ROOT / "static").resolve() not in target.parents or not target.is_file():
            return self.not_found()
        import mimetypes as _mt
        self.send_bytes(target.read_bytes(),
                        _mt.guess_type(target.name)[0] or "application/octet-stream",
                        extra={"Cache-Control": "public,max-age=604800"})

    # -- public API + sources page
    def app_json(self, r):
        base = base_url(self)
        cat = r["category"] or "其他"
        return {
            "id": r["id"], "name": r["name"], "bundle_id": r["bundle_id"],
            "version": r["version"], "build": r["build"],
            "min_os": r["min_os"], "size": r["size"],
            "category": cat, "cached": bool(r["stored"]),
            "downloads": r["downloads"], "filename": r["filename"],
            "description": r["description"], "source": r["source"],
            "icon_url": f"{base}/icon/{r['id']}" if r["icon"] else "",
            "download_url": f"{os.environ.get('DL_BASE', base)}/download/{r['id']}",
            "detail_url": f"{base}/app/{r['id']}",
            "category_source_url": f"{base}/source/{CATEGORY_SLUGS.get(cat,'other')}.json",
            "updated_at": r["created_at"],
        }

    def api_apps(self, qs):
        q = qs.get("q", [""])[0].strip()
        cat = qs.get("cat", [""])[0].strip()
        cat = {"工具與巨魔": "工具与巨魔", "影音娛樂": "影音娱乐",
               "生活辦公": "生活办公", "Tools & TrollStore": "工具与巨魔",
               "Media": "影音娱乐", "Social": "社交聊天",
               "Life & Office": "生活办公",
               "Other": "其他"}.get(cat, cat)
        sort = qs.get("sort", ["new"])[0]
        page_no = max(1, int(qs.get("page", ["1"])[0] or 1))
        per = min(100, max(1, int(qs.get("per_page", ["50"])[0] or 50)))
        where, args = [], []
        if q:
            where.append("(name LIKE ? OR bundle_id LIKE ? OR filename LIKE ?)")
            args += [f"%{q}%", f"%{q}%", f"%{q}%"]
        if cat:
            where.append("COALESCE(category,'其他')=?")
            args.append(cat)
        order = {"downloads": "downloads DESC, created_at DESC",
                 "name": "name ASC"}.get(sort, "created_at DESC")
        order_args = []
        if q and sort not in ("downloads", "name"):
            order = ("CASE WHEN LOWER(name)=LOWER(?) THEN 0 "
                     "WHEN LOWER(name) LIKE LOWER(?) THEN 1 "
                     "WHEN LOWER(bundle_id) LIKE LOWER(?) THEN 2 "
                     "ELSE 3 END, LENGTH(name), created_at DESC")
            order_args = [q, q + "%", "%" + q + "%"]
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with db() as c:
            total = c.execute(f"SELECT COUNT(*) n FROM apps {clause}",
                              args).fetchone()["n"]
            rows = c.execute(
                f"SELECT * FROM apps {clause} ORDER BY {order} LIMIT ? OFFSET ?",
                args + order_args + [per, (page_no - 1) * per]).fetchall()
        self.send_json({"total": total, "page": page_no, "per_page": per,
                        "apps": [self.app_json(r) for r in rows]})

    def api_app(self, app_id):
        with db() as c:
            r = c.execute("SELECT * FROM apps WHERE id=?", (app_id,)).fetchone()
        if not r:
            return self.send_json({"error": "not found"}, 404)
        self.send_json(self.app_json(r))

    def api_categories(self):
        base = base_url(self)
        with db() as c:
            counts = {r["category"] or "其他": r["n"] for r in c.execute(
                "SELECT category, COUNT(*) n FROM apps GROUP BY category")}
        self.send_json({"categories": [
            {"name": name, "slug": CATEGORY_SLUGS[name],
             "icon": CATEGORY_ICONS.get(name, ""),
             "count": counts.get(name, 0),
             "source_url": f"{base}/source/{CATEGORY_SLUGS[name]}.json",
             "page_url": f"{base}/?cat={quote(name)}"}
            for name in CATEGORIES]})

    def api_stats(self):
        with db() as c:
            row = c.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(downloads),0) d FROM apps").fetchone()
            cached = c.execute(
                "SELECT COUNT(*) n FROM apps WHERE stored IS NOT NULL "
                "AND stored != ''").fetchone()
        self.send_json({"apps": row["n"], "downloads": row["d"],
                        "cached": cached["n"],
                        "categories": len(CATEGORIES)})

    def sources_page(self):
        base = base_url(self)
        with db() as c:
            counts = {r["category"] or "其他": r["n"] for r in c.execute(
                "SELECT category, COUNT(*) n FROM apps GROUP BY category")}
            dls = {r["category"] or "其他": r["d"] for r in c.execute(
                "SELECT category, COALESCE(SUM(downloads),0) d FROM apps "
                "GROUP BY category")}
        total = sum(counts.values())
        total_dl = sum(dls.values())
        cards = [f"""<div class="srccard"><h3>📦 全部应用</h3>
<div class="meta">{total} 个应用 · 已下载：{total_dl}次 · 所有分类合集</div>
<code>{base}/source.json</code><div class="row">
<button class="btn small" data-copy="{base}/source.json">复制订阅源</button>
<a class="btn ghost small" href="/">浏览应用</a></div></div>"""]
        for name in CATEGORIES:
            slug = CATEGORY_SLUGS[name]
            url = f"{base}/source/{slug}.json"
            cards.append(f"""<div class="srccard">
<h3>{CATEGORY_ICONS.get(name,'')} {name}</h3>
<div class="meta">{counts.get(name,0)} 个应用 · 已下载：{dls.get(name,0)}次</div><code>{url}</code>
<div class="row"><button class="btn small" data-copy="{url}">复制订阅源</button>
<a class="btn ghost small" href="/?cat={quote(name)}">浏览</a></div></div>""")
        body = f"""<div class="hero"><h1>分类订阅源</h1>
<p>按使用场景拆分的独立订阅源，复制地址导入侧载工具即可。
只保留每应用最新版，频道更新后自动同步。</p></div>
<div class="srcgrid">{''.join(cards)}</div>"""
        self.send_bytes(page("分类订阅源", body))

    def source_json(self, category=None):
        base = base_url(self)
        with db() as c:
            if category:
                rows = c.execute(
                    "SELECT * FROM apps WHERE COALESCE(category,'其他')=? "
                    "ORDER BY created_at DESC", (category,)).fetchall()
            else:
                rows = c.execute("SELECT * FROM apps ORDER BY created_at DESC").fetchall()
        apps = {}
        for r in rows:
            key = r["bundle_id"] or f"app-{r['id']}"
            app = apps.setdefault(key, {
                "name": r["name"] or "App",
                "bundleIdentifier": r["bundle_id"] or "",
                "developerName": SITE_NAME,
                "subtitle": "",
                "localizedDescription": r["description"] or "",
                "iconURL": f"{base}/icon/{r['id']}" if r["icon"] else "",
                "tintColor": "2F7CF6",
                "category": r["category"] or "其他",
                "screenshotURLs": [],
                "versions": [],
                "appPermissions": {"entitlements": [], "privacy": {}},
            })
            app["versions"].append({
                "version": r["version"] or "1.0",
                "buildVersion": r["build"] or "",
                "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(r["created_at"])),
                "localizedDescription": r["description"] or "",
                "downloadURL": f"{os.environ.get('DL_BASE', base)}/download/{r['id']}",
                "size": r["size"],
                "minOSVersion": r["min_os"] or "",
            })
        slug = CATEGORY_SLUGS.get(category, "") if category else ""
        self.send_json({
            "name": f"{SITE_NAME} · {category}" if category else SITE_NAME,
            "identifier": os.environ.get("SOURCE_ID", "com.example.ipa-source")
                          + (f".{slug}" if slug else ""),
            "sourceURL": f"{base}/source/{slug}.json" if slug else f"{base}/source.json",
            "apps": list(apps.values()),
            "news": [],
        })


    def admin_auth_post(self, path):
        if path == "/admin/logout":
            return self.send_json({"status": "ok"}, extra={
                "Set-Cookie": "ipa_admin=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self.send_json({"error": "bad json"}, 400)
        if not turnstile_ok(str(data.get("turnstile") or "")):
            return self.send_json({"error": "人机验证未通过，请重试"}, 403)
        username = str(data.get("username") or "").strip()[:64]
        password = str(data.get("password") or "")
        if path == "/admin/setup":
            if load_auth():
                return self.send_json({"error": "already configured"}, 409)
            token = str(data.get("token") or "")
            if not ADMIN_TOKEN or not hmac.compare_digest(token, ADMIN_TOKEN):
                return self.send_json({"error": "令牌不正确"}, 401)
            if not username or len(password) < 8:
                return self.send_json({"error": "用户名必填，密码至少 8 位"}, 400)
            salt = os.urandom(16)
            save_accounts([{"username": username, "salt": salt.hex(),
                            "hash": _pw_hash(password, salt),
                            "created_at": int(time.time())}])
        else:  # login
            accounts = load_accounts()
            if not accounts:
                return self.send_json({"error": "尚未设置管理员账号"}, 409)
            acct = next((a for a in accounts
                         if hmac.compare_digest(username, a.get("username", ""))),
                        None)
            ok_pw = bool(acct) and hmac.compare_digest(
                _pw_hash(password, bytes.fromhex(acct["salt"])), acct["hash"])
            if not ok_pw:
                time.sleep(1)
                return self.send_json({"error": "用户名或密码不正确"}, 401)
        cookie = (f"ipa_admin={make_session(username)}; Path=/; "
                  f"Max-Age={7*86400}; HttpOnly; SameSite=Lax; Secure")
        return self.send_json({"status": "ok"}, extra={"Set-Cookie": cookie})

    def admin_login_page(self):
        configured = bool(load_auth())
        title = "管理员登录" if configured else "设置管理员账号"
        token_field = "" if configured else (
            '<input id="token" placeholder="管理员令牌" '
            'autocomplete="off">')
        endpoint = "/admin/login" if configured else "/admin/setup"
        body = f"""<div class="login-wrap"><div class="login-card">
<span class="login-badge"><i></i>ADMIN CONSOLE</span>
<h1>{title}</h1>
<p class="sub">{'输入账号密码进入后台管理' if configured else '首次使用：创建管理员账号（需令牌验证）'}</p>
<form id="auth-form">
<label>USERNAME</label>
<input id="username" placeholder="用户名" autocomplete="username">
<label>PASSWORD</label>
<input id="password" type="password" placeholder="密码（至少 8 位）"
 autocomplete="{'current-password' if configured else 'new-password'}">
{'<label>ADMIN TOKEN</label>' + token_field if not configured else ''}
{('<div class="cf-turnstile" data-sitekey="' + TURNSTILE_SITEKEY +
  '" data-theme="dark" style="margin:12px 0;display:flex;justify-content:center"></div>'
  '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>')
  if TURNSTILE_SITEKEY else ''}
<button class="login-btn" type="submit">{'登 录' if configured else '创建账号并登录'}</button>
</form><p id="msg" class="login-msg"></p>
<div class="login-foot">IPA SOURCE · SECURE ACCESS</div>
</div></div>
<script>
document.getElementById('auth-form').onsubmit=async e=>{{
 e.preventDefault();
 const body={{username:username.value.trim(),password:password.value}};
 const tk=document.getElementById('token'); if(tk)body.token=tk.value.trim();
 const ts=document.querySelector('[name=cf-turnstile-response]');
 if(ts)body.turnstile=ts.value;
 const r=await fetch('{endpoint}',{{method:'POST',
  headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});
 if(r.ok)location.href='/admin';
 else msg.textContent=(await r.json()).error||'失败';}};
</script>"""
        self.send_bytes(page(title, body, splash=False, chrome=False))

    def admin(self, qs):
        if not self.is_admin(qs):
            return self.admin_login_page()
        super_js = "true" if self.is_super(qs) else "false"
        body = f"""<script>const IS_SUPER={super_js};</script>""" + """<style>
/* compact admin layout */
main{padding-top:14px}
.sect{margin:18px 0 10px}.sect h2{font-size:17px}
/* homepage stats bar is display:none site-wide; admin tiles must show */
#ov-stats{display:grid!important;gap:8px!important;margin:10px 0 0!important;
grid-template-columns:repeat(auto-fit,minmax(104px,1fr))!important;
background:none!important;border:none!important;box-shadow:none!important;padding:0!important}
#ov-stats .stat{background:var(--card)!important;border:1px solid var(--line)!important;
padding:8px 10px!important;border-radius:12px!important;font-size:11.5px}
#ov-stats .stat+.stat{border-left:1px solid var(--line)!important}
#ov-stats .stat b{font-size:16px!important}
.srccard::after{display:none!important}
.srccard{padding:12px 14px;border-radius:14px}
.srccard h3{font-size:14.5px;margin-bottom:4px}
.meta{font-size:12px;line-height:1.55}
.drop{padding:22px 16px;border-radius:14px;font-size:13.5px}
#admin-search{flex-direction:row;max-width:none}
#admin-search input{padding:10px 13px;font-size:14.5px;border-radius:12px}
#admin-search .btn{width:auto;padding:10px 18px;font-size:14px;border-radius:12px}
.btn.small{padding:6px 12px;font-size:13px}
.admin-foot{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:14px}
.admin-foot .srccard{margin-top:0}
.foot-links{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
.foot-links a{display:inline-block;padding:7px 13px;border-radius:999px;font-size:13px;
font-weight:600;color:#9c2f22;background:rgba(255,255,255,.65);
border:1px solid rgba(181,56,42,.3)}
.cat-row{display:flex;align-items:center;gap:9px;font-size:12.5px;padding:3px 0}
.cat-row .cn{width:64px;flex:none;color:#4a3f30;font-weight:600}
.cat-row .bar{flex:1;height:6px;border-radius:99px;overflow:hidden;background:rgba(181,56,42,.14)}
.cat-row .bar i{display:block;height:100%;border-radius:99px;
background:linear-gradient(90deg,#c65a4a,#b5382a)}
.cat-row b{color:#9c2f22;flex:none;min-width:44px;text-align:right}
.admin-sign{text-align:center;color:#6b5d49;font-size:12.5px;font-weight:600;
margin:18px 0 4px;line-height:1.9}
@media(max-width:640px){.admin-foot{grid-template-columns:1fr}}
@media(max-width:640px){
 #ov-stats{grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:7px!important}
 #ov-stats .stat{padding:7px 8px!important}#ov-stats .stat b{font-size:15px!important}
 main{padding:12px 12px 48px}
}
</style><div class="sect" style="margin-top:4px"><h2>🛠 后台管理</h2>
<span class="meta"><button class="btn ghost" id="logout">退出登录</button></span></div>
<div class="stats" id="ov-stats"></div>
<div class="srccard" style="margin-top:10px"><h3>同步进度</h3>
<div id="sync-box" class="meta">读取中…</div></div>
<div class="srccard" id="accounts-panel" style="margin-top:10px"><h3>👤 管理员账号</h3><div id="accounts-box" class="meta">读取中…</div>
<div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
<input id="acct-user" autocomplete="off" placeholder="新账号用户名" style="flex:1;min-width:130px;padding:8px 11px;border-radius:10px;font-size:13.5px;border:1px solid rgba(181,56,42,.25)">
<input id="acct-pw" type="password" autocomplete="new-password" placeholder="密码（至少8位）" style="flex:1;min-width:130px;padding:8px 11px;border-radius:10px;font-size:13.5px;border:1px solid rgba(181,56,42,.25)">
<button class="btn small" onclick="addAccount()">添加账号</button></div></div>
<div class="srccard msg-card" style="margin-top:10px;position:relative">
<span id="msg-dot" style="position:absolute;top:14px;right:16px;color:#2e9e5b;font-size:15px;visibility:hidden">●</span>
<h3 style="cursor:pointer" title="点击展开私信" onclick="const b=document.getElementById('messages-box');
b.style.display=b.style.display==='none'?'block':'none';
document.getElementById('msg-arrow').textContent=b.style.display==='none'?'▸':'▾';
if(b.style.display!=='none')fetch('/admin/messages/mark-read',{method:'POST',
headers:{'Content-Type':'application/json'},body:'{}'}).then(()=>{
const dt=document.getElementById('msg-dot');if(dt){dt.style.background='#22c55e';
dt.style.setProperty('--dot-ring','rgba(34,197,94,.18)');}})">💬 私信
<span id="msg-arrow">▸</span></h3>
<div id="messages-box" class="meta" style="display:none">读取中…</div></div>
<div class="srccard" style="margin-top:10px;padding:12px 14px"><h3 style="font-size:14.5px;margin-bottom:6px">🛰️ 数据中心</h3>
<div id="storage-box" class="meta">读取中…</div>
<div id="vps-box" class="meta" style="margin-top:8px">VPS 读取中…</div></div>
<div class="srccard" id="probe-panel" style="margin-top:10px;padding:12px 14px"><h3 style="font-size:14.5px;margin-bottom:6px">👁️ 访问探针</h3>
<div id="probe-box" class="meta">读取中…</div></div>
<div class="drop" id="drop" style="margin-top:10px">拖放 .ipa 到这里上传，或点击选择
<input type="file" id="file" accept=".ipa,.tipa" hidden></div>
<p id="msg" class="meta"></p>
<div class="sect"><h2>已抓取 IPA</h2><span class="meta" id="app-count"></span></div>
<form class="search" id="admin-search"><input id="q" placeholder="搜索应用名 / Bundle ID">
<button class="btn" type="submit">搜索</button></form>
<div id="app-list" style="margin-top:10px"></div>
<div class="admin-foot">
<div class="srccard"><h3>📊 分类分布</h3>
<div id="cat-box" class="meta">读取中…</div></div>
<div class="srccard"><h3>🧭 快捷入口</h3>
<div class="foot-links">
<a href="https://ipa.example.com/" target="_blank" rel="noopener">🏠 前台首页</a>
<a href="https://ipa.example.com/sources" target="_blank" rel="noopener">📂 分类源</a>
<a href="https://ipa.example.com/source.json" target="_blank" rel="noopener">🔗 全部订阅源</a>
</div>
<div class="meta">同步频道：@iOS_TrollStore · @ae86_ios · @huamidev<br>
新帖实时监听 + 每 6 小时复查 · 超过 600 MB / 18+ / AI / 游戏不抓取</div></div>
</div>
<div class="admin-sign">🎋 应用源 AppHub · 后台管理<br>
<span style="font-weight:500">本站仅供学习交流 · 内容来自网络，如有侵权请联系删除</span></div>
<dialog id="edit-dlg" style="border:none;border-radius:22px;padding:22px;
max-width:min(92vw,460px);background:linear-gradient(160deg,#f8f3e9,#efe7d6);
box-shadow:0 24px 60px rgba(156,47,34,.35)">
<h3 style="margin:0 0 14px">编辑应用</h3>
<form class="search" id="edit-form" style="flex-direction:column">
<input id="e-name" placeholder="名称">
<select id="e-cat" style="padding:13px 16px;border-radius:16px;font-size:15px;
border:1px solid rgba(181,56,42,.4);background:rgba(255,255,255,.85)"></select>
<textarea id="e-desc" rows="4" placeholder="简介"
style="padding:13px 16px;border-radius:16px;font-size:15px;
border:1px solid rgba(181,56,42,.4);background:rgba(255,255,255,.85)"></textarea>
<div class="row"><button class="btn" type="submit">保存</button>
<button class="btn ghost" type="button" id="e-cancel">取消</button>
<button class="btn ghost" type="button" id="e-uncache">清缓存</button>
<button class="btn danger" type="button" id="e-delete">删除</button></div>
</form></dialog>
<script>
const $=id=>document.getElementById(id);
const esc=t=>String(t??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=n=>{n=+n||0;const u=['B','KB','MB','GB'];let i=0;
while(n>=1024&&i<3){n/=1024;i++;}return (i?n.toFixed(1):n)+' '+u[i];};
const post=async(url,body)=>{const r=await fetch(url,{method:'POST',
headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
if(!r.ok)throw new Error((await r.json()).error||r.status);return r.json();};
let CATS=[],editId=null;
async function loadAccounts(){try{
 const d=await (await fetch('/admin/accounts',{method:'POST',
  headers:{'Content-Type':'application/json'},body:'{}'})).json();
 $('accounts-box').innerHTML=(d.accounts||[]).map(a=>
  `<div style="display:flex;justify-content:space-between;align-items:center;
   padding:6px 0;border-bottom:1px solid rgba(181,56,42,.08)">
   <span>👤 <b>${esc(a.username)}</b> · ${a.role||''}</span><span>
   <button class="mini" onclick="changePw('${esc(a.username)}')">改密码</button>
   ${a.username==='Admin'?'<span style="color:#b5382a;font-weight:700">总管理</span>'
    :`<button class="mini" onclick="delAccount('${esc(a.username)}')">删除</button>`}
   </span></div>`).join('')||'暂无账号';}catch(e){}}
async function acctPost(path,body){const r=await fetch(path,{method:'POST',
 headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const d=await r.json().catch(()=>({}));
 if(!r.ok)alert(d.error||'操作失败');loadAccounts();}
async function addAccount(){const u=$('acct-user').value.trim(),p=$('acct-pw').value;
 if(!u||p.length<8){alert('用户名必填，密码至少 8 位');return;}
 await acctPost('/admin/accounts/add',{username:u,password:p});
 $('acct-user').value='';$('acct-pw').value='';}
async function delAccount(u){if(!confirm('删除管理员账号 '+u+'？'))return;
 await acctPost('/admin/accounts/delete',{username:u});}
async function changePw(u){const p=prompt('为 '+u+' 设置新密码（至少8位）');
 if(!p)return;await acctPost('/admin/accounts/password',{username:u,password:p});}
async function loadMessages(){try{
 const d=await (await fetch('/admin/messages',{method:'POST',
  headers:{'Content-Type':'application/json'},body:'{}'})).json();
 const unreadN=(d.messages||[]).filter(m=>!m.is_read).length;const unread=unreadN>0;
 const dot=document.getElementById('msg-dot');
 if(dot){dot.style.visibility='visible';dot.style.background=unread?'#e0392b':'#22c55e';dot.style.setProperty('--dot-ring',unread?'rgba(224,57,43,.2)':'rgba(34,197,94,.18)');}
 $('messages-box').innerHTML=(d.messages||[]).map(m=>
  `<div style="padding:8px 0;border-bottom:1px solid rgba(181,56,42,.1)">
   ${m.is_read?'':'<span style="color:#c74334">●</span> '}<b>${esc(m.name||'访客')}</b>
   <span style="opacity:.65">${new Date(m.ts*1000).toLocaleString()}</span>
   ${m.contact?`<span>· ${esc(m.contact)}</span>`:''}<br>${esc(m.body)}
   ${m.reply?`<div style="margin-top:5px;color:#9c2f22">↩️ ${esc(m.reply)}</div>`:''}
   <div style="margin-top:6px"><button class="mini" onclick="replyMsg(${m.id})">回复</button>
   <button class="mini" onclick="delMsg(${m.id})">删除</button></div></div>`).join('')
  ||'暂无私信';
}catch(e){}}
async function replyMsg(id){const r=prompt('回复内容');if(!r)return;
 await fetch('/admin/messages/reply',{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify({id,reply:r})});
 loadMessages();}
async function delMsg(id){if(!confirm('删除这条私信？'))return;
 await fetch('/admin/messages/delete',{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
 loadMessages();}
async function overview(){
 const d=await (await fetch('/admin/overview')).json();CATS=d.all_categories;
 try{const p=await (await fetch('/admin/probe')).json();
 const dev=ua=>/iPhone|iPad/.test(ua)?'📱 iOS':/Android/.test(ua)?'📱 Android':
 /Macintosh/.test(ua)?'💻 Mac':/Windows/.test(ua)?'💻 Windows':'🖥️ 其他';
 document.getElementById('probe-box').innerHTML=
 (p.alerts&&p.alerts.length?`<div style="background:#fde8e4;border:1px solid #e5735f;
 color:#9c2f22;border-radius:12px;padding:10px 14px;margin-bottom:10px;font-weight:600">
 🚨 流量异常警报<br>${p.alerts.join('<br>')}</div>`:'')+
 `<div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-bottom:12px">
  <div style="text-align:center;padding:7px 4px;border-radius:10px;background:rgba(255,255,255,.55)">
   <b style="font-size:16px;color:#b5382a">${p.today.pv}</b><div>今日 PV · UV ${p.today.uv}</div></div>
  <div style="text-align:center;padding:7px 4px;border-radius:10px;background:rgba(255,255,255,.55)">
   <b style="font-size:16px;color:#b5382a">${p.week.pv}</b><div>近7天 PV · UV ${p.week.uv}</div></div>
  <div style="text-align:center;padding:7px 4px;border-radius:10px;background:rgba(255,255,255,.55)">
   <b style="font-size:16px;color:#b5382a">${p.total.pv}</b><div>累计 PV · UV ${p.total.uv}</div></div></div>`+
 (p.banned&&p.banned.length?`<div style="margin-bottom:12px;font-size:12.5px;line-height:1.9">
 <b>已封禁 IP</b><br>`+
  p.banned.map(x=>`🚫 ${x.ip} <button class="mini" onclick="unbanIp('${x.ip}')">解封</button>`)
  .join('<br>')+`</div>`:'')+
 (p.recent.length?`<div style="font-size:12.5px;line-height:1.9"><b>最近5分钟访问</b><br>`+
  p.recent.map(r=>`${new Date(r.ts*1000).toLocaleTimeString('zh-CN',{hour12:false})}
   ${dev(r.ua||'')} ${r.ip} ${r.path==='/'?'首页':r.path}
   ${IS_SUPER?`<button class="mini" onclick="banIp('${r.ip}')">封禁</button>`:''}`).join('<br>')+`</div>`:'<div style="font-size:12.5px"><b>最近5分钟访问</b><br>暂无访问</div>')+
 (p.downloads_log&&p.downloads_log.length?`<div style="margin-top:12px;font-size:12.5px;line-height:1.9">
 <b>下载日志</b><br>`+
  p.downloads_log.map(r=>`${new Date(r.ts*1000).toLocaleString('zh-CN',{hour12:false})}
   ${r.ip}${r.geo?'（'+r.geo+'）':''} 下载了 <b>${esc(r.app_name||'')}</b>
   ${IS_SUPER?`<button class="mini" onclick="banIp('${r.ip}')">封禁</button>`:''}`).join('<br>')+`</div>`
  :'<div style="margin-top:12px">暂无下载记录</div>');
 }catch(e){}
 $('ov-stats').innerHTML=`
 <div class="stat"><b>${d.apps}</b>已索引应用</div>
 <div class="stat"><b>${d.cached_count}</b>已缓存 ${fmt(d.cached_size)} / ${fmt(d.cache_budget)}</div>
 <div class="stat"><b>${d.downloads}</b>累计下载</div>
 <div class="stat"><b>${fmt(d.disk_free)}</b>服务器剩余空间</div>
 <div class="stat"><b>${d.queue_pending}</b>等待拉取队列</div>`;
 const sy=d.sync||{};
 if(sy.total){const pct=Math.min(100,Math.round(sy.done/sy.total*100));
  $('sync-box').innerHTML=`<div style="height:12px;border-radius:99px;overflow:hidden;
  background:rgba(255,255,255,.7);border:1px solid rgba(181,56,42,.3)">
  <div style="height:100%;width:${pct}%;border-radius:99px;
  background:linear-gradient(90deg,#c65a4a,#b5382a)"></div></div>
  <p>${sy.state||''} · ${sy.done}/${sy.total}（${pct}%）`+
  (sy.current?` · 正在处理 ${esc(sy.current)}`:'')+
  (sy.reported_at?` · 更新于 ${new Date(sy.reported_at*1000).toLocaleTimeString()}`:'')+'</p>';
 }else $('sync-box').textContent='同步端尚未上报进度（重启同步后自动上报）';
 const st=d.storage||{};
 const pct=(a,b)=>b?Math.min(100,a/b*100):0;
 const line=(label,val,p)=>`<div style="display:flex;align-items:center;gap:10px;
 font-size:12.5px;padding:3px 0">
 <span style="width:74px;color:#7a6f5f;flex:none">${label}</span>
 <div style="flex:1;height:5px;border-radius:99px;overflow:hidden;
 background:rgba(181,56,42,.14)">
 <div style="height:100%;width:${p}%;border-radius:99px;
 background:linear-gradient(90deg,#c65a4a,#b5382a)"></div></div>
 <b style="color:#9c2f22;flex:none">${val}</b></div>`;
 $('storage-box').innerHTML=
 line('📦 IPA 缓存',`${st.files?.count||0} 包 · ${fmt(st.files?.size)}/${fmt(d.cache_budget)}`,
   pct(st.files?.size||0,d.cache_budget))
 +line('💿 磁盘剩余',`${fmt(st.disk_free)}/${fmt(st.disk_total)}`,
   pct(st.disk_used||0,st.disk_total||1))
 +`<div style="font-size:11.5px;color:#8a7d68;margin-top:6px">
 📍 VPS <code>${esc(st.root||'')}</code> · 数据库 ${fmt(st.db?.size)} ·
 图标 ${st.icons?.count||0} 个 · 未缓存 IPA 在 Telegram 按需拉取</div>`;
 const cats=d.categories||[];const cmax=Math.max(1,...cats.map(c=>c.n));
 $('cat-box').innerHTML=cats.length?cats.map(c=>
  `<div class="cat-row"><span class="cn">${esc(c.category||'其他')}</span>
   <span class="bar"><i style="width:${Math.round(c.n/cmax*100)}%"></i></span>
   <b>${c.n} 个</b></div>`).join('')
  :'<div class="empty" style="padding:14px 0">暂无数据</div>';
}
let _appsExpanded=false;
function renderAdminApps(){
 const apps=window._apps||[];
 const box=$('app-list');
 const cols=Math.max(1,Math.floor(((box.clientWidth||320)+10)/68));
 const limit=_appsExpanded?apps.length:cols*3;
 const item=a=>`<a href="javascript:void(0)" onclick="edit(${a.id})"
 title="${esc(a.name)} ${esc(a.version||'')}"
 style="display:flex;flex-direction:column;align-items:center;gap:4px;width:58px">
 ${a.icon_url?`<img src="${a.icon_url}" alt="${esc(a.name)}"
 style="width:50px;height:50px;border-radius:13px;object-fit:cover;
 box-shadow:0 8px 20px rgba(156,47,34,.22)">`
 :`<div style="width:50px;height:50px;border-radius:13px;display:flex;
 align-items:center;justify-content:center;font-size:24px;font-weight:700;
 color:#fff;background:linear-gradient(145deg,#c65a4a,#b5382a)">${esc((a.name||'?')[0].toUpperCase())}</div>`}
 <span style="font-size:11.5px;color:#7a6f5f;font-weight:600">${fmt(a.size)}</span>
 </a>`;
 box.innerHTML=apps.length?
  '<div style="display:flex;flex-wrap:wrap;gap:10px">'
  +apps.slice(0,limit).map(item).join('')+'</div>'
  +(apps.length>cols*3?
   `<div style="text-align:center;margin-top:14px">
    <button class="btn ghost" onclick="_appsExpanded=!_appsExpanded;renderAdminApps()">
    ${_appsExpanded?'收起 ▲':'展开全部 '+apps.length+' 个 ▼'}</button></div>`:'')
  :'<div class="empty">暂无应用</div>';
}
async function loadApps(q=''){
 // API caps per_page at 100; page through so every fetched app shows
 let apps=[],total=0,page=1;
 while(true){
  const d=await (await fetch('/api/apps?per_page=100&sort=new&page='+page
   +'&q='+encodeURIComponent(q))).json();
  total=d.total;apps=apps.concat(d.apps||[]);
  if(apps.length>=total||!(d.apps||[]).length)break;
  page++;
 }
 $('app-count').textContent=`共 ${total} 个 · 新到旧`;
 window._apps=apps;
 _appsExpanded=false;
 renderAdminApps();

}
window.edit=id=>{const a=window._apps.find(x=>x.id===id);editId=id;
 $('e-name').value=a.name||'';$('e-desc').value=a.description||'';
 $('e-cat').innerHTML=CATS.map(c=>
  `<option ${c===a.category?'selected':''}>${c}</option>`).join('');
 $('edit-dlg').showModal();};
$('e-cancel').onclick=()=>$('edit-dlg').close();
$('e-uncache').onclick=async()=>{await post('/admin/uncache/'+editId);
 $('edit-dlg').close();$('msg').textContent='缓存已清除';overview();};
$('e-delete').onclick=async()=>{
 const a=window._apps.find(x=>x.id===editId);
 if(!confirm('确定删除「'+(a?a.name:'')+'」？'))return;
 await post('/admin/delete/'+editId);$('edit-dlg').close();
 overview();loadApps($('q').value);};
$('edit-form').onsubmit=async e=>{e.preventDefault();
 await post('/admin/update/'+editId,{name:$('e-name').value,
 category:$('e-cat').value,description:$('e-desc').value});
 $('edit-dlg').close();$('msg').textContent='已保存';loadApps($('q').value);};
window.uncache=async id=>{await post('/admin/uncache/'+id);
 $('msg').textContent='缓存已清除';overview();loadApps($('q').value);};
window.del=async(id,name)=>{if(!confirm('确定删除「'+name+'」？'))return;
 await post('/admin/delete/'+id);overview();loadApps($('q').value);};
$('admin-search').onsubmit=e=>{e.preventDefault();loadApps($('q').value.trim());};
$('logout').onclick=async()=>{await post('/admin/logout');location.href='/admin';};
const drop=$('drop'),file=$('file');
drop.onclick=()=>file.click();
drop.ondragover=e=>{e.preventDefault();drop.style.borderColor='#b5382a';};
drop.ondrop=e=>{e.preventDefault();upload(e.dataTransfer.files[0]);};
file.onchange=()=>upload(file.files[0]);
async function upload(f){if(!f)return;$('msg').textContent='上传中 '+f.name+' …';
 const r=await fetch('/admin/upload/'+encodeURIComponent(f.name),
 {method:'PUT',body:f});
 $('msg').textContent=f.name+': '+(await r.text());
 overview();loadApps();loadAccounts();scrollTo(0,0);}
overview();loadApps();loadMessages();if(IS_SUPER)loadAccounts();else{$('accounts-panel').style.display='none';$('probe-panel').style.display='none';}setInterval(overview,15000);setInterval(loadMessages,30000);
</script>"""
        self.send_bytes(page("后台管理", body, splash=False, chrome=False))


def main():
    init_db()
    with db() as c:
        for r in c.execute("SELECT * FROM apps WHERE category IS NULL OR category=''").fetchall():
            c.execute("UPDATE apps SET category=? WHERE id=?",
                      (classify(r["name"], r["filename"], r["description"],
                                r["bundle_id"]), r["id"]))
    threading.Thread(target=inbox_watcher, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"{SITE_NAME} listening on {HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
