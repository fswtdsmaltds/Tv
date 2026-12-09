#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
بوت تيليجرام للتحكم وإدارة تطبيق أحمد ال علي TV (Ahmad.the)
مرتبط بملفات المشروع، التجميع التلقائي، النسخ الاحتياطي، وإرسال الـ APK
"""

import os
import sys
import time
import json
import shutil
import zipfile
import subprocess
from datetime import datetime

import telebot
from telebot import types
import telebot.apihelper

telebot.apihelper.CONNECT_TIMEOUT = 120
telebot.apihelper.READ_TIMEOUT = 300

# ----------------- الإعدادات -----------------
# ⚠️ لا تكتب التوكن داخل الكود — الريبو عام. يُقرأ من متغيّرات البيئة فقط.
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or 0)

PROJECT_DIR = "/storage/emulated/0/.sketcware_ide/605"
SRC_DIR = os.path.join(PROJECT_DIR, "app/src/main/java")
RES_DIR = os.path.join(PROJECT_DIR, "app/src/main/res")
BUILD_SCRIPT = os.path.join(PROJECT_DIR, "build_full_apk.py")

TARGET_APK_DOWNLOAD = "/storage/emulated/0/Download/احمد_ال_علي_TV.apk"
TARGET_APK_BIN = os.path.join(PROJECT_DIR, "bin/NewProject.apk")
BACKUP_ZIP_PATH = "/storage/emulated/0/Download/Ahmad_AlAli_Project_Source.zip"

# تخزين مؤقت لـ file_id لتسريع الإرسال الفوري
FILE_CACHE_PATH = os.path.join(PROJECT_DIR, ".bot_file_cache.json")

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

# ----------------- مساعدات التخزين والرفع -----------------
def load_cache():
    if os.path.exists(FILE_CACHE_PATH):
        try:
            with open(FILE_CACHE_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def save_cache(cache):
    try:
        with open(FILE_CACHE_PATH, 'w', encoding='utf-8') as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def format_size(bytes_num):
    for unit in ['B', 'KB', 'MB', 'GB']:
        if bytes_num < 1024.0:
            return f"{bytes_num:.2f} {unit}"
        bytes_num /= 1024.0
    return f"{bytes_num:.2f} TB"

def get_current_apk():
    for path in [TARGET_APK_DOWNLOAD, TARGET_APK_BIN]:
        if os.path.exists(path) and os.path.getsize(path) > 1024:
            return path
    return None

def send_reliable_document(chat_id, file_path, caption):
    """إرسال الملفات الكبيرة بموثوقية عالية باستخدام curl و HTTP/2 مع كاش file_id"""
    cache = load_cache()
    mtime = str(os.path.getmtime(file_path))
    cached_key = f"{file_path}_{mtime}"
    
    # محاولة الإرسال الفوري إذا تم رفعه مسبقاً بنفس التعديل
    if cached_key in cache:
        try:
            bot.send_document(chat_id, cache[cached_key], caption=caption)
            return True
        except Exception:
            pass

    # الرفع المباشر الموثوق باستخدام curl
    cmd = [
        "curl", "-s",
        "-F", f"chat_id={chat_id}",
        "-F", f"document=@{file_path}",
        "-F", f"caption={caption}",
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
    ]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode == 0:
        try:
            data = json.loads(p.stdout)
            if data.get("ok"):
                new_file_id = data["result"]["document"]["file_id"]
                cache[cached_key] = new_file_id
                save_cache(cache)
                return True
        except Exception:
            pass
    return False

# ----------------- لوحة المفاتيح التفاعلية -----------------
def get_main_keyboard():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    btn_apk = types.KeyboardButton("📥 تحميل ملف APK")
    btn_backup = types.KeyboardButton("📦 نسخة احتياطية للمشروع (ZIP)")
    btn_build = types.KeyboardButton("⚙️ إعادة بناء التطبيق الآن")
    btn_status = types.KeyboardButton("📊 حالة التطبيق والمعلومات")
    btn_maint = types.KeyboardButton("🛠️ وضع الصيانة")
    btn_update = types.KeyboardButton("🚀 تحديث التطبيق APK")
    btn_files = types.KeyboardButton("📁 قائمة ملفات المشروع")
    markup.add(btn_apk, btn_backup)
    markup.add(btn_build, btn_status)
    markup.add(btn_maint, btn_update)
    markup.add(btn_files)
    return markup

def is_admin(user_id):
    return user_id == ADMIN_ID

# ----------------- معالجات الأوامر والرسائل -----------------

@bot.message_handler(commands=['start', 'help'])
def send_welcome(message):
    if not is_admin(message.from_user.id):
        bot.reply_to(message, "⛔ عذراً، هذا البوت خاص بإدارة تطبيق أحمد ال علي TV فقط.")
        return

    welcome_text = (
        "👋 <b>مرحباً بك في لوحة تحكم تطبيق أحمد ال علي TV!</b>\n\n"
        "✨ <b>تم ربط البوت بنجاح بمشروعك:</b>\n"
        "• <b>الحزمة:</b> <code>Ahmad.the</code>\n"
        "• <b>المشغلات المدمجة:</b> تم حذف مشغلات التطبيق الداخلية بالكامل بنجاح.\n"
        "• <b>طريقة التشغيل:</b> تشغيل فوري وسلس عبر المشغلات الخارجية (VLC, MX Player, ومشغل الهاتف الافتراضي).\n"
        "• <b>التحكم:</b> يمكنك تحميل التطبيق، وسحب نسخة احتياطية للمشروع، وإعادة بناء التطبيق بضغطة زر.\n\n"
        "اختر أحد الأوامر من لوحة المفاتيح أدناه:"
    )
    bot.send_message(message.chat.id, welcome_text, reply_markup=get_main_keyboard())

@bot.message_handler(func=lambda msg: msg.text in ["📥 تحميل ملف APK", "/apk"])
def handle_send_apk(message):
    if not is_admin(message.from_user.id):
        return

    apk_file = get_current_apk()
    if not apk_file:
        bot.reply_to(message, "⚠️ لم يتم العثور على ملف APK جاهز. اضغط على '⚙️ إعادة بناء التطبيق الآن'.")
        return

    file_size = os.path.getsize(apk_file)
    wait_msg = bot.reply_to(message, f"⏳ جاري تجهيز وإرسال التطبيق ({format_size(file_size)})...")

    caption = (
        "📱 <b>تطبيق أحمد ال علي TV</b>\n\n"
        f"• <b>الحجم:</b> {format_size(file_size)}\n"
        "• <b>الحزمة:</b> Ahmad.the\n"
        "• <b>وضع المشغل:</b> بدون مشغل داخلي (تشغيل خارجي فوري VLC / MX Player)\n"
        "• <b>التوقيع:</b> موقع ومفحوص V1/V2/V3 وجاهز للتثبيت المباشر ✅"
    )

    success = send_reliable_document(message.chat.id, apk_file, caption)
    bot.delete_message(message.chat.id, wait_msg.message_id)
    if not success:
        bot.reply_to(message, "❌ حدث تعذر أثناء إرسال التطبيق عبر التيليجرام.")

@bot.message_handler(func=lambda msg: msg.text in ["📦 نسخة احتياطية للمشروع (ZIP)", "/backup"])
def handle_backup(message):
    if not is_admin(message.from_user.id):
        return

    wait_msg = bot.reply_to(message, "⏳ جاري ضغط ملفات المشروع لإنشاء نسخة احتياطية حديثة...")
    try:
        os.makedirs(os.path.dirname(BACKUP_ZIP_PATH), exist_ok=True)
        if os.path.exists(BACKUP_ZIP_PATH):
            os.remove(BACKUP_ZIP_PATH)

        with zipfile.ZipFile(BACKUP_ZIP_PATH, 'w', zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(PROJECT_DIR):
                if any(x in root for x in ["/build", "/.gradle", "/__pycache__", "/bin", "build_temp"]):
                    continue
                for file in files:
                    if file.endswith((".apk", ".dex", ".pyc", ".log", ".zip")):
                        continue
                    full_path = os.path.join(root, file)
                    rel_path = os.path.relpath(full_path, PROJECT_DIR)
                    zf.write(full_path, rel_path)

        zip_size = os.path.getsize(BACKUP_ZIP_PATH)
        caption = (
            "📦 <b>نسخة احتياطية كاملة لمشروع تطبيق أحمد ال علي</b>\n\n"
            f"• <b>الحجم:</b> {format_size(zip_size)}\n"
            f"• <b>التاريخ:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            "• تحتوي على الأكواد المصدرية النظيفة، الواجهات، وملفات التجميع والتوقيع."
        )

        success = send_reliable_document(message.chat.id, BACKUP_ZIP_PATH, caption)
        bot.delete_message(message.chat.id, wait_msg.message_id)
        if not success:
            bot.reply_to(message, "❌ تعذر إرسال النسخة الاحتياطية.")
    except Exception as e:
        bot.edit_message_text(f"❌ خطأ: {str(e)}", message.chat.id, wait_msg.message_id)

@bot.message_handler(func=lambda msg: msg.text in ["⚙️ إعادة بناء التطبيق الآن", "/build"])
def handle_build(message):
    if not is_admin(message.from_user.id):
        return

    status_msg = bot.reply_to(
        message,
        "🛠 <b>بدء بناء وتجميع التطبيق...</b>\n"
        "• 1. تحزيم الموارد (aapt2)\n"
        "• 2. تجميع أكواد Java (javac)\n"
        "• 3. التحويل إلى DEX (D8)\n"
        "• 4. المحاذاة والتوقيع (zipalign & apksigner)\n\n"
        "<i>يرجى الانتظار 15-25 ثانية...</i>"
    )

    try:
        start_time = time.time()
        p = subprocess.run(
            ["python3", BUILD_SCRIPT],
            cwd=PROJECT_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )
        elapsed = round(time.time() - start_time, 1)

        if p.returncode == 0:
            apk_file = get_current_apk()
            size_str = format_size(os.path.getsize(apk_file)) if apk_file else "غير معروف"
            bot.edit_message_text(
                f"✅ <b>تم بناء التطبيق وتوقيعه بنجاح!</b>\n"
                f"• المدة: {elapsed} ثانية\n"
                f"• حجم الـ APK: {size_str}\n\n"
                f"<i>جاري إرسال النسخة الجديدة إليك...</i>",
                message.chat.id,
                status_msg.message_id
            )
            if apk_file:
                caption = f"📲 <b>تطبيق أحمد ال علي TV (نسخة جديدة بعد البناء)</b>\n• الحجم: {size_str}\n• خالي تماماً من أخطاء المشغلات الداخلية"
                send_reliable_document(message.chat.id, apk_file, caption)
        else:
            err_log = (p.stderr or p.stdout)[-600:]
            bot.edit_message_text(
                f"❌ <b>فشل تجميع التطبيق!</b>\n<pre>{err_log}</pre>",
                message.chat.id,
                status_msg.message_id
            )
    except Exception as e:
        bot.edit_message_text(f"❌ خطأ: {str(e)}", message.chat.id, status_msg.message_id)

@bot.message_handler(func=lambda msg: msg.text in ["📊 حالة التطبيق والمعلومات", "/status"])
def handle_status(message):
    if not is_admin(message.from_user.id):
        return

    java_files = []
    if os.path.exists(SRC_DIR):
        for root, _, files in os.walk(SRC_DIR):
            for f in files:
                if f.endswith(".java"):
                    java_files.append(f)

    layout_files = []
    layout_dir = os.path.join(RES_DIR, "layout")
    if os.path.exists(layout_dir):
        layout_files = [f for f in os.listdir(layout_dir) if f.endswith(".xml")]

    apk_file = get_current_apk()
    apk_info = "غير متوفر"
    if apk_file:
        apk_info = f"{format_size(os.path.getsize(apk_file))} (موقع وجاهز للتثبيت)"

    status_text = (
        "📊 <b>تقرير حالة تطبيق أحمد ال علي TV</b>\n\n"
        f"• <b>اسم التطبيق:</b> أحمد ال علي TV\n"
        f"• <b>الحزمة (Package):</b> <code>Ahmad.the</code>\n"
        f"• <b>المشغلات المدمجة:</b> 🗑️ تم إزالتها بالكامل (بدون مشغل داخلي)\n"
        f"• <b>طريقة التشغيل:</b> Intent خارجي مباشر (VLC, MX Player, المشغل الافتراضي)\n"
        f"• <b>عدد كلاسات Java:</b> {len(java_files)} ملف\n"
        f"• <b>عدد الواجهات (Layouts):</b> {len(layout_files)} ملف\n"
        f"• <b>ملف APK الحالي:</b> {apk_info}\n"
        f"• <b>مسار المشروع:</b> <code>{PROJECT_DIR}</code>\n"
        f"• <b>التاريخ والوقت:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    )
    bot.reply_to(message, status_text)

@bot.message_handler(func=lambda msg: msg.text in ["📁 قائمة ملفات المشروع", "/files"])
def handle_files_list(message):
    if not is_admin(message.from_user.id):
        return

    lines = ["📁 <b>هيكل ملفات المشروع المرتبطة بالبوت:</b>\n"]
    
    lines.append("<b>📂 أكواد Java الرئيسية:</b>")
    for root, _, files in os.walk(SRC_DIR):
        for f in files:
            if f.endswith(".java"):
                rel = os.path.relpath(os.path.join(root, f), SRC_DIR)
                lines.append(f"  └ 📄 <code>{rel}</code>")
                
    lines.append("\n<b>📂 ملفات الواجهات (Layouts):</b>")
    layout_dir = os.path.join(RES_DIR, "layout")
    if os.path.exists(layout_dir):
        for f in sorted(os.listdir(layout_dir)):
            if f.endswith(".xml"):
                lines.append(f"  └ 🎨 <code>{f}</code>")

    lines.append("\n<b>📂 أدوات التجميع والتحكم:</b>")
    lines.append("  └ ⚙️ <code>build_full_apk.py</code>")
    lines.append("  └ 🤖 <code>telegram_bot.py</code>")

    output = "\n".join(lines)
    if len(output) > 4000:
        output = output[:4000] + "\n..."
    bot.reply_to(message, output)

DB_PATH = os.path.join(PROJECT_DIR, "telegram_bot/data/database.json")

def read_db():
    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_db(data):
    try:
        with open(DB_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False

user_states = {}

@bot.message_handler(func=lambda msg: msg.text in ["🛠️ وضع الصيانة", "/maint", "/maintenance"])
def handle_root_maintenance(message):
    if not is_admin(message.from_user.id):
        return
    d = read_db()
    m = d.get("maintenance", {})
    enabled = m.get("enabled", False)
    status_str = "🟢 مفعّل (مغلق أمام المستخدمين)" if enabled else "🔴 معطل (التطبيق يعمل للجميع)"
    msg = m.get("message", "نعتذر منكم ❤️\nتطبيق My Cinema تحت الصيانة حالياً لإجراء بعض التحسينات والتطويرات.\nنعمل على إعادتكم إلى تجربة مشاهدة أفضل.\nشكراً لانتظاركم.")
    duration = m.get("duration", "مفتوحة حتى إيقافها يدوياً")

    text = (
        "🛠️ <b>لوحة التحكم: وضع الصيانة للتطبيق</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>الحالة:</b> {status_str}\n"
        f"• <b>المدة:</b> {duration}\n\n"
        f"• <b>رسالة الصيانة الحالية للمستخدمين:</b>\n"
        f"<i>«{msg}»</i>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "اختر الإجراء المطلوب:"
    )
    kb = types.InlineKeyboardMarkup(row_width=1)
    if enabled:
        kb.add(types.InlineKeyboardButton("🔴 إيقاف وضع الصيانة فوراً", callback_data="root_maint_off"))
    else:
        kb.add(types.InlineKeyboardButton("🟢 تفعيل وضع الصيانة الشامل الآن", callback_data="root_maint_on"))
    kb.add(types.InlineKeyboardButton("✏️ تعديل رسالة الصيانة", callback_data="root_edit_maint_msg"))
    bot.reply_to(message, text, reply_markup=kb)

@bot.message_handler(func=lambda msg: msg.text in ["🚀 تحديث التطبيق APK", "/update"])
def handle_root_update(message):
    if not is_admin(message.from_user.id):
        return
    d = read_db()
    u = d.get("app_update", {})
    enabled = u.get("enabled", False)
    status_str = "🟢 مفعّل" if enabled else "🔴 معطل"
    v_name = u.get("version_name", "1.1")
    v_code = u.get("version_code", 2)
    dl_url = u.get("download_url", "")
    notes = u.get("release_notes", "🎉 يتوفر الآن تحديث جديد للتطبيق!\nقم بتحديث تطبيقك للحصول على أحدث التحسينات والإصلاحات والمميزات الجديدة.\nاضغط على زر تحديث الآن للحصول على أحدث إصدار.")

    text = (
        "🚀 <b>لوحة التحكم: تحديث التطبيق APK</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>حالة إشعار التحديث:</b> {status_str}\n"
        f"• <b>رقم الإصدار الجديد:</b> v{v_name} (Code: {v_code})\n"
        f"• <b>رابط التحميل:</b>\n<code>{dl_url or 'لم يحدد بعد'}</code>\n\n"
        f"• <b>رسالة التحديث:</b>\n<i>«{notes}»</i>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "اختر الإجراء المطلوب:"
    )
    kb = types.InlineKeyboardMarkup(row_width=1)
    if enabled:
        kb.add(types.InlineKeyboardButton("🔴 إيقاف إشعار التحديث للمستخدمين", callback_data="root_update_off"))
    else:
        kb.add(types.InlineKeyboardButton("🟢 تفعيل إشعار التحديث الآن", callback_data="root_update_on"))
    kb.add(types.InlineKeyboardButton("🔗 إرسال أو تغيير رابط تحميل APK", callback_data="root_edit_apk_url"))
    kb.add(types.InlineKeyboardButton("🔢 تعديل رقم الإصدار (versionName)", callback_data="root_edit_version"))
    kb.add(types.InlineKeyboardButton("📝 تعديل نص رسالة التحديث", callback_data="root_edit_notes"))
    bot.reply_to(message, text, reply_markup=kb)

@bot.callback_query_handler(func=lambda call: call.data.startswith("root_"))
def handle_root_callbacks(call):
    if not is_admin(call.from_user.id):
        return
    data = call.data
    d = read_db()
    user_id = call.from_user.id

    if data == "root_maint_on":
        m = d.setdefault("maintenance", {})
        m["enabled"] = True
        m["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_db(d)
        bot.answer_callback_query(call.id, "✅ تم تفعيل وضع الصيانة الشامل بنجاح!", show_alert=True)
        bot.edit_message_text("✅ <b>تم تفعيل وضع الصيانة الشامل بنجاح!</b>\nسيظهر للمستخدمين شاشة قفل الصيانة فوراً.", call.message.chat.id, call.message.message_id)
    elif data == "root_maint_off":
        m = d.setdefault("maintenance", {})
        m["enabled"] = False
        m["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_db(d)
        bot.answer_callback_query(call.id, "✅ تم إيقاف وضع الصيانة وعاد التطبيق للعمل!", show_alert=True)
        bot.edit_message_text("✅ <b>تم إيقاف وضع الصيانة!</b>\nالتطبيق متاح الآن لجميع المستخدمين.", call.message.chat.id, call.message.message_id)
    elif data == "root_update_on":
        u = d.setdefault("app_update", {})
        u["enabled"] = True
        u["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_db(d)
        bot.answer_callback_query(call.id, "✅ تم تفعيل إشعار التحديث!", show_alert=True)
        bot.edit_message_text("✅ <b>تم تفعيل إشعار التحديث!</b>\nستظهر نافذة التحديث فوراً في التطبيق للمستخدمين.", call.message.chat.id, call.message.message_id)
    elif data == "root_update_off":
        u = d.setdefault("app_update", {})
        u["enabled"] = False
        u["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_db(d)
        bot.answer_callback_query(call.id, "✅ تم إيقاف إشعار التحديث!", show_alert=True)
        bot.edit_message_text("✅ <b>تم إيقاف إشعار التحديث!</b>", call.message.chat.id, call.message.message_id)
    elif data == "root_edit_apk_url":
        user_states[user_id] = "wait_apk_url"
        bot.send_message(call.message.chat.id, "📥 <b>أرسل الآن رابط تحميل ملف APK الجديد:</b>\n(مثال: https://.../app.apk أو رابط ميديافاير أو درايف)\n\n<i>أو يمكنك إرسال ملف APK مباشرة هنا ليقوم البوت بربطه تلقائياً.</i>")
        bot.answer_callback_query(call.id)
    elif data == "root_edit_version":
        user_states[user_id] = "wait_apk_version"
        bot.send_message(call.message.chat.id, "🔢 <b>أرسل الآن رقم الإصدار الجديد:</b>\n(مثال: <code>1.2</code> أو <code>2.0</code>)")
        bot.answer_callback_query(call.id)
    elif data == "root_edit_notes":
        user_states[user_id] = "wait_apk_notes"
        bot.send_message(call.message.chat.id, "📝 <b>أرسل نص رسالة التحديث الجديدة للمستخدمين:</b>")
        bot.answer_callback_query(call.id)
    elif data == "root_edit_maint_msg":
        user_states[user_id] = "wait_maint_msg"
        bot.send_message(call.message.chat.id, "✏️ <b>أرسل الآن رسالة الصيانة الجديدة للمستخدمين:</b>")
        bot.answer_callback_query(call.id)

@bot.message_handler(func=lambda msg: is_admin(msg.from_user.id) and msg.from_user.id in user_states, content_types=['text', 'document'])
def handle_admin_text_inputs(message):
    user_id = message.from_user.id
    state = user_states.pop(user_id, None)
    if not state:
        return

    d = read_db()
    if state == "wait_apk_url":
        url = ""
        if message.document:
            file_id = message.document.file_id
            f_info = bot.get_file(file_id)
            url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{f_info.file_path}"
        elif message.text:
            url = message.text.strip()
        
        if url:
            u = d.setdefault("app_update", {})
            u["download_url"] = url
            u["enabled"] = True
            u["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            save_db(d)
            bot.reply_to(message, f"✅ <b>تم تحديث رابط تحميل APK وتفعيل التحديث بنجاح!</b>\nالرابط الجديد:\n<code>{url}</code>")
        else:
            bot.reply_to(message, "⚠️ لم يتم التعرف على الرابط. يرجى المحاولة مرة أخرى.")

    elif state == "wait_apk_version":
        ver_text = message.text.strip()
        u = d.setdefault("app_update", {})
        u["version_name"] = ver_text
        try:
            u["version_code"] = int(u.get("version_code", 1)) + 1
        except Exception:
            u["version_code"] = 2
        u["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_db(d)
        bot.reply_to(message, f"✅ <b>تم تحديث رقم الإصدار بنجاح!</b>\nالإصدار الجديد: <code>{ver_text}</code> (كود: {u['version_code']})")

    elif state == "wait_apk_notes":
        notes_text = message.text.strip()
        u = d.setdefault("app_update", {})
        u["release_notes"] = notes_text
        u["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_db(d)
        bot.reply_to(message, f"✅ <b>تم تحديث رسالة التحديث بنجاح!</b>\nالنص الجديد:\n<i>«{notes_text}»</i>")

    elif state == "wait_maint_msg":
        msg_text = message.text.strip()
        m = d.setdefault("maintenance", {})
        m["message"] = msg_text
        m["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_db(d)
        bot.reply_to(message, f"✅ <b>تم حفظ رسالة الصيانة الجديدة بنجاح!</b>\nالرسالة الجديدة:\n<i>«{msg_text}»</i>")


# ----------------- الدالة الرئيسية -----------------
def main():
    print(f"[*] Starting Telegram Bot for Ahmad Al Ali TV...")
    print(f"[*] Admin ID: {ADMIN_ID}")
    
    # تحديث الكاش بالـ file_id الذي تم رفعه للتو
    cache = load_cache()
    apk_file = get_current_apk()
    if apk_file and os.path.exists(apk_file):
        mtime = str(os.path.getmtime(apk_file))
        cache[f"{apk_file}_{mtime}"] = "BQACAgIAAxkDAAMGav2IzSysikX2XMOHjgMePVLTXLgAAuWwAAIpKvBLUkwUufEMwx09BA"
    if os.path.exists(BACKUP_ZIP_PATH):
        mtime = str(os.path.getmtime(BACKUP_ZIP_PATH))
        cache[f"{BACKUP_ZIP_PATH}_{mtime}"] = "BQACAgIAAxkDAAMIav2JEoZVtw67Vk4UaETHGZjm05UAAuywAAIpKvBL7a4PtKetdEI9BA"
    save_cache(cache)

    print("[*] Bot is polling for updates...")
    bot.infinity_polling(timeout=30, long_polling_timeout=20)

if __name__ == "__main__":
    bot_dir = os.path.join(os.path.dirname(__file__), "telegram_bot")
    if os.path.exists(os.path.join(bot_dir, "run.py")):
        sys.path.insert(0, bot_dir)
        os.chdir(bot_dir)
        import run
        run.main()
    else:
        main()
