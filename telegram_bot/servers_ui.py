"""
=========================================================================
servers_ui.py — لوحة إدارة السيرفرات داخل بوت تيليجرام.

كل شيء من البوت:
  ➕ إضافة سيرفر (قالب جاهز: AES / HMAC / JSON / M3U / دراما لايف / ياسين)
  ✏️ تعديل (الاسم، الرابط، المفاتيح، الهيدرز، المسارات، الصيغة)
  ⛔ تعطيل / ✅ تفعيل
  🗑️ حذف (يحذف قسمه من التطبيق أيضًا)
  🧪 اختبار اتصال حقيقي
  🔄 سحب القنوات إلى قسم السيرفر
  🧩 تعديل متقدم بـ JSON كامل (تحكّم مطلق بكل حقل)
  🔢 ترتيب الظهور في التطبيق

لا يوجد أي سيرفر مكتوب داخل الكود — كل شيء يُخزَّن في data/servers.json.
=========================================================================
"""

import json
import threading

from telebot import types

import servers_store
import providers

DRAMALIVE_ID = "srv_dramalive"
_DL_TOPICS = {}          # server_id -> [topics]  (كاش لعرض القائمة)
_DL_SYNCING = set()      # سيرفرات يجري سحبها حاليًا


# ---------------------------------------------------------------------------
# مساعدات عرض
# ---------------------------------------------------------------------------

def _kb(rows):
    kb = types.InlineKeyboardMarkup()
    for row in rows:
        kb.row(*row)
    return kb


def _btn(text, data):
    return types.InlineKeyboardButton(text, callback_data=data)


def main_button():
    return _btn("🖥️ إدارة السيرفرات", "srv_menu")


def render_list():
    servers = servers_store.list_servers()
    lines = ["🖥️ <b>إدارة السيرفرات</b>", "━━━━━━━━━━━━━━━━━━━━━━",
             "كل السيرفرات تُدار من هنا — لا شيء مكتوب داخل التطبيق.",
             ""]
    rows = []
    if not servers:
        lines.append("لا يوجد أي سيرفر بعد. اضغط «إضافة سيرفر» وابدأ.")
    else:
        for s in servers:
            mark = "✅" if s.get("enabled", True) else "⛔"
            lines.append("%s <b>%s</b>  ·  <code>%s</code>  ·  %s" % (
                mark, s.get("name", ""), s.get("id", ""), s.get("preset", "")))
            rows.append([_btn("%s %s" % (mark, s.get("name", "")), "srv_view:" + s.get("id", ""))])

    lines += ["", "📊 الإجمالي: <b>%d</b> سيرفر  ·  المفعّل: <b>%d</b>" % (
        len(servers), len([x for x in servers if x.get("enabled", True)]))]

    rows.append([_btn("➕ إضافة سيرفر", "srv_add"), _btn("🔄 تحديث", "srv_menu")])
    rows.append([_btn("🏠 القائمة الرئيسية", "main_menu")])
    return "\n".join(lines), _kb(rows)


def render_presets():
    text = ("➕ <b>إضافة سيرفر</b>\n━━━━━━━━━━━━━━━━━━━━━━\n"
            "اختر نوع السيرفر — القالب يعبّي الإعدادات الافتراضية، وتقدر تعدّل أي حقل بعدها.\n")
    rows = [[_btn("📺 دراما لايف — إضافة تلقائية (موصى به)", "srv_dl_quick")]]
    for key, label in servers_store.preset_list():
        rows.append([_btn(label, "srv_add_preset:" + key)])
    rows.append([_btn("🔙 رجوع", "srv_menu")])
    return text, _kb(rows)


# ---------------------------------------------------------------------------
# دراما لايف — إضافة تلقائية + استيراد القنوات موضوعًا موضوعًا
# ---------------------------------------------------------------------------

def _ensure_section(server):
    """يضمن أن السيرفر ظاهر كقسم داخل التطبيق."""
    try:
        import sections_store
        sections_store.upsert_section({
            "id": server.get("section_id") or server.get("id"),
            "name": server.get("name"),
            "icon": server.get("icon") or "play",
            "order": server.get("order", 50),
            "banner": server.get("banner", ""),
            "server_id": server.get("id"),
            "dynamic": True,
            "hidden": not server.get("enabled", True),
        })
    except Exception:
        pass


def create_or_update_dramalive(name="دراما لايف", order=5):
    """
    إنشاء سيرفر دراما لايف جاهز بضغطة واحدة:
    كل المرايا والمفاتيح وبصمة الجهاز تُعبّى تلقائيًا — بدون أي إعداد يدوي.
    """
    existing = servers_store.get_server(DRAMALIVE_ID)
    if existing:
        config = json.loads(json.dumps(existing.get("config") or {}))
        config.setdefault("engine", "dramalive")
        server, _ = servers_store.upsert_server({
            "name": name or existing.get("name") or "دراما لايف",
            "preset": "dramalive",
            "icon": existing.get("icon") or "play",
            "order": existing.get("order", order),
            "enabled": True,
            "config": config,
        }, server_id=DRAMALIVE_ID)
    else:
        server, _ = servers_store.upsert_server({
            "id": DRAMALIVE_ID,
            "name": name or "دراما لايف",
            "preset": "dramalive",
            "icon": "play",
            "order": order,
            "enabled": True,
            "config": servers_store.preset_defaults("dramalive"),
        })
    _ensure_section(server)
    providers.clear_cache(DRAMALIVE_ID)
    return server


