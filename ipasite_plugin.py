"""ipasite - sync IPA files from Telegram channels to https://ipa.example.com

- Watches the configured channels for new .ipa/.tipa documents.
- Backfills history since SINCE (metadata first: only the newest file per
  app-name group is downloaded, so old versions are never fetched).
- The site keeps one entry per bundle_id (latest version only, old deleted),
  so duplicates/older uploads are discarded server-side too.
- Command: ,ipasite status | sync
"""

import asyncio
import base64
import json
import plistlib
import zipfile
import re
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from pyrogram import filters
from pyrogram.errors import FloodWait, UserAlreadyParticipant
from pyrogram.handlers import MessageHandler

from pagermaid.dependence import scheduler
from pagermaid.listener import listener
from pagermaid.services import bot

CHANNELS = ["iOS_TrollStore", "ae86_ios", "huamidev"]
SINCE = datetime(2026, 10, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
CACHE_BUDGET_BYTES = 10 * 1024 ** 3   # keep newest packages cached up to this
MAX_FILE_BYTES = 600 * 1024 * 1024  # >600MB discarded

BASE = Path(__file__).resolve().parents[3] / "ipa-site"
# Admin API base: local override file (not in public source) so sync can use
# the admin host directly instead of the Cloudflare-proxied public domain,
# which rejects python-urllib requests (CF error 1010) and 404s admin GETs.
_site_override = BASE / "site-url.txt"
SITE = (_site_override.read_text("utf-8").strip().rstrip("/")
        if _site_override.exists() else "https://ipa.example.com")
TOKEN_FILE = BASE / "admin-token.txt"
STATE_FILE = BASE / "sync-state.json"
LOG_FILE = BASE / "sync.log"
TMP_DIR = BASE / "tmp-sync"
TMP_DIR.mkdir(parents=True, exist_ok=True)

_lock = asyncio.Lock()
_priority = []          # new channel posts: processed before backfill
_queue_fail = {}        # app_id -> (fail_count, retry_after_ts)
_backfilling = False
_large_queue_ok = False  # large queue items only when sync idle
_state = {"done": {}, "last_scan": None, "stats": {}}
if STATE_FILE.exists():
    try:
        _state.update(json.loads(STATE_FILE.read_text("utf-8")))
    except Exception:
        pass


def log(msg):
    line = f"[{datetime.now(ZoneInfo('Asia/Shanghai')):%Y-%m-%d %H:%M:%S}] {msg}"
    print(f"[ipasite] {msg}", flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def save_state():
    try:
        STATE_FILE.write_text(json.dumps(_state, ensure_ascii=False), "utf-8")
    except Exception as e:
        log(f"save state failed: {e}")


def token():
    return TOKEN_FILE.read_text("utf-8").strip()


def site_stats():
    req = urllib.request.Request(
        f"{SITE}/admin/stats", headers={"X-Admin-Token": token()})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def parse_ipa(path):
    """Extract metadata + icon from a downloaded IPA (then package is deleted)."""
    try:
        zf = zipfile.ZipFile(path)
    except Exception:
        return None
    info_name = None
    for n in zf.namelist():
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
    icon_b64 = ""
    candidates = [n for n in zf.namelist()
                  if n.startswith(app_dir + "/") and n.lower().endswith(".png")
                  and "appicon" in n.rsplit("/", 1)[-1].lower()]
    if candidates:
        best = max(candidates, key=lambda n: zf.getinfo(n).file_size)
        try:
            icon_b64 = base64.b64encode(zf.read(best)).decode()
        except Exception:
            pass
    return {
        "name": info.get("CFBundleDisplayName") or info.get("CFBundleName") or path.stem,
        "bundle_id": info.get("CFBundleIdentifier") or "",
        "version": str(info.get("CFBundleShortVersionString") or ""),
        "build": str(info.get("CFBundleVersion") or ""),
        "min_os": str(info.get("MinimumOSVersion") or ""),
        "icon_base64": icon_b64,
    }


def register_app(meta, filename, size, source, description, channel, message_id, uid):
    payload = dict(meta)
    payload.update({"filename": filename, "size": size, "source": source,
                    "description": (description or "")[:1500],
                    "tg_channel": channel, "tg_message_id": message_id,
                    "file_unique_id": uid})
    req = urllib.request.Request(
        f"{SITE}/admin/register",
        data=json.dumps(payload).encode(),
        headers={"X-Admin-Token": token(), "Content-Type": "application/json",
                 "Connection": "close"},
        method="POST")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2)


def upload_cache(path, app_id):
    """Blocking PUT of a package into the site cache; run in a thread."""
    headers = {"X-Admin-Token": token(),
               "Content-Type": "application/octet-stream",
               "Content-Length": str(path.stat().st_size)}
    req = urllib.request.Request(f"{SITE}/admin/cache/{app_id}",
                                 data=open(path, "rb"), headers=headers,
                                 method="PUT")
    with urllib.request.urlopen(req, timeout=3600) as r:
        return json.loads(r.read())


def disk_ok():
    try:
        req = urllib.request.Request(f"{SITE}/admin/overview",
                                     headers={"X-Admin-Token": token()})
        with urllib.request.urlopen(req, timeout=20) as r:
            free = json.load(r).get("disk_free", 0)
        if free < 5 * 1024 ** 3:
            log(f"disk free {free/1073741824:.1f}GB < 5GB, pausing fetch")
            return False
    except Exception as e:
        log(f"disk check failed: {e}")
    return True


def fetch_queue():
    req = urllib.request.Request(f"{SITE}/admin/queue",
                                 headers={"X-Admin-Token": token()})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read()).get("queue", [])


