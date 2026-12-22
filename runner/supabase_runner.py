"""
supabase_runner.py - الرانر المحلي.

بيشتغل على لاب المحل أو الراسبيري باي، وبيعمل حاجتين بس:
  1. ينفّذ أوامر التشغيل/الإيقاف اللي الصفحة بتحطها في جدول commands (الفيشات على الشبكة المحلية،
     Supabase ما يقدرش يوصلها).
  2. يمسك العدّاد محليًا: لو النت قطع، بيفصل الكهرباء في وقت النهاية من الكاش اللي عنده.

مكتبات بايثون الأساسية بس (urllib). مفيش supabase client.

    python3 runner/supabase_runner.py --config runner/config.json
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import core  # noqa: E402  (نفس مشغّلات الفيشات بتاعة النسخة المحلية)


class Cloud:
    """REST بسيط على PostgREST بتاع Supabase بمفتاح service_role."""

    def __init__(self, url, key):
        self.url = url.rstrip("/")
        self.key = key

    def _req(self, method, path, body=None, prefer=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + "/rest/v1/" + path, data=data, method=method)
        req.add_header("apikey", self.key)
        req.add_header("Authorization", "Bearer " + self.key)
        req.add_header("Content-Type", "application/json")
        req.add_header("Prefer", prefer or "return=representation")
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read().decode() or "[]"
            return json.loads(raw)

    def select(self, table, query):
        return self._req("GET", "%s?%s" % (table, query))

    def insert(self, table, row):
        return self._req("POST", table, row)

    def patch(self, table, query, row):
        return self._req("PATCH", "%s?%s" % (table, query), row)

    def upsert(self, table, row, conflict="shop_id,screen_num"):
        return self._req("POST", "%s?on_conflict=%s" % (table, conflict), row,
                         prefer="resolution=merge-duplicates,return=representation")


def now_iso():
    return datetime.now().astimezone().isoformat()


def parse_ts(s):
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def price_for(rate, seconds):
    return round(max(1, math.ceil(max(seconds, 0) / 60.0)) * rate / 60.0, 2)


class Runner:
    def __init__(self, cfg):
        self.cfg = cfg
        self.shop = cfg["shop_id"]
        self.cloud = Cloud(cfg["supabase_url"], cfg["service_key"])
        self.devices = core.Devices(cfg)          # sim | sonoff | esp32 من نفس config
        self.cache_path = os.path.join(HERE, "cache.json")
        self.pending_path = os.path.join(HERE, "pending.json")
        self.sessions = self._load(self.cache_path, [])
        self.queue = self._load(self.pending_path, [])
        self.online = True

    # ---------- ملفات محلية ----------
    def _load(self, path, default):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def _save(self, path, data):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)

    # ---------- الشبكة ----------
    def refresh_sessions(self):
        """كاش الجلسات الشغالة عشان العدّاد يشتغل لو النت قطع."""
        try:
            rows = self.cloud.select(
                "sessions", "select=id,screen_num,start_ts,end_ts,rate_per_hour,status,kind"
                "&shop_id=eq.%s&status=eq.active" % self.shop)
            self.sessions = rows
            self._save(self.cache_path, rows)
            self.online = True
            return True
        except Exception as e:
            self.online = False
            print("[offline] مش قادر أقرأ الجلسات: %s" % e)
            return False

    def flush_queue(self):
        if not self.queue:
            return
        left = []
        for row in self.queue:
            try:
                self.cloud.patch("sessions", "id=eq.%s" % row["id"], row["patch"])
            except Exception:
                left.append(row)
        self.queue = left
        self._save(self.pending_path, left)

    # ---------- الأوامر ----------
    def run_commands(self):
        try:
            rows = self.cloud.select(
                "commands", "select=id,screen_num,action,session_id"
                "&shop_id=eq.%s&status=eq.pending&order=id.asc&limit=20" % self.shop)
        except Exception as e:
            print("[offline] مش قادر أقرأ الأوامر: %s" % e)
            return
        for row in rows:
            ok, detail = self.devices.set(row["screen_num"], row["action"] == "on")
            body = {"status": "done" if ok else "failed", "done_at": now_iso(),
                    "error": None if ok else str(detail)[:300]}
            try:
                self.cloud.patch("commands", "id=eq.%s" % row["id"], body)
                self.cloud.upsert("screen_state",
                                  {"shop_id": self.shop, "screen_num": row["screen_num"],
                                   "power_on": row["action"] == "on", "ok": ok,
                                   "detail": str(detail)[:300], "ts": now_iso()})
            except Exception as e:
                print("[offline] الأمر اتنفّذ بس مش اترفع: %s" % e)

    # ---------- العدّاد ----------
    def enforce_timers(self):
        now = time.time()
        for s in list(self.sessions):
            end = parse_ts(s.get("end_ts"))
            if end is None or end > now:
                continue
            start = parse_ts(s["start_ts"]) or now
            mins = max(1, math.ceil((end - start) / 60.0))
            price = price_for(float(s["rate_per_hour"]), end - start)
            ok, detail = self.devices.set(s["screen_num"], False)
            print("[timer] الشاشة %s خلص وقتها (%s)" % (s["screen_num"], "اتقفلت" if ok else "الفيشة مش بترد"))
            patch = {"status": "done", "closed_ts": datetime.fromtimestamp(end).astimezone().isoformat(),
                     "minutes": mins, "price": price}
            try:
                self.cloud.patch("sessions", "id=eq.%s" % s["id"], patch)
                self.cloud.upsert("screen_state",
                                  {"shop_id": self.shop, "screen_num": s["screen_num"],
                                   "power_on": False, "ok": ok, "detail": str(detail)[:300],
                                   "ts": now_iso()})
                self.cloud.insert("commands", {"shop_id": self.shop, "screen_num": s["screen_num"],
                                               "action": "off", "session_id": s["id"],
                                               "status": "done", "done_at": now_iso()})
            except Exception as e:
                self.queue.append({"id": s["id"], "patch": patch})
                self._save(self.pending_path, self.queue)
                print("[offline] الفصل حصل محليًا وهيتسجل لما النت يرجع: %s" % e)
            self.sessions = [x for x in self.sessions if x["id"] != s["id"]]
            self._save(self.cache_path, self.sessions)

    def loop(self):
        print("الرانر شغال — المحل %s — وضع %s" % (self.shop, self.devices.driver))
        last_refresh = 0
        while True:
            try:
                if time.time() - last_refresh > 10:
                    self.refresh_sessions()
                    self.flush_queue()
                    last_refresh = time.time()
                self.run_commands()
                self.enforce_timers()
            except Exception as e:
                print("خطأ: %s" % e)
            time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    args = ap.parse_args()
    with open(args.config, encoding="utf-8") as f:
        cfg = json.load(f)
    for k in ("supabase_url", "service_key", "shop_id"):
        if not cfg.get(k):
            print("ناقص %s في %s" % (k, args.config))
            return 1
    Runner(cfg).loop()


if __name__ == "__main__":
    sys.exit(main() or 0)
