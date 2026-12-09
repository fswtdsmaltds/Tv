"""
=========================================================================
dramalive.py — مزوّد «دراما لايف» الأصلي (native provider).

الفرق عن باقي السيرفرات: دراما لايف مو API عادي بـ JSON مفتوح، بل:

    1) كل طلب لازم يكون <b>مشفّر AES-128-CBC</b> ومُرسَل كـ text/plain
       بصيغة:  base64(ciphertext) + ":" + base64(iv)
    2) كل طلب لازم يحمل «بصمة جهاز» ثابتة (user_id / device_id / version …)
    3) القناة ما تعطي رابط جاهز: لازم سلسلة:
           /getLiveAllStreamsById  →  الرابط الداخلي (أو JSON فيه رابط + هيدرز)
           /redirect/getLiveByRedirect →  الرابط النهائي (m3u8)
    4) بعض القنوات محميّة بنظام شاهد (agent=shai) وما تعطي رابط مباشر.

هذا الملف يغلّف كل هذا: يعطي مواضيع (topics)، قنوات كل موضوع، ويحلّل رابط
التشغيل النهائي لأي قناة. لا يوجد أي مفتاح داخل التطبيق: كل شيء هنا في السيرفر.
=========================================================================
"""

import base64
import json
import logging
import re

import requests

logger = logging.getLogger("A2TV.dramalive")

# ── الإعدادات الافتراضية (كل حقل قابل للتغيير من البوت/لوحة الإدارة) ────────
DEFAULT_KEY = "0123456789abcdef"      # 16 بايت (AES-128)
DEFAULT_IV = "fedcba9876543210"       # 16 بايت
DEFAULT_BASES = [
    "http://main.eastgoessouth.online/api/live/livedrama/v13.0.0",
    "http://live.eastgoessouth.online/api/live/livedrama/v13.0.0",
    "http://dramalive.app:8787/api/live/livedrama/v13.0.0",
    "http://18.194.81.219:8787/api/live/livedrama/v13.0.0",
]
DEFAULT_REDIRECT = [
    "http://redirect.eastgoessouth.online/redirect/getLiveByRedirect",
    "http://main.eastgoessouth.online/redirect/getLiveByRedirect",
    "http://live.eastgoessouth.online/redirect/getLiveByRedirect",
]
DEFAULT_UA = "Dalvik/2.1.0 (Linux; U; Android 14; 2201116SG Build/UKQ1.230917.001)"

DEFAULT_PARAMS = {
    "user_id": "empty",
    "device_id": "8c59910a30b42c94",
    "device_api": "34",
    "version_name": "13.0.3",
    "language": "ar",
    "timezone": "Africa/Cairo",
    "device_type": "phone",
    "KEY_ACTIVATED_TYPE": "202122",
    "store": "google",
    "appCount": "",
    "mainServer": DEFAULT_BASES[0],
    "type": "tv",
}

PATH_TOPICS = "getliveTopics"
PATH_TOPIC_CHANNELS = "getLiveByTopic"
PATH_STREAMS = "getLiveAllStreamsById"


class DramaLiveError(Exception):
    """خطأ عام في الاتصال/الفك."""


class ChannelUnavailable(DramaLiveError):
    """القناة موجودة لكن ما فيه رابط مباشر (مثال: محميّة بشاهد)."""


# ---------------------------------------------------------------------------
# AES (pycryptodome، مع fallback إلى cryptography)
# ---------------------------------------------------------------------------

def _aes_encrypt(key, iv, plain):
    pad = 16 - (len(plain) % 16)
    plain = plain + bytes([pad]) * pad
    try:
        from Crypto.Cipher import AES
        return AES.new(key, AES.MODE_CBC, iv).encrypt(plain)
    except Exception:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        return enc.update(plain) + enc.finalize()


def _aes_decrypt(key, iv, data):
    try:
        from Crypto.Cipher import AES
        pt = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
    except Exception:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        pt = dec.update(data) + dec.finalize()
    if not pt:
        return b""
    pad = pt[-1]
    if 0 < pad <= 16:
        pt = pt[:-pad]
    return pt


def _b64(data):
    return base64.b64encode(data).decode()


def _unb64(text):
    text = str(text or "").strip()
    return base64.b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------------------
# العميل
# ---------------------------------------------------------------------------

