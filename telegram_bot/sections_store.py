"""
Sections store — إدارة أقسام السيرفرات (sections) في الباك اند.

كل قسم يمثّل "سيرفر" يظهر في تبويب القنوات داخل التطبيق:

    {
      "id": "srv_ostora",
      "name": "سيرفر الأسطورة TV",
      "icon": "bolt",
      "order": 3,
      "banner": "https://.../ostora_tv.png",
      "channels": [ ... ]        # اختياري: قنوات مضمّنة داخل القسم
    }

القنوات الفعلية تُقرأ من قاعدة البيانات الرئيسية (database.json) لكل قناة
يكون حقلها "section" أو "category" مساويًا لمعرّف القسم، وتُدمج مع القنوات
المضمّنة داخل القسم نفسه.
"""

import json
import os
import re
import threading
from datetime import datetime

_lock = threading.RLock()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
SECTIONS_FILE = os.path.join(DATA_DIR, "sections.json")

DEFAULT_DATA = {
    "updated": "",
    "sections": []
}

VALID_ID = re.compile(r"^[A-Za-z0-9_\-]{2,64}$")


def _default_data():
    return json.loads(json.dumps(DEFAULT_DATA))


def load_sections():
    """يرجع dict كامل: {"updated": ..., "sections": [...]}."""
    with _lock:
        if not os.path.exists(SECTIONS_FILE):
            return _default_data()
        try:
            with open(SECTIONS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return _default_data()
        if not isinstance(data, dict):
            return _default_data()
        data.setdefault("updated", "")
        if not isinstance(data.get("sections"), list):
            data["sections"] = []
        return data


def save_sections(data):
    with _lock:
        os.makedirs(DATA_DIR, exist_ok=True)
        data = dict(data or {})
        data["updated"] = data.get("updated") or datetime.now().strftime("%Y-%m-%d")
        if not isinstance(data.get("sections"), list):
            data["sections"] = []
        tmp = SECTIONS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SECTIONS_FILE)
        return data


def list_sections():
    return load_sections().get("sections", [])


def get_section(section_id):
    if not section_id:
        return None
    target = str(section_id).strip().lower()
    for s in list_sections():
        if str(s.get("id", "")).strip().lower() == target:
            return s
    return None


def add_section(section_id, name, icon="📁", order=50, banner="", channels=None):
    """ينشئ قسمًا جديدًا أو يحدّث قسمًا موجودًا بنفس المعرّف."""
    clean_id = str(section_id or "").strip()
    if not VALID_ID.match(clean_id):
        raise ValueError("معرّف القسم غير صالح (حروف إنجليزية/أرقام/_/- فقط)")
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("اسم القسم مطلوب")

    with _lock:
        data = load_sections()
        sections = data.get("sections", [])
        entry = {
            "id": clean_id,
            "name": clean_name,
            "icon": str(icon or "📁").strip(),
            "order": int(order if order is not None else 50),
            "banner": str(banner or "").strip(),
            "channels": channels if isinstance(channels, list) else [],
        }
        replaced = False
        for i, s in enumerate(sections):
            if str(s.get("id", "")).strip().lower() == clean_id.lower():
                # احتفظ بالقنوات القديمة إن لم تُمرَّر قنوات جديدة
                if not entry["channels"]:
                    entry["channels"] = s.get("channels", [])
                sections[i] = entry
                replaced = True
                break
        if not replaced:
            sections.append(entry)
        data["sections"] = sorted(sections, key=lambda x: (int(x.get("order", 50) or 50), str(x.get("name", ""))))
        save_sections(data)
        return entry


