#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
قراءة حالة إير كايرو والنيل للطيران من خلال متصفح حقيقي (Playwright).

لماذا متصفح؟ موقعا الشركتين يمنعان طلبات الخادم المباشرة:
- إير كايرو: الاستعلام يمر عبر reCAPTCHA غير مرئي ثم إلى نظام الحجز.
- النيل للطيران: نافذة الحالة على book.nileair.com خلف جدار Imperva.
متصفح حقيقي يفتح الصفحة كما يفتحها أي زائر، بلا كسر أي حماية وبلا حل كابتشا.

يُشغَّل عند الطلب (workflow_dispatch) وليس مع كل تحديث دوري.
يكتب النتيجة في data/status.json مع الاحتفاظ بحالات بقية الرحلات.
"""
import json
import os
import re
import sys
import datetime

try:
    from zoneinfo import ZoneInfo
    CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover
    CAIRO_TZ = datetime.timezone(datetime.timedelta(hours=2))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLIGHTS_PATH = os.path.join(ROOT, "flights.json")
OUT_PATH = os.path.join(ROOT, "data", "status.json")

TARGET_AIRLINES = {"SM", "NP"}

STATUS_MAP = [
    ("cancel", "cancelled", "ملغاة"),
    ("landed", "landed", "هبطت"),
    ("arrived", "landed", "هبطت"),
    ("took off", "in_air", "في الجو"),
    ("left the gate", "delayed", "تأخرت عن الموعد"),
    ("delayed", "delayed", "متأخرة"),
]


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def cairo_str(dt):
    local = dt.astimezone(CAIRO_TZ)
    months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
              "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
    hour = local.hour
    suffix = "ص" if hour < 12 else "م"
    h12 = hour % 12 or 12
    return "%d %s %d، %d:%02d %s" % (local.day, months[local.month - 1], local.year, h12, local.minute, suffix)


def map_status(text):
    low = (text or "").lower()
    for needle, kind, ar in STATUS_MAP:
        if needle in low:
            return kind, ar
    return "scheduled", "مجدولة"


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def normalise(item):
    raw = (item.get("flight") or "").strip().upper().replace(" ", "")
    m = re.match(r"^([A-Z]{2})(\d{1,4})$", raw)
    if not m:
        return None
    if m.group(1) not in TARGET_AIRLINES:
        return None
    return {"flight": m.group(1) + m.group(2), "airline": m.group(1),
            "number": m.group(2), "date": (item.get("date") or "").strip()}


def lines_of(text):
    return [l.strip() for l in text.split("\n") if l.strip()]


TIME_RE = re.compile(r"^(\d{1,2}:\d{2})$")
DELAY_RE = re.compile(r"\(\s*0?h\s*(\d+)\s*min\s*delay\s*\)", re.I)


def previous_time_before(lines, label, max_back=6):
    for idx, line in enumerate(lines):
        if label.lower() in line.lower():
            for back in range(1, max_back + 1):
                if idx - back < 0:
                    break
                m = TIME_RE.match(lines[idx - back])
                if m:
                    return m.group(1)
    return ""


def read_aircairo(page, number, date_str):
    page.goto("https://aircairo.com/en-eg/flight-status", wait_until="domcontentloaded", timeout=90000)
    page.fill("#flight-status-number-input", str(number))
    page.click("text=Show Status")
    # ينتقل إلى نظام الحجز التابع للشركة
    page.wait_for_url(re.compile(r"online\.aircairo\.com"), timeout=90000)
    page.wait_for_function(
        "() => document.body.innerText.includes('Current flight status')",
        timeout=120000,
    )
    text = page.inner_text("body")
    lines = lines_of(text)
    out = {
        "found": True,
        "source_note": "browser",
        "status_raw": "",
    }
    m = re.search(r"Flight from (.+?) \(([A-Z]{3})\) to (.+?) \(([A-Z]{3})\)", text)
    if m:
        out["from_city_en"], out["from_code"] = m.group(1).strip(), m.group(2)
        out["to_city_en"], out["to_code"] = m.group(3).strip(), m.group(4)
    dep = re.search(r"Departure date:.*?at (\d{1,2}:\d{2})", text)
    arr = re.search(r"Arrival date:.*?at (\d{1,2}:\d{2})", text)
    if dep:
        out["sched_dep"] = dep.group(1)
    if arr:
        out["sched_arr"] = arr.group(1)
    est_dep = previous_time_before(lines, "Estimated time of departure")
    est_arr = previous_time_before(lines, "Estimated time of arrival")
    if est_dep:
        out["est_dep"] = est_dep
    if est_arr:
        out["est_arr"] = est_arr
    delays = DELAY_RE.findall(text)
    if delays:
        out["delay_minutes"] = int(delays[0])
    status_text = ""
    if est_dep and out.get("sched_dep") and est_dep != out["sched_dep"]:
        status_text = "delayed"
    if est_arr and out.get("sched_arr") and est_arr != out["sched_arr"]:
        status_text = status_text or "delayed"
    kind, label = map_status(status_text)
    if status_text == "delayed" and out.get("delay_minutes"):
        label = "متأخرة %d دقيقة" % out["delay_minutes"]
    out["status_kind"], out["status_label"] = kind, label
    out["status_raw"] = text.split("Current flight status", 1)[-1].strip().split("\n")[0][:80]
    return out


def read_nileair(page, number, date_str):
    page.goto("https://www.nileair.com/", wait_until="domcontentloaded", timeout=90000)
    for label in ("Accept", "Decline"):
        try:
            btn = page.query_selector("text=%s" % label)
            if btn and btn.is_visible():
                btn.click()
                break
        except Exception:
            pass
    try:
        page.click("text=Flight Status", timeout=20000)
    except Exception:
        pass
    y, m, d = date_str.split("-")
    us_date = "%s/%s/%s" % (m, d, y)
    page.fill("#flight-number", str(number))
    page.fill("#flight-status-date", us_date)
    # نفس طلب الموقع نفسه (قراءة فقط) للحصول على رابط نافذة الحالة
    popup = page.evaluate(
        """async ({num, date}) => {
            const fd = new FormData();
            fd.append('flight-number', String(num));
            fd.append('departure-date', date);
            const r = await fetch('https://www.nileair.com/', {
                method: 'POST', body: fd,
                headers: {'X-Requested-With': 'XMLHttpRequest',
                          'X-OCTOBER-REQUEST-HANDLER': 'onFlightStatusSubmit'}
            });
            const j = await r.json().catch(() => null);
            return j && j.data && j.data.url ? j.data.url : '';
        }""",
        {"num": number, "date": us_date},
    )
    if not popup:
        raise RuntimeError("لم يُعطِ موقع النيل للطيران رابط الحالة")
    page.goto(popup, wait_until="domcontentloaded", timeout=90000)
    page.wait_for_function(
        "() => document.body.innerText.includes('Itinerary') || document.body.innerText.includes('Pardon Our Interruption')",
        timeout=90000,
    )
    text = page.inner_text("body")
    if "Pardon Our Interruption" in text:
        raise RuntimeError("جدار Imperva منع حتى المتصفح")
    lines = lines_of(text)
    out = {"found": True, "source_note": "browser", "status_raw": ""}
    m = re.search(r"(\d{1,2}:\d{2})\s+([A-Za-z .'-]+)\s*\n", text)
    # السطران الأولان في المسار: "06:30 Cairo" ثم "08:00 Aswan"
    route_times = [l for l in lines if re.match(r"^\d{1,2}:\d{2} [A-Za-z]", l)]
    if len(route_times) >= 2:
        out["sched_dep"] = route_times[0].split()[0]
        out["sched_arr"] = route_times[1].split()[0]
        out["from_city_en"] = route_times[0].split(None, 1)[1]
        out["to_city_en"] = route_times[1].split(None, 1)[1]
    airport = re.search(r"([A-Z]{3})\)", text)
    if airport:
        out["from_code"] = airport.group(1)
    codes = re.findall(r"\(([A-Z]{3})\)", text)
    if len(codes) >= 2:
        out["from_code"], out["to_code"] = codes[0], codes[1]

    events = {}
    for line in lines:
        mm = re.match(r"^(\d{1,2}:\d{2})\s+(.+)$", line)
        if mm and "Cairo" not in line and "Aswan" not in line:
            events[mm.group(2).strip().lower()] = mm.group(1)
    took_off = next((v for k, v in events.items() if "took off" in k), "")
    left_gate = next((v for k, v in events.items() if "left the gate" in k), "")
    landed = next((v for k, v in events.items() if "landed" in k or "arrived" in k), "")
    eta = next((v for k, v in events.items() if "estimated time of arrival" in k), "")
    if landed:
        out["status_kind"], out["status_label"] = "landed", "هبطت"
        out["act_arr"] = landed
    elif took_off:
        out["status_kind"], out["status_label"] = "in_air", "في الجو"
        out["act_dep"] = took_off
        if eta:
            out["est_arr"] = eta
    elif left_gate:
        out["status_kind"], out["status_label"] = "delayed", "على البوابة"
        out["est_dep"] = left_gate
    else:
        out["status_kind"], out["status_label"] = "scheduled", "مجدولة"
        if eta:
            out["est_arr"] = eta
    out["status_raw"] = ", ".join("%s %s" % (k, v) for k, v in list(events.items())[:3])[:120]
    return out


CITY_AR = {
    "cairo": "القاهرة", "aswan": "أسوان", "luxor": "الأقصر", "hurghada": "الغردقة",
    "sharm el sheikh": "شرم الشيخ", "alexandria": "الإسكندرية", "jeddah": "جدة",
    "riyadh": "الرياض", "kuwait": "الكويت", "dubai": "دبي", "sharjah": "الشارقة",
}
AIRPORT_AR = {
    "CAI": "مطار القاهرة الدولي", "ASW": "مطار أسوان الدولي", "LXR": "مطار الأقصر الدولي",
    "HRG": "مطار الغردقة الدولي", "SSH": "مطار شرم الشيخ الدولي",
}


def enrich(record, result):
    for key in ("status_kind", "status_label", "status_raw", "sched_dep", "sched_arr",
                "est_dep", "est_arr", "act_dep", "act_arr", "delay_minutes"):
        if result.get(key):
            record[key] = result[key]
    if result.get("from_code"):
        record["from_code"] = result["from_code"]
        record["from_airport"] = AIRPORT_AR.get(result["from_code"], result["from_code"])
    if result.get("to_code"):
        record["to_code"] = result["to_code"]
        record["to_airport"] = AIRPORT_AR.get(result["to_code"], result["to_code"])
    if result.get("from_city_en"):
        record["from_city"] = CITY_AR.get(result["from_city_en"].strip().lower(), result["from_city_en"])
    if result.get("to_city_en"):
        record["to_city"] = CITY_AR.get(result["to_city_en"].strip().lower(), result["to_city_en"])
    record["source_note"] = "browser"
    record["found"] = True
    record["ok"] = True
    record["error"] = None
    record["error_code"] = None


def main():
    from playwright.sync_api import sync_playwright

    data = load_json(FLIGHTS_PATH, {"flights": []})
    previous = load_json(OUT_PATH, {"flights": []})
    rows = previous.get("flights", [])
    by_key = {(r.get("flight"), r.get("date")): r for r in rows}
    today = now_utc().astimezone(CAIRO_TZ).strftime("%Y-%m-%d")

    targets = []
    for item in data.get("flights", []):
        fl = normalise(item)
        if fl:
            fl["date"] = fl["date"] or today
            targets.append(fl)

    results = {}
    errors = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"])
        context = browser.new_context(
            locale="en-GB",
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
            viewport={"width": 1280, "height": 900},
        )
        page = context.new_page()
        for fl in targets:
            key = (fl["flight"], fl["date"])
            try:
                if fl["airline"] == "SM":
                    results[key] = read_aircairo(page, fl["number"], fl["date"])
                else:
                    results[key] = read_nileair(page, fl["number"], fl["date"])
                print("نجح %s %s" % (fl["flight"], fl["date"]))
            except Exception as exc:  # noqa: BLE001
                errors[key] = str(exc)[:300]
                print("فشل %s %s: %s" % (fl["flight"], fl["date"], exc))
            try:
                page.goto("about:blank")
            except Exception:
                pass
        browser.close()

    checked = now_utc().isoformat().replace("+00:00", "Z")
    for fl in targets:
        key = (fl["flight"], fl["date"])
        rec = by_key.get(key)
        if rec is None:
            rec = {"flight": fl["flight"], "airline": fl["airline"], "date": fl["date"],
                   "source_url": ("https://aircairo.com/en-eg/flight-status" if fl["airline"] == "SM"
                                  else "https://www.nileair.com/")}
            rows.append(rec)
            by_key[key] = rec
        rec["checked_at"] = checked
        if key in results:
            enrich(rec, results[key])
            rec["last_ok_at"] = checked
        else:
            rec["ok"] = False
            rec["error"] = "تعذّرت القراءة بالمتصفح: %s" % errors.get(key, "سبب غير معروف")
            rec["error_code"] = "browser_read_failed"

    payload = {
        "generated_at": previous.get("generated_at") or checked,
        "generated_at_cairo": previous.get("generated_at_cairo") or cairo_str(now_utc()),
        "browser_checked_at": checked,
        "browser_checked_at_cairo": cairo_str(now_utc()),
        "flights": rows,
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("تم تحديث %d رحلة عبر المتصفح" % len(results))
    if errors and not results:
        sys.exit(1)


if __name__ == "__main__":
    main()
