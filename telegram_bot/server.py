"""
Async REST API Backend for A2 TV App.
Powered by aiohttp.web with CORS support and JSON endpoints.
"""

import os
import sys
import asyncio
import time
import json
import hmac
import hashlib
from aiohttp import web
from config import API_HOST, API_PORT, APP_PACKAGE, CURRENT_APP_VERSION_CODE, SECRET_KEY
from database import db
import proxy_os
import sections_store
import servers_store
import providers
import admin_tokens

# Salt & Expected Cert Hash for API Signature Validation
API_SECRET_SALT = "AhmadTV-SecureGuard-Salt-2026-v2#Alpha"
EXPECTED_SHA256 = "a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc"

# CORS Middleware to allow requests from Android WebView
@web.middleware
async def cors_middleware(request, handler):
    if request.method == "OPTIONS":
        response = web.Response(status=200)
    else:
        try:
            response = await handler(request)
        except web.HTTPException as ex:
            response = ex
        except Exception as e:
            response = web.json_response({
                "status": "error",
                "message": str(e)
            }, status=500)

    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Requested-With, X-Admin-Key, X-App-Signature, X-App-Timestamp, X-App-Nonce, X-App-Pkg"
    return response

DEFAULT_MAINTENANCE_MSG = "التطبيق تحت الصيانة حالياً، نعمل على تحسين تجربتك. يرجى المحاولة لاحقاً"

# Endpoints that are always open and NEVER blocked by maintenance
PROTECTED_ENDPOINTS = set()

@web.middleware
async def maintenance_middleware(request, handler):
    # Public API endpoints (/api/categories, /api/channels, /api/app-config) are always accessible
    return await handler(request)

@web.middleware
async def security_signature_middleware(request, handler):
    path = request.path
    if request.method == "OPTIONS":
        return await handler(request)

    # Allow public root, health, ping, and static uploads
    if path in ["/", "/health", "/ping"] or path.startswith("/static"):
        return await handler(request)

    # مفتاح المشرف: قيمة واحدة فقط من البيئة (لا مفاتيح احتياطية مكتوبة في الكود)
    admin_key = ""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        admin_key = auth_header[7:].strip()
    if not admin_key:
        admin_key = request.headers.get("X-Admin-Key", "").strip()
    if not admin_key and path.startswith("/api/admin/"):
        admin_key = (request.query.get("token") or "").strip()
    if admin_key and _safe_equal(admin_key, SECRET_KEY):
        return await handler(request)

    # مسارات الإدارة: كل معالج فيها يتحقق من مفتاح المشرف بنفسه
    if path.startswith("/api/admin/"):
        return await handler(request)

    # For API endpoints, verify the cryptographic app signature
    if path.startswith("/api/"):
        sig = request.headers.get("X-App-Signature", "").strip()
        ts_str = request.headers.get("X-App-Timestamp", "").strip()
        nonce = request.headers.get("X-App-Nonce", "").strip()
        pkg = request.headers.get("X-App-Pkg", "").strip()

        if not sig or not ts_str or not nonce:
            return json_ar({
                "status": "error",
                "tamper": True,
                "message": "Security signature verification failed: Missing headers"
            }, status=403)

        if pkg and pkg != "Ahmad.the":
            return json_ar({
                "status": "error",
                "tamper": True,
                "message": "Invalid package identity"
            }, status=403)

        try:
            ts = int(ts_str)
            now = int(time.time())
            if abs(now - ts) > 900:
                return json_ar({
                    "status": "error",
                    "tamper": True,
                    "message": "Security token expired"
                }, status=403)
        except (ValueError, TypeError):
            return json_ar({
                "status": "error",
                "tamper": True,
                "message": "Invalid security timestamp"
            }, status=403)

        method = request.method.upper()
        data_to_sign = f"{method}|{path}|{ts_str}|{nonce}|{EXPECTED_SHA256}"
        expected_sig = hmac.new(
            API_SECRET_SALT.encode("utf-8"),
            data_to_sign.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(sig.lower(), expected_sig.lower()):
            return json_ar({
                "status": "error",
                "tamper": True,
                "message": "Invalid cryptographic signature"
            }, status=403)

    return await handler(request)


# ---------------------------------------------------------------------------
# أدوات أمان مشتركة
# ---------------------------------------------------------------------------

def _safe_equal(a, b):
    """مقارنة بزمن ثابت حتى لا يُستنتج المفتاح من فروق التوقيت."""
    try:
        return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))
    except Exception:
        return False


_RATE = {}
RATE_WINDOW = 60          # ثانية
RATE_LIMIT_APP = 240      # طلب/دقيقة لكل IP لمسارات التطبيق
RATE_LIMIT_PROXY = 90     # طلب/دقيقة لكل IP لمسارات الوسيط


def _rate_ok(key, limit):
    now = time.time()
    bucket = _RATE.get(key)
    if not bucket or now - bucket[0] > RATE_WINDOW:
        _RATE[key] = [now, 1]
        return True
    if bucket[1] >= limit:
        return False
    bucket[1] += 1
    return True


@web.middleware
async def rate_limit_middleware(request, handler):
    """حدّ طلبات بسيط يمنع سحب الوسيط أو تجريف الـ API."""
    if request.method == "OPTIONS":
        return await handler(request)
    path = request.path
    if not path.startswith("/api/"):
        return await handler(request)
    peer = request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote or "?"
    limit = RATE_LIMIT_PROXY if path.startswith("/api/proxy/") else RATE_LIMIT_APP
    if not _rate_ok(peer + "|" + ("proxy" if limit == RATE_LIMIT_PROXY else "app"), limit):
        return json_ar({"status": "error", "message": "طلبات كثيرة جدًا، أعد المحاولة بعد قليل"}, status=429)
    return await handler(request)