class DramaLiveClient(object):
    """
    config = إعدادات السيرفر من servers.json (كلها اختيارية):

        base_url            : المرآة الأساسية
        mirrors             : [روابط بديلة]
        redirect_url        : رابط getLiveByRedirect
        redirect_mirrors    : [بدائل]
        dl_key / crypto.key : مفتاح AES (نص 16 حرف أو hex 32)
        dl_iv  / crypto.iv  : IV
        dl_params           : dict بصمة الجهاز (تُدمج فوق الافتراضي)
        headers             : هيدرز إضافية
        dl_timeout          : مهلة الطلب (ثانية)
    """

    def __init__(self, config=None):
        cfg = dict(config or {})
        self.timeout = int(cfg.get("dl_timeout") or 25)

        bases = []
        base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
        if base_url:
            bases.append(base_url)
        for m in (cfg.get("mirrors") or DEFAULT_BASES):
            m = str(m or "").strip().rstrip("/")
            if m and m not in bases:
                bases.append(m)
        self.bases = bases or list(DEFAULT_BASES)

        redirects = []
        r_url = str(cfg.get("redirect_url") or "").strip()
        if r_url:
            redirects.append(r_url)
        for r in (cfg.get("redirect_mirrors") or DEFAULT_REDIRECT):
            r = str(r or "").strip()
            if r and r not in redirects:
                redirects.append(r)
        self.redirects = redirects or list(DEFAULT_REDIRECT)

        self.key = self._secret(cfg.get("dl_key") or (cfg.get("crypto") or {}).get("key"), DEFAULT_KEY)
        self.iv = self._secret(cfg.get("dl_iv") or (cfg.get("crypto") or {}).get("iv"), DEFAULT_IV)

        self.params = dict(DEFAULT_PARAMS)
        self.params["mainServer"] = self.bases[0]
        extra = cfg.get("dl_params")
        if isinstance(extra, dict):
            self.params.update({str(k): ("" if v is None else v) for k, v in extra.items()})

        headers = {str(k).lower(): str(v) for k, v in (cfg.get("headers") or {}).items()}
        self.ua = headers.get("user-agent") or DEFAULT_UA
        self.headers = {
            "Content-Type": "text/plain; charset=UTF-8",
            "Accept": "*/*",
            "User-Agent": self.ua,
            "Connection": "keep-alive",
        }
        for k, v in headers.items():
            if k not in ("user-agent", "content-type", "accept"):
                self.headers[k] = v

    # -- أدوات -----------------------------------------------------------------

    @staticmethod
    def _secret(value, fallback):
        raw = str(value or "").strip() or fallback
        if re.fullmatch(r"[0-9a-fA-F]{32}", raw):
            return bytes.fromhex(raw)
        b = raw.encode("utf-8")
        if len(b) not in (16, 24, 32):
            b = (b + b"\0" * 16)[:16]
        return b

    def _encrypt(self, payload):
        pt = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return _b64(_aes_encrypt(self.key, self.iv, pt)) + ":" + _b64(self.iv)

    def _decrypt(self, text):
        text = str(text or "").strip()
        if ":" not in text:
            return text
        left, right = text.split(":", 1)
        try:
            iv = _unb64(right)
        except Exception:
            iv = self.iv
        return _aes_decrypt(self.key, iv or self.iv, _unb64(left)).decode("utf-8", "replace")

    def _post(self, url, payload):
        body = self._encrypt(dict(self.params, **payload)).encode("utf-8")
        resp = requests.post(url, data=body, headers=self.headers, timeout=self.timeout)
        if resp.status_code not in (200, 201, 202):
            raise DramaLiveError("HTTP %s من %s" % (resp.status_code, url))
        return json.loads(self._decrypt(resp.text))

    def _call(self, path, payload=None):
        last = None
        for base in self.bases:
            try:
                return self._post(base.rstrip("/") + "/" + path.lstrip("/"), payload or {})
            except Exception as exc:
                last = exc
                logger.warning("dramalive %s على %s فشل: %s", path, base, exc)
        raise DramaLiveError("كل المرايا فشلت لـ %s: %s" % (path, last))

    def _redirect(self, url):
        last = None
        for target in self.redirects:
            try:
                return self._post(target, {"url": url})
            except Exception as exc:
                last = exc
                logger.warning("dramalive redirect فشل على %s: %s", target, exc)
        raise DramaLiveError("redirect فشل: %s" % last)

    # -- الواجهة ---------------------------------------------------------------

    def topics(self):
        """قائمة المواضيع(الأقسام): [{'id','name','logo'}]."""
        data = self._call(PATH_TOPICS)
        raw = (data or {}).get("live_topics") or (data or {}).get("topics") or []
        if isinstance(raw, dict):
            raw = list(raw.values())
        out, seen = [], set()
        for t in raw:
            if not isinstance(t, dict):
                continue
            tid = str(t.get("id_topic") or t.get("id") or "").strip()
            if not tid or tid in seen:
                continue
            seen.add(tid)
            out.append({
                "id": tid,
                "name": str(t.get("name_topic") or t.get("name") or tid).strip(),
                "logo": str(t.get("img_url_topic") or t.get("logo") or "").strip(),
            })
        return out

    def channels(self, topic_id):
        """قنوات موضوع واحد."""
        data = self._call(PATH_TOPIC_CHANNELS, {"topic": str(topic_id)})
        raw = (data or {}).get("live")
        if raw is None:
            raw = (data or {}).get("channels") or (data or {}).get("data") or []
        if isinstance(raw, dict):
            raw = list(raw.values())
        out, seen = [], set()
        for c in raw or []:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id_live") or c.get("id") or "").strip()
            if not cid or cid in seen:
                continue
            seen.add(cid)
            out.append({
                "id": cid,
                "name": str(c.get("name") or c.get("title") or cid).strip(),
                "logo": str(c.get("img_url") or c.get("logo") or "").strip(),
                "group": str(c.get("id_topic") or topic_id),
                "type": str(c.get("type") or "tv"),
                "agent": str(c.get("agent") or ""),
                "raw_url": c.get("url"),
            })
        return out

    def streams(self, channel_id):
        """الاستجابة الخام لـ getLiveAllStreamsById (تحتوي live)."""
        data = self._call(PATH_STREAMS, {"id": str(channel_id)})
        live = (data or {}).get("live")
        if isinstance(live, list):
            live = live[0] if live else {}
        return live or {}

    # -- حلّ رابط التشغيل -------------------------------------------------------

    @staticmethod
    def _from_json_string(raw):
        """بعض القنوات ترجع url على شكل JSON نصي فيه رابط وهيدرز."""
        try:
            data = json.loads(raw)
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        url = str(data.get("url") or "").strip()
        if not url:
            return None
        headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
        return {"url": url, "headers": headers, "agent": str(data.get("agent") or "")}

    @staticmethod
    def _looks_placeholder(url):
        if not url:
            return True
        if url in ("1", "0", " ", ""):
            return True
        return (".LS." in url) or ("_custom_handler_" in url) or url.startswith("http://.") \
            or url.endswith("_DL_/s")

    def _finalize(self, candidate_url, depth=0):
        """يحوّل رابطًا داخليًا إلى رابط تشغيل حقيقي (أو يرفع ChannelUnavailable)."""
        url = str(candidate_url or "").strip()
        if not url:
            return None
        if url.startswith("{"):
            parsed = self._from_json_string(url)
            if not parsed:
                return None
            if self._looks_placeholder(parsed["url"]):
                return None
            return {"url": parsed["url"], "headers": parsed.get("headers") or {},
                    "agent": parsed.get("agent", ""), "kind": "json"}

        if " -;- " in url:
            for part in url.split(" -;- "):
                got = self._finalize(part, depth + 1)
                if got:
                    return got
            return None

        url = url.split(" -- redirect")[0].strip()
        if not url:
            return None
        if self._looks_placeholder(url):
            if depth >= 1:
                return None
            try:
                res = self._redirect(url)
            except DramaLiveError:
                return None
            data = (res or {}).get("data") or {}
            final = str(data.get("url") or "").strip()
            agent = str(data.get("agent") or "").strip()
            if not final or final == "1":
                raise ChannelUnavailable("القناة محميّة بنظام (%s) وما تعطي رابط مباشر" % (agent or "DRM"))
            if self._looks_placeholder(final):
                return None
            headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
            return {"url": final, "headers": headers, "agent": agent, "kind": "redirect"}

        if url.startswith("http") or url.startswith("rtmp") or url.startswith("rtsp"):
            return {"url": url, "headers": {}, "agent": "", "kind": "direct"}
        return None

    def play(self, channel_id):
        """
        يرجع {'url','headers','agent','kind'} لرابط التشغيل النهائي.
        يرفع ChannelUnavailable إذا القناة محميّة، وDramaLiveError لو فشل الاتصال.
        """
        live = self.streams(channel_id)
        candidates = [live.get("url")]
        backup = live.get("backup")
        if isinstance(backup, str) and backup.strip():
            candidates.extend(backup.split(" -;- "))
        if isinstance(backup, list):
            candidates.extend(backup)

        last_error = None
        for cand in candidates:
            try:
                got = self._finalize(cand)
            except ChannelUnavailable as exc:
                last_error = exc
                continue
            if got and got.get("url"):
                return got
        if last_error:
            raise last_error
        raise ChannelUnavailable("ما فيه رابط تشغيل متاح لهذه القناة")


# ---------------------------------------------------------------------------
# مساعدات سريعة
# ---------------------------------------------------------------------------

def default_config():
    """config جاهز لسيرفر دراما لايف جديد."""
    return {
        "engine": "dramalive",
        "base_url": DEFAULT_BASES[0],
        "mirrors": list(DEFAULT_BASES),
        "redirect_url": DEFAULT_REDIRECT[0],
        "redirect_mirrors": list(DEFAULT_REDIRECT),
        "headers": {"user-agent": DEFAULT_UA, "accept": "*/*"},
        "auth": {"mode": "none"},
        "crypto": {"mode": "none"},
        "dl_params": dict(DEFAULT_PARAMS),
        "dl_timeout": 25,
        "categories": {"path": PATH_TOPICS, "method": "POST"},
        "channels": {"path": PATH_TOPIC_CHANNELS, "method": "POST"},
        "stream": {"path": PATH_STREAMS, "method": "POST"},
        "json": {"items": "live", "id": "id_live", "name": "name",
                 "logo": "img_url", "source": "url", "quality": ""},
        "play": "proxy",
    }
