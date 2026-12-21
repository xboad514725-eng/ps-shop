"""
server.py - سيرفر نظام شاشات البلايستيشن.
بيشتغل بمكتبات بايثون الأساسية بس: مفيش pip ولا إنترنت.

    python server.py            # على البورت 5000 من config.json
    python server.py --port 8080
"""
import argparse
import json
import os
import socket
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import core

BASE = os.path.dirname(os.path.abspath(__file__))
COOKIE = "ps_session"
MAX_BODY = 64 * 1024
LOGIN_MAX_FAILS = 5
LOGIN_BLOCK_SECONDS = 60

_cfg = None
_svc = None
_login_fails = {}      # ip -> [count, blocked_until]
_fails_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


class Handler(BaseHTTPRequestHandler):
    server_version = "PSShop/2.0"
    protocol_version = "HTTP/1.1"

    # ---------- low level ----------
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None, raw=False):
        data = body if raw else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _html(self, code, html):
        self._send(code, html.encode("utf-8"), "text/html; charset=utf-8", raw=True)

    def _json(self, code, obj):
        self._send(code, obj)

    def _token(self):
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            c = SimpleCookie(raw)
        except Exception:
            return None
        m = c.get(COOKIE)
        return m.value if m else None

    def _authed(self):
        return _svc.check_token(self._token())

    def _need_auth(self):
        if self._authed():
            return True
        self._json(401, {"error": "محتاج تسجيل دخول", "login": True})
        return False

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return {}

    def _ip(self):
        return self.client_address[0] if self.client_address else "?"

    def _set_cookie(self, tok):
        return [("Set-Cookie",
                 "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d"
                 % (COOKIE, tok, _svc.SESSION_DAYS * 86400))]

    # ---------- GET ----------
    def do_GET(self):
        u = urlparse(self.path)
        path = u.path
        if path == "/api/health":
            return self._json(200, {"ok": True, "driver": _svc.devices.driver,
                                    "screens": len(_cfg["screens"])})
        if path == "/api/me":
            return self._json(200, {"authenticated": self._authed(),
                                    "shop_name": _cfg.get("shop_name", "")})
        if path == "/api/state":
            if not self._need_auth():
                return
            return self._json(200, _svc.state())
        if path == "/api/report":
            if not self._need_auth():
                return
            day = (parse_qs(u.query).get("date") or [None])[0]
            return self._json(200, _svc.report(day))
        if path == "/api/export.csv":
            if not self._need_auth():
                return
            day = (parse_qs(u.query).get("date") or ["all"])[0] or "all"
            txt = _svc.csv_text(day)
            name = "sessions-%s.csv" % (day if day != "all" else "all")
            return self._send(200, txt.encode("utf-8"), "text/csv; charset=utf-8",
                              [("Content-Disposition", 'attachment; filename="%s"' % name)], raw=True)
        if path.startswith("/receipt/"):
            if not self._need_auth():
                return
            try:
                sid = int(path.split("/", 2)[2])
            except (IndexError, ValueError):
                return self._html(400, "<h1>رقم فاتورة غير صحيح</h1>")
            html = _svc.receipt(sid)
            if html is None:
                return self._html(404, '<meta charset="utf-8"><h1>مفيش فاتورة بالرقم ده</h1>')
            return self._html(200, html)
        if path in ("/", "/index.html"):
            return self._static("index.html")
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon", raw=True)
        if path.startswith("/static/"):
            return self._static(os.path.basename(path))
        return self._json(404, {"error": "مش موجود"})

    def _static(self, name):
        full = os.path.join(BASE, "static", name)
        if not os.path.isfile(full):
            return self._json(404, {"error": "الملف مش موجود"})
        ctype = {"index.html": "text/html; charset=utf-8",
                 "app.js": "application/javascript; charset=utf-8",
                 "app.css": "text/css; charset=utf-8"}.get(name, "application/octet-stream")
        with open(full, "rb") as f:
            data = f.read()
        self._send(200, data, ctype, raw=True)

    # ---------- POST ----------
    def do_POST(self):
        path = urlparse(self.path).path
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self._json(415, {"error": "لازم JSON"})
        if path == "/api/login":
            return self._login()
        if path == "/api/logout":
            tok = self._token()
            _svc.drop_token(tok)
            return self._send(200, {"ok": True}, extra=[
                ("Set-Cookie", "%s=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0" % COOKIE)])
        if not self._need_auth():
            return
        d = self._body()
        if path == "/api/start":
            obj, code = _svc.start(d.get("screen"), d.get("minutes"),
                                   d.get("mode") or "timed",
                                   d.get("end"), d.get("start"))
            return self._json(code, obj)
        if path == "/api/extend":
            obj, code = _svc.extend(d.get("screen"), d.get("minutes"))
            return self._json(code, obj)
        if path == "/api/stop":
            obj, code = _svc.stop(d.get("screen"))
            return self._json(code, obj)
        return self._json(404, {"error": "مش موجود"})

    def _login(self):
        ip = self._ip()
        now = time.time()
        with _fails_lock:
            rec = _login_fails.setdefault(ip, [0, 0])
            if rec[1] > now:
                return self._json(429, {"error": "محاولات كتير. استنى %d ثانية"
                                        % int(rec[1] - now)})
        d = self._body()
        if not _svc.pin_ok(d.get("pin")):
            with _fails_lock:
                rec[0] += 1
                if rec[0] >= LOGIN_MAX_FAILS:
                    rec[0] = 0
                    rec[1] = now + LOGIN_BLOCK_SECONDS
            return self._json(401, {"error": "الرقم السري غلط"})
        with _fails_lock:
            _login_fails.pop(ip, None)
        tok = _svc.new_token()
        return self._send(200, {"ok": True}, extra=self._set_cookie(tok))


def main():
    global _cfg, _svc
    ap = argparse.ArgumentParser(description="PS Shop server")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--config", default=os.path.join(BASE, "config.json"))
    ap.add_argument("--db", default=os.path.join(BASE, "shop.db"))
    args = ap.parse_args()

    _cfg = core.load_config(args.config)
    _svc = core.Service(_cfg, db_path=args.db)
    port = args.port or int(_cfg.get("port", 5000))

    threading.Thread(target=core.timer_loop, args=(_svc,), daemon=True).start()
    threading.Thread(target=core.resync_on_boot, args=(_svc,), daemon=True).start()

    srv = ThreadingHTTPServer((args.host, port), Handler)
    srv.daemon_threads = True
    print("=" * 46)
    print("  %s" % _cfg.get("shop_name", "PS Shop"))
    print("  الوضع: %s | عدد الشاشات: %d" % (_svc.devices.driver, len(_cfg["screens"])))
    print("  على اللاب:    http://localhost:%d" % port)
    print("  من الموبايل:  http://%s:%d" % (lan_ip(), port))
    print("  الرقم السري:  موجود في config.json")
    print("=" * 46)
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nقفل السيرفر...")
    finally:
        _svc.stop_flag.set()
        srv.server_close()


if __name__ == "__main__":
    main()