def json_ar(data, status=200):
    return web.json_response(
        data,
        status=status,
        dumps=lambda obj: json.dumps(obj, ensure_ascii=False),
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0"
        }
    )

# Routes Handlers
async def handle_health(request):
    return json_ar({
        "status": "ok",
        "healthy": True,
        "service": "A2 TV API & Bot",
        "timestamp": int(time.time())
    })

async def handle_root(request):
    return json_ar({
        "status": "online",
        "service": "A2 TV Backend API & Telegram Bot",
        "version": "2.0.0",
        "package": APP_PACKAGE,
        "endpoints": {
            "health": "/health",
            "app_config": "/api/app-config",
            "channels": "/api/channels",
            "categories": "/api/categories",
            "maintenance": "/api/maintenance",
            "update": "/api/update",
            "channel_apis": "/api/channel-apis"
        }
    })

async def handle_app_config(request):
    """Returns combined app configuration (maintenance, update, and channels overview)."""
    maintenance = db.get_maintenance()
    update_info = db.get_app_update()
    channels = db.get_channels()
    categories = db.get_categories()
    latest_notif = sanitize_notif(db.get_latest_notification())
    sound_info = db.get_notification_sound()
    apis = db.get_channel_apis()

    return json_ar({
        "status": "success",
        "package": APP_PACKAGE,
        "maintenance": maintenance,
        "update": update_info,
        "notification": latest_notif,
        "notification_sound": sanitize_url(sound_info.get("url", "")),
        "notification_sound_name": sound_info.get("name", "افتراضي"),
        "counts": {
            "channels": len(channels),
            "categories": len(categories),
            "apis": len(apis)
        }
    })

from config import API_HOST, API_PORT, APP_PACKAGE, CURRENT_APP_VERSION_CODE, PUBLIC_URL
import os

def sanitize_url(u):
    if not u or not isinstance(u, str):
        return u
    u = u.strip()
    if not u:
        return ""
    if "/static/uploads/" in u:
        fn = u.split("/static/uploads/", 1)[1]
        return f"{PUBLIC_URL}/static/uploads/{fn}"
    if "/uploads/" in u:
        fn = u.split("/uploads/", 1)[1]
        return f"{PUBLIC_URL}/static/uploads/{fn}"
    if u.startswith("/static/"):
        return f"{PUBLIC_URL}{u}"
    if u.startswith("http://0.0.0.0:8080") or u.startswith("http://127.0.0.1:8080"):
        part = u.split(":8080", 1)[1]
        return f"{PUBLIC_URL}{part}"
    for old_host in ["maj83bd-production.up.railway.app"]:
        if old_host in u:
            part = u.split(old_host, 1)[1]
            return f"{PUBLIC_URL}{part}"
    return u

def sanitize_notif(n):
    if not n or not isinstance(n, dict):
        return n
    res = dict(n)
    if "image" in res:
        res["image"] = sanitize_url(res["image"])
    if "sound" in res:
        res["sound"] = sanitize_url(res["sound"])
    return res

async def handle_categories(request):
    """Returns channel categories, optionally filtered by api_id."""
    api_id = request.query.get("api_id", None)
    include_hidden = request.query.get("include_hidden", "false").lower() in ("true", "1")
    categories = db.get_categories(api_id)
    if not include_hidden:
        categories = [c for c in categories if not c.get("hidden", False)]
    
    # Sanitize category image URLs
    for c in categories:
        if c.get("image"):
            c["image"] = sanitize_url(c["image"])

    return json_ar({
        "status": "success",
        "count": len(categories),
        "filter_api": api_id or "all",
        "categories": categories
    })

async def handle_channels(request):
    """Returns all channels or filtered by category, api_id, or search query."""
    category = request.query.get("category", None)
    api_id = request.query.get("api_id", None)
    search_q = request.query.get("q", request.query.get("search", None))
    include_disabled = request.query.get("include_disabled", "false").lower() in ("true", "1")

    if search_q:
        channels = db.search_channels(search_q, category)
    else:
        channels = db.get_channels(category)

    if not include_disabled:
        channels = [c for c in channels if not c.get("disabled", False)]

    if api_id and api_id != "all":
        channels = [c for c in channels if c.get("api_id") == api_id]

    # Sanitize channel logos
    for ch in channels:
        if ch.get("logo"):
            ch["logo"] = sanitize_url(ch["logo"])

    return json_ar({
        "status": "success",
        "filter": category or "all",
        "filter_api": api_id or "all",
        "search": search_q or "",
        "count": len(channels),
        "channels": channels
    })

# ===== أقسام السيرفرات (sections) =====
async def handle_sections(request):
    """يرجع أقسام السيرفرات مع قنوات كل قسم (لتبويب القنوات في التطبيق)."""
    include_empty = request.query.get("include_empty", "true").lower() in ("true", "1")
    payload = sections_store.sections_with_channels(db, sanitize_url=sanitize_url, include_empty=include_empty)
    return json_ar({
        "status": "success",
        "updated": payload.get("updated", ""),
        "count": len(payload.get("sections", [])),
        "sections": payload.get("sections", [])
    })

