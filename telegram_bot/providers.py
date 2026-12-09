"""
=========================================================================
providers.py — محرّك المزوّدين الديناميكي.

يقرأ إعدادات أي سيرفر من servers_store (التي يضبطها المشرف من البوت) وينفّذ:

    GET /api/proxy/s/<server_id>/categories
    GET /api/proxy/s/<server_id>/channels?cat=ID
    GET /api/proxy/s/<server_id>/stream?id=CHANNEL&cat=ID

لا يوجد أي سيرفر أو مفتاح مكتوب في هذا الملف — كل شيء من قاعدة البوت.
المفاتيح تبقى على السيرفر، والتطبيق يستلم فقط: الاسم، الشعار، ومسار التشغيل.
=========================================================================
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import time
from urllib.parse import urlparse

import requests
from aiohttp import web

import servers_store
import dramalive

logger = logging.getLogger("A2TV.providers")

DEFAULT_TIMEOUT = 20
_CACHE = {}
_CACHE_TTL = 45          # ثانية: كاش قصير لتخفيف الحمل على مزوّديهم


# ---------------------------------------------------------------------------
# محرّك دراما لايف الأصلي (AES + بصمة جهاز + سلسلة streams/redirect)
# ---------------------------------------------------------------------------

def engine_of(server):
    """اسم المحرّك: من config.engine أو من نوع السيرفر."""
    cfg = (server or {}).get("config") or {}
    name = str(cfg.get("engine") or (server or {}).get("preset") or "").strip().lower()
    if name in ("dramalive", "drama", "drama_live", "dramalivetv"):
        return "dramalive"
    return name


def is_dramalive(server):
    return engine_of(server) == "dramalive"


def dramalive_client(server):
    """يبني عميل دراما لايف من إعدادات السيرفر (بدون أي مفتاح داخل التطبيق)."""
    return dramalive.DramaLiveClient((server or {}).get("config") or {})


# ---------------------------------------------------------------------------
# أدوات
# ---------------------------------------------------------------------------

def _tmpl(text, mapping):
    """استبدال {var} بدون استخدام str.format (حتى لا تنكسر الروابط بأقواس)."""
    out = str(text or "")
    for k, v in mapping.items():
        out = out.replace("{" + k + "}", str(v))
    return out


def _dig(obj, path, default=None):
    """قراءة مسار مثل data.items.0.name أو data[0].name."""
    if path is None or str(path).strip() == "":
        return obj
    cur = obj
    parts = str(path).replace("[", ".").replace("]", "").split(".")
    for part in parts:
        if part == "":
            continue
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return default
        elif isinstance(cur, dict):
            if part not in cur:
                return default
            cur = cur[part]
        else:
            return default
    return cur if cur is not None else default


def _first(obj, *keys):
    for k in keys:
        if not k:
            continue
        v = _dig(obj, k) if "." in str(k) else (obj.get(k) if isinstance(obj, dict) else None)
        if isinstance(v, (str, int, float)) and str(v).strip():
            return str(v).strip()
    return ""


def _bytes_from(value, encoding):
    v = str(value or "").strip()
    if not v:
        return b""
    if encoding == "base64":
        try:
            return base64.b64decode(v + "=" * (-len(v) % 4))
        except Exception:
            return b""
    if encoding == "utf8":
        return v.encode("utf-8")
    try:
        return bytes.fromhex(v)
    except Exception:
        return v.encode("utf-8", "ignore")


def _clean_stream_url(raw):
    """تنظيف روابط البث كما تأتي من المزوّدين (بادئات، urlvplayer:// ...)."""
    if not raw:
        return ""
    url = str(raw).strip()
    mark = url.find("<F>")
    if mark >= 0:
        url = url[mark + 3:]
    if url.startswith("urlvplayer://"):
        url = url[13:]
    if url.startswith("urlplayer://"):
        url = url[11:]
    m = re.search(r"https?://[^\s\"'<>]+", url)
    return m.group(0) if m else ""


def _decode(raw, cfg):
    """يفكّ استجابة المزوّد حسب إعداد crypto في السيرفر."""
    if raw is None:
        return ""
    text = raw.strip()
    crypto = cfg.get("crypto") or {}
    mode = str(crypto.get("mode") or "none").lower()

    if mode in ("", "none", "plain"):
        return text

    if mode == "base64":
        try:
            return base64.b64decode(text + "=" * (-len(text) % 4)).decode("utf-8", "ignore")
        except Exception:
            return text

    if mode in ("aes", "aes-cbc", "aes-cbc-b64", "aes-256-cbc"):
        try:
            from Crypto.Cipher import AES
            from Crypto.Util.Padding import unpad
        except Exception:
            logger.error("pycryptodome غير مثبّت")
            return ""

        data_b64 = text
        iv_b64 = ""
        split_mark = crypto.get("iv_split")
        prefix = crypto.get("prefix") or ""
        if prefix and data_b64.startswith(prefix):
            data_b64 = data_b64[len(prefix):]
        if split_mark and split_mark in data_b64:
            data_b64, iv_b64 = data_b64.split(split_mark, 1)

        encoding = str(crypto.get("encoding") or "hex").lower()
        key = _bytes_from(crypto.get("key"), encoding)
        if iv_b64:
            try:
                iv = base64.b64decode(iv_b64 + "=" * (-len(iv_b64) % 4))
            except Exception:
                iv = _bytes_from(iv_b64, encoding)
        else:
            iv = _bytes_from(crypto.get("iv"), encoding)

        if len(key) not in (16, 24, 32) or len(iv) != 16:
            logger.warning("مفتاح/IV غير صالح لهذا السيرفر")
            return ""

        try:
            payload = base64.b64decode(data_b64 + "=" * (-len(data_b64) % 4))
            cipher = AES.new(key, AES.MODE_CBC, iv)
            return unpad(cipher.decrypt(payload), AES.block_size).decode("utf-8", "ignore")
        except Exception as exc:
            logger.warning("فك التشفير فشل: %s", exc)
            return ""

    return text


def _now_values(auth):
    """قيم الطابع الزمني والـ nonce — تُستخدم في المسار والتوقيع معًا."""
    ts = str(int(time.time() * 1000)) if str((auth or {}).get("ts_unit")) == "ms" else str(int(time.time()))
    nonce = "%x" % (int(time.time() * 1000) % 0xFFFFFFFFFFFF)
    return ts, nonce


def _sign(cfg, method, path, query, body, ts=None, nonce=None):
    """يبني الهيدرز حسب إعداد auth في السيرفر. يرجع dict."""
    auth = cfg.get("auth") or {}
    mode = str(auth.get("mode") or "none").lower()
    headers = {}
    if mode == "header":
        name = str(auth.get("header") or "").strip()
        value = str(auth.get("value") or "").strip()
        if name and value:
            headers[name] = value
        return headers

    if mode != "hmac":
        return headers

    secret = str(auth.get("secret") or "")
    if not secret:
        return headers

    default_ts, default_nonce = _now_values(auth)
    ts = ts or default_ts
    nonce = nonce or default_nonce
    signed_path = path + (("?" + query) if (query and auth.get("sign_query")) else "")

    mapping = {
        "method": method.upper(),
        "path": path,
        "query": query,
        "ts": ts,
        "nonce": nonce,
        "body": body or "",
        "signed_path": signed_path,
    }
    data = _tmpl(auth.get("template") or "{method}{path}{ts}{body}", mapping)

    algo = str(auth.get("algo") or "sha256").lower()
    digest = getattr(hashlib, algo, hashlib.sha256)
    key_bytes = _bytes_from(secret, str(auth.get("encoding") or "utf8").lower())
    sig = hmac.new(key_bytes, data.encode("utf-8"), digest).hexdigest()
    if str(auth.get("encoding")) == "base64":
        sig = base64.b64encode(bytes.fromhex(sig)).decode()

    value = _tmpl(auth.get("value_template") or "{sig}", {"sig": sig, "ts": ts, "nonce": nonce})
    header_name = str(auth.get("header") or "X-Signature").strip()
    if header_name:
        headers[header_name] = value
    if auth.get("ts_header"):
        headers[str(auth["ts_header"])] = ts
    if auth.get("nonce_header"):
        headers[str(auth["nonce_header"])] = nonce
    return headers


def _build_request(server, action, cat="", cid="", page="1"):
    cfg = server.get("config") or {}
    base = str(cfg.get("base_url") or "").rstrip("/")
    spec = cfg.get(action) or {}

    auth = cfg.get("auth") or {}
    ts, nonce = _now_values(auth)
    mapping = {"cat": cat, "id": cid, "page": page, "server_id": server.get("id", ""),
               "ts": ts, "nonce": nonce, "token": ts}
    path_tpl = str(spec.get("path") or "")
    path = _tmpl(path_tpl, mapping)

    method = str(spec.get("method") or "GET").upper()
    body = _tmpl(spec.get("body") or "", mapping)

    query = ""
    base_url = base
    if path:
        if path.startswith("http://") or path.startswith("https://"):
            base_url = path
        elif "?" in path:
            base_url = base + path.split("?", 1)[0]
            query = path.split("?", 1)[1]
        else:
            base_url = base + (path if path.startswith("/") else "/" + path)

    headers = dict(cfg.get("headers") or {})
    mode = str(auth.get("sign_path_mode") or "full").lower()
    if mode == "relative":
        sign_path = path.split("?", 1)[0] or "/"
    elif mode == "full_url":
        sign_path = base_url
    else:
        # افتراضيًا: المسار الكامل كما يُرسل فعلًا (بدون الدومين)
        parsed = urlparse(base_url)
        sign_path = parsed.path or "/"
        if mode == "full_query" and query:
            sign_path = sign_path + "?" + query
    headers.update(_sign(cfg, method, sign_path, query, body, ts=ts, nonce=nonce))
    if body and "content-type" not in {k.lower() for k in headers}:
        headers["Content-Type"] = "application/json"
    return method, base_url, query, body, headers


def _fetch(server, action, cat="", cid="", page="1"):
    """ينفّذ الطلب ويرجع النص المفكوك (أو None)."""
    method, url, query, body, headers = _build_request(server, action, cat, cid, page)
    if not url:
        return None
    if query:
        url = url + ("&" if "?" in url else "?") + query
    try:
        resp = requests.request(
            method,
            url,
            params=None,
            data=body.encode("utf-8") if body and method != "GET" else None,
            headers=headers,
            timeout=DEFAULT_TIMEOUT,
            verify=False,
        )
        if resp.status_code not in (200, 201, 202):
            logger.warning("[%s] %s -> HTTP %s", server.get("id"), action, resp.status_code)
            return None
        return _decode(resp.text, server.get("config") or {})
    except Exception as exc:
        logger.warning("[%s] %s fetch failed: %s", server.get("id"), action, exc)
        return None


# ---------------------------------------------------------------------------
# تحويل الاستجابة إلى عناصر موحّدة
# ---------------------------------------------------------------------------

def _mapping(cfg):
    j = cfg.get("json") or {}
    return {
        "items": j.get("items") or "",
        "id": j.get("id") or "id",
        "name": j.get("name") or "name",
        "logo": j.get("logo") or "logo",
        "source": j.get("source") or "url",
        "group": j.get("group") or "",
        "quality": j.get("quality") or "quality",
        "stream_url": j.get("stream_url") or "",
    }


def _as_list(node):
    if isinstance(node, list):
        return node
    if isinstance(node, dict):
        for key in ("data", "items", "channels", "list", "results", "topics", "categories", "live"):
            if isinstance(node.get(key), list):
                return node[key]
        for v in node.values():
            if isinstance(v, list):
                return v
    return []


def _parse_m3u(text):
    """يحلّل بلايليست M3U إلى عناصر."""
    out = []
    if not text or "#EXTM3U" not in text.upper():
        return out
    pending = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.upper().startswith("#EXTINF"):
            name = line.split(",", 1)[1].strip() if "," in line else ""
            logo = ""
            group = ""
            m = re.search(r'tvg-logo="([^"]*)"', line, re.I)
            if m:
                logo = m.group(1)
            m = re.search(r'group-title="([^"]*)"', line, re.I)
            if m:
                group = m.group(1)
            pending = {"name": name, "logo": logo, "group": group}
        elif line.startswith("#"):
            continue
        else:
            if line.startswith("http") or line.startswith("rtsp"):
                item = dict(pending)
                item["url"] = line
                item.setdefault("name", "قناة")
                out.append(item)
            pending = {}
    return out


def _normalize(items, cfg, server):
    mapping = _mapping(cfg)
    out = []
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        cid = _first(it, mapping["id"], "id", "channel_id", "stream_id", "slug")
        name = _first(it, mapping["name"], "name", "title", "channel_name")
        logo = _first(it, mapping["logo"], "logo", "poster", "image", "icon", "thumb")
        source = _clean_stream_url(_first(it, mapping["source"], "url", "source", "stream", "link"))
        quality = _first(it, mapping["quality"], "quality", "resolution") or "HD"
        group = _first(it, mapping["group"], "group", "category", "category_name", "topic")
        if not cid:
            cid = str(idx + 1)
        out.append({
            "id": cid,
            "name": name or ("قناة " + str(idx + 1)),
            "logo": logo,
            "quality": quality,
            "group": group,
            "_source": source,
        })
    return out


def _cache_key(server, action, cat):
    return "%s|%s|%s" % (server.get("id"), action, cat)


def _cached(key):
    hit = _CACHE.get(key)
    if not hit:
        return None
    ts, data = hit
    if time.time() - ts > _CACHE_TTL:
        return None
    return data


def _store(key, data):
    _CACHE[key] = (time.time(), data)
    if len(_CACHE) > 400:
        oldest = sorted(_CACHE.items(), key=lambda kv: kv[1][0])[:100]
        for k, _ in oldest:
            _CACHE.pop(k, None)


def clear_cache(server_id=None):
    if not server_id:
        _CACHE.clear()
        return
    for k in [k for k in _CACHE if k.startswith(str(server_id) + "|")]:
        _CACHE.pop(k, None)


# ---------------------------------------------------------------------------
# واجهات عالية المستوى (تُستخدم من البوت والإدارة أيضًا)
# ---------------------------------------------------------------------------

def fetch_categories(server):
    cfg = server.get("config") or {}
    if str(server.get("preset")) == "m3u":
        return []
    key = _cache_key(server, "categories", "")
    cached = _cached(key)
    if cached is not None:
        return cached

    if is_dramalive(server):
        try:
            topics = dramalive_client(server).topics()
        except Exception as exc:
            logger.warning("[%s] dramalive topics failed: %s", server.get("id"), exc)
            return []
        out = [{"id": t["id"], "name": t["name"], "logo": t.get("logo", "")} for t in topics]
        _store(key, out)
        return out

    text = _fetch(server, "categories")
    if not text:
        return []
    try:
        node = json.loads(text)
    except Exception:
        return []
    items_path = (cfg.get("json") or {}).get("items") or ""
    items = _as_list(_dig(node, items_path, node) if items_path else node)
    out = []
    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            continue
        cid = _first(it, "id", "category_id", "cat", "topicId", "slug") or str(idx + 1)
        name = _first(it, "name", "title", "category_name", "topic") or ("قسم " + str(idx + 1))
        out.append({"id": cid, "name": name})
    _store(key, out)
    return out


def fetch_channels(server, cat=""):
    cfg = server.get("config") or {}
    key = _cache_key(server, "channels", cat)
    cached = _cached(key)
    if cached is not None:
        return cached

    if is_dramalive(server):
        try:
            items = dramalive_client(server).channels(cat)
        except Exception as exc:
            logger.warning("[%s] dramalive channels(%s) failed: %s", server.get("id"), cat, exc)
            return []
        out = []
        for c in items:
            out.append({
                "id": c["id"],
                "name": c["name"],
                "logo": c.get("logo", ""),
                "quality": "HD",
                "group": c.get("group", cat),
                "_source": "",
            })
        _store(key, out)
        return out

    text = _fetch(server, "channels", cat=cat)
    if not text:
        return []

    if str(server.get("preset")) == "m3u" or "#EXTM3U" in text[:200].upper():
        items = _parse_m3u(text)
        out = []
        for idx, it in enumerate(items):
            out.append({
                "id": "m3u_" + str(idx + 1),
                "name": it.get("name", "قناة"),
                "logo": it.get("logo", ""),
                "quality": "HD",
                "group": it.get("group", ""),
                "_source": it.get("url", ""),
            })
        _store(key, out)
        return out

    try:
        node = json.loads(text)
    except Exception:
        return []
    mapping = _mapping(cfg)
    items = _as_list(_dig(node, mapping["items"], node) if mapping["items"] else node)
    out = _normalize(items, cfg, server)
    _store(key, out)
    return out


def resolve_stream(server, cid, cat=""):
    """يرجع رابط البث الحقيقي للقناة (يُحسب لحظيًا حتى لا تنتهي صلاحيته)."""
    cfg = server.get("config") or {}

    if is_dramalive(server):
        client = dramalive_client(server)
        try:
            return client.play(cid).get("url", "")
        except dramalive.ChannelUnavailable as exc:
            logger.info("[%s] قناة %s غير متاحة: %s", server.get("id"), cid, exc)
            return ""
        except Exception as exc:
            logger.warning("[%s] dramalive play(%s) failed: %s", server.get("id"), cid, exc)
            return ""

    if str(cfg.get("play")) == "direct":
        for ch in fetch_channels(server, cat):
            if str(ch.get("id")) == str(cid):
                return ch.get("_source", "")
        return ""

    text = _fetch(server, "stream", cat=cat, cid=cid)
    if not text:
        return ""

    if "#EXTM3U" in text[:200].upper():
        m = re.search(r"https?://[^\s\"'<>]+", text)
        return m.group(0) if m else ""

    try:
        node = json.loads(text)
    except Exception:
        return _clean_stream_url(text)

    mapping = _mapping(cfg)
    if mapping["stream_url"]:
        direct = _clean_stream_url(_dig(node, mapping["stream_url"]))
        if direct:
            return direct

    direct = _clean_stream_url(_first(node, "url", "source", "stream", "link", "playUrl", "m3u8"))
    if direct:
        return direct

    items = _as_list(_dig(node, mapping["items"], node) if mapping["items"] else node)
    for it in items:
        if not isinstance(it, dict):
            continue
        item_id = _first(it, mapping["id"], "id", "channel_id", "stream_id")
        if str(item_id) == str(cid):
            return _clean_stream_url(_first(it, mapping["source"], "url", "source", "stream", "link"))
    for it in items:
        if isinstance(it, dict):
            direct = _clean_stream_url(_first(it, mapping["source"], "url", "source", "stream", "link"))
            if direct:
                return direct
    return ""


# ---------------------------------------------------------------------------
# نقاط النهاية للتطبيق
# ---------------------------------------------------------------------------

def _server_or_404(server_id):
    server = servers_store.get_server(server_id)
    if not server:
        return None, web.json_response({"status": "error", "message": "السيرفر غير موجود"}, status=404)
    if not server.get("enabled", True):
        return None, web.json_response({"status": "error", "message": "السيرفر معطّل"}, status=403)
    return server, None


def _public_base():
    try:
        from config import PUBLIC_URL
        return str(PUBLIC_URL or "").rstrip("/")
    except Exception:
        return ""


async def handle_categories(request):
    server, err = _server_or_404(request.match_info.get("sid", ""))
    if err:
        return err
    loop = request.app.loop
    cats = await loop.run_in_executor(None, fetch_categories, server)
    return web.json_response(
        {"status": "success", "server": server.get("id"), "count": len(cats), "categories": cats},
        dumps=lambda o: json.dumps(o, ensure_ascii=False),
    )


async def handle_channels(request):
    server, err = _server_or_404(request.match_info.get("sid", ""))
    if err:
        return err
    cat = (request.query.get("cat") or "").strip()
    loop = request.app.loop
    items = await loop.run_in_executor(None, fetch_channels, server, cat)
    base = _public_base()
    play_mode = str((server.get("config") or {}).get("play") or "proxy")

    channels = []
    for ch in items:
        entry = {
            "id": ch.get("id", ""),
            "name": ch.get("name", ""),
            "logo": ch.get("logo", ""),
            "quality": ch.get("quality", "HD"),
            "group": ch.get("group", ""),
            "cat": cat,
        }
        if play_mode == "direct" and ch.get("_source"):
            entry["url"] = ch["_source"]
        else:
            entry["play"] = "/api/proxy/s/%s/stream?id=%s&cat=%s" % (
                server.get("id"), requests.utils.quote(str(ch.get("id", ""))), requests.utils.quote(cat))
            entry["url"] = base + entry["play"]
        channels.append(entry)

    return web.json_response(
        {"status": "success", "server": server.get("id"), "count": len(channels), "channels": channels},
        dumps=lambda o: json.dumps(o, ensure_ascii=False),
    )


async def handle_stream(request):
    server, err = _server_or_404(request.match_info.get("sid", ""))
    if err:
        return err
    cid = (request.query.get("id") or "").strip()
    cat = (request.query.get("cat") or "").strip()
    if not cid:
        return web.json_response({"status": "error", "message": "id مطلوب"}, status=400)

    loop = request.app.loop
    url = await loop.run_in_executor(None, resolve_stream, server, cid, cat)
    if not url:
        return web.json_response({"status": "error", "message": "القناة غير متاحة حاليًا"}, status=404)
    raise web.HTTPFound(url)


def test_server(server):
    """اختبار سريع: يجلب الأقسام أو القنوات ويرجع تقريرًا."""
    categories = fetch_categories(server)
    channels = fetch_channels(server, categories[0]["id"] if categories else "")
    return {
        "ok": bool(categories or channels),
        "categories": len(categories),
        "channels": len(channels),
        "sample": channels[0]["name"] if channels else "",
    }


def _section_id(server):
    return server.get("section_id") or server.get("id")


def _section_channel_list(server):
    """قنوات القسم المخزّنة حاليًا في sections.json."""
    import sections_store
    sec = sections_store.get_section(_section_id(server)) or {}
    chans = sec.get("channels")
    return list(chans) if isinstance(chans, list) else []


def _build_entries(server, collected):
    """يحوّل قنوات المزوّد إلى عناصر جاهزة للتخزين في القسم."""
    base = _public_base()
    play_mode = str((server.get("config") or {}).get("play") or "proxy")
    out = []
    for ch in collected:
        if play_mode == "direct" and ch.get("_source"):
            url = ch["_source"]
        else:
            url = "%s/api/proxy/s/%s/stream?id=%s&cat=%s" % (
                base, server.get("id"), requests.utils.quote(str(ch.get("id", ""))),
                requests.utils.quote(str(ch.get("cat", ""))))
        out.append({
            "id": str(ch.get("id", "")),
            "name": ch.get("name", ""),
            "logo": ch.get("logo", ""),
            "url": url,
            "quality": ch.get("quality", "HD"),
            "group": ch.get("group", ""),
            "cat": str(ch.get("cat", "")),
        })
    return out


def _merge_into_section(server, entries):
    """
    دمج القنوات داخل قسم السيرفر (بدون حذف الموجود).
    يرجع (المضاف, الإجمالي).
    """
    import sections_store
    existing = _section_channel_list(server)
    index = {str(c.get("id", "")): i for i, c in enumerate(existing)}
    added = 0
    for e in entries:
        key = str(e.get("id", ""))
        if key in index:
            cur = dict(existing[index[key]])
            cur.update({k: v for k, v in e.items() if v not in ("", None)})
            existing[index[key]] = cur
        else:
            index[key] = len(existing)
            existing.append(e)
            added += 1

    sections_store.upsert_section({
        "id": _section_id(server),
        "name": server.get("name"),
        "icon": server.get("icon") or "tv",
        "order": server.get("order", 50),
        "banner": server.get("banner", ""),
        "server_id": server.get("id"),
        "dynamic": True,
        "hidden": not server.get("enabled", True),
        "channels": existing,
    })
    clear_cache(server.get("id"))
    return added, len(existing)


def import_topic(server, topic_id, topic_name="", limit=15000):
    """
    يسحب قنوات موضوع واحد (مثل «مباريات مباشرة» أو «مصر») ويضيفها لقسم السيرفر.
    يرجع dict: {"topic","fetched","added","total"}.
    """
    items = fetch_channels(server, topic_id)
    collected = []
    for ch in items[:limit]:
        ch = dict(ch)
        ch["cat"] = topic_id
        ch["group"] = ch.get("group") or topic_name or topic_id
        collected.append(ch)
    added, total = _merge_into_section(server, _build_entries(server, collected))
    return {"topic": topic_id, "fetched": len(collected), "added": added, "total": total}


def import_into_section(server, limit=12000, topic_ids=None, progress=None):
    """
    يسحب قنوات السيرفر ويحفظها داخل قسمه في sections.json
    (نسخة احتياطية تعمل حتى لو تعطّل الوسيط لحظيًا).

    topic_ids: قائمة مواضيع محددة (لدراما لايف) — None = كل المواضيع.
    progress: دالة اختيارية (index, total, topic) للتقارير.
    """
    cats = fetch_categories(server)
    if topic_ids:
        wanted = {str(x) for x in topic_ids}
        cats = [c for c in cats if str(c.get("id")) in wanted]

    collected = []
    seen = set()

    if cats:
        for i, c in enumerate(cats):
            if progress:
                try:
                    progress(i, len(cats), c)
                except Exception:
                    pass
            for ch in fetch_channels(server, c["id"]):
                if ch["id"] in seen:
                    continue
                seen.add(ch["id"])
                ch = dict(ch)
                ch["cat"] = c["id"]
                ch["group"] = ch.get("group") or c.get("name", "")
                collected.append(ch)
                if len(collected) >= limit:
                    break
            if len(collected) >= limit:
                break
    else:
        collected = fetch_channels(server, "")

    added, total = _merge_into_section(server, _build_entries(server, collected[:limit]))
    return total


def clear_section_channels(server):
    """يفرّغ قنوات قسم السيرفر (مع الإبقاء على القسم نفسه)."""
    import sections_store
    sec = sections_store.get_section(_section_id(server)) or {}
    removed = len(sec.get("channels") or [])
    sections_store.upsert_section({
        "id": _section_id(server),
        "name": server.get("name"),
        "icon": server.get("icon") or "tv",
        "order": server.get("order", 50),
        "banner": server.get("banner", ""),
        "server_id": server.get("id"),
        "dynamic": True,
        "hidden": not server.get("enabled", True),
        "channels": [],
    })
    clear_cache(server.get("id"))
    return removed


def section_channel_count(server):
    return len(_section_channel_list(server))


def register_routes(app):
    app.router.add_get("/api/proxy/s/{sid}/categories", handle_categories)
    app.router.add_get("/api/proxy/s/{sid}/channels", handle_channels)
    app.router.add_get("/api/proxy/s/{sid}/stream", handle_stream)
