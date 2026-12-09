"""
=========================================================================
admin_tokens.py — رموز دخول قصيرة الأجل للوحة تحكم التطبيق.

المشكلة القديمة: مفتاح المشرف كان مكتوبًا داخل الـ APK، أي أن أي شخص يفكّ
التطبيق يستطيع استدعاء كل مسارات الإدارة (صيانة، إشعارات، حذف أقسام...).

الحل:
  1) البوت يولّد رمزًا من 6 أرقام صالحًا 15 دقيقة.
  2) التطبيق يستبدله بـ token موقّع مرتبط بمعرّف الجهاز، صلاحيته 7 أيام.
  3) لا يوجد أي مفتاح إداري داخل التطبيق.

الرمز ومنطق التوقيع يبقيان على السيرفر فقط.
=========================================================================
"""

import base64
import hashlib
import hmac
import os
import random
import threading
import time

_lock = threading.RLock()
_CODES = {}                 # code -> expiry
TOKEN_TTL = 7 * 24 * 3600   # 7 أيام
CODE_TTL = 15 * 60          # 15 دقيقة


def _secret():
    try:
        from config import SECRET_KEY
        return str(SECRET_KEY or "change-me").encode("utf-8")
    except Exception:
        return b"change-me"


def _sign(payload):
    return hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).digest()


def issue_code():
    """ينشئ رمز دخول جديد (يُرسَل للمشرف عبر البوت)."""
    with _lock:
        now = time.time()
        for c in [c for c, exp in _CODES.items() if exp < now]:
            _CODES.pop(c, None)
        code = "%06d" % random.randint(0, 999999)
        while code in _CODES:
            code = "%06d" % random.randint(0, 999999)
        _CODES[code] = now + CODE_TTL
        return code, CODE_TTL


def _consume(code):
    with _lock:
        exp = _CODES.get(str(code or "").strip())
        if not exp:
            return False
        if exp < time.time():
            _CODES.pop(str(code).strip(), None)
            return False
        _CODES.pop(str(code).strip(), None)
        return True


def exchange(code, device_id):
    """يبدّل رمز الدخول بـ token طويل الأجل. يرجع token أو None."""
    if not _consume(code):
        return None
    device = str(device_id or "unknown")[:120]
    exp = int(time.time()) + TOKEN_TTL
    payload = "%s|%d" % (device, exp)
    raw = base64.urlsafe_b64encode(payload.encode("utf-8")).decode()
    sig = base64.urlsafe_b64encode(_sign(payload)).decode().rstrip("=")
    return "v1.%s.%s" % (raw, sig)


def validate(token):
    """يتحقق من صلاحية token (توقيع + انتهاء)."""
    try:
        if not token or not str(token).startswith("v1."):
            return False
        _, raw, sig = str(token).split(".", 2)
        payload = base64.urlsafe_b64decode(raw.encode()).decode("utf-8")
        expected = base64.urlsafe_b64encode(_sign(payload)).decode().rstrip("=")
        if not hmac.compare_digest(expected, sig):
            return False
        _, exp = payload.rsplit("|", 1)
        return int(exp) > time.time()
    except Exception:
        return False