async def handle_admin_section_add(request):
    """إضافة/تحديث قسم سيرفر: {"key","id","name","icon","order","banner"}."""
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    try:
        entry = sections_store.add_section(
            data.get("id", ""),
            data.get("name", ""),
            icon=data.get("icon", "📁"),
            order=data.get("order", 50),
            banner=data.get("banner", ""),
            channels=data.get("channels", None)
        )
    except ValueError as e:
        return json_ar({"status": "error", "message": str(e)}, status=400)
    notify_telegram_admin("🗂️ <b>تمت إضافة/تحديث قسم سيرفر</b>:\n• الاسم: " + str(entry.get("name")) + "\n• المعرّف: " + str(entry.get("id")))
    return json_ar({
        "status": "success",
        "message": "تم حفظ القسم بنجاح",
        "section": entry
    })

async def handle_admin_section_delete(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    ok = sections_store.delete_section(data.get("id", ""))
    if not ok:
        return json_ar({"status": "error", "message": "القسم غير موجود"}, status=404)
    return json_ar({"status": "success", "message": "تم حذف القسم"})

async def handle_admin_section_channel_add(request):
    """إضافة قناة داخل قسم سيرفر: {"key","section","name","url","logo","quality"}."""
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    section_id = str(data.get("section", "") or data.get("category", "")).strip()
    name = str(data.get("name", "")).strip()
    url = str(data.get("url", "")).strip()
    if not section_id or not name or not url:
        return json_ar({"status": "error", "message": "معرّف القسم واسم القناة ورابط البث مطلوبة"}, status=400)
    section = sections_store.get_section(section_id)
    if section is None:
        return json_ar({"status": "error", "message": "القسم غير موجود في sections.json"}, status=404)
    ch = db.add_single_channel(
        name=name,
        url=url,
        category_id=str(section.get("id")),
        category_name=section.get("name"),
        logo=str(data.get("logo", "📺")).strip(),
        quality=str(data.get("quality", "HD")).strip(),
        referer=str(data.get("referer", "")).strip(),
        useragent=str(data.get("user_agent", data.get("useragent", ""))).strip()
    )
    notify_telegram_admin("📺 <b>قناة جديدة في " + str(section.get("name")) + "</b>:\n• " + name)
    return json_ar({
        "status": "success",
        "message": "تمت إضافة القناة إلى القسم",
        "section": section.get("id"),
        "channel": ch
    })

async def handle_export_m3u(request):
    """Exports all active channels in standard IPTV M3U format."""
    category = request.query.get("category", None)
    m3u_text = db.export_channels_m3u(category)
    return web.Response(
        text=m3u_text,
        content_type="audio/x-mpegurl",
        headers={
            "Content-Disposition": 'attachment; filename="a2tv_playlist.m3u"',
            "Access-Control-Allow-Origin": "*"
        }
    )

async def handle_stats(request):
    """Returns comprehensive channel and category statistics."""
    stats = db.get_channel_stats()
    return json_ar({
        "status": "success",
        "stats": stats
    })

async def handle_maintenance(request):
    """Returns maintenance status."""
    maintenance = db.get_maintenance()
    return json_ar({
        "status": "success",
        "maintenance": maintenance
    })

async def handle_update(request):
    """Checks if there is a new update available for the app."""
    update_info = db.get_app_update()
    try:
        current_v = int(request.query.get("current_version", CURRENT_APP_VERSION_CODE))
    except (ValueError, TypeError):
        current_v = CURRENT_APP_VERSION_CODE

    has_update = update_info.get("enabled", False) and (update_info.get("version_code", 0) > current_v)

    return json_ar({
        "status": "success",
        "current_version": current_v,
        "has_update": has_update,
        "update": update_info
    })

async def handle_channel_apis(request):
    """Returns list of active channel APIs."""
    apis = db.get_channel_apis()
    return json_ar({
        "status": "success",
        "count": len(apis),
        "apis": apis
    })

async def handle_notifications(request):
    """Returns latest push notifications."""
    limit = int(request.query.get("limit", 10))
    notifs = [sanitize_notif(n) for n in db.get_notifications(limit=limit)]
    latest = sanitize_notif(db.get_latest_notification())
    sound_info = db.get_notification_sound()
    return json_ar({
        "status": "success",
        "count": len(notifs),
        "latest": latest,
        "notification_sound": sanitize_url(sound_info.get("url", "")),
        "notifications": notifs
    })

async def handle_fcm_register(request):
    """Registers or updates a client FCM device token."""
    try:
        data = await request.json()
        token = data.get("token", "").strip()
        device_id = data.get("device_id", "").strip()
        model = data.get("model", "").strip()
        version = data.get("version", "").strip()
        platform = data.get("platform", "android").strip()
        if not token:
            return json_ar({"status": "error", "message": "token is required"}, status=400)
        ok, res = db.register_device_token(token, device_id=device_id, model=model, app_version=version, platform=platform)
        return json_ar({"status": "success", "device": res})
    except Exception as e:
        return json_ar({"status": "error", "message": str(e)}, status=500)

async def handle_fcm_unregister(request):
    """Unregisters a client FCM device token."""
    try:
        data = await request.json()
        token = data.get("token", "").strip()
        if not token:
            return json_ar({"status": "error", "message": "token is required"}, status=400)
        ok = db.unregister_device_token(token)
        return json_ar({"status": "success", "unregistered": ok})
    except Exception as e:
        return json_ar({"status": "error", "message": str(e)}, status=500)

async def handle_fcm_stats(request):
    """Returns FCM device registration statistics."""
    from fcm_sender import is_firebase_configured
    tokens = db.get_all_fcm_tokens()
    return json_ar({
        "status": "success",
        "registered_devices": len(tokens),
        "firebase_configured": is_firebase_configured()
    })

# ----------------- Admin API Endpoints (Protected by SECRET_KEY) -----------------

# ===== إدارة السيرفرات (كل التحكم من البوت) =====

async def handle_servers_public(request):
    """
    قائمة السيرفرات المفيدة للتطبيق فقط: بدون أي مفتاح أو مسار داخلي.
    التطبيق يبني منها أقسامه، ويجلب القنوات عبر /api/proxy/s/<id>/...
    """
    return json_ar({
        "status": "success",
        "updated": servers_store.load_all().get("updated", ""),
        "count": len(servers_store.public_list()),
        "servers": servers_store.public_list()
    })


def _apply_section_for_server(server):
    """يضمن ظهور السيرفر كقسم داخل التطبيق مباشرة."""
    try:
        sections_store.upsert_section({
            "id": server.get("section_id") or server.get("id"),
            "name": server.get("name"),
            "icon": server.get("icon") or "tv",
            "order": server.get("order", 50),
            "banner": server.get("banner", ""),
            "server_id": server.get("id"),
            "dynamic": True,
            "hidden": not server.get("enabled", True),
        })
    except Exception as exc:
        logger.warning("section upsert failed: %s", exc)


async def handle_admin_server_save(request):
    """إضافة أو تعديل سيرفر: {"id"?,"name","preset","config","icon","order","banner","enabled"}"""
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)

    try:
        server, created = servers_store.upsert_server(data, server_id=data.get("id"))
    except ValueError as exc:
        return json_ar({"status": "error", "message": str(exc)}, status=400)

    _apply_section_for_server(server)
    providers.clear_cache(server.get("id"))
    notify_telegram_admin(
        ("✅ <b>سيرفر جديد</b>" if created else "✏️ <b>تم تعديل سيرفر</b>") +
        "\n• الاسم: " + str(server.get("name")) +
        "\n• المعرّف: <code>" + str(server.get("id")) + "</code>" +
        "\n• النوع: " + str(server.get("preset"))
    )
    return json_ar({
        "status": "success",
        "created": created,
        "server": servers_store.public_view(server),
        "message": "تم حفظ السيرفر" if created else "تم تحديث السيرفر"
    })