def is_ipa(doc):
    name = (getattr(doc, "file_name", None) or "").lower()
    return name.endswith((".ipa", ".tipa"))


# Games are not collected (owner decision 2026-12-14): skip before download.
GAME_KEYWORDS = ["游戏", "王者荣耀", "原神", "和平精英", "暗黑", "台球",
                 "传奇", "手游", "街机", "gba模拟器", "nds模拟器",
                 "psp模拟器", "游戏模拟器"]


def is_game(filename="", caption="", name=""):
    text = f"{name} {filename}".lower()
    if any(k in text for k in GAME_KEYWORDS):
        return True
    if re.search(r"(?<![a-z])game(?![a-z])", text):
        return True
    return "#游戏" in (caption or "")


def group_key(filename):
    """App-name key from a filename: drop version numbers and separators."""
    name = re.sub(r"\.(ipa|tipa)$", "", filename.lower())
    name = re.sub(r"\[.*?\]", "", name)
    name = re.sub(r"\(.*?\)", "", name)
    name = re.sub(r"(arm64e?|iphoneos|trollstore|巨魔|破解|增强版?|去广告|解锁|会员)",
                  "", name)
    name = re.sub(r"[\d._\-+~ ]+", "", name)
    return name or filename.lower()


async def ensure_joined(username):
    try:
        chat = await bot.get_chat(username)
    except FloodWait as e:
        await asyncio.sleep(e.value + 1)
        chat = await bot.get_chat(username)
    try:
        await bot.get_chat_member(chat.id, "me")
    except Exception:
        try:
            await bot.join_chat(username)
            log(f"joined @{username}")
        except UserAlreadyParticipant:
            pass
        except Exception as e:
            log(f"join @{username} failed: {e}")
    return chat


async def process_message(message, channel_title=""):
    """Download, parse metadata, register index entry, cache if budget allows.

    The package itself is not stored permanently: the site keeps metadata +
    Telegram reference, and re-fetches on demand (LRU cache on the VPS).
    """
    doc = message.document
    if not doc or not is_ipa(doc):
        return "skip"
    uid = doc.file_unique_id
    if uid in _state["done"]:
        return "done-before"
    if doc.file_size and doc.file_size > MAX_FILE_BYTES:
        _state["done"][uid] = "too-large"
        save_state()
        return "too-large"
    filename = doc.file_name or f"{uid}.ipa"
    if is_game(filename, message.caption or ""):
        log(f"blocked (game): {filename}")
        _state["done"][uid] = "blocked-game"
        save_state()
        return "blocked-game"
    tmp = TMP_DIR / f"{uid}-{filename}"
    try:
        if not disk_ok():
            return "disk"
        log(f"fetching {filename} ({(doc.file_size or 0) / 1048576:.1f} MB)")
        await message.download(file_name=str(tmp))
        meta = await asyncio.to_thread(parse_ipa, tmp)
        if not meta or not meta["bundle_id"]:
            log(f"parse failed {filename}")
            _state["done"][uid] = "invalid"
            save_state()
            return "invalid"
        _hay = f"{meta['name']} {filename} {message.caption or ''}"
        if is_game(filename, message.caption or "", meta["name"]):
            log(f"blocked (game): {filename}")
            _state["done"][uid] = "blocked-game"
            save_state()
            return "blocked-game"
        if re.search(r"18\+|成人|色情|涩图|porn|adult|AI聊天|AIChat|ChatGPT|大模型|AI助手|AI写作|AI绘画|AI女友|INSAV|insav|ios151",
                     _hay, re.I):
            log(f"blocked (18+/AI): {filename}")
            _state["done"][uid] = "blocked"
            save_state()
            return "blocked"
        channel = getattr(message.chat, "username", "") or ""
        source = f"@{channel}/{message.id}" if channel else channel_title
        result = await asyncio.to_thread(
            register_app, meta, filename, tmp.stat().st_size, source,
            message.caption or "", channel, message.id, uid)
        status = result.get("status", "?")
        log(f"indexed {meta['name']} {meta['version']} ({meta['bundle_id']}) -> {status}")
        if status == "added":
            try:
                stats = await asyncio.to_thread(site_stats)
                if tmp.stat().st_size < 100 * 1024 * 1024 and stats.get("cached_size", 0) + tmp.stat().st_size <= CACHE_BUDGET_BYTES:
                    await asyncio.to_thread(upload_cache, tmp, result["id"])
                    log(f"cached {filename} on site")
            except Exception as e:
                log(f"cache upload skipped: {e}")
        _state["done"][uid] = status
        save_state()
        return status
    except FloodWait as e:
        log(f"flood wait {e.value}s")
        await asyncio.sleep(e.value + 1)
        return "flood"
    except Exception as e:
        log(f"process {filename} failed: {e}")
        traceback.print_exc()
        return "error"
    finally:
        tmp.unlink(missing_ok=True)