def upsert_section(entry):
    """
    إضافة/تحديث قسم مع الاحتفاظ بكل الحقول الإضافية (server_id, dynamic, groups …).
    تُستخدم من محرّك السيرفرات الديناميكي.
    """
    clean_id = str((entry or {}).get("id", "")).strip()
    if not VALID_ID.match(clean_id):
        raise ValueError("معرّف القسم غير صالح")
    with _lock:
        data = load_sections()
        sections = data.get("sections", [])
        new_entry = dict(entry or {})
        new_entry["id"] = clean_id
        if not str(new_entry.get("name", "")).strip():
            new_entry["name"] = clean_id
        for i, s in enumerate(sections):
            if str(s.get("id", "")).strip().lower() == clean_id.lower():
                merged = dict(s)
                merged.update(new_entry)
                if "channels" not in new_entry:
                    merged["channels"] = s.get("channels", [])
                sections[i] = merged
                new_entry = merged
                break
        else:
            new_entry.setdefault("channels", [])
            sections.append(new_entry)
        data["sections"] = sorted(sections, key=lambda x: (int(x.get("order", 50) or 50), str(x.get("name", ""))))
        save_sections(data)
        return new_entry


def delete_section(section_id):
    with _lock:
        data = load_sections()
        target = str(section_id or "").strip().lower()
        before = len(data.get("sections", []))
        data["sections"] = [s for s in data.get("sections", [])
                            if str(s.get("id", "")).strip().lower() != target]
        changed = len(data["sections"]) != before
        if changed:
            save_sections(data)
        return changed


def add_channel_to_section(section_id, channel):
    """يضيف قناة إلى مصفوفة channels داخل القسم نفسه."""
    with _lock:
        data = load_sections()
        target = str(section_id or "").strip().lower()
        for s in data.get("sections", []):
            if str(s.get("id", "")).strip().lower() != target:
                continue
            chs = s.setdefault("channels", [])
            chs.append(channel)
            save_sections(data)
            return s
        return None


def sections_with_channels(db, sanitize_url=None, include_empty=True):
    """
    يدمج كل قسم مع قنواته:
      - قنوات القسم المضمّنة داخل sections.json
      - قنوات database.json التي حقلها section/category = معرّف القسم
    """
    data = load_sections()
    all_channels = []
    try:
        all_channels = db.get_channels(None) or []
    except Exception:
        all_channels = []

    out = []
    for s in data.get("sections", []):
        sid = str(s.get("id", "")).strip()
        if not sid:
            continue
        channels = []
        seen = set()
        for ch in s.get("channels", []) or []:
            if not isinstance(ch, dict):
                continue
            url = str(ch.get("url") or ch.get("streamUrl") or "").strip()
            if not url:
                continue
            cid = str(ch.get("id") or "")
            if cid in seen:
                continue
            seen.add(cid)
            ch = dict(ch)
            ch["category"] = sid
            ch.setdefault("section", sid)
            if sanitize_url and ch.get("logo"):
                ch["logo"] = sanitize_url(ch["logo"])
            channels.append(ch)

        for ch in all_channels:
            if not isinstance(ch, dict):
                continue
            if str(ch.get("section") or "").strip().lower() != sid.lower() and \
               str(ch.get("category") or "").strip().lower() != sid.lower():
                continue
            cid = str(ch.get("id") or "")
            if cid in seen:
                continue
            seen.add(cid)
            item = dict(ch)
            if sanitize_url and item.get("logo"):
                item["logo"] = sanitize_url(item["logo"])
            channels.append(item)

        if not channels and not include_empty:
            continue

        # الباقات الفرعية: نمرّرها مع تصفية المعرّفات الموجودة فقط
        groups = []
        available = {str(c.get("id", "")) for c in channels}
        for g in s.get("groups", []) or []:
            if not isinstance(g, dict):
                continue
            gid = str(g.get("id", "")).strip()
            if not gid:
                continue
            ids = [str(x) for x in (g.get("channel_ids") or []) if str(x) in available]
            if not ids:
                continue
            groups.append({
                "id": gid,
                "name": g.get("name", gid),
                "icon": g.get("icon", "📁"),
                "count": len(ids),
                "channel_ids": ids,
            })

        out.append({
            "id": sid,
            "name": s.get("name", sid),
            "icon": s.get("icon", "📁"),
            "order": s.get("order", 50),
            "banner": s.get("banner", ""),
            "server_id": s.get("server_id", ""),
            "dynamic": bool(s.get("dynamic", False)),
            "count": len(channels),
            "channels": channels,
            "groups": groups,
        })

    out.sort(key=lambda x: (int(x.get("order", 50) or 50), str(x.get("name", ""))))
    return {"updated": data.get("updated", ""), "sections": out}