async def handle_admin_server_delete(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)
    sid = str(data.get("id", "")).strip()
    server = servers_store.get_server(sid)
    if not server:
        return json_ar({"status": "error", "message": "السيرفر غير موجود"}, status=404)
    servers_store.delete_server(sid)
    sections_store.delete_section(server.get("section_id") or sid)
    providers.clear_cache(sid)
    return json_ar({"status": "success", "message": "تم حذف السيرفر وقسمه"})


async def handle_admin_server_toggle(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)
    sid = str(data.get("id", "")).strip()
    enabled = bool(data.get("enabled", True))
    server = servers_store.set_enabled(sid, enabled)
    if not server:
        return json_ar({"status": "error", "message": "السيرفر غير موجود"}, status=404)
    _apply_section_for_server(server)
    providers.clear_cache(sid)
    return json_ar({"status": "success", "enabled": enabled, "server": servers_store.public_view(server)})


async def handle_admin_server_test(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)
    server = servers_store.get_server(data.get("id", ""))
    if not server:
        return json_ar({"status": "error", "message": "السيرفر غير موجود"}, status=404)
    loop = asyncio.get_event_loop()
    report = await loop.run_in_executor(None, providers.test_server, server)
    return json_ar({"status": "success", "report": report})


async def handle_admin_server_sync(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)
    server = servers_store.get_server(data.get("id", ""))
    if not server:
        return json_ar({"status": "error", "message": "السيرفر غير موجود"}, status=404)
    loop = asyncio.get_event_loop()
    count = await loop.run_in_executor(None, providers.import_into_section, server)
    return json_ar({"status": "success", "channels": count, "message": "تم سحب %d قناة إلى قسم السيرفر" % count})


# ===== دراما لايف: إدارة القنوات من الباك اند مباشرة =====

DRAMALIVE_SERVER_ID = "srv_dramalive"


async def handle_admin_dramalive_quick_add(request):
    """
    إنشاء/تحديث سيرفر دراما لايف بضغطة:
        POST /api/admin/dramalive/quick-add  {"key": "...", "name": "دراما لايف", "order": 5}
    كل المرايا والمفاتيح وبصمة الجهاز تنعبّى تلقائيًا.
    """
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)

    name = str(data.get("name") or "دراما لايف").strip()
    order = int(data.get("order") or 5)
    existing = servers_store.get_server(DRAMALIVE_SERVER_ID)
    try:
        if existing:
            config = json.loads(json.dumps(existing.get("config") or {}))
            config.setdefault("engine", "dramalive")
            server, created = servers_store.upsert_server({
                "name": name,
                "preset": "dramalive",
                "icon": existing.get("icon") or "play",
                "order": existing.get("order", order),
                "enabled": True,
                "config": config,
            }, server_id=DRAMALIVE_SERVER_ID)
        else:
            server, created = servers_store.upsert_server({
                "id": DRAMALIVE_SERVER_ID,
                "name": name,
                "preset": "dramalive",
                "icon": "play",
                "order": order,
                "enabled": True,
                "config": servers_store.preset_defaults("dramalive"),
            })
    except ValueError as exc:
        return json_ar({"status": "error", "message": str(exc)}, status=400)

    _apply_section_for_server(server)
    providers.clear_cache(server.get("id"))
    loop = asyncio.get_event_loop()
    report = await loop.run_in_executor(None, providers.test_server, server)
    return json_ar({
        "status": "success",
        "created": created,
        "server": servers_store.public_view(server),
        "report": report,
    })


