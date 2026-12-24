#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
يقرأ الرحلات من flights.json، ويجلب حالة كل رحلة من موقع شركة الطيران نفسها،
ثم يكتب data/status.json الذي تعرضه الصفحة.

قواعد ثابتة:
- طلب واحد لكل رحلة في كل تشغيل، بالتتابع، بترويسة متصفح عادية.
- عند 429 أو حجب: نتوقف عن هذه الشركة في هذا التشغيل ونسجل السبب، ولا نختلق حالة.
- إذا فشل الفحص، نحتفظ بآخر حالة معروفة مع وقتها، ونعلن أن الفحص فشل.
"""
import base64
import html as htmllib
import json
import os
import re
import sys
import time
import datetime
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request

try:
    from zoneinfo import ZoneInfo
    CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover
    CAIRO_TZ = datetime.timezone(datetime.timedelta(hours=2))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLIGHTS_PATH = os.path.join(ROOT, "flights.json")
OUT_PATH = os.path.join(ROOT, "data", "status.json")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
}

AIRLINES = {
    "MS": {"code": "MS", "name_ar": "مصر للطيران", "name_en": "EgyptAir",
           "status_url": "https://www.egyptair.com/en/fly/Pages/flight-status.aspx"},
    "SM": {"code": "SM", "name_ar": "إير كايرو", "name_en": "Air Cairo",
           "status_url": "https://aircairo.com/en-eg/flight-status"},
    "NP": {"code": "NP", "name_ar": "النيل للطيران", "name_en": "Nile Air",
           "status_url": "https://www.nileair.com/"},
}

# أسماء المدن كما ترد من مواقع الشركات بالإنجليزية -> العربية
CITIES_AR = {
    "cairo": "القاهرة", "aswan": "أسوان", "luxor": "الأقصر", "hurghada": "الغردقة",
    "sharm el sheikh": "شرم الشيخ", "sharm el-sheikh": "شرم الشيخ", "alexandria": "الإسكندرية",
    "marsa alam": "مرسى علم", "abu simbel": "أبو سمبل", "assuit": "أسيوط", "asyut": "أسيوط",
    "sohag": "سوهاج", "taba": "طابا", "el arish": "العريش", "saint catherine": "سانت كاترين",
    "jeddah": "جدة", "riyadh": "الرياض", "dammam": "الدمام", "medina": "المدينة المنورة",
    "medinah": "المدينة المنورة", "abha": "أبها", "taif": "الطائف", "tabuk": "تبوك",
    "gassim": "القصيم", "yanbu": "ينبع", "hofuf": "الهفوف", "neom": "نيوم",
    "kuwait": "الكويت", "dubai": "دبي", "sharjah": "الشارقة", "abu dhabi": "أبوظبي",
    "doha": "الدوحة", "muscat": "مسقط", "manama": "المنامة", "amman": "عمّان",
    "beirut": "بيروت", "istanbul": "إسطنبول", "sabiha": "صبيحة", "ankara": "أنقرة",
    "athens": "أثينا", "rome": "روما", "milan": "ميلانو", "venice": "البندقية",
    "vienna": "فيينا", "budapest": "بودابست", "paris": "باريس", "london": "لندن",
    "frankfurt": "فرانكفورت", "munich": "ميونخ", "amsterdam": "أمستردام",
    "baghdad": "بغداد", "basra": "البصرة", "erbil": "أربيل", "sulaymaniyah": "السليمانية",
    "casablanca": "الدار البيضاء", "tunis": "تونس", "algiers": "الجزائر", "khartoum": "الخرطوم",
    "bahrain": "البحرين", "fujairah": "الفجيرة", "berlin": "برلين", "copenhagen": "كوبنهاجن",
    "stockholm": "ستوكهولم", "oslo": "أوسلو", "zurich": "زيورخ", "geneva": "جنيف",
    "madrid": "مدريد", "barcelona": "برشلونة", "lisbon": "لشبونة", "moscow": "موسكو",
    "addis ababa": "أديس أبابا", "nairobi": "نيروبي", "lagos": "لاغوس", "accra": "أكرا",
}

AIRPORTS_AR = {
    "cairo intl": "مطار القاهرة الدولي", "cairo intl apt": "مطار القاهرة الدولي",
    "aswan intl": "مطار أسوان الدولي", "luxor intl": "مطار الأقصر الدولي",
    "hurghada intl": "مطار الغردقة الدولي", "sharm el sheikh intl": "مطار شرم الشيخ الدولي",
    "alexandria intl": "مطار برج العرب الدولي", "borg el arab": "مطار برج العرب",
    "marsa alam intl": "مطار مرسى علم الدولي", "abu simbel": "مطار أبو سمبل",
    "assuit intl": "مطار أسيوط", "sohag intl": "مطار سوهاج", "taba intl": "مطار طابا",
}

STATUS_MAP = [
    ("on time", "on_time", "في الموعد"),
    ("ontime", "on_time", "في الموعد"),
    ("scheduled", "scheduled", "مجدولة"),
    ("departed", "in_air", "في الجو"),
    ("in air", "in_air", "في الجو"),
    ("en route", "in_air", "في الجو"),
    ("enroute", "in_air", "في الجو"),
    ("landed", "landed", "هبطت"),
    ("arrived", "landed", "هبطت"),
    ("delayed", "delayed", "متأخرة"),
    ("cancel", "cancelled", "ملغاة"),
    ("diverted", "diverted", "محوّلة"),
]


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def cairo_str(dt):
    """صياغة عربية لوقت القاهرة."""
    local = dt.astimezone(CAIRO_TZ)
    months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
              "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
    hour = local.hour
    suffix = "ص" if hour < 12 else "م"
    h12 = hour % 12 or 12
    return "%d %s %d، %d:%02d %s" % (local.day, months[local.month - 1], local.year,
                                     h12, local.minute, suffix)


def map_status(raw):
    if not raw:
        return "unknown", "غير معروفة"
    low = raw.strip().lower()
    for needle, kind, ar in STATUS_MAP:
        if needle in low:
            return kind, ar
    return "unknown", raw.strip()


def city_ar(name, fallback=""):
    key = (name or "").strip().lower()
    return CITIES_AR.get(key) or fallback or (name or "").strip()


def airport_ar(name):
    key = (name or "").strip().lower()
    if not key:
        return ""
    for needle, ar in AIRPORTS_AR.items():
        if needle in key:
            return ar
    return ""


class Http(object):
    """جلسة HTTP بسيطة مع كوكيز وترويسات متصفح."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, url, data=None, extra_headers=None, timeout=40):
        headers = dict(HEADERS)
        if extra_headers:
            headers.update(extra_headers)
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            resp = self.opener.open(req, timeout=timeout)
            return resp.getcode(), resp.read().decode("utf-8", "replace"), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            payload = ""
            try:
                payload = exc.read().decode("utf-8", "replace")
            except Exception:
                pass
            return exc.code, payload, dict(exc.headers or {})
        except Exception as exc:  # شبكة، مهلة، DNS
            return 0, "network_error: %s" % exc, {}


