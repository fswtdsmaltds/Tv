"""
=========================================================================
servers_store.py — سجل السيرفرات (المزوّدين) القابل للتحكم الكامل من البوت.

لا يوجد أي سيرفر مكتوب داخل كود التطبيق أو كود السيرفر بعد الآن:
كل مزوّد (جنرال TV، دراما لايف، ياسين TV، الأسطورة، أوسكار، أي M3U، أي JSON API)
يُضاف/يُعدّل/يُحذف من لوحة البوت، ويُخزَّن في data/servers.json.

بنية السيرفر:

    {
      "id": "srv_genral",
      "name": "سيرفر جنرال TV",
      "icon": "tv",
      "order": 5,
      "banner": "",
      "enabled": true,
      "section_id": "srv_genral",        # قسم مرتبط يظهر في التطبيق
      "preset": "os",                    # os | hmac | json | m3u | dramalive | yacine
      "config": {
        "base_url": "https://.../api/v3",
        "headers": {"User-Agent": "..."},
        "auth":   {"mode": "header|hmac|none", ...},
        "crypto": {"mode": "none|base64|aes-cbc", ...},
        "categories": {"path": "/categories"},
        "channels":   {"path": "/channels?cat={cat}"},
        "stream":     {"path": "/stream?id={id}&cat={cat}"},
        "json": {"items": "data", "id": "id", "name": "name",
                  "logo": "logo", "source": "url", "quality": "quality"},
        "play": "proxy"                    # proxy | direct
      }
    }

المفاتيح (key/iv/secret) تبقى هنا فقط، ولا تُرسَل للتطبيق أبدًا.
=========================================================================
"""

import json
import os
import re
import threading
from datetime import datetime

_lock = threading.RLock()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
SERVERS_FILE = os.path.join(DATA_DIR, "servers.json")

VALID_ID = re.compile(r"^[A-Za-z0-9_\-]{2,64}$")
VALID_SLUG = re.compile(r"[^A-Za-z0-9_\-]+")

# ---------------------------------------------------------------------------
# قوالب جاهزة (presets) — تعبّي الحقول الافتراضية فقط، وكل حقل قابل للتعديل
# ---------------------------------------------------------------------------

DEFAULT_UA = "Mozilla/5.0 (Android 15; Mobile; rv:145.0) Gecko/145.0 Firefox/145.0"