async def handle_admin_dramalive_topics(request):
    """
    كل مواضيع دراما لايف:  GET /api/admin/dramalive/topics?token=...&server=srv_dramalive
    """
    if not is_admin_request(request):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)
    sid = (request.query.get("server") or DRAMALIVE_SERVER_ID).strip()
    server = servers_store.get_server(sid)
    if not server:
        return json_ar({"status": "error", "message": "السيرفر غير موجود"}, status=404)
    clear = request.query.get("refresh", "0") in ("1", "true", "yes")
    if clear:
        providers.clear_cache(sid)
    loop = asyncio.get_event_loop()
    topics = await loop.run_in_executor(None, providers.fetch_categories, server)
    return json_ar({
        "status": "success",
        "server": sid,
        "count": len(topics),
        "topics": topics,
        "imported_channels": providers.section_channel_count(server),
    })


async def handle_admin_dramalive_import(request):
    """
    سحب قنوات مواضيع محددة (أو الكل) داخل قسم السيرفر:
        POST /api/admin/dramalive/import
        {"key":"...","server":"srv_dramalive","topics":["hot_now","20"]}
        {"key":"...","topics":"all","limit":12000}
    """
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)

    sid = str(data.get("server") or DRAMALIVE_SERVER_ID).strip()
    server = servers_store.get_server(sid)
    if not server:
        return json_ar({"status": "error", "message": "السيرفر غير موجود"}, status=404)

    wanted = data.get("topics")
    if isinstance(wanted, str) and wanted.strip().lower() in ("all", "*", ""):
        wanted = None
    elif isinstance(wanted, str):
        wanted = [x.strip() for x in wanted.split(",") if x.strip()]
    elif isinstance(wanted, list):
        wanted = [str(x).strip() for x in wanted if str(x).strip()]
    else:
        wanted = None

    limit = int(data.get("limit") or 12000)
    loop = asyncio.get_event_loop()

    if wanted:
        results = []
        for tid in wanted:
            res = await loop.run_in_executor(None, providers.import_topic, server, tid)
            results.append(res)
        total = providers.section_channel_count(server)
        return json_ar({
            "status": "success",
            "server": sid,
            "topics": results,
            "added": sum(r.get("added", 0) for r in results),
            "channels": total,
        })

    total = await loop.run_in_executor(None, providers.import_into_section, server, limit)
    return json_ar({"status": "success", "server": sid, "scanned": "all", "channels": total})


async def handle_admin_dramalive_clear(request):
    """تفريغ قنوات قسم دراما لايف (القسم يبقى)."""
    try:
        data = await request.json()
    except Exception:
        data = {}
    if not is_admin_request(request, body_key=data.get("key", "")):
        return json_ar({"status": "error", "message": "غير مصرح به"}, status=401)
    sid = str(data.get("server") or DRAMALIVE_SERVER_ID).strip()
    server = servers_store.get_server(sid)
    if not server:
        return json_ar({"status": "error", "message": "السيرفر غير موجود"}, status=404)
    removed = providers.clear_section_channels(server)
    return json_ar({"status": "success", "removed": removed, "server": sid})


def is_admin_request(request, body_key=None):
    """تحقق موحّد: مفتاح واحد فقط، مقارنة آمنة، ولا مفاتيح مكتوبة في الكود."""
    from config import SECRET_KEY
    if not SECRET_KEY or len(str(SECRET_KEY)) < 12:
        return False
    auth = request.headers.get("Authorization", "").replace("Bearer ", "").strip()
    admin_key = request.headers.get("X-Admin-Key", "").strip()
    query_key = request.query.get("token", "").strip()
    for candidate in (auth, admin_key, query_key, body_key):
        if not candidate:
            continue
        if _safe_equal(candidate, SECRET_KEY):
            return True
        # رمز دخول مؤقت صادر من البوت (صالح 7 أيام ومرتبط بالجهاز)
        if admin_tokens.validate(candidate):
            return True
    return False

def notify_telegram_admin(text):
    try:
        from bot import bot, ADMIN_ID
        if bot and ADMIN_ID:
            bot.send_message(ADMIN_ID, text)
    except Exception:
        pass

async def handle_admin_exchange(request):
    """
    يبدّل رمز الدخول (6 أرقام من البوت) بـ token للوحة التحكم.
    لا يحتاج مفتاحًا مسبقًا، لكنه محدود بمعدّل الطلبات ومدة الرمز 15 دقيقة.
    """
    try:
        data = await request.json()
    except Exception:
        data = {}
    token = admin_tokens.exchange(data.get("code", ""), data.get("device", ""))
    if not token:
        return json_ar({"status": "error", "message": "الرمز غير صحيح أو منتهي. اطلب رمزًا جديدًا من البوت."}, status=401)
    return json_ar({"status": "success", "token": token, "expires_in": admin_tokens.TOKEN_TTL})


async def handle_admin_verify(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "مفتاح المشرف غير صحيح أو غير مصرح به"}, status=401)
    
    stats = db.get_channel_stats()
    maint = db.get_maintenance()
    update = db.get_app_update()
    return json_ar({
        "status": "success",
        "role": "super_admin",
        "server_version": "2.0.0",
        "maintenance": maint,
        "update": update,
        "stats": stats
    })

