"""
core.py - منطق نظام شاشات البلايستيشن (v3).
كل حاجة بمكتبات بايثون الأساسية: مفيش pip ومفيش إنترنت.
"""
import hmac
import io
import json
import math
import os
import secrets
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
WARN_SECONDS = 300          # آخر 5 دقايق: الشاشة بتبقى حمرا


# ---------------------------------------------------------------- config
def load_config(path=None):
    p = path or os.path.join(BASE, "config.json")
    with open(p, encoding="utf-8") as f:
        cfg = json.load(f)
    screens = cfg.get("screens") or []
    if not screens:
        n = int(cfg.get("screen_count", 7))
        screens = [{"num": i} for i in range(1, n + 1)]
    default_rate = float(cfg.get("price_per_hour", 30))
    for i, s in enumerate(screens, 1):
        s.setdefault("num", i)
        s.setdefault("name", "شاشة %d" % s["num"])
        s.setdefault("tier", "PS5")
        s.setdefault("price_per_hour", default_rate)
        s["price_per_hour"] = float(s["price_per_hour"])
        s.setdefault("plug_ip", "")
        s.setdefault("plug_deviceid", "")
    cfg["screens"] = screens
    cfg["pin"] = str(cfg.get("pin", "1234"))
    cfg["currency"] = cfg.get("currency", "جنيه")
    cfg["shop_name"] = cfg.get("shop_name", "بلايستيشن فايف")
    return cfg


def money(x):
    return round(float(x) + 1e-9, 2)


def fmt_money(x):
    x = money(x)
    return str(int(x)) if abs(x - round(x)) < 1e-9 else ("%.2f" % x)