# ---------------------------------------------------------------- مصر للطيران
def fetch_egyptair(http, flight_number, date_str):
    url = AIRLINES["MS"]["status_url"]
    code, html, _ = http.request(url)
    if code == 429:
        raise Blocked("egyptair_rate_limited", "مصر للطيران: HTTP 429 (طلبات كثيرة)")
    if code != 200 or "aspnetForm" not in html:
        raise Blocked("egyptair_unreachable", "مصر للطيران: HTTP %s" % code)

    fields = {}
    for m in re.finditer(r'<input[^>]*type="hidden"[^>]*>', html):
        tag = m.group(0)
        name = re.search(r'name="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name:
            fields[name.group(1)] = value.group(1) if value else ""
    prefix = "ctl00$ctl50$g_9e27dea3_0c2d_4217_b0dc_c9d85e56c323$ctl00$"
    if "txtFlightNo" not in html or "__VIEWSTATE" not in fields:
        raise Blocked("egyptair_page_changed", "مصر للطيران: تغيّرت صفحة الحالة")

    dt = datetime.datetime.strptime(date_str, "%Y-%m-%d")
    post = dict(fields)
    post.update({
        "__EVENTTARGET": "", "__EVENTARGUMENT": "", "__LASTFOCUS": "",
        prefix + "txtFlightNo": str(flight_number),
        prefix + "rdpCalender": dt.strftime("%d %B %Y"),
        prefix + "rblAirlineType": "1",
        prefix + "rblFilterType": "1",
        prefix + "btnFind": "Find Flight",
    })
    code, html, _ = http.request(url, data=post, extra_headers={"Referer": url})
    if code == 429:
        raise Blocked("egyptair_rate_limited", "مصر للطيران: HTTP 429 (طلبات كثيرة)")
    if code != 200:
        raise Blocked("egyptair_unreachable", "مصر للطيران: HTTP %s" % code)

    if "No flights" in html or "no flights found" in html.lower():
        return {"found": False, "note": "لا توجد رحلة بهذا الرقم في هذا التاريخ"}

    rows = re.findall(r'<tr>\s*(<td>.*?</td>\s*){6,}</tr>', html, re.S)
    table = re.search(r'id="[^"]*grdFlightStatus"(.*?)</table>', html, re.S)
    if not table:
        raise Blocked("egyptair_page_changed", "مصر للطيران: لم أجد جدول النتائج")
    rows = re.findall(r"<tr>(.*?)</tr>", table.group(1), re.S)
    for row in rows:
        cells = [re.sub(r"<[^>]+>", " ", c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        cells = [re.sub(r"\s+", " ", htmllib.unescape(c)).replace("\xa0", " ").strip() for c in cells]
        cells = ["" if c in ("&nbsp;", "nbsp;") else c for c in cells]
        if len(cells) < 10 or not cells[0].upper().startswith("MS"):
            continue
        dep_city, dep_airport = split_city_airport(cells[4])
        arr_city, arr_airport = split_city_airport(cells[8])
        kind, label = map_status(cells[9])
        return {
            "found": True,
            "status_kind": kind,
            "status_label": label,
            "status_raw": cells[9],
            "from_city": city_ar(dep_city),
            "from_airport": airport_ar(dep_airport) or dep_airport,
            "to_city": city_ar(arr_city),
            "to_airport": airport_ar(arr_airport) or arr_airport,
            "sched_dep": cells[2] or "",
            "act_dep": cells[3] or "",
            "sched_arr": cells[6] or "",
            "act_arr": cells[7] or "",
            "flight_display": cells[0].replace(" ", " "),
        }
    return {"found": False, "note": "لا توجد رحلة بهذا الرقم في هذا التاريخ"}


def split_city_airport(text):
    if not text:
        return "", ""
    parts = [p.strip() for p in text.split(",", 1)]
    if len(parts) == 2:
        return parts[0], parts[1]
    return parts[0], ""


# ------------------------------------------------------------------ إير كايرو
def fetch_aircairo(http, flight_number, date_str):
    url = AIRLINES["SM"]["status_url"]
    code, body, headers = http.request(url)
    if code in (403, 503) and ("Just a moment" in body or "cf-mitigated" in {k.lower() for k in headers}):
        raise Blocked("aircairo_cloudflare", "موقع إير كايرو يمنع القراءة الآلية (حماية Cloudflare، HTTP %s)" % code)
    if code == 429:
        raise Blocked("aircairo_rate_limited", "إير كايرو: HTTP 429 (طلبات كثيرة)")
    if code != 200:
        raise Blocked("aircairo_unreachable", "إير كايرو: HTTP %s" % code)
    # الصفحة تصل أحياناً، لكن الاستعلام نفسه يمر عبر reCAPTCHA غير مرئي
    raise Blocked("aircairo_captcha", "موقع إير كايرو يمنع القراءة الآلية (الاستعلام محمي بـ reCAPTCHA)")


# -------------------------------------------------------------- النيل للطيران
def fetch_nileair(http, flight_number, date_str):
    code, body, _ = http.request(
        "https://www.nileair.com/",
        data={"flight-number": str(flight_number), "departure-date": date_str},
        extra_headers={
            "X-Requested-With": "XMLHttpRequest",
            "X-OCTOBER-REQUEST-HANDLER": "onFlightStatusSubmit",
            "Referer": "https://www.nileair.com/",
        },
    )
    if code != 200:
        raise Blocked("nileair_unreachable", "النيل للطيران: HTTP %s" % code)
    try:
        payload = json.loads(body)
    except ValueError:
        raise Blocked("nileair_page_changed", "النيل للطيران: رد غير متوقع")
    popup = (payload.get("data") or {}).get("url")
    if not popup:
        raise Blocked("nileair_page_changed", "النيل للطيران: لم يُعطَ رابط الحالة")
    code, html, _ = http.request(popup, extra_headers={"Referer": "https://www.nileair.com/"})
    if "Pardon Our Interruption" in html or "Incapsula" in html:
        raise Blocked("nileair_bot_wall", "موقع النيل للطيران يمنع القراءة الآلية (جدار حماية Imperva)")
    if code != 200:
        raise Blocked("nileair_unreachable", "النيل للطيران: HTTP %s" % code)
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    m = re.search(r"(NP\s?%s.{0,300}?(Scheduled|On Time|Departed|Landed|Delayed|Cancelled))"
                  % re.escape(str(flight_number)), text, re.I)
    if not m:
        raise Blocked("nileair_page_changed", "النيل للطيران: لم أستطع قراءة الحالة من الرد")
    kind, label = map_status(m.group(2))
    return {"found": True, "status_kind": kind, "status_label": label,
            "status_raw": m.group(2), "note": ""}


class Blocked(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


FETCHERS = {"MS": fetch_egyptair, "SM": fetch_aircairo, "NP": fetch_nileair}


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def normalise_flight(item):
    raw = (item.get("flight") or "").strip().upper().replace(" ", "")
    m = re.match(r"^([A-Z]{2})(\d{1,4})$", raw)
    if not m:
        return None
    code, number = m.group(1), m.group(2)
    if code not in AIRLINES:
        return None
    return {"flight": code + number, "airline": code, "number": number,
            "date": (item.get("date") or "").strip()}


def main():
    data = load_json(FLIGHTS_PATH, {"flights": []})
    previous = load_json(OUT_PATH, {"flights": []})
    prev_by_key = {}
    for row in previous.get("flights", []):
        prev_by_key[(row.get("flight"), row.get("date"))] = row

    http = Http()
    out = []
    blocked_airlines = {}
    today = now_utc().astimezone(CAIRO_TZ).strftime("%Y-%m-%d")

    for item in data.get("flights", []):
        fl = normalise_flight(item)
        if not fl:
            continue
        date_str = fl["date"] or today
        airline = AIRLINES[fl["airline"]]
        record = {
            "flight": fl["flight"],
            "airline": fl["airline"],
            "airline_name": airline["name_ar"],
            "airline_name_en": airline["name_en"],
            "date": date_str,
            "source_url": airline["status_url"],
            "ok": False,
            "checked_at": now_utc().isoformat().replace("+00:00", "Z"),
            "error": None,
        }
        prev = prev_by_key.get((fl["flight"], fl["date"])) or {}
        if prev:
            for key in ("source_note", "status_kind", "status_label", "status_raw", "from_city", "from_airport",
                        "to_city", "to_airport", "sched_dep", "sched_arr", "est_dep", "est_arr",
                        "act_dep", "act_arr", "found"):
                if key in prev:
                    record[key] = prev[key]
            if prev.get("last_ok_at"):
                record["last_ok_at"] = prev["last_ok_at"]
            # لا نعلن الحالة المحفوظة حالة حالية: تبقى ok=false حتى ينجح فحص هذه المرة،
            # فتعرض الصفحة وقت آخر قراءة حقيقية مع تنبيه أن الفحص الأخير فشل.

        if fl["airline"] in blocked_airlines:
            record["error"] = blocked_airlines[fl["airline"]]
        else:
            try:
                result = FETCHERS[fl["airline"]](http, fl["number"], date_str)
                if result.get("found") is False:
                    record["found"] = False
                    record["status_kind"] = "unknown"
                    record["status_label"] = "لم تُعثر الرحلة"
                    record["error"] = result.get("note")
                    record["ok"] = False
                else:
                    for key, value in result.items():
                        if key != "found":
                            record[key] = value
                    record["found"] = True
                    record["ok"] = True
                    record["error"] = None
                    record["last_ok_at"] = record["checked_at"]
            except Blocked as exc:
                record["error"] = exc.message
                record["error_code"] = exc.code
                blocked_airlines[fl["airline"]] = exc.message
            except Exception as exc:  # noqa: BLE001
                record["error"] = "خطأ غير متوقع: %s" % exc
        out.append(record)
        time.sleep(2)

    payload = {
        "generated_at": now_utc().isoformat().replace("+00:00", "Z"),
        "generated_at_cairo": cairo_str(now_utc()),
        "flights": out,
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("كتبت %d رحلة إلى %s" % (len(out), OUT_PATH))
    for row in out:
        print(" - %s %s: %s" % (row["flight"], row["date"],
                                row.get("status_label") if row["ok"] else ("فشل: %s" % row.get("error"))))


if __name__ == "__main__":
    main()