PRESETS = {
    "os": {
        "label": "سيرفر AES-256 (النمط القديم: header id + مفتاح/IV)",
        "defaults": {
            "headers": {"user-agent": DEFAULT_UA, "accept": "*/*"},
            "auth": {"mode": "header", "header": "id", "value": ""},
            "crypto": {"mode": "aes-cbc", "key": "", "iv": "", "encoding": "hex", "input": "base64"},
            "categories": {"path": "/categories"},
            "channels": {"path": "/category/{cat}?page=1"},
            "stream": {"path": "/category/{cat}?page=1"},
            "json": {"items": "", "id": "id", "name": "name",
                     "logo": "poster", "source": "source", "quality": "quality"},
            "play": "proxy",
        },
    },
    "hmac": {
        "label": "سيرفر بتوقيع HMAC (مثل ريزن / أوسكار / جنرال)",
        "defaults": {
            "headers": {"user-agent": DEFAULT_UA, "accept": "*/*"},
            "auth": {
                "mode": "hmac",
                "header": "X-Client-Auth",
                "secret": "",
                "algo": "sha256",
                "encoding": "hex",
                "template": "{method}{path}{ts}{body}",
                "ts_unit": "s",
                "ts_header": "",
                "nonce_header": "",
                "value_template": "{sig}",
            },
            "crypto": {"mode": "none"},
            "categories": {"path": "/categories"},
            "channels": {"path": "/channels?cat={cat}"},
            "stream": {"path": "/stream?id={id}&cat={cat}"},
            "json": {"items": "data", "id": "id", "name": "name",
                     "logo": "logo", "source": "url", "quality": "quality"},
            "play": "proxy",
        },
    },
    "json": {
        "label": "سيرفر JSON عادي (بدون تشفير)",
        "defaults": {
            "headers": {"user-agent": DEFAULT_UA, "accept": "application/json"},
            "auth": {"mode": "none"},
            "crypto": {"mode": "none"},
            "categories": {"path": "/categories"},
            "channels": {"path": "/channels?cat={cat}"},
            "stream": {"path": "/stream?id={id}&cat={cat}"},
            "json": {"items": "data", "id": "id", "name": "name",
                     "logo": "logo", "source": "url", "quality": "quality"},
            "play": "proxy",
        },
    },
    "m3u": {
        "label": "رابط M3U / M3U8 مباشر",
        "defaults": {
            "headers": {"user-agent": DEFAULT_UA},
            "auth": {"mode": "none"},
            "crypto": {"mode": "none"},
            "categories": {"path": ""},
            "channels": {"path": ""},
            "stream": {"path": ""},
            "json": {"items": "", "id": "", "name": "", "logo": "", "source": ""},
            "play": "direct",
        },
    },
    "dramalive": {
        "label": "دراما لايف (تلقائي: مواضيع + قنوات + روابط)",
        "defaults": {
            "engine": "dramalive",
            "base_url": "http://main.eastgoessouth.online/api/live/livedrama/v13.0.0",
            "mirrors": [
                "http://main.eastgoessouth.online/api/live/livedrama/v13.0.0",
                "http://live.eastgoessouth.online/api/live/livedrama/v13.0.0",
                "http://dramalive.app:8787/api/live/livedrama/v13.0.0",
                "http://18.194.81.219:8787/api/live/livedrama/v13.0.0",
            ],
            "redirect_url": "http://redirect.eastgoessouth.online/redirect/getLiveByRedirect",
            "redirect_mirrors": [
                "http://redirect.eastgoessouth.online/redirect/getLiveByRedirect",
                "http://main.eastgoessouth.online/redirect/getLiveByRedirect",
                "http://live.eastgoessouth.online/redirect/getLiveByRedirect",
            ],
            "headers": {"user-agent": "Dalvik/2.1.0 (Linux; U; Android 14; 2201116SG Build/UKQ1.230917.001)", "accept": "*/*"},
            "auth": {"mode": "none"},
            "crypto": {"mode": "none"},
            "dl_params": {
                "user_id": "empty", "device_id": "8c59910a30b42c94", "device_api": "34",
                "version_name": "13.0.3", "language": "ar", "timezone": "Africa/Cairo",
                "device_type": "phone", "KEY_ACTIVATED_TYPE": "202122", "store": "google",
                "appCount": "", "type": "tv",
            },
            "dl_timeout": 25,
            "categories": {"path": "getliveTopics", "method": "POST"},
            "channels": {"path": "getLiveByTopic", "method": "POST"},
            "stream": {"path": "getLiveAllStreamsById", "method": "POST"},
            "json": {"items": "live", "id": "id_live", "name": "name",
                     "logo": "img_url", "source": "url", "quality": ""},
            "play": "proxy",
        },
    },
    "yacine": {
        "label": "ياسين TV (نمط JSON بمفتاح ثابت)",
        "defaults": {
            "headers": {"user-agent": DEFAULT_UA, "accept": "*/*"},
            "auth": {"mode": "header", "header": "x-api-key", "value": ""},
            "crypto": {"mode": "none"},
            "categories": {"path": "/api/v1/categories"},
            "channels": {"path": "/api/v1/channels?category={cat}"},
            "stream": {"path": "/api/v1/stream?id={id}"},
            "json": {"items": "data", "id": "id", "name": "name",
                     "logo": "logo", "source": "url", "quality": "quality"},
            "play": "proxy",
        },
    },
}


def preset_list():
    """[(key, label), ...] لعرضها في لوحة البوت."""
    return [(k, v["label"]) for k, v in PRESETS.items()]