def dl_topics(server_id, refresh=False):
    """مواضيع دراما لايف (كاش بالذاكرة لعرضها كأزرار)."""
    if not refresh and server_id in _DL_TOPICS:
        return _DL_TOPICS[server_id]
    server = servers_store.get_server(server_id)
    if not server:
        return []
    try:
        topics = providers.fetch_categories(server)
    except Exception:
        topics = []
    if topics:
        _DL_TOPICS[server_id] = topics
    return _DL_TOPICS.get(server_id, topics)


def imported_topics(server_id):
    """مجموعة معرّفات المواضيع التي سبق استيراد قنواتها."""
    server = servers_store.get_server(server_id)
    if not server:
        return set()
    import sections_store
    sec = sections_store.get_section(server.get("section_id") or server_id) or {}
    out = set()
    for ch in sec.get("channels") or []:
        cat = str(ch.get("cat") or "").strip()
        if cat:
            out.add(cat)
    return out


TOPICS_PER_PAGE = 8


def render_dl_topics(server_id, page=0, note=""):
    server = servers_store.get_server(server_id)
    if not server:
        return "⚠️ السيرفر غير موجود.", _kb([[_btn("🔙 رجوع", "srv_menu")]])

    topics = dl_topics(server_id, refresh=(page < 0))
    if not topics:
        return ("⚠️ ما قدرت أجيب مواضيع دراما لايف حاليًا — جرّب «🧪 اختبار الاتصال» أو أعد المحاولة بعد قليل."), _kb([
            [_btn("🔄 إعادة المحاولة", "srv_dl_topics:%s:0" % server_id)],
            [_btn("🔙 رجوع", "srv_view:" + server_id)],
        ])

    page = max(0, min(page, (len(topics) - 1) // TOPICS_PER_PAGE))
    start = page * TOPICS_PER_PAGE
    chunk = topics[start:start + TOPICS_PER_PAGE]
    done = imported_topics(server_id)

    lines = [
        "📂 <b>إضافة قنوات دراما لايف</b>",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "اضغط على الموضوع → تنزل قنواته كلها وتظهر كقسم داخل التطبيق فورًا.",
        "• المواضيع: <b>%d</b>  ·  المضاف عندك: <b>%d</b> موضوع" % (len(topics), len(done)),
    ]
    if note:
        lines += ["", note]

    rows = []
    for i, t in enumerate(chunk):
        idx = start + i
        mark = "✅" if str(t.get("id")) in done else "➕"
        name = str(t.get("name") or t.get("id"))[:28]
        rows.append([_btn("%s %s" % (mark, name), "srv_dl_imp:%s:%d" % (server_id, idx))])

    nav = []
    if page > 0:
        nav.append(_btn("⬅️ السابق", "srv_dl_topics:%s:%d" % (server_id, page - 1)))
    nav.append(_btn("%d/%d" % (page + 1, (len(topics) - 1) // TOPICS_PER_PAGE + 1), "srv_dl_noop"))
    if start + TOPICS_PER_PAGE < len(topics):
        nav.append(_btn("التالي ➡️", "srv_dl_topics:%s:%d" % (server_id, page + 1)))
    rows.append(nav)

    rows.append([_btn("🔄 تحديث القائمة", "srv_dl_refresh:%s" % server_id),
                 _btn("🧹 تفريغ القنوات", "srv_dl_clear:" + server_id)])
    rows.append([_btn("🔙 رجوع للسيرفر", "srv_view:" + server_id)])
    return "\n".join(lines), _kb(rows)


def _dl_progress_message(server_id):
    return ("⏳ <b>جاري سحب كل مواضيع دراما لايف…</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "المواضيع كثيرة (265) والسحب ياخد دقايق. رح أخبرك أول ما يخلص — "
            "لا تسكّر البوت، وباقي الأزرار شغالة عادي.")


def start_bulk_import(bot, chat_id, server_id):
    """سحب كل المواضيع في الخلفية مع تقرير تقدّم."""
    if server_id in _DL_SYNCING:
        bot.send_message(chat_id, "⏳ السحب شغّال أصلًا على هذا السيرفر… استنى شوي.")
        return
    server = servers_store.get_server(server_id)
    if not server:
        bot.send_message(chat_id, "⚠️ السيرفر غير موجود.")
        return

    _DL_SYNCING.add(server_id)

    def worker():
        msg = None
        try:
            msg = bot.send_message(chat_id, _dl_progress_message(server_id), parse_mode="HTML")
        except Exception:
            msg = None
        try:
            topics = dl_topics(server_id, refresh=True)
            total = len(topics)
            added_total = 0
            for i, t in enumerate(topics):
                try:
                    res = providers.import_topic(server, t["id"], t.get("name", ""))
                    added_total += res.get("added", 0)
                except Exception:
                    pass
                if msg and (i + 1) % 15 == 0:
                    try:
                        bot.edit_message_text(
                            "⏳ <b>سحب دراما لايف</b>\n━━━━━━━━━━━━━━━━━━━━━━\n"
                            "• خلّصت <b>%d/%d</b> موضوع\n• القنوات المضافة: <b>%d</b>" % (
                                i + 1, total, added_total),
                            chat_id, msg.message_id, parse_mode="HTML")
                    except Exception:
                        pass
            count = providers.section_channel_count(server)
            text = ("✅ <b>خلص سحب دراما لايف</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━━━\n"
                    "• المواضيع: <b>%d</b>\n• أضيف الآن: <b>%d</b> قناة\n"
                    "• إجمالي قنوات القسم في التطبيق: <b>%d</b>" % (total, added_total, count))
            if msg:
                try:
                    bot.edit_message_text(text, chat_id, msg.message_id, parse_mode="HTML")
                except Exception:
                    bot.send_message(chat_id, text, parse_mode="HTML")
            else:
                bot.send_message(chat_id, text, parse_mode="HTML")
        except Exception as exc:
            try:
                bot.send_message(chat_id, "⚠️ توقف السحب: %s" % str(exc)[:200])
            except Exception:
                pass
        finally:
            _DL_SYNCING.discard(server_id)

    threading.Thread(target=worker, daemon=True).start()


def render_card(server_id):
    s = servers_store.get_server(server_id)
    if not s:
        return "⚠️ السيرفر غير موجود.", _kb([[ _btn("🔙 رجوع", "srv_menu") ]])

    cfg = s.get("config") or {}
    auth = cfg.get("auth") or {}
    crypto = cfg.get("crypto") or {}
    base = cfg.get("base_url", "")

    lines = [
        "🖥️ <b>%s</b>" % s.get("name", ""),
        "━━━━━━━━━━━━━━━━━━━━━━",
        "• المعرّف: <code>%s</code>" % s.get("id", ""),
        "• النوع: <code>%s</code>" % s.get("preset", ""),
        "• الحالة: %s" % ("✅ مفعّل" if s.get("enabled", True) else "⛔ معطّل"),
        "• الرابط: <code>%s</code>" % (base or "—"),
        "• الترتيب: <b>%s</b>" % s.get("order", 50),
        "• التشغيل: %s" % ("مباشر" if str(cfg.get("play")) == "direct" else "عبر الوسيط (المفاتيح محمية)"),
    ]

    if auth.get("mode") == "header":
        lines.append("• الهيدر: <code>%s: %s</code>" % (auth.get("header", ""), servers_store.mask_secret(auth.get("value"))))
    elif auth.get("mode") == "hmac":
        lines.append("• HMAC: <code>%s</code> · المفتاح %s" % (auth.get("header", ""), servers_store.mask_secret(auth.get("secret"))))
    if str(crypto.get("mode", "none")) != "none":
        lines.append("• التشفير: %s · المفتاح %s" % (crypto.get("mode"), servers_store.mask_secret(crypto.get("key"))))

    lines.append("• المسارات: أقسام <code>%s</code> · قنوات <code>%s</code>" % (
        (cfg.get("categories") or {}).get("path", "—"), (cfg.get("channels") or {}).get("path", "—")))

    if providers.is_dramalive(s):
        rows = [
            [_btn("📂 إضافة موضوع وقنواته", "srv_dl_topics:%s:0" % server_id)],
            [_btn("🔄 سحب كل المواضيع", "srv_sync:" + server_id),
             _btn("🧹 تفريغ القنوات", "srv_dl_clear:" + server_id)],
            [_btn("🧪 اختبار الاتصال", "srv_test:" + server_id),
             _btn("🔢 الترتيب", "srv_order:" + server_id)],
            [_btn("✏️ تعديل", "srv_edit:" + server_id)],
            [(_btn("⛔ تعطيل", "srv_toggle:" + server_id) if s.get("enabled", True)
              else _btn("✅ تفعيل", "srv_toggle:" + server_id)),
             _btn("🗑️ حذف", "srv_del:" + server_id)],
            [_btn("🧩 تعديل متقدم (JSON)", "srv_json:" + server_id)],
            [_btn("🔙 رجوع للقائمة", "srv_menu")],
        ]
        lines.append("• قنوات القسم: <b>%d</b>" % providers.section_channel_count(s))
        return "\n".join(lines), _kb(rows)

    rows = [
        [_btn("🧪 اختبار الاتصال", "srv_test:" + server_id)],
        [_btn("🔄 سحب القنوات إلى القسم", "srv_sync:" + server_id)],
        [_btn("✏️ تعديل", "srv_edit:" + server_id)],
        [(_btn("⛔ تعطيل", "srv_toggle:" + server_id) if s.get("enabled", True)
          else _btn("✅ تفعيل", "srv_toggle:" + server_id)),
         _btn("🔢 الترتيب", "srv_order:" + server_id)],
        [_btn("🧩 تعديل متقدم (JSON)", "srv_json:" + server_id)],
        [_btn("🗑️ حذف", "srv_del:" + server_id)],
        [_btn("🔙 رجوع للقائمة", "srv_menu")],
    ]
    return "\n".join(lines), _kb(rows)


EDIT_FIELDS = [
    ("name", "✏️ الاسم"),
    ("base_url", "🌐 الرابط الأساسي"),
    ("auth_value", "🔑 المفتاح / قيمة الهيدر"),
    ("auth_header", "🏷️ اسم الهيدر"),
    ("auth_secret", "🔏 مفتاح HMAC"),
    ("crypto_key", "🗝️ مفتاح التشفير"),
    ("crypto_iv", "🧩 IV"),
    ("channels_path", "📺 مسار القنوات"),
    ("stream_path", "▶️ مسار التشغيل"),
    ("json_items", "🧭 مسار عناصر JSON"),
    ("play", "🔀 نوع التشغيل (proxy/direct)"),
    ("icon", "🎨 الأيقونة"),
    ("banner", "🖼️ صورة القسم"),
]


def render_edit(server_id):
    s = servers_store.get_server(server_id)
    if not s:
        return "⚠️ السيرفر غير موجود.", _kb([[_btn("🔙 رجوع", "srv_menu")]])
    rows = []
    pair = []
    for key, label in EDIT_FIELDS:
        pair.append(_btn(label, "srv_set:%s:%s" % (server_id, key)))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([_btn("🔙 رجوع للسيرفر", "srv_view:" + server_id)])
    return ("✏️ <b>تعديل: %s</b>\n━━━━━━━━━━━━━━━━━━━━━━\nاختر الحقل اللي بدك تغيّره."
            % s.get("name", "")), _kb(rows)


# ---------------------------------------------------------------------------
# خطوات الإضافة (كل خطوة: مفتاح الحقل + نص السؤال)
# ---------------------------------------------------------------------------

STEPS = {
    "m3u": [("name", "✏️ أرسل <b>اسم السيرفر</b> كما سيظهر في التطبيق."),
            ("base_url", "🔗 أرسل <b>رابط ملف M3U/M3U8</b> الكامل.")],
    "json": [("name", "✏️ أرسل <b>اسم السيرفر</b>."),
             ("base_url", "🌐 أرسل <b>الرابط الأساسي</b> للـ API (مثال: https://api.site.com/v1).")],
    "dramalive": [("name", "✏️ أرسل <b>اسم السيرفر</b>."),
                  ("base_url", "🌐 أرسل <b>الرابط الأساسي</b> لدراما لايف (مثال: https://api.site.com).")],
    "yacine": [("name", "✏️ أرسل <b>اسم السيرفر</b>."),
               ("base_url", "🌐 أرسل <b>الرابط الأساسي</b>."),
               ("auth_value", "🔑 أرسل <b>قيمة الهيدر</b> (المفتاح/التوكن). اكتب <b>تخطي</b> إذا ما فيه.")],
    "os": [("name", "✏️ أرسل <b>اسم السيرفر</b>."),
           ("base_url", "🌐 أرسل <b>الرابط الأساسي</b> (ينتهي عادة بـ /api/vX)."),
           ("auth_header", "🏷️ أرسل <b>اسم الهيدر</b> الخاص بالتعريف (مثال: id). اكتب تخطي إذا ما فيه."),
           ("auth_value", "🔑 أرسل <b>قيمة الهيدر</b>. اكتب تخطي إذا ما فيه."),
           ("crypto_key", "🗝️ أرسل <b>مفتاح AES</b> (hex). اكتب تخطي إذا ما فيه تشفير."),
           ("crypto_iv", "🧩 أرسل <b>IV</b> (hex). اكتب تخطي إذا ما فيه.")],
    "hmac": [("name", "✏️ أرسل <b>اسم السيرفر</b>."),
             ("base_url", "🌐 أرسل <b>الرابط الأساسي</b>."),
             ("auth_secret", "🔏 أرسل <b>مفتاح HMAC</b> (سرّي)."),
             ("auth_header", "🏷️ أرسل <b>اسم هيدر التوقيع</b> (مثال: X-Client-Auth). اكتب تخطي للافتراضي.")],
}


def step_prompt(preset, index):
    steps = STEPS.get(preset) or STEPS["json"]
    if index >= len(steps):
        return None
    return steps[index][1]


def step_field(preset, index):
    steps = STEPS.get(preset) or STEPS["json"]
    if index >= len(steps):
        return None
    return steps[index][0]


def finish_text(server, report=None):
    lines = ["✅ <b>تم حفظ السيرفر</b>",
             "━━━━━━━━━━━━━━━━━━━━━━",
             "• الاسم: <b>%s</b>" % server.get("name", ""),
             "• المعرّف: <code>%s</code>" % server.get("id", ""),
             "• ظهر كقسم في التطبيق مباشرة."]
    if report:
        if report.get("ok"):
            lines += ["", "🧪 <b>نتيجة الاختبار:</b>",
                      "• أقسام: %s" % report.get("categories", 0),
                      "• قنوات: %s" % report.get("channels", 0)]
            if report.get("sample"):
                lines.append("• مثال: %s" % report.get("sample"))
        else:
            lines += ["", "⚠️ الاختبار ما رجّع بيانات — راجع الرابط/المفاتيح/المسارات من «تعديل»."]
    return "\n".join(lines), _kb([
        [_btn("🔄 سحب القنوات الآن", "srv_sync:" + server.get("id", ""))],
        [_btn("🖥️ بطاقة السيرفر", "srv_view:" + server.get("id", ""))],
        [_btn("🔙 قائمة السيرفرات", "srv_menu")],
    ])


# ---------------------------------------------------------------------------
# تنفيذ الأزرار
# ---------------------------------------------------------------------------

FIELD_PROMPTS = {
    "name": "✏️ أرسل الاسم الجديد للسيرفر.",
    "base_url": "🌐 أرسل الرابط الأساسي الجديد (يبدأ بـ http).",
    "auth_value": "🔑 أرسل قيمة الهيدر/المفتاح الجديدة. اكتب <b>حذف</b> لمسحها.",
    "auth_header": "🏷️ أرسل اسم الهيدر الجديد. اكتب <b>حذف</b> لمسحه.",
    "auth_secret": "🔏 أرسل مفتاح HMAC الجديد. اكتب <b>حذف</b> لمسحه.",
    "crypto_key": "🗝️ أرسل مفتاح التشفير الجديد. اكتب <b>حذف</b> لمسحه.",
    "crypto_iv": "🧩 أرسل IV الجديد. اكتب <b>حذف</b> لمسحه.",
    "channels_path": "📺 أرسل مسار جلب القنوات (يدعم {cat} و{page}).",
    "stream_path": "▶️ أرسل مسار تشغيل القناة (يدعم {id} و{cat}).",
    "json_items": "🧭 أرسل مسار مصفوفة العناصر داخل الاستجابة (مثال: data أو data.items).",
    "play": "🔀 أرسل <b>proxy</b> (المفاتيح محمية عبر سيرفرك) أو <b>direct</b> (روابط مباشرة).",
    "icon": "🎨 أرسل اسم الأيقونة (tv / sport / movie / star / bolt ...).",
    "banner": "🖼️ أرسل رابط صورة القسم.",
}


def _apply_field(cfg, field, value):
    """يضع القيمة في المكان الصحيح داخل config."""
    cfg = dict(cfg or {})
    cfg.setdefault("auth", {})
    cfg.setdefault("crypto", {})
    cfg.setdefault("json", {})
    cfg.setdefault("categories", {})
    cfg.setdefault("channels", {})
    cfg.setdefault("stream", {})

    if field == "base_url":
        cfg["base_url"] = value
    elif field == "auth_value":
        cfg.setdefault("auth", {})
        cfg["auth"]["mode"] = "header" if str(cfg["auth"].get("mode", "none")) == "none" else cfg["auth"].get("mode")
        cfg["auth"]["value"] = value
    elif field == "auth_header":
        cfg["auth"]["header"] = value
    elif field == "auth_secret":
        cfg["auth"]["mode"] = "hmac" if value else "none"
        cfg["auth"]["secret"] = value
    elif field == "crypto_key":
        cfg["crypto"]["key"] = value
        if value:
            cfg["crypto"]["mode"] = cfg["crypto"].get("mode") if cfg["crypto"].get("mode") not in (None, "none") else "aes-cbc"
    elif field == "crypto_iv":
        cfg["crypto"]["iv"] = value
    elif field == "channels_path":
        cfg["channels"]["path"] = value
    elif field == "stream_path":
        cfg["stream"]["path"] = value
    elif field == "json_items":
        cfg["json"]["items"] = value
    elif field == "play":
        cfg["play"] = "direct" if value.lower().startswith("direct") else "proxy"
    return cfg


def handle_wizard_value(bot, chat_id, user_id, state, text, user_states, reply):
    """
    يعالج قيمة أُرسلت في خطوة الإضافة. يرجع True إذا استُهلكت الرسالة.
    """
    preset = state.get("preset", "json")
    index = int(state.get("index", 0))
    data = state.setdefault("data", {})
    field = step_field(preset, index)
    if field is None:
        user_states.pop(user_id, None)
        return False

    skip_words = ("تخطي", "skip", "-")
    value = "" if text.strip().lower() in skip_words else text.strip()

    if field == "name":
        data["name"] = text.strip()
    elif field == "base_url":
        data["base_url"] = value
    elif field == "auth_value":
        data.setdefault("_fields", {})["auth_value"] = value
    elif field == "auth_header":
        data.setdefault("_fields", {})["auth_header"] = value
    elif field == "auth_secret":
        data.setdefault("_fields", {})["auth_secret"] = value
    elif field == "crypto_key":
        data.setdefault("_fields", {})["crypto_key"] = value
    elif field == "crypto_iv":
        data.setdefault("_fields", {})["crypto_iv"] = value

    index += 1
    state["index"] = index
    nxt = step_prompt(preset, index)

    if nxt:
        user_states[user_id] = state
        reply(nxt)
        return True

    # انتهت الخطوات → احفظ
    user_states.pop(user_id, None)
    config = servers_store.preset_defaults(preset)
    config["base_url"] = data.get("base_url", "")
    for f, v in (data.get("_fields") or {}).items():
        config = _apply_field(config, f, v)

    try:
        server, _ = servers_store.upsert_server({
            "name": data.get("name", ""),
            "preset": preset,
            "config": config,
            "enabled": True,
        })
    except ValueError as exc:
        reply("⚠️ %s" % str(exc))
        return True

    try:
        import sections_store
        sections_store.upsert_section({
            "id": server["section_id"], "name": server["name"],
            "icon": server.get("icon", "tv"), "order": server.get("order", 50),
            "server_id": server["id"], "dynamic": True,
        })
    except Exception:
        pass

    report = None
    try:
        report = providers.test_server(server)
    except Exception:
        report = None

    text_out, kb = finish_text(server, report)
    bot.send_message(chat_id, text_out, reply_markup=kb, parse_mode="HTML")
    return True


def handle_callbacks(bot, call, user_states, edit):
    """
    كل أزرار السيرفرات. edit(text, kb) تعدّل رسالة البوت الحالية.
    يرجع True إذا كان الزر يخص السيرفرات.
    """
    data = call.data or ""
    chat_id = call.message.chat.id
    user_id = call.from_user.id
    if not data.startswith("srv_"):
        return False

    if data == "srv_menu":
        user_states.pop(user_id, None)
        text, kb = render_list()
        edit(text, kb)
        return True

    if data == "srv_add":
        text, kb = render_presets()
        edit(text, kb)
        return True

    if data.startswith("srv_add_preset:"):
        preset = data.split(":", 1)[1]
        user_states[user_id] = {"action": "srv_wizard", "preset": preset, "index": 0, "data": {}}
        prompt = step_prompt(preset, 0) or "✏️ أرسل اسم السيرفر."
        kb = _kb([[_btn("❌ إلغاء", "srv_menu")]])
        edit("➕ <b>سيرفر جديد</b> · <code>%s</code>\n━━━━━━━━━━━━━━━━━━━━━━\n%s" % (preset, prompt), kb)
        return True

    if data == "srv_dl_quick":
        user_states.pop(user_id, None)
        edit("⏳ عم أنشئ سيرفر دراما لايف وأعبّي إعداداته تلقائيًا…", _kb([[_btn("…", "srv_dl_noop")]]))
        try:
            server = create_or_update_dramalive()
        except Exception as exc:
            edit("⚠️ ما قدرت أنشئ السيرفر: %s" % str(exc), _kb([[_btn("🔙 رجوع", "srv_menu")]]))
            return True
        try:
            report = providers.test_server(server)
        except Exception:
            report = {"ok": False}
        if report.get("ok"):
            note = ("✅ <b>دراما لايف جاهز</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━━━\n"
                    "• المواضيع: <b>%d</b>\n• قنوات أول موضوع: <b>%d</b>\n"
                    "• مثال: %s\n\n"
                    "اضغط «📂 إضافة موضوع وقنواته» واختار أي موضوع (مباريات مباشرة، مصر، …) "
                    "وقنواته تنزل بقسمه داخل التطبيق فورًا." % (
                        report.get("categories", 0), report.get("channels", 0), report.get("sample", "—")))
        else:
            note = ("⚠️ اتصال دراما لايف ما رجّع بيانات الآن. السيرفر انحفظ — جرّب "
                    "«🧪 اختبار الاتصال» بعد شوي أو استخدم «تعديل» لتغيير المرآة.")
        providers.clear_cache(server.get("id"))
        text, kb = render_card(server.get("id"))
        edit(note + "\n\n" + text, kb)
        return True

    if data == "srv_dl_noop":
        return True

    if data.startswith("srv_dl_refresh:"):
        sid = data.split(":", 1)[1] if ":" in data else ""
        _DL_TOPICS.pop(sid, None)
        providers.clear_cache(sid)
        text, kb = render_dl_topics(sid, 0, "🔄 تم تحديث القائمة من المزوّد.")
        edit(text, kb)
        return True

    if data.startswith("srv_dl_topics:"):
        parts = data.split(":")
        sid = parts[1] if len(parts) > 1 else ""
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        text, kb = render_dl_topics(sid, page)
        edit(text, kb)
        return True

    if data.startswith("srv_dl_imp:"):
        parts = data.split(":")
        sid = parts[1] if len(parts) > 1 else ""
        try:
            idx = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            idx = 0
        server = servers_store.get_server(sid)
        topics = dl_topics(sid)
        if not server or not topics or idx >= len(topics):
            text, kb = render_dl_topics(sid, 0)
            edit("⚠️ الموضوع غير متاح — أحدّث القائمة.\n\n" + text, kb)
            return True
        topic = topics[idx]
        edit("⏳ عم أسحب قنوات «%s»…" % topic.get("name", ""), _kb([[_btn("…", "srv_dl_noop")]]))
        try:
            res = providers.import_topic(server, topic["id"], topic.get("name", ""))
            note = ("✅ <b>تمت الإضافة</b>\n"
                    "• الموضوع: <b>%s</b>\n• قنواته: <b>%d</b>\n• أضيف جديد: <b>%d</b>\n"
                    "• إجمالي قنوات القسم: <b>%d</b>" % (
                        topic.get("name", ""), res.get("fetched", 0),
                        res.get("added", 0), res.get("total", 0)))
        except Exception as exc:
            note = "⚠️ فشل سحب الموضوع: %s" % str(exc)[:200]
        page = idx // TOPICS_PER_PAGE
        text, kb = render_dl_topics(sid, page, note)
        edit(text, kb)
        return True

    if data.startswith("srv_dl_clear:"):
        sid = data.split(":", 1)[1] if ":" in data else ""
        server = servers_store.get_server(sid)
        if not server:
            edit("⚠️ السيرفر غير موجود.", _kb([[_btn("🔙", "srv_menu")]]))
            return True
        removed = providers.clear_section_channels(server)
        text, kb = render_card(sid)
        edit("🧹 تم تفريغ القنوات (%d قناة) — القسم نفسه باقي.\n\n%s" % (removed, text), kb)
        return True

    parts = data.split(":")
    action = parts[0]
    sid = parts[1] if len(parts) > 1 else ""

    if action == "srv_view":
        text, kb = render_card(sid)
        edit(text, kb)
        return True

    if action == "srv_edit":
        text, kb = render_edit(sid)
        edit(text, kb)
        return True

    if action == "srv_toggle":
        server = servers_store.get_server(sid)
        if not server:
            edit("⚠️ السيرفر غير موجود.", _kb([[_btn("🔙", "srv_menu")]]))
            return True
        new_state = not server.get("enabled", True)
        server = servers_store.set_enabled(sid, new_state)
        try:
            import sections_store
            sections_store.upsert_section({
                "id": server.get("section_id") or sid,
                "name": server.get("name"),
                "icon": server.get("icon", "tv"),
                "order": server.get("order", 50),
                "server_id": sid,
                "dynamic": True,
                "hidden": not new_state,
            })
        except Exception:
            pass
        providers.clear_cache(sid)
        text, kb = render_card(sid)
        edit(("✅ تم تفعيل السيرفر.\n\n" if new_state else "⛔ تم تعطيل السيرفر (اختفى من التطبيق).\n\n") + text, kb)
        return True

    if action == "srv_del":
        server = servers_store.get_server(sid)
        if not server:
            edit("⚠️ السيرفر غير موجود.", _kb([[_btn("🔙", "srv_menu")]]))
            return True
        edit("🗑️ <b>تأكيد الحذف</b>\n\nسيتم حذف «%s» وقسمه من التطبيق نهائيًا." % server.get("name", ""),
             _kb([[_btn("✅ نعم، احذف", "srv_del_ok:" + sid), _btn("❌ رجوع", "srv_view:" + sid)]]))
        return True

    if action == "srv_del_ok":
        server = servers_store.get_server(sid)
        ok = servers_store.delete_server(sid)
        if server:
            try:
                import sections_store
                sections_store.delete_section(server.get("section_id") or sid)
            except Exception:
                pass
        providers.clear_cache(sid)
        text, kb = render_list()
        edit(("🗑️ تم حذف السيرفر وقسمه.\n\n" if ok else "⚠️ السيرفر غير موجود.\n\n") + text, kb)
        return True

    if action == "srv_test":
        server = servers_store.get_server(sid)
        if not server:
            edit("⚠️ السيرفر غير موجود.", _kb([[_btn("🔙", "srv_menu")]]))
            return True
        providers.clear_cache(sid)
        try:
            report = providers.test_server(server)
        except Exception as exc:
            report = {"ok": False, "error": str(exc)}
        if report.get("ok"):
            msg = ("🧪 <b>الاختبار نجح</b>\n"
                   "• أقسام: %s\n• قنوات: %s\n• مثال: %s" % (
                       report.get("categories", 0), report.get("channels", 0), report.get("sample", "—")))
        else:
            msg = ("🧪 <b>الاختبار فشل</b>\n"
                   "ما رجّع بيانات. تحقق من: الرابط، المفاتيح، الهيدرز، والمسارات (تعديل متقدم).")
        text, kb = render_card(sid)
        edit(msg + "\n\n" + text, kb)
        return True

    if action == "srv_sync":
        server = servers_store.get_server(sid)
        if not server:
            edit("⚠️ السيرفر غير موجود.", _kb([[_btn("🔙", "srv_menu")]]))
            return True
        if providers.is_dramalive(server):
            edit("⏳ بدأت سحب كل مواضيع دراما لايف بالخلفية — رح يوصلك تقرير أول ما يخلص.",
                 _kb([[_btn("🔙 رجوع للسيرفر", "srv_view:" + sid)]]))
            start_bulk_import(bot, chat_id, sid)
            return True
        try:
            count = providers.import_into_section(server)
        except Exception:
            count = 0
        text, kb = render_card(sid)
        edit(("🔄 تم سحب <b>%d</b> قناة إلى قسم السيرفر داخل التطبيق.\n\n" % count) + text, kb)
        return True

    if action == "srv_order":
        user_states[user_id] = {"action": "srv_order", "id": sid}
        edit("🔢 أرسل رقم الترتيب (1 = الأول في التطبيق).",
             _kb([[_btn("❌ إلغاء", "srv_view:" + sid)]]))
        return True

    if action == "srv_json":
        server = servers_store.get_server(sid)
        if not server:
            edit("⚠️ السيرفر غير موجود.", _kb([[_btn("🔙", "srv_menu")]]))
            return True
        sample = {
            "name": server.get("name"),
            "preset": server.get("preset"),
            "icon": server.get("icon"),
            "order": server.get("order"),
            "enabled": server.get("enabled", True),
            "config": server.get("config", {}),
        }
        user_states[user_id] = {"action": "srv_json", "id": sid}
        edit("🧩 <b>تحكّم كامل (JSON)</b>\n"
             "━━━━━━━━━━━━━━━━━━━━━━\n"
             "عدّل أي حقل (headers / auth / crypto / paths / json mapping / play) وأرسل الكائن كاملًا.\n\n"
             "<b>البنية الحالية:</b>\n<pre>%s</pre>" % json.dumps(sample, ensure_ascii=False, indent=1)[:3000],
             _kb([[_btn("❌ إلغاء", "srv_view:" + sid)]]))
        return True

    if action == "srv_set":
        field = parts[2] if len(parts) > 2 else ""
        if field not in FIELD_PROMPTS:
            edit("⚠️ حقل غير معروف.", _kb([[_btn("🔙", "srv_edit:" + sid)]]))
            return True
        user_states[user_id] = {"action": "srv_set", "id": sid, "field": field}
        edit(FIELD_PROMPTS[field], _kb([[_btn("❌ إلغاء", "srv_edit:" + sid)]]))
        return True

    return False


def handle_text(bot, message, user_id, state, text, user_states):
    """يرجع True إذا كانت الرسالة تخص ويزارد السيرفرات."""
    action = state.get("action")

    if action == "srv_wizard":
        return handle_wizard_value(
            bot, message.chat.id, user_id, state, text, user_states,
            lambda t: bot.reply_to(message, t, parse_mode="HTML"))

    if action == "srv_order":
        sid = state.get("id", "")
        user_states.pop(user_id, None)
        try:
            order = int(text.strip())
        except ValueError:
            bot.reply_to(message, "⚠️ أرسل رقمًا صحيحًا.")
            return True
        servers_store.set_order(sid, order)
        server = servers_store.get_server(sid)
        if server:
            try:
                import sections_store
                sections_store.upsert_section({
                    "id": server.get("section_id") or sid,
                    "name": server.get("name"),
                    "icon": server.get("icon", "tv"),
                    "order": order,
                    "server_id": sid,
                    "dynamic": True,
                    "hidden": not server.get("enabled", True),
                })
            except Exception:
                pass
        text_out, kb = render_card(sid)
        bot.reply_to(message, "✅ تم تحديث الترتيب إلى %d.\n\n%s" % (order, text_out),
                     reply_markup=kb, parse_mode="HTML")
        return True

    if action == "srv_json":
        sid = state.get("id", "")
        user_states.pop(user_id, None)
        try:
            payload = json.loads(text)
            if not isinstance(payload, dict):
                raise ValueError("لازم كائن JSON")
        except Exception:
            bot.reply_to(message, "⚠️ JSON غير صالح. أعد المحاولة من بطاقة السيرفر.")
            return True
        payload["id"] = sid
        try:
            server, _ = servers_store.upsert_server(payload, server_id=sid)
        except ValueError as exc:
            bot.reply_to(message, "⚠️ %s" % str(exc))
            return True
        providers.clear_cache(sid)
        text_out, kb = render_card(sid)
        bot.reply_to(message, "✅ تم حفظ الإعدادات المتقدمة.\n\n" + text_out,
                     reply_markup=kb, parse_mode="HTML")
        return True

    if action == "srv_set":
        sid = state.get("id", "")
        field = state.get("field", "")
        user_states.pop(user_id, None)
        server = servers_store.get_server(sid)
        if not server:
            bot.reply_to(message, "⚠️ السيرفر غير موجود.")
            return True

        payload = {
            "name": server.get("name"),
            "preset": server.get("preset"),
            "icon": server.get("icon"),
            "order": server.get("order"),
            "banner": server.get("banner"),
            "enabled": server.get("enabled", True),
            "config": json.loads(json.dumps(server.get("config") or {})),
        }
        value = text.strip()
        if value.lower() in ("حذف", "delete", "-"):
            value = ""

        if field == "name":
            payload["name"] = value
        elif field in ("icon", "banner"):
            payload[field] = value
        else:
            payload["config"] = _apply_field(payload["config"], field, value)

        try:
            server, _ = servers_store.upsert_server(payload, server_id=sid)
        except ValueError as exc:
            bot.reply_to(message, "⚠️ %s" % str(exc))
            return True

        providers.clear_cache(sid)
        try:
            import sections_store
            sections_store.upsert_section({
                "id": server.get("section_id") or sid,
                "name": server.get("name"),
                "icon": server.get("icon", "tv"),
                "order": server.get("order", 50),
                "banner": server.get("banner", ""),
                "server_id": sid,
                "dynamic": True,
                "hidden": not server.get("enabled", True),
            })
        except Exception:
            pass

        text_out, kb = render_card(sid)
        bot.reply_to(message, "✅ تم الحفظ.\n\n" + text_out, reply_markup=kb, parse_mode="HTML")
        return True

    return False
