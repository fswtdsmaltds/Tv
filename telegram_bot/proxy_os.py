"""
=========================================================================
proxy_os.py — وسيط مزوّد البث (os/main.php) على السيرفر.

الفكرة: التطبيق لا يعرف المفتاح ولا رأس الـ id ولا عنوان المزوّد.
كل ما يعرفه هو سيرفرك: /api/proxy/os/...

- GET /api/proxy/os/categories        → قائمة الأقسام (إن توفّرت)
- GET /api/proxy/os/channels?cat=ID   → قنوات القسم (اسم، شعار، معرّف فقط)
- GET /api/proxy/os/stream?id=&cat=   → 302 إلى رابط البث الحقيقي
=========================================================================
"""
import base64
import json
import logging

import requests
from aiohttp import web

logger = logging.getLogger(__name__)

# ------- إعدادات المزوّد (سرّية: تبقى على السيرفر فقط) -------
OS_BASE = "https://4if16snmumghp0i4cj4f82c2uhsxh55ptay3rsk03zl9vznzwg.sa050.shop/api/v6.2"
OS_HEADER_ID = "c0fc0d759097ebae"
OS_KEY_HEX = "4E5C6D1A8B3FE8137A3B9DF26A9C4DE195267B8E6F6C0B4E1C3AE1D27F2B4E6F"
OS_IV_HEX = "A9C21F8D7E6B4A9DB12E4F9D5C1A7B8E"
OS_UA = "Mozilla/5.0 (Android 15; Mobile; rv:145.0) Gecko/145.0 Firefox/145.0"
TIMEOUT = 20


def _decrypt(raw: str) -> str:
    """فك AES-256-CBC (نفس منطق main.php)."""
    try:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad
    except Exception:  # pragma: no cover
        logger.error("pycryptodome غير مثبّت — أضِفه إلى requirements.txt")
        return ""
    try:
        key = bytes.fromhex(OS_KEY_HEX)
        iv = bytes.fromhex(OS_IV_HEX)
        data = base64.b64decode(raw.strip())
        cipher = AES.new(key, AES.MODE_CBC, iv)
        return unpad(cipher.decrypt(data), AES.block_size).decode("utf-8", "ignore")
    except Exception as exc:
        logger.warning("decrypt failed: %s", exc)
        return ""


def _fetch(path: str):
    url = f"{OS_BASE}{path}"
    try:
        resp = requests.get(
            url,
            headers={"id": OS_HEADER_ID, "user-agent": OS_UA, "accept": "*/*"},
            timeout=TIMEOUT,
            verify=False,
        )
        if resp.status_code != 200 or not resp.text:
            return None
        return _decrypt(resp.text)
    except Exception as exc:
        logger.warning("provider fetch failed %s: %s", url, exc)
        return None


def _first(obj, *keys):
    for k in keys:
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _clean_source(raw: str) -> str:
    if not raw:
        return ""
    url = raw
    if "<F>" in url:
        url = url.split("<F>")[-1]
    if url.startswith("urlvplayer://"):
        url = url[13:]
    import re
    m = re.search(r"https?://[^\s\"']+", url)
    return m.group(0) if m else ""


def _items_of(payload: str):
    try:
        root = json.loads(payload)
    except Exception:
        return []
    data = root.get("data") if isinstance(root, dict) else None
    items = None
    if isinstance(data, dict):
        items = data.get("items")
    if items is None and isinstance(root, dict):
        items = root.get("items")
    if isinstance(data, list):
        items = data
    return items or []


# ---------------------------------------------------------------- handlers

async def handle_os_categories(request):
    """أقسام المزوّد إن وُجدت نقطة تدعمها، وإلا قائمة فارغة."""
    loop = request.app.loop
    for path in ("/categories", "/genres", "/home"):
        payload = await loop.run_in_executor(None, _fetch, path)
        if not payload:
            continue
        try:
            root = json.loads(payload)
        except Exception:
            continue
        data = root.get("data") if isinstance(root, dict) else None
        arr = None
        if isinstance(data, dict):
            arr = data.get("categories") or data.get("genres")
        if arr is None and isinstance(root, dict):
            arr = root.get("categories") or root.get("genres")
        if not arr:
            continue
        out = []
        for c in arr:
            cid = _first(c, "id", "category_id", "slug")
            name = _first(c, "name", "title", "category_name")
            if cid and name:
                out.append({"id": cid, "name": name})
        if out:
            return web.json_response({"status": "success", "categories": out}, dumps=lambda o: json.dumps(o, ensure_ascii=False))
    return web.json_response({"status": "success", "categories": []}, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def handle_os_channels(request):
    cat = (request.query.get("cat") or "").strip()
    if not cat:
        return web.json_response({"status": "error", "message": "cat مطلوب"}, status=400)

    loop = request.app.loop
    payload = await loop.run_in_executor(None, _fetch, f"/category/{cat}?page=1")
    if not payload:
        return web.json_response({"status": "error", "message": "تعذر جلب القسم"}, status=502)

    items = _items_of(payload)
    channels = []
    for i, it in enumerate(items):
        cid = _first(it, "id", "channel_id", "stream_id") or f"{cat}-{i}"
        name = _first(it, "name", "title", "channel_name") or f"قناة {i + 1}"
        logo = _first(it, "poster", "logo", "image", "icon", "thumb")
        source = _clean_source(_first(it, "source", "url", "stream", "link"))
        if not source:
            continue
        channels.append({
            "id": cid,
            "name": name,
            "logo": logo,
            "cat": cat,
            # لا نرسل رابط البث للتطبيق — فقط مسار الوسيط
            "play": f"/api/proxy/os/stream?id={cid}&cat={cat}",
        })

    return web.json_response(
        {"status": "success", "count": len(channels), "channels": channels},
        dumps=lambda o: json.dumps(o, ensure_ascii=False),
    )


async def handle_os_stream(request):
    """إعادة توجيه 302 إلى رابط البث الحقيقي — المفتاح يبقى على السيرفر."""
    cid = (request.query.get("id") or "").strip()
    cat = (request.query.get("cat") or "").strip()
    if not cid or not cat:
        return web.json_response({"status": "error", "message": "id و cat مطلوبان"}, status=400)

    loop = request.app.loop
    payload = await loop.run_in_executor(None, _fetch, f"/category/{cat}?page=1")
    if not payload:
        return web.json_response({"status": "error", "message": "تعذر جلب القسم"}, status=502)

    for it in _items_of(payload):
        item_id = _first(it, "id", "channel_id", "stream_id")
        if item_id == cid:
            url = _clean_source(_first(it, "source", "url", "stream", "link"))
            if url:
                raise web.HTTPFound(url)
            break

    return web.json_response({"status": "error", "message": "القناة غير متاحة"}, status=404)


def register_routes(app):
    app.router.add_get("/api/proxy/os/categories", handle_os_categories)
    app.router.add_get("/api/proxy/os/channels", handle_os_channels)
    app.router.add_get("/api/proxy/os/stream", handle_os_stream)