async def drain_priority():
    while _priority:
        message, title = _priority.pop(0)
        log(f"priority: new post {getattr(message.document, 'file_name', '')}")
        await process_message(message, title)


async def serve_queue(_locked=False):
    """Fetch packages users requested on the site and fill the cache."""
    try:
        queue = await asyncio.to_thread(fetch_queue)
    except Exception:
        return
    queue.sort(key=lambda i: i.get("size") or 0)
    for item in queue:
        if not _large_queue_ok and (item.get("size") or 0) >= 100 * 1024 * 1024:
            continue  # large downloads wait until small tools are up
        _fc, _retry = _queue_fail.get(item["id"], (0, 0))
        if time.time() < _retry:
            continue
        if _locked:
            await _serve_queue_item(item)
            continue
        if _lock.locked():
            return
        async with _lock:
            await _serve_queue_item(item)


async def _serve_queue_item(item):
    if True:
        try:
            log(f"queue: fetching app {item['id']} {item['filename']}")
            message = await bot.get_messages(item["tg_channel"],
                                             item["tg_message_id"])
            doc = message.document if message else None
            if not doc:
                return
            if doc.file_size and doc.file_size > MAX_FILE_BYTES:
                log(f"queue item {item['id']} skipped: >600MB")
                return
            tmp = TMP_DIR / f"queue-{item['id']}-{item['filename']}"
            try:
                await message.download(file_name=str(tmp))
                await asyncio.to_thread(upload_cache, tmp, item["id"])
                log(f"queue: cached app {item['id']}")
            finally:
                tmp.unlink(missing_ok=True)
            _queue_fail.pop(item["id"], None)
        except Exception as e:
            _fc, _ = _queue_fail.get(item["id"], (0, 0))
            _fc += 1
            _wait = min(1800, 120 * (2 ** _fc))
            _queue_fail[item["id"]] = (_fc, time.time() + _wait)
            log(f"queue item {item['id']} failed ({_fc}x, retry in {_wait}s): {e}")