def fmt_clock(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def fmt_dt(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def day_start(ts=None):
    d = datetime.fromtimestamp(ts if ts is not None else time.time())
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def price_for(rate_per_hour, seconds):
    """السعر بالدقيقة المبدوءة: كل دقيقة بتُحسب كاملة من أول ثانية فيها."""
    minutes = max(1, int(math.ceil(max(seconds, 0) / 60.0)))
    return money(minutes * rate_per_hour / 60.0)


def started_minutes(seconds):
    return max(1, int(math.ceil(max(seconds, 0) / 60.0)))


# ---------------------------------------------------------------- devices
class Devices:
    """بيتكلم مع فيشات Sonoff أو ESP32. driver = sim | sonoff | esp32"""

    def __init__(self, cfg, log_path=None):
        self.cfg = cfg
        self.driver = cfg.get("driver", "sim")
        self.log_path = log_path or os.path.join(BASE, "device.log")
        self._by_num = {s["num"]: s for s in cfg["screens"]}

    def _log(self, screen, action, ok, detail=""):
        line = "%s\t%s\t%s\t%s\t%s\n" % (
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"), screen, action,
            "OK" if ok else "FAIL", detail)
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    def set(self, screen, on):
        action = "ON" if on else "OFF"
        try:
            if self.driver == "sim":
                ok, detail = True, "sim"
            elif self.driver == "sonoff":
                ok, detail = self._sonoff(screen, on)
            elif self.driver == "esp32":
                ok, detail = self._esp32(screen, on)
            else:
                ok, detail = False, "driver مش معروف: %s" % self.driver
        except Exception as e:
            ok, detail = False, "%s: %s" % (type(e).__name__, e)
        self._log(screen, action, ok, detail)
        if self.driver == "sim":
            print("[SIM] الشاشة %s -> %s" % (screen, action))
        elif not ok:
            print("[DEVICE] فشل أمر %s للشاشة %s: %s" % (action, screen, detail))
        return ok, detail

    def _sonoff(self, screen, on):
        s = self._by_num.get(screen) or {}
        ip = (s.get("plug_ip") or "").strip()
        if not ip:
            return False, "مفيش IP للفيشة"
        body = json.dumps({"deviceid": s.get("plug_deviceid", ""),
                           "data": {"switch": "on" if on else "off"}}).encode()
        req = urllib.request.Request("http://%s:8081/zeroconf/switch" % ip, data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:
            data = json.loads(r.read().decode() or "{}")
        return data.get("error", 1) == 0, str(data)[:200]

    def _esp32(self, screen, on):
        e = self.cfg.get("esp32", {})
        url = (e.get("url") or "").rstrip("/")
        if not url:
            return False, "مفيش عنوان للـ ESP32"
        q = urllib.parse.urlencode({"screen": screen, "key": e.get("api_key", "")})
        full = "%s/%s?%s" % (url, "on" if on else "off", q)
        with urllib.request.urlopen(full, timeout=3) as r:
            return r.status == 200, "HTTP %s" % r.status


# ---------------------------------------------------------------- storage
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    screen INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'timed',      -- timed | open | range
    start_ts REAL NOT NULL,
    end_ts REAL,                             -- النهاية المخططة (NULL لو مفتوح)
    rate_per_hour REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',   -- active | done | stopped
    closed_ts REAL,
    price REAL,
    minutes INTEGER,
    label TEXT,                              -- مثال: من 8:00 لـ 9:00
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_screen_status ON sessions(screen, status);
CREATE INDEX IF NOT EXISTS idx_sessions_start ON sessions(start_ts);

CREATE TABLE IF NOT EXISTS screen_state (
    screen INTEGER PRIMARY KEY,
    on_now INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1,
    ts REAL NOT NULL DEFAULT 0,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token TEXT PRIMARY KEY,
    created_ts REAL NOT NULL,
    last_seen_ts REAL NOT NULL,
    expires_ts REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    screen INTEGER,
    session_id INTEGER,
    detail TEXT
);
"""


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            self._migrate(c)

    def _migrate(self, c):
        """لو فيه قاعدة بيانات من النسخة القديمة (v2) بنحوّلها من غير ما نضيع جلسات."""
        cols = [r["name"] for r in c.execute("PRAGMA table_info(sessions)").fetchall()]
        if "kind" in cols and "rate_per_hour" in cols:
            return
        print("ترقية قاعدة البيانات من النسخة القديمة...")
        c.execute("ALTER TABLE sessions RENAME TO sessions_old")
        c.executescript(SCHEMA)
        rows = c.execute("SELECT * FROM sessions_old").fetchall()
        for r in rows:
            d = dict(r)
            c.execute(
                "INSERT INTO sessions(screen,kind,start_ts,end_ts,rate_per_hour,status,"
                "closed_ts,price,minutes) VALUES(?,?,?,?,?,?,?,?,?)",
                (d.get("screen", 1), "timed", d.get("start_ts", 0), d.get("end_ts"),
                 d.get("price_per_hour", 30), d.get("status", "done"),
                 d.get("stopped_ts"), d.get("price"), d.get("minutes")))
        c.execute("DROP TABLE sessions_old")

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


# ---------------------------------------------------------------- service
class Service:
    SESSION_DAYS = 30
    MAX_MINUTES = 24 * 60

    def __init__(self, cfg, db_path=None, devices=None):
        self.cfg = cfg
        self.store = Store(db_path or os.path.join(BASE, "shop.db"))
        self.devices = devices or Devices(cfg)
        self.screens = {s["num"]: s for s in cfg["screens"]}
        self.stop_flag = threading.Event()
        self._off_retry = {}

    # ---------- auth ----------
    def pin_ok(self, pin):
        return hmac.compare_digest(str(pin or "").strip(), self.cfg["pin"])

    def new_token(self):
        tok = secrets.token_urlsafe(32)
        now = time.time()
        with self.store.lock, self.store.db() as c:
            c.execute("INSERT INTO auth_sessions(token,created_ts,last_seen_ts,expires_ts)"
                      " VALUES(?,?,?,?)", (tok, now, now, now + self.SESSION_DAYS * 86400))
        return tok

    def check_token(self, tok):
        if not tok:
            return False
        now = time.time()
        with self.store.lock, self.store.db() as c:
            r = c.execute("SELECT * FROM auth_sessions WHERE token=?", (tok,)).fetchone()
            if not r:
                return False
            if r["expires_ts"] < now:
                c.execute("DELETE FROM auth_sessions WHERE token=?", (tok,))
                return False
            c.execute("UPDATE auth_sessions SET last_seen_ts=? WHERE token=?", (now, tok))
            return True

    def drop_token(self, tok):
        if not tok:
            return
        with self.store.lock, self.store.db() as c:
            c.execute("DELETE FROM auth_sessions WHERE token=?", (tok,))

    # ---------- helpers ----------
    def _event(self, c, kind, screen, session_id, detail=""):
        c.execute("INSERT INTO events(ts,kind,screen,session_id,detail) VALUES(?,?,?,?,?)",
                  (time.time(), kind, screen, session_id, detail))

    def _set_screen_state(self, c, screen, on_now, ok, detail):
        c.execute("INSERT INTO screen_state(screen,on_now,ok,ts,detail) VALUES(?,?,?,?,?)"
                  " ON CONFLICT(screen) DO UPDATE SET on_now=excluded.on_now, ok=excluded.ok,"
                  " ts=excluded.ts, detail=excluded.detail",
                  (screen, 1 if on_now else 0, 1 if ok else 0, time.time(), detail))

    def _active(self, c, screen):
        return c.execute("SELECT * FROM sessions WHERE screen=? AND status='active'"
                         " ORDER BY id DESC LIMIT 1", (screen,)).fetchone()

    def _last_closed(self, c, screen):
        return c.execute("SELECT * FROM sessions WHERE screen=? AND status IN ('done','stopped')"
                         " ORDER BY id DESC LIMIT 1", (screen,)).fetchone()

    def _close(self, c, row, when, status):
        secs = max(when - row["start_ts"], 0)
        price = price_for(row["rate_per_hour"], secs)
        minutes = started_minutes(secs)
        c.execute("UPDATE sessions SET status=?, closed_ts=?, price=?, minutes=? WHERE id=?",
                  (status, when, price, minutes, row["id"]))
        self._event(c, "close_" + status, row["screen"], row["id"],
                    "%d دقيقة · %s" % (minutes, fmt_money(price)))
        return price, minutes

    # ---------- actions ----------
    def start(self, screen, minutes=None, mode="timed", end_hm=None, start_hm=None):
        try:
            screen = int(screen)
        except (TypeError, ValueError):
            return {"error": "بيانات غير صحيحة"}, 400
        if screen not in self.screens:
            return {"error": "الجهاز رقم %s مش موجود" % screen}, 400
        rate = float(self.screens[screen]["price_per_hour"])
        now = time.time()
        kind, end_ts, label = "timed", None, ""

        if mode == "open":
            kind, end_ts, label = "open", None, "مفتوح"
        elif mode == "range":
            try:
                hh, mm = [int(x) for x in str(end_hm).split(":")[:2]]
                end_dt = datetime.fromtimestamp(now).replace(hour=hh, minute=mm, second=0, microsecond=0)
            except (TypeError, ValueError):
                return {"error": "اكتب وقت النهاية صح (مثال 21:00)"}, 400
            end_ts = end_dt.timestamp()
            if end_ts <= now + 30:
                return {"error": "وقت النهاية لازم يكون بعد دلوقتي"}, 400
            if end_ts - now > self.MAX_MINUTES * 60:
                return {"error": "أقصى وقت 24 ساعة"}, 400
            kind = "range"
            label = "لحد %s" % end_hm
        else:
            try:
                minutes = float(minutes)
            except (TypeError, ValueError):
                return {"error": "بيانات غير صحيحة"}, 400
            if minutes <= 0:
                return {"error": "الوقت لازم يكون أكبر من صفر"}, 400
            if minutes > self.MAX_MINUTES:
                return {"error": "أقصى وقت 24 ساعة"}, 400
            end_ts = now + minutes * 60
            label = ("ساعة" if abs(minutes - 60) < 0.01 else
                     "ساعتين" if abs(minutes - 120) < 0.01 else "%s دقيقة" % fmt_money(minutes))

        with self.store.lock, self.store.db() as c:
            busy = self._active(c, screen)
            if busy:
                return {"error": "الجهاز شغال بالفعل", "session_id": busy["id"]}, 409
            ok, detail = self.devices.set(screen, True)
            self._set_screen_state(c, screen, 1, ok, detail)
            if not ok:
                self._event(c, "start_failed", screen, None, detail)
                return {"error": "مش قادر أشغّل الجهاز: %s" % detail}, 502
            cur = c.execute(
                "INSERT INTO sessions(screen,kind,start_ts,end_ts,rate_per_hour,status,label,note)"
                " VALUES(?,?,?,?,?,'active',?,?)",
                (screen, kind, now, end_ts, rate, label,
                 ("من %s لـ %s" % (start_hm, end_hm)) if (mode == "range" and start_hm) else None))
            sid = cur.lastrowid
            self._event(c, "start", screen, sid, label)
        return {"ok": True, "session_id": sid, "kind": kind, "end_ts": end_ts,
                "label": label, "rate_per_hour": rate,
                "price_per_minute": money(rate / 60)}, 200

    def extend(self, screen, minutes):
        try:
            screen, minutes = int(screen), float(minutes)
        except (TypeError, ValueError):
            return {"error": "بيانات غير صحيحة"}, 400
        if minutes <= 0:
            return {"error": "الوقت لازم يكون أكبر من صفر"}, 400
        with self.store.lock, self.store.db() as c:
            row = self._active(c, screen)
            if not row:
                return {"error": "مفيش جلسة شغالة على الجهاز %s" % screen}, 404
            if not row["end_ts"]:
                return {"error": "الجلسة دي مفتوحة، مفيش وقت تزوّده — اقفلها وابدأ من جديد"}, 400
            new_end = max(row["end_ts"], time.time()) + minutes * 60
            ok, detail = self.devices.set(screen, True)
            self._set_screen_state(c, screen, 1, ok, detail)
            if not ok:
                return {"error": "مش قادر أوصل للجهاز: %s" % detail}, 502
            c.execute("UPDATE sessions SET end_ts=? WHERE id=?", (new_end, row["id"]))
            self._event(c, "extend", screen, row["id"], "+%s دقيقة" % fmt_money(minutes))
        return {"ok": True, "session_id": row["id"], "end_ts": new_end}, 200

    def stop(self, screen):
        try:
            screen = int(screen)
        except (TypeError, ValueError):
            return {"error": "بيانات غير صحيحة"}, 400
        if screen not in self.screens:
            return {"error": "الجهاز رقم %s مش موجود" % screen}, 400
        with self.store.lock, self.store.db() as c:
            row = self._active(c, screen)
            ok, detail = self.devices.set(screen, False)
            self._set_screen_state(c, screen, 0, ok, detail)
            if not ok:
                self._event(c, "stop_failed", screen, row["id"] if row else None, detail)
                return {"error": "مش قادر أقفل الجهاز: %s" % detail}, 502
            out = {"ok": True, "session_id": None}
            if row:
                price, minutes = self._close(c, row, time.time(), "stopped")
                out.update(session_id=row["id"], price=price, minutes=minutes)
        return out, 200

    # ---------- state ----------
    def _running(self, row, now):
        secs = max(now - row["start_ts"], 0)
        return price_for(row["rate_per_hour"], secs), started_minutes(secs), int(secs)

    def state(self):
        now = time.time()
        ds = day_start(now)
        with self.store.lock, self.store.db() as c:
            active = {r["screen"]: r for r in
                      c.execute("SELECT * FROM sessions WHERE status='active'").fetchall()}
            st = {r["screen"]: r for r in c.execute("SELECT * FROM screen_state").fetchall()}
            closed = c.execute("SELECT COALESCE(SUM(price),0) AS t, COUNT(*) AS n FROM sessions"
                               " WHERE status IN ('done','stopped') AND start_ts>=?", (ds,)).fetchone()
            lasts = {s["num"]: self._last_closed(c, s["num"]) for s in self.cfg["screens"]}
        live_total, live_count = 0.0, 0
        out = []
        for s in self.cfg["screens"]:
            n = s["num"]
            r = active.get(n)
            ss = st.get(n)
            item = {
                "num": n, "name": s["name"], "tier": s["tier"],
                "price_per_hour": s["price_per_hour"],
                "price_per_minute": money(s["price_per_hour"] / 60),
                "active": bool(r), "session_id": None, "kind": None, "label": "",
                "start_ts": None, "end_ts": None, "remaining": None, "elapsed": 0,
                "running_price": 0, "running_minutes": 0, "warn": False,
                "power_on": bool(ss["on_now"]) if ss else False,
                "device_ok": bool(ss["ok"]) if ss else True,
                "device_detail": (ss["detail"] if ss else "") or "",
                "last": None,
            }
            if r:
                price, mins, secs = self._running(r, now)
                rem = int(max(r["end_ts"] - now, 0)) if r["end_ts"] else None
                item.update(session_id=r["id"], kind=r["kind"], label=r["label"] or "",
                            start_ts=r["start_ts"], end_ts=r["end_ts"], remaining=rem,
                            elapsed=secs, running_price=price, running_minutes=mins,
                            warn=bool(r["end_ts"] is not None and rem is not None
                                      and rem <= WARN_SECONDS))
                live_total += price
                live_count += 1
            last = lasts.get(n)
            if last:
                item["last"] = {"id": last["id"], "price": last["price"],
                                "minutes": last["minutes"], "kind": last["kind"],
                                "start_ts": last["start_ts"],
                                "closed_ts": last["closed_ts"],
                                "status": last["status"], "label": last["label"] or ""}
            out.append(item)
        return {
            "shop_name": self.cfg["shop_name"],
            "currency": self.cfg["currency"],
            "now": now,
            "driver": self.devices.driver,
            "warn_seconds": WARN_SECONDS,
            "today_total": money(closed["t"] + live_total),
            "today_closed": money(closed["t"]),
            "today_count": closed["n"] + live_count,
            "active_count": live_count,
            "screens": out,
        }

    # ---------- reports ----------
    def report(self, day=None):
        now = time.time()
        ds = day_start(day)
        de = (datetime.fromtimestamp(ds) + timedelta(days=1)).timestamp()
        fmt = lambda t: datetime.fromtimestamp(t).strftime("%H:%M")
        with self.store.lock, self.store.db() as c:
            rows = c.execute("SELECT * FROM sessions WHERE start_ts>=? AND start_ts<?"
                             " ORDER BY start_ts DESC", (ds, de)).fetchall()
            days = c.execute(
                "SELECT date(start_ts,'unixepoch','localtime') AS d,"
                " ROUND(SUM(price),2) AS total, COUNT(*) AS n FROM sessions"
                " WHERE status IN ('done','stopped') GROUP BY d ORDER BY d DESC LIMIT 7").fetchall()
        sessions, revenue, minutes_sum = [], 0.0, 0
        per_screen, per_hour = {}, {}
        for r in rows:
            if r["status"] == "active":
                price, mins, secs = self._running(r, now)
                end_txt = "—"
                used = mins
            else:
                price = float(r["price"] or 0)
                mins = r["minutes"] or 0
                used = mins
                end_txt = fmt(r["closed_ts"] or r["end_ts"] or r["start_ts"])
            revenue += price
            minutes_sum += used
            per_screen.setdefault(r["screen"], {"screen": r["screen"], "n": 0, "revenue": 0.0})
            per_screen[r["screen"]]["n"] += 1
            per_screen[r["screen"]]["revenue"] += price
            hr = datetime.fromtimestamp(r["start_ts"]).hour
            per_hour[hr] = per_hour.get(hr, 0) + 1
            sessions.append({
                "id": r["id"], "screen": r["screen"],
                "screen_name": self.screens.get(r["screen"], {}).get("name", str(r["screen"])),
                "start": fmt(r["start_ts"]), "end": end_txt,
                "minutes": used, "price": money(price), "status": r["status"],
                "kind": r["kind"], "label": r["label"] or "",
            })
        busiest_screen = busiest_hour = None
        if per_screen:
            bs = sorted(per_screen.values(), key=lambda x: (-x["n"], -x["revenue"], x["screen"]))[0]
            busiest_screen = {"screen": bs["screen"],
                              "name": self.screens.get(bs["screen"], {}).get("name", ""),
                              "sessions": bs["n"], "revenue": money(bs["revenue"])}
        if per_hour:
            hr, n = sorted(per_hour.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            busiest_hour = {"hour": hr, "label": "%02d:00 - %02d:00" % (hr, (hr + 1) % 24),
                            "sessions": n}
        st = self.state()
        today_row = next((d for d in days if d["d"] == datetime.fromtimestamp(ds).strftime("%Y-%m-%d")), None)
        day_list = [{"date": d["d"], "total": d["total"], "count": d["n"]} for d in days]
        if today_row:
            for d in day_list:
                if d["date"] == today_row["d"]:
                    d["total"] = money(float(today_row["total"]) + (st["today_total"] - st["today_closed"]))
                    d["count"] = today_row["n"] + st["active_count"]
        return {
            "date": datetime.fromtimestamp(ds).strftime("%Y-%m-%d"),
            "revenue": money(revenue),
            "sessions_count": len(sessions),
            "avg_minutes": round(minutes_sum / len(sessions), 1) if sessions else 0,
            "busiest_screen": busiest_screen,
            "busiest_hour": busiest_hour,
            "active_now": st["active_count"],
            "screens_count": len(self.cfg["screens"]),
            "sessions": sessions,
            "days": day_list,
            "currency": self.cfg["currency"],
        }

    def csv_text(self, day="all"):
        with self.store.lock, self.store.db() as c:
            if day and day != "all":
                ds = day_start(datetime.strptime(day, "%Y-%m-%d").timestamp())
                de = (datetime.fromtimestamp(ds) + timedelta(days=1)).timestamp()
                rows = c.execute("SELECT * FROM sessions WHERE start_ts>=? AND start_ts<?"
                                 " ORDER BY start_ts", (ds, de)).fetchall()
            else:
                rows = c.execute("SELECT * FROM sessions ORDER BY start_ts").fetchall()
        status_ar = {"active": "شغالة", "done": "خلصت", "stopped": "اتقفلت بدري"}
        kind_ar = {"timed": "بالساعة", "open": "مفتوح", "range": "وقت مخصوص"}
        import csv as _csv
        buf = io.StringIO()
        w = _csv.writer(buf)
        w.writerow(["رقم الفاتورة", "الجهاز", "النوع", "البداية", "النهاية",
                    "الدقايق المحسوبة", "سعر الدقيقة", "الإجمالي", "الحالة"])
        for r in rows:
            end = r["closed_ts"] or r["end_ts"]
            w.writerow([r["id"], self.screens.get(r["screen"], {}).get("name", r["screen"]),
                        kind_ar.get(r["kind"], r["kind"]),
                        fmt_dt(r["start_ts"]), fmt_dt(end) if end else "—",
                        r["minutes"] or "", fmt_money((r["rate_per_hour"] or 0) / 60),
                        fmt_money(r["price"] or 0), status_ar.get(r["status"], r["status"])])
        return "\ufeff" + buf.getvalue()

    # ---------- receipt ----------
    def receipt(self, sid):
        with self.store.lock, self.store.db() as c:
            r = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        esc = lambda s: (str(s).replace("&", "&amp;").replace("<", "&lt;")
                         .replace(">", "&gt;").replace('"', "&quot;"))
        rate = float(r["rate_per_hour"] or 0)
        price = r["price"]
        minutes = r["minutes"]
        if r["status"] == "active":
            price, minutes, _ = self._running(r, time.time())
        end_ts = r["closed_ts"] or r["end_ts"]
        kind_ar = {"timed": "بالساعة", "open": "مفتوح", "range": "وقت مخصوص"}.get(r["kind"], r["kind"])
        phone = esc(self.cfg.get("shop_phone", "") or "")
        return RECEIPT_TMPL.format(
            shop=esc(self.cfg["shop_name"]),
            phone_line=('<div class="sub">تليفون: %s</div>' % phone) if phone else "",
            sid=r["id"], num=r["screen"],
            kind=esc(kind_ar), label=esc(r["label"] or ""),
            start=fmt_dt(r["start_ts"]),
            end=fmt_dt(end_ts) if end_ts else "—",
            minutes=minutes if minutes is not None else 0,
            per_min=fmt_money(rate / 60), per_hour=fmt_money(rate),
            price=fmt_money(price if price is not None else 0),
            cur=esc(self.cfg["currency"]),
            status={"active": "شغالة الآن", "done": "خلصت", "stopped": "اتقفلت بدري"}.get(r["status"], r["status"]),
            now=datetime.now().strftime("%Y-%m-%d %H:%M"))


RECEIPT_TMPL = """<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>فاتورة {sid}</title>
<style>
 body{{font-family:Tahoma,Arial,sans-serif;width:302px;margin:10px auto;color:#000;background:#fff}}
 h1{{text-align:center;margin:0 0 2px;font-size:23px;letter-spacing:.5px}}
 .inv{{text-align:center;font-size:13px;margin-bottom:6px}}
 .sub{{text-align:center;font-size:12px;color:#333}}
 hr{{border:0;border-top:1px dashed #000;margin:7px 0}}
 .r{{display:flex;justify-content:space-between;margin:5px 0;font-size:14px}}
 .tot{{font-size:19px;font-weight:700}}
 .foot{{text-align:center;font-size:12px;margin-top:8px}}
 .no-print{{display:flex;gap:8px;margin-top:14px}}
 button{{flex:1;font:inherit;padding:11px;border:1px solid #333;background:#f2f2f2;border-radius:8px}}
 @media print{{ .no-print{{display:none}} body{{width:auto;margin:0}} }}
</style></head><body>
<h1>{shop}</h1>
{phone_line}
<div class="inv">فاتورة رقم {sid}</div>
<hr>
<div class="r"><span>الجهاز رقم</span><b>{num}</b></div>
<div class="r"><span>نوع الوقت</span><span>{kind}</span></div>
<div class="r"><span>البداية</span><span>{start}</span></div>
<div class="r"><span>النهاية</span><span>{end}</span></div>
<div class="r"><span>المدة</span><span>{minutes} دقيقة</span></div>
<div class="r"><span>سعر الدقيقة</span><span>{per_min} {cur}</span></div>
<div class="r"><span>سعر الساعة</span><span>{per_hour} {cur}</span></div>
<hr>
<div class="r tot"><span>الإجمالي</span><span>{price} {cur}</span></div>
<hr>
<div class="foot">الحالة: {status} · طُبعت {now}</div>
<div class="foot">شكرًا لزيارتكم</div>
<div class="no-print">
  <button onclick="window.print()">إعادة طباعة</button>
  <button onclick="window.close()">إغلاق</button>
</div>
</body></html>"""


# ---------------------------------------------------------------- loops
def timer_loop(svc, interval=1.0):
    """العدّاد على السيرفر: كل ثانية بيبص على الأجهزة اللي وقتها خلص."""
    while not svc.stop_flag.is_set():
        try:
            tick(svc)
        except Exception as e:
            print("timer error:", e)
        time.sleep(interval)


def tick(svc, now=None):
    now = now or time.time()
    with svc.store.lock, svc.store.db() as c:
        due = c.execute("SELECT * FROM sessions WHERE status='active' AND end_ts IS NOT NULL"
                        " AND end_ts<=?", (now,)).fetchall()
    for r in due:
        last = svc._off_retry.get(r["screen"], 0)
        if now - last < 3:      # مانضربش الفيشة كل ثانية لو مش ردّت
            continue
        svc._off_retry[r["screen"]] = now
        ok, detail = svc.devices.set(r["screen"], False)
        with svc.store.lock, svc.store.db() as c:
            svc._set_screen_state(c, r["screen"], 0 if ok else 1, ok, detail)
            if ok:
                svc._close(c, r, min(now, r["end_ts"]), "done")
                svc._off_retry.pop(r["screen"], None)


def resync_on_boot(svc, delay=2.0):
    """بعد ما السيرفر يقوم: يرجّع الحالة الصح لكل جهاز."""
    if delay:
        time.sleep(delay)
    now = time.time()
    with svc.store.lock, svc.store.db() as c:
        active = {r["screen"]: r for r in
                  c.execute("SELECT * FROM sessions WHERE status='active'").fetchall()}
        st = {r["screen"]: r for r in c.execute("SELECT * FROM screen_state").fetchall()}
    for s in svc.cfg["screens"]:
        n = s["num"]
        r = active.get(n)
        if r and (r["end_ts"] is None or r["end_ts"] > now):
            ok, detail = svc.devices.set(n, True)
            on = 1
        elif st.get(n) and st[n]["on_now"]:
            ok, detail = svc.devices.set(n, False)
            on = 0
        else:
            continue
        with svc.store.lock, svc.store.db() as c:
            svc._set_screen_state(c, n, on, ok, detail)
