"""اختبار السيرفر: python3 tests/smoke_test.py http://127.0.0.1:5099 1234"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5099"
PIN = sys.argv[2] if len(sys.argv) > 2 else "1234"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core  # noqa: E402

jar = CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
fails = []


def call(path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(BASE + path, data=body,
                                 method="POST" if body else "GET",
                                 headers={"Content-Type": "application/json"} if body else {})
    try:
        with opener.open(req, timeout=10) as r:
            raw = r.read().decode("utf-8")
            try:
                return r.status, json.loads(raw)
            except ValueError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw


def check(name, cond, extra=""):
    print(("PASS  " if cond else "FAIL  ") + name + (("   -> " + str(extra)) if extra else ""))
    if not cond:
        fails.append(name)


def screen(st, num):
    return [x for x in st["screens"] if x["num"] == num][0]


print("== 0) حساب السعر بالدقيقة ==")
check("ساعة = 30", core.price_for(30, 3600) == 30.0, core.price_for(30, 3600))
check("ساعة ودقيقة = 30.50", core.price_for(30, 3660) == 30.5, core.price_for(30, 3660))
check("أول ثانية بتحسب دقيقة", core.price_for(30, 1) == 0.5, core.price_for(30, 1))

print("== 1) السيرفر محمي ==")
code, h = call("/api/health")
check("health 200", code == 200 and h.get("ok"), h)
check("state من غير دخول 401", call("/api/state")[0] == 401)
check("start من غير دخول 401", call("/api/start", {"screen": 1, "minutes": 60})[0] == 401)

print("== 2) الدخول ==")
check("PIN غلط 401", call("/api/login", {"pin": "9999"})[0] == 401)
check("PIN صح 200", call("/api/login", {"pin": PIN})[0] == 200)
check("الجلسة شغالة", call("/api/me")[1].get("authenticated") is True)

print("== 3) الأجهزة والإعدادات ==")
code, st = call("/api/state")
check("7 أجهزة", len(st["screens"]) == 7, len(st["screens"]))
check("كلهم PS5", all(s["tier"] == "PS5" for s in st["screens"]))
check("30 جنيه/ساعة", all(s["price_per_hour"] == 30 for s in st["screens"]))
check("0.50 للدقيقة", all(s["price_per_minute"] == 0.5 for s in st["screens"]))
check("الأسماء من 1 لـ 7", [s["num"] for s in st["screens"]] == list(range(1, 8)))

print("== 4) ساعة / ساعتين / أوبن ==")
code, r = call("/api/start", {"screen": 1, "minutes": 60})
check("ساعة على جهاز 1", code == 200 and r["kind"] == "timed", r)
code, st = call("/api/state")
s1 = screen(st, 1)
check("فاضل ~60 دقيقة", 3590 <= s1["remaining"] <= 3600, s1["remaining"])
check("السعر الحالي 0.5", s1["running_price"] == 0.5, s1["running_price"])
check("تشغيل تاني = 409", call("/api/start", {"screen": 1, "minutes": 60})[0] == 409)

check("ساعتين على جهاز 2", call("/api/start", {"screen": 2, "minutes": 120})[0] == 200)
code, st = call("/api/state")
check("جهاز 2 فاضل ~120 دقيقة", 7190 <= screen(st, 2)["remaining"] <= 7200, screen(st, 2)["remaining"])

code, r = call("/api/start", {"screen": 3, "mode": "open"})
check("أوبن على جهاز 3", code == 200 and r["kind"] == "open", r)
time.sleep(2.2)
code, st = call("/api/state")
s3 = screen(st, 3)
check("المفتوح: مفيش نهاية", s3["end_ts"] is None and s3["remaining"] is None, s3["end_ts"])
check("المفتوح: الوقت بيزيد", s3["elapsed"] >= 2, s3["elapsed"])
check("المفتوح: السعر بيزيد كل دقيقة", s3["running_price"] == 0.5, s3["running_price"])
check("مينفعش تزوّد وقت لمفتوح", call("/api/extend", {"screen": 3, "minutes": 60})[0] == 400)

print("== 5) من / إلى ==")
import datetime
end_hm = (datetime.datetime.now() + datetime.timedelta(minutes=2)).strftime("%H:%M")
start_hm = datetime.datetime.now().strftime("%H:%M")
code, r = call("/api/start", {"screen": 4, "mode": "range", "start": start_hm, "end": end_hm})
check("من %s لـ %s على جهاز 4" % (start_hm, end_hm), code == 200 and r["kind"] == "range", r)
code, st = call("/api/state")
s4 = screen(st, 4)
check("جهاز 4 فاضل ~دقيقتين", 0 < s4["remaining"] <= 120, s4["remaining"])
check("جهاز 4 في حالة تنبيه (أقل من 5 دقايق)", s4["warn"] is True, s4["warn"])
past = (datetime.datetime.now() - datetime.timedelta(minutes=30)).strftime("%H:%M")
check("وقت نهاية عدّى = 400", call("/api/start", {"screen": 7, "mode": "range", "end": past})[0] == 400)

print("== 6) تنبيه الـ5 دقايق ==")
check("جلسة 4.5 دقيقة على جهاز 6", call("/api/start", {"screen": 6, "minutes": 4.5})[0] == 200)
code, st = call("/api/state")
s6 = screen(st, 6)
check("warn=True وفاضل <= 300", s6["warn"] and s6["remaining"] <= 300, (s6["warn"], s6["remaining"]))
check("جهاز 1 (ساعة) مش في تنبيه", screen(st, 1)["warn"] is False)
check("banner بياخد warn_seconds=300", st["warn_seconds"] == 300, st["warn_seconds"])

print("== 7) زيادة الوقت ==")
code, r = call("/api/extend", {"screen": 1, "minutes": 60})
check("زود ساعة على جهاز 1", code == 200, r)
code, st = call("/api/state")
check("جهاز 1 بقى ~120 دقيقة", 7190 <= screen(st, 1)["remaining"] <= 7200, screen(st, 1)["remaining"])

print("== 8) إيقاف يدوي + السعر بالدقيقة ==")
code, r = call("/api/stop", {"screen": 1})
check("إيقاف جهاز 1", code == 200 and r["price"] == 0.5 and r["minutes"] == 1, r)
code, st = call("/api/state")
s1 = screen(st, 1)
check("جهاز 1 فاضي", not s1["active"], s1["active"])
check("آخر فاتورة ظاهرة على الكارت", s1["last"] and s1["last"]["id"] == r["session_id"], s1["last"])

print("== 9) القفل الأوتوماتيك عند صفر ==")
code, r = call("/api/start", {"screen": 5, "minutes": 0.05})
sid5 = r.get("session_id")
check("جلسة 3 ثواني على جهاز 5", code == 200, r)
time.sleep(1.2)
check("لسه شغال قبل الصفر", screen(call("/api/state")[1], 5)["active"])
time.sleep(3.0)
code, st = call("/api/state")
s5 = screen(st, 5)
check("اتقفل لوحده عند الصفر", not s5["active"], s5["active"])
check("فاتورته ظهرت على الكارت", s5["last"] and s5["last"]["id"] == sid5, s5["last"])
check("السعر 0.50 (دقيقة واحدة مبدوءة)", s5["last"]["price"] == 0.5, s5["last"]["price"])

print("== 10) الفاتورة ==")
code, html = call("/receipt/%d" % sid5)
check("الفاتورة بتفتح", code == 200, code)
check("أول سطر: بلايستيشن فايف", "<h1>بلايستيشن فايف</h1>" in html)
check("فيها رقم الجهاز", "الجهاز رقم" in html and "<b>5</b>" in html)
check("فيها سعر الدقيقة", "سعر الدقيقة" in html and "0.50" in html)
check("فيها زر إعادة طباعة", "إعادة طباعة" in html)
check("فاتورة مش موجودة 404", call("/receipt/99999")[0] == 404)

print("== 11) التقارير ==")
code, rep = call("/api/report")
check("إيراد > 0", rep["revenue"] > 0, rep["revenue"])
check("عدد الجلسات 6", rep["sessions_count"] == 6, rep["sessions_count"])
check("أكتر جهاز موجود", rep["busiest_screen"] is not None, rep["busiest_screen"])
check("أكتر ساعة موجودة", rep["busiest_hour"] is not None, rep["busiest_hour"])
check("آخر 7 أيام", len(rep["days"]) >= 1, rep["days"])
check("الجلسة المفتوحة بتبان في التقارير", any(x["kind"] == "open" for x in rep["sessions"]))
code, csv_txt = call("/api/export.csv?date=all")
check("CSV بيرجع سطور", code == 200 and csv_txt.count("\n") >= 4, code)

print("== 12) الخروج ==")
check("logout", call("/api/logout", {})[0] == 200)
check("بعد الخروج 401", call("/api/state")[0] == 401)

print()
print("النتيجة: %d فشل من الاختبارات" % len(fails))
if fails:
    print("فشل:", ", ".join(fails))
sys.exit(1 if fails else 0)