def report_status(state, done, total, current=""):
    try:
        body = json.dumps({"state": state, "done": done, "total": total,
                           "current": current}).encode()
        req = urllib.request.Request(
            f"{SITE}/admin/sync-status", data=body, method="POST",
            headers={"X-Admin-Token": token(),
                     "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15).read()
    except Exception:
        pass


async def scan_and_sync(reason="manual"):
    if _lock.locked():
        log("sync already running, skip")
        return
    async with _lock:
        log(f"sync start ({reason}), since {SINCE:%Y-%m-%d}")
        candidates = {}   # group_key -> (date, chat_id, message_id, title)
        seen_uids = set()
        total_found = 0
        for username in CHANNELS:
            try:
                chat = await ensure_joined(username)
            except Exception as e:
                log(f"@{username} resolve failed: {e}")
                continue
            found = 0
            try:
                async for message in bot.get_chat_history(chat.id):
                    date = message.date
                    if date is None:
                        continue
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=timezone.utc)
                    if date < SINCE:
                        break
                    doc = message.document
                    if not doc or not is_ipa(doc):
                        continue
                    if doc.file_size and doc.file_size > MAX_FILE_BYTES:
                        continue
                    if is_game(doc.file_name or "", message.caption or ""):
                        continue
                    if doc.file_unique_id in seen_uids:
                        continue
                    seen_uids.add(doc.file_unique_id)
                    found += 1
                    key = group_key(doc.file_name or "")
                    prev = candidates.get(key)
                    if prev is None or date > prev[0]:
                        candidates[key] = (date, chat.id, message.id,
                                           chat.title or username,
                                           doc.file_size or 0, doc.file_name or '',
                                           doc.file_unique_id)
            except FloodWait as e:
                log(f"@{username} flood wait {e.value}s during scan")
                await asyncio.sleep(e.value + 1)
            except Exception as e:
                log(f"@{username} scan failed: {e}")
            total_found += found
            log(f"@{username}: {found} IPA since {SINCE:%Y-%m-%d}")
        # <100MB first (newest among them), then larger newest-first
        todo = sorted(candidates.values(),
                      key=lambda x: (1 if (x[4] or 0) >= 100 * 1024 * 1024 else 0,
                                     -x[0].timestamp()))
        _state["last_scan"] = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
        _state["stats"] = {"found": total_found, "groups": len(todo)}
        save_state()
        total_bytes = sum(x[4] for x in todo)
        log(f"scan done: {total_found} IPA, {len(todo)} app groups, "
            f"candidate total {total_bytes / 1073741824:.1f} GB")
        if (BASE / "sync-paused").exists():
            log("sync-paused flag present: scan only, no downloads")
            return
        # Skip groups already processed in earlier runs: after a restart the
        # loop otherwise re-walks hundreds of done groups (1s sleep + status
        # report each) before reaching anything new.
        pending = [x for x in todo if x[6] not in _state["done"]]
        done = len(todo) - len(pending)
        log(f"resume: {done} groups already done, {len(pending)} pending")
        await asyncio.to_thread(report_status, "同步中", done, len(todo))
        global _backfilling
        _backfilling = True
        for _date, chat_id, message_id, title, _size, _fname, _uid in pending:
            await drain_priority()
            try:
                message = await bot.get_messages(chat_id, message_id)
                if message and not getattr(message, "empty", False):
                    await process_message(message, title)
                    done += 1
            except FloodWait as e:
                await asyncio.sleep(e.value + 1)
            except Exception as e:
                log(f"fetch {chat_id}/{message_id} failed: {e}")
            await asyncio.to_thread(report_status, "同步中", done,
                                    len(todo), _fname)
            await serve_queue(_locked=True)
            await asyncio.sleep(1)
        _backfilling = False
        global _large_queue_ok
        _large_queue_ok = True
        await drain_priority()
        await serve_queue(_locked=True)
        await asyncio.to_thread(report_status, "同步完成", done, len(todo))
        log(f"sync finished: processed {done}/{len(todo)} groups")


async def on_new_message(_client, message):
    if message.date and message.date.replace(
            tzinfo=timezone.utc) < SINCE.astimezone(timezone.utc):
        return
    _priority.append((message, ""))
    log(f"priority queued: {getattr(message.document, 'file_name', '')}")
    if not _lock.locked():
        async def _run():
            async with _lock:
                await drain_priority()
        asyncio.create_task(_run())


bot.add_handler(
    MessageHandler(on_new_message,
                   filters.chat(CHANNELS) & filters.document),
    group=10,
)


@listener(command="ipasite", description="IPA 站同步状态/手动同步",
          parameters="[status|sync]")
async def ipasite_command(message):
    arg = (message.parameter or ["status"])[0] if message.parameter else "status"
    if arg == "sync":
        await message.edit("IPA 同步已启动，进度看网站或日志。")
        asyncio.create_task(scan_and_sync("command"))
        return
    try:
        stats = await asyncio.to_thread(site_stats)
        text = (f"IPA 站：{stats['count']} 个应用，"
                f"{stats['total_size'] / 1073741824:.2f} GB\n"
                f"上次扫描：{_state.get('last_scan') or '无'}\n"
                f"已处理文件：{len(_state['done'])}")
    except Exception as e:
        text = f"查询失败：{e}"
    await message.edit(text)


@scheduler.scheduled_job(
    "date",
    run_date=datetime.now(ZoneInfo("Asia/Shanghai")) + timedelta(seconds=30),
    id="ipasite_startup",
)
async def ipasite_startup():
    await scan_and_sync("startup")


@scheduler.scheduled_job("cron", hour="*/6", minute=17, id="ipasite_rescan")
async def ipasite_rescan():
    await scan_and_sync("periodic")


@scheduler.scheduled_job("cron", second="*/30", id="ipasite_queue")
async def ipasite_queue():
    await serve_queue()