def preset_defaults(preset_key):
    """يرجع dict جديد (نسخة) من الإعدادات الافتراضية للقالب."""
    p = PRESETS.get(str(preset_key or "").strip().lower()) or PRESETS["json"]
    return json.loads(json.dumps(p["defaults"]))


def _merge(base, extra):
    """دمج عميق: extra يتغلّب على base."""
    if not isinstance(extra, dict):
        return base
    out = dict(base or {})
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# تخزين
# ---------------------------------------------------------------------------

def _empty():
    return {"updated": "", "servers": []}


def load_all():
    with _lock:
        if not os.path.exists(SERVERS_FILE):
            return _empty()
        try:
            with open(SERVERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return _empty()
        if not isinstance(data, dict):
            return _empty()
        data.setdefault("updated", "")
        if not isinstance(data.get("servers"), list):
            data["servers"] = []
        return data


def save_all(data):
    with _lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        data = dict(data or {})
        data["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        if not isinstance(data.get("servers"), list):
            data["servers"] = []
        tmp = SERVERS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SERVERS_FILE)
        return data


def list_servers(enabled_only=False):
    items = list(load_all().get("servers", []))
    if enabled_only:
        items = [s for s in items if s.get("enabled", True)]
    items.sort(key=lambda s: (int(s.get("order", 50) or 50), str(s.get("name", ""))))
    return items


def get_server(server_id):
    if not server_id:
        return None
    target = str(server_id).strip().lower()
    for s in load_all().get("servers", []):
        if str(s.get("id", "")).strip().lower() == target:
            return s
    return None


def make_id(name, existing=None):
    """يولّد معرّفًا لاتينيًا صالحًا من الاسم مع بادئة srv_."""
    existing = {str(s.get("id", "")).lower() for s in (existing or list_servers())}
    slug = VALID_SLUG.sub("_", str(name or "")).strip("_").lower()
    if not slug or not re.search(r"[a-z0-9]", slug):
        slug = "server"
    slug = slug[:40]
    candidate = "srv_" + slug
    n = 2
    while candidate.lower() in existing:
        candidate = "srv_" + slug + "_" + str(n)
        n += 1
    return candidate


def _clean_config(cfg, preset_key):
    """يطبّع الإعدادات: يعبّي الناقص من القالب ويحذف الفارغ."""
    base = preset_defaults(preset_key)
    cfg = _merge(base, cfg if isinstance(cfg, dict) else {})
    cfg["base_url"] = str(cfg.get("base_url", "") or "").strip()
    if cfg["base_url"] and not cfg["base_url"].startswith("http"):
        cfg["base_url"] = "https://" + cfg["base_url"]
    cfg["base_url"] = cfg["base_url"].rstrip("/")
    for key in ("headers", "auth", "crypto", "json"):
        if not isinstance(cfg.get(key), dict):
            cfg[key] = {}
    for key in ("categories", "channels", "stream"):
        if not isinstance(cfg.get(key), dict):
            cfg[key] = {}
    # حذف القيم الفارغة من الهيدرز
    cfg["headers"] = {str(k): str(v) for k, v in cfg["headers"].items() if str(k).strip()}
    cfg["play"] = "direct" if str(cfg.get("play", "proxy")).lower() == "direct" else "proxy"
    return cfg


def upsert_server(payload, server_id=None):
    """
    إضافة أو تعديل سيرفر.
    payload: {"name","preset","config","icon","order","banner","enabled"}
    يرجع (server, created: bool) أو يرفع ValueError.
    """
    with _lock:
        data = load_all()
        servers = data.get("servers", [])
        name = str((payload or {}).get("name", "") or "").strip()
        if not name:
            raise ValueError("اسم السيرفر مطلوب")

        existing = None
        sid = str(server_id or "").strip()
        if sid:
            for s in servers:
                if str(s.get("id", "")).lower() == sid.lower():
                    existing = s
                    break
            if existing is None:
                raise ValueError("السيرفر غير موجود")
        else:
            requested = str((payload or {}).get("id") or "").strip()
            taken = any(str(s.get("id", "")).lower() == requested.lower() for s in servers) if requested else False
            if requested and VALID_ID.match(requested) and not taken:
                sid = requested
            else:
                sid = make_id(name, servers)
            if not VALID_ID.match(sid):
                raise ValueError("معرّف السيرفر غير صالح")
            for s in servers:
                if str(s.get("id", "")).lower() == sid.lower():
                    raise ValueError("هذا المعرّف مستخدم مسبقًا")

        preset = str((payload or {}).get("preset") or (existing or {}).get("preset") or "json").strip().lower()
        if preset not in PRESETS:
            raise ValueError("نوع السيرفر غير معروف: " + preset)

        cfg_in = (payload or {}).get("config")
        if cfg_in is None and existing:
            cfg_in = existing.get("config", {})
        config = _clean_config(cfg_in, preset)
        if not config["base_url"] and preset != "m3u":
            raise ValueError("رابط السيرفر الأساسي (base_url) مطلوب")

        entry = {
            "id": sid,
            "name": name,
            "icon": str((payload or {}).get("icon") or (existing or {}).get("icon") or "tv").strip(),
            "order": int((payload or {}).get("order") or (existing or {}).get("order") or (len(servers) + 1)),
            "banner": str((payload or {}).get("banner") or (existing or {}).get("banner") or "").strip(),
            "enabled": bool((payload or {}).get("enabled", (existing or {}).get("enabled", True))),
            "preset": preset,
            "section_id": sid,
            "config": config,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

        if existing is not None:
            existing.update(entry)
            entry = existing
        else:
            entry["created_at"] = entry["updated_at"]
            servers.append(entry)

        data["servers"] = servers
        save_all(data)
        return entry, existing is None


def delete_server(server_id):
    with _lock:
        data = load_all()
        servers = data.get("servers", [])
        before = len(servers)
        data["servers"] = [s for s in servers if str(s.get("id", "")).lower() != str(server_id or "").lower()]
        if len(data["servers"]) == before:
            return False
        save_all(data)
        return True


def set_enabled(server_id, enabled):
    with _lock:
        data = load_all()
        for s in data.get("servers", []):
            if str(s.get("id", "")).lower() == str(server_id or "").lower():
                s["enabled"] = bool(enabled)
                s["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                save_all(data)
                return s
    return None


def set_order(server_id, order):
    with _lock:
        data = load_all()
        for s in data.get("servers", []):
            if str(s.get("id", "")).lower() == str(server_id or "").lower():
                s["order"] = int(order)
                s["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                save_all(data)
                return s
    return None


def public_view(server):
    """
    النسخة الآمنة التي تُرسَل للتطبيق: بدون مفاتيح ولا أسرار ولا مسارات داخلية.
    """
    if not server:
        return {}
    return {
        "id": server.get("id", ""),
        "name": server.get("name", ""),
        "icon": server.get("icon", "tv"),
        "order": server.get("order", 50),
        "banner": server.get("banner", ""),
        "enabled": bool(server.get("enabled", True)),
        "preset": server.get("preset", "json"),
        "section_id": server.get("section_id") or server.get("id", ""),
    }


def public_list():
    return [public_view(s) for s in list_servers(enabled_only=True)]


def mask_secret(value, keep=4):
    """لتقارير البوت فقط: يخفي أغلب المفتاح."""
    v = str(value or "")
    if len(v) <= keep * 2:
        return "•" * len(v)
    return v[:keep] + "…" + v[-keep:]


def summary_line(server):
    """سطر العرض في قائمة البوت."""
    cfg = server.get("config") or {}
    url = cfg.get("base_url", "")
    host = re.sub(r"^https?://", "", url).split("/")[0] if url else "—"
    return "%s | %s | %s" % (server.get("name", ""), server.get("preset", ""), host)