async def handle_admin_maintenance(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    
    enabled = bool(data.get("enabled", False))
    message = data.get("message", "التطبيق قيد الصيانة مؤقتاً")
    telegram_url = data.get("telegram_url", "https://t.me/")
    res = db.set_maintenance(enabled, message=message, admin_id="AppAdmin", theme="dark_purple")
    
    action_str = "تفعيل 🛑" if enabled else "إلغاء تفعيل 🟢"
    notify_telegram_admin(f"🛠️ <b>تنبيه من لوحة تحكم التطبيق</b>:\nتم {action_str} وضع الصيانة!\nالرسالة: {message}")
    return json_ar({
        "status": "success",
        "message": f"تم {action_str} وضع الصيانة بنجاح",
        "maintenance": res
    })

async def handle_admin_notification(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    
    title = data.get("title", "تنبيه من إدارة التطبيق").strip()
    message = data.get("message", "").strip()
    image = data.get("image", "").strip() or None
    send_fcm = bool(data.get("send_fcm", True))
    
    if not message:
        return json_ar({"status": "error", "message": "نص الإشعار مطلوب"}, status=400)
    
    notif_id = db.add_notification(title, message, image=image)
    
    fcm_result = None
    if send_fcm:
        try:
            from fcm_sender import send_fcm_notification
            fcm_result = send_fcm_notification(title, message, image_url=image)
        except Exception as e:
            fcm_result = {"error": str(e)}
            
    notify_telegram_admin(f"📢 <b>إشعار جديد تم إرساله من لوحة تحكم التطبيق</b>:\n<b>{title}</b>\n{message}")
    return json_ar({
        "status": "success",
        "message": "تم إرسال الإشعار وحفظه بنجاح",
        "notification_id": notif_id,
        "fcm": fcm_result
    })

async def handle_admin_update(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    
    version_code = int(data.get("version_code", 1))
    version_name = str(data.get("version_name", "1.0")).strip()
    download_url = str(data.get("download_url", "")).strip()
    release_notes = str(data.get("release_notes", "تحديث جديد متوفر للتطبيق")).strip()
    is_force = bool(data.get("is_force", False))
    enabled = bool(data.get("enabled", True))
    
    res = db.set_app_update(version_code=version_code, version_name=version_name,
                            download_url=download_url, release_notes=release_notes,
                            is_force=is_force, enabled=enabled)
                            
    notify_telegram_admin(f"🚀 <b>تحديث جديد للتطبيق من لوحة التحكم</b>:\n• الإصدار: {version_name} ({version_code})\n• إجباري: {'نعم' if is_force else 'اختياري'}\n• الرابط: {download_url}")
    return json_ar({
        "status": "success",
        "message": "تم ضبط التحديث بنجاح",
        "update": res
    })

async def handle_admin_add_channel(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    
    name = data.get("name", "").strip()
    url = data.get("url", "").strip()
    cat_id = data.get("category", "general").strip()
    cat_name = data.get("category_name", None)
    logo = data.get("logo", "📺").strip()
    quality = data.get("quality", "HD").strip()
    referer = data.get("referer", "").strip()
    useragent = data.get("user_agent", "").strip()
    
    if not name or not url:
        return json_ar({"status": "error", "message": "اسم القناة ورابط البث مطلوبان"}, status=400)
        
    ch = db.add_single_channel(name=name, url=url, category_id=cat_id, category_name=cat_name,
                               logo=logo, quality=quality, referer=referer, useragent=useragent)
    notify_telegram_admin(f"📺 <b>تمت إضافة قناة جديدة من لوحة تحكم التطبيق</b>:\n• الاسم: {name}\n• القسم: {cat_id}\n• الجودة: {quality}")
    return json_ar({
        "status": "success",
        "message": "تمت إضافة القناة بنجاح",
        "channel": ch
    })

async def handle_admin_add_category(request):
    try:
        data = await request.json()
    except Exception:
        data = {}
    key = data.get("key", "")
    if not is_admin_request(request, body_key=key):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
        
    cid = data.get("id", "").strip()
    name = data.get("name", "").strip()
    icon = data.get("icon", "📁").strip()
    image = data.get("image", "").strip() or None
    
    if not cid or not name:
        return json_ar({"status": "error", "message": "معرف واسم القسم مطلوبان"}, status=400)
        
    cat = db.add_category(cid, name, icon=icon, image=image)
    notify_telegram_admin(f"🗂️ <b>تمت إضافة قسم جديد من لوحة تحكم التطبيق</b>:\n• المعرف: {cid}\n• الاسم: {name}")
    return json_ar({
        "status": "success",
        "message": "تمت إضافة القسم بنجاح",
        "category": cat
    })

async def handle_admin_stats(request):
    if not is_admin_request(request):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
        
    from fcm_sender import is_firebase_configured
    stats = db.get_channel_stats()
    fcm_count = db.get_fcm_devices_count()
    maint = db.get_maintenance()
    update = db.get_app_update()
    vod = db.get_vod_all()
    return json_ar({
        "status": "success",
        "stats": stats,
        "fcm_devices": fcm_count,
        "firebase_configured": is_firebase_configured(),
        "maintenance": maint,
        "update": update,
        "movies_count": len(vod.get("movies", [])),
        "series_count": len(vod.get("series", []))
    })

# ----------------- مسارات الأفلام والمسلسلات (VOD APIs) -----------------
async def handle_vod_all(request):
    """جلب كافة الأفلام والمسلسلات والمحتوى المميز"""
    vod = db.get_vod_all()
    return json_ar({
        "status": "success",
        "movies": vod.get("movies", []),
        "series": vod.get("series", [])
    })

async def handle_vod_movies(request):
    """جلب الأفلام مع إمكانية الفلترة حسب القسم"""
    cat = request.query.get("category", "").strip()
    movies = db.get_movies(category=cat if cat else None)
    return json_ar({"status": "success", "movies": movies, "count": len(movies)})

async def handle_vod_series(request):
    """جلب المسلسلات مع إمكانية الفلترة حسب القسم"""
    cat = request.query.get("category", "").strip()
    series = db.get_series(category=cat if cat else None)
    return json_ar({"status": "success", "series": series, "count": len(series)})

async def handle_admin_vod_add(request):
    """إضافة فيلم أو مسلسل جديد من لوحة تحكم المشرف"""
    if not is_admin_request(request):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    try:
        data = await request.json()
        item_type = data.get("type", "movie")
        if item_type == "movie":
            added = db.add_movie(data)
        else:
            added = db.add_series(data)
        return json_ar({"status": "success", "item": added, "message": "تمت إضافة العمل بنجاح"})
    except Exception as e:
        return json_ar({"status": "error", "message": str(e)}, status=400)

async def handle_admin_vod_delete(request):
    """حذف فيلم أو مسلسل من لوحة المشرف"""
    if not is_admin_request(request):
        return json_ar({"status": "error", "message": "غير مصرح به - مفتاح المشرف مطلوب"}, status=401)
    try:
        data = await request.json()
        item_id = data.get("id")
        item_type = data.get("type", "movie")
        if not item_id:
            return json_ar({"status": "error", "message": "مطلوب معرف العمل id"}, status=400)
        db.delete_vod_item(item_id, item_type)
        return json_ar({"status": "success", "message": "تم حذف العمل بنجاح"})
    except Exception as e:
        return json_ar({"status": "error", "message": str(e)}, status=400)

async def handle_verify_integrity(request):
    """
    نقطة نهاية للتحقق الأمني من توقيع وسلامة تطبيق أحمد العلي (Ahmed Al Ali)
    """
    pkg = request.headers.get("X-App-Pkg", "")
    if pkg and pkg != "Ahmad.the":
        return json_ar({
            "status": "error",
            "tamper": True,
            "message": "اسم الحزمة غير مطابق للنسخة الرسمية لتطبيق أحمد العلي"
        }, status=403)

    return json_ar({
        "status": "success",
        "verified": True,
        "app_name": "Ahmed Al Ali TV",
        "package": "Ahmad.the",
        "signature_sha256": EXPECTED_SHA256,
        "message": "تم التحقق من سلامة توقيع التطبيق بنجاح: النسخة أصلية ومعتمدة"
    })

def make_app():
    app = web.Application(middlewares=[cors_middleware, rate_limit_middleware, security_signature_middleware, maintenance_middleware])
    app.router.add_get("/", handle_root)
    app.router.add_get("/health", handle_health)
    app.router.add_get("/health/", handle_health)
    app.router.add_get("/ping", handle_health)
    app.router.add_get("/api/verify_integrity", handle_verify_integrity)
    app.router.add_get("/api/verify_integrity/", handle_verify_integrity)
    app.router.add_post("/api/verify_integrity", handle_verify_integrity)
    app.router.add_post("/api/verify_integrity/", handle_verify_integrity)
    app.router.add_get("/api/app-config", handle_app_config)
    app.router.add_get("/api/app-config/", handle_app_config)
    app.router.add_get("/api/config", handle_app_config)
    app.router.add_get("/api/config/", handle_app_config)
    
    app.router.add_get("/api/categories", handle_categories)
    app.router.add_get("/api/categories/", handle_categories)
    
    app.router.add_get("/api/channels", handle_channels)
    app.router.add_get("/api/channels/", handle_channels)
    app.router.add_get("/api/sections", handle_sections)
    app.router.add_get("/api/sections/", handle_sections)

    # ===== السيرفرات الديناميكية (كل التحكم من البوت) =====
    app.router.add_get("/api/servers", handle_servers_public)
    app.router.add_get("/api/servers/", handle_servers_public)
    app.router.add_post("/api/admin/server/save", handle_admin_server_save)
    app.router.add_post("/api/admin/server/save/", handle_admin_server_save)
    app.router.add_post("/api/admin/server/delete", handle_admin_server_delete)
    app.router.add_post("/api/admin/server/delete/", handle_admin_server_delete)
    app.router.add_post("/api/admin/server/toggle", handle_admin_server_toggle)
    app.router.add_post("/api/admin/server/toggle/", handle_admin_server_toggle)
    app.router.add_post("/api/admin/server/test", handle_admin_server_test)
    app.router.add_post("/api/admin/server/test/", handle_admin_server_test)
    app.router.add_post("/api/admin/server/sync", handle_admin_server_sync)
    app.router.add_post("/api/admin/server/sync/", handle_admin_server_sync)
    app.router.add_post("/api/admin/dramalive/quick-add", handle_admin_dramalive_quick_add)
    app.router.add_post("/api/admin/dramalive/quick-add/", handle_admin_dramalive_quick_add)
    app.router.add_get("/api/admin/dramalive/topics", handle_admin_dramalive_topics)
    app.router.add_get("/api/admin/dramalive/topics/", handle_admin_dramalive_topics)
    app.router.add_post("/api/admin/dramalive/import", handle_admin_dramalive_import)
    app.router.add_post("/api/admin/dramalive/import/", handle_admin_dramalive_import)
    app.router.add_post("/api/admin/dramalive/clear", handle_admin_dramalive_clear)
    app.router.add_post("/api/admin/dramalive/clear/", handle_admin_dramalive_clear)

    app.router.add_get("/api/export/m3u", handle_export_m3u)
    app.router.add_get("/api/export/m3u/", handle_export_m3u)

    app.router.add_get("/api/stats", handle_stats)
    app.router.add_get("/api/stats/", handle_stats)
    
    app.router.add_get("/api/maintenance", handle_maintenance)
    app.router.add_get("/api/maintenance/", handle_maintenance)
    
    app.router.add_get("/api/update", handle_update)
    app.router.add_get("/api/update/", handle_update)
    
    app.router.add_get("/api/channel-apis", handle_channel_apis)
    app.router.add_get("/api/channel-apis/", handle_channel_apis)

    app.router.add_get("/api/notifications", handle_notifications)
    app.router.add_get("/api/notifications/", handle_notifications)

    app.router.add_post("/api/fcm/register", handle_fcm_register)
    app.router.add_post("/api/fcm/register/", handle_fcm_register)
    app.router.add_post("/api/fcm/unregister", handle_fcm_unregister)
    app.router.add_post("/api/fcm/unregister/", handle_fcm_unregister)
    app.router.add_get("/api/fcm/stats", handle_fcm_stats)
    app.router.add_get("/api/fcm/stats/", handle_fcm_stats)

    # Admin Protected APIs
    app.router.add_post("/api/admin/exchange", handle_admin_exchange)
    app.router.add_post("/api/admin/exchange/", handle_admin_exchange)
    app.router.add_post("/api/admin/verify", handle_admin_verify)
    app.router.add_post("/api/admin/verify/", handle_admin_verify)
    app.router.add_post("/api/admin/maintenance", handle_admin_maintenance)
    app.router.add_post("/api/admin/maintenance/", handle_admin_maintenance)
    app.router.add_post("/api/admin/notification", handle_admin_notification)
    app.router.add_post("/api/admin/notification/", handle_admin_notification)
    app.router.add_post("/api/admin/update", handle_admin_update)
    app.router.add_post("/api/admin/update/", handle_admin_update)
    app.router.add_post("/api/admin/channel/add", handle_admin_add_channel)
    app.router.add_post("/api/admin/channel/add/", handle_admin_add_channel)
    app.router.add_post("/api/admin/category/add", handle_admin_add_category)
    app.router.add_post("/api/admin/category/add/", handle_admin_add_category)
    app.router.add_post("/api/admin/section/add", handle_admin_section_add)
    app.router.add_post("/api/admin/section/add/", handle_admin_section_add)
    app.router.add_post("/api/admin/section/delete", handle_admin_section_delete)
    app.router.add_post("/api/admin/section/delete/", handle_admin_section_delete)
    app.router.add_post("/api/admin/section/channel/add", handle_admin_section_channel_add)
    app.router.add_post("/api/admin/section/channel/add/", handle_admin_section_channel_add)
    app.router.add_get("/api/admin/stats", handle_admin_stats)
    app.router.add_get("/api/admin/stats/", handle_admin_stats)

    # VOD (Movies & Series) APIs
    app.router.add_get("/api/vod/all", handle_vod_all)
    app.router.add_get("/api/vod/all/", handle_vod_all)
    app.router.add_get("/api/vod/movies", handle_vod_movies)
    app.router.add_get("/api/vod/movies/", handle_vod_movies)
    app.router.add_get("/api/vod/series", handle_vod_series)
    app.router.add_get("/api/vod/series/", handle_vod_series)
    app.router.add_post("/api/admin/vod/add", handle_admin_vod_add)
    app.router.add_post("/api/admin/vod/add/", handle_admin_vod_add)
    app.router.add_post("/api/admin/vod/delete", handle_admin_vod_delete)
    app.router.add_post("/api/admin/vod/delete/", handle_admin_vod_delete)

    uploads_dir = os.path.join(os.path.dirname(__file__), "data", "uploads")
    os.makedirs(uploads_dir, exist_ok=True)
    app.router.add_static("/static/uploads/", path=uploads_dir, show_index=False)
    app.router.add_static("/uploads/", path=uploads_dir, show_index=False)

    updates_dir = os.path.join(os.path.dirname(__file__), "data", "updates")
    os.makedirs(updates_dir, exist_ok=True)
    app.router.add_static("/static/", path=updates_dir, show_index=False)

    # ===== وسيط مزوّد البث (os) =====
    try:
        proxy_os.register_routes(app)
    except Exception as _e:
        logger.error('proxy_os routes failed: %s', _e)

    # ===== وسيط السيرفرات الديناميكية =====
    try:
        providers.register_routes(app)
    except Exception as _e:
        logger.error('providers routes failed: %s', _e)

    return app

def run_server(host=None, port=None, handle_signals=True):
    actual_host = host or os.environ.get("API_HOST", "0.0.0.0")
    raw_port = os.environ.get("PORT") or os.environ.get("API_PORT") or port or API_PORT or 8080
    actual_port = int(raw_port)
    print(f"🚀 [A2TV] Starting REST API Web Server on http://{actual_host}:{actual_port} ...")
    app = make_app()
    web.run_app(app, host=actual_host, port=actual_port, handle_signals=handle_signals, print=print)

if __name__ == "__main__":
    import threading
    try:
        from bot import run_bot
        bot_thread = threading.Thread(target=run_bot, name="TelegramBotThread", daemon=True)
        bot_thread.start()
        print("🤖 [A2TV] Telegram Bot started in background thread")
    except Exception as e:
        print(f"⚠️ [A2TV] Failed to start bot in background: {e}")
    run_server(handle_signals=True)
