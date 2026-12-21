"""بيشغّل السيرفر في وضع sim ويصوّر الواجهة (سكرين شوت + فريمات فيديو)."""
import datetime, json, os, shutil, subprocess, sys, time
import urllib.request
from http.cookiejar import CookieJar
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOTS = os.path.join(ROOT, "docs", "shots")
FRAMES = "/tmp/frames"
PORT = 5097
BASE = "http://127.0.0.1:%d" % PORT

for d in (SHOTS, FRAMES):
    shutil.rmtree(d, ignore_errors=True)
os.makedirs(SHOTS, exist_ok=True)
os.makedirs(FRAMES, exist_ok=True)
for f in ("/tmp/demo.db", "/tmp/demo.db-wal", "/tmp/demo.db-shm"):
    if os.path.exists(f):
        os.remove(f)

srv = subprocess.Popen([sys.executable, "server.py", "--port", str(PORT), "--db", "/tmp/demo.db"],
                       cwd=ROOT, stdout=open("/tmp/demo_srv.log", "w"), stderr=subprocess.STDOUT)
time.sleep(2)
if srv.poll() is not None:
    print("السيرفر مقفش يشتغل:", open("/tmp/demo_srv.log", encoding="utf-8").read()[-500:])
    raise SystemExit(1)

# توكن منفصل عشان نزرع جلسة قصيرة زي ما لو حد قعد على جهاز 5
cj = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
def api(path, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(BASE + path, data=body, method="POST" if body else "GET",
                                 headers={"Content-Type": "application/json"} if body else {})
    with cj.open(req, timeout=10) as r:
        return json.loads(r.read().decode())

api("/api/login", {"pin": "1234"})
n = [0]

def pump(page, seconds):
    end = time.time() + seconds
    while time.time() < end:
        try:
            page.screenshot(path=os.path.join(FRAMES, "f%05d.png" % n[0]))
            n[0] += 1
        except Exception:
            pass
        time.sleep(0.42)

def shot(page, name):
    page.screenshot(path=os.path.join(SHOTS, name + ".png"))
    print("shot", name)

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                args=["--no-sandbox", "--disable-dev-shm-usage", "--force-color-profile=srgb"])
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                              is_mobile=True, has_touch=True, locale="ar-EG")
    page = ctx.new_page()
    page.on("dialog", lambda d: d.accept())
    errs = []
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.goto(BASE, wait_until="networkidle")
    page.wait_for_timeout(600)
    shot(page, "01-login")

    for d in "1234":
        page.click('#login .pad button[data-d="%s"]' % d)
    page.click('#login .pad button[data-d="ok"]')
    page.wait_for_timeout(1400)
    shot(page, "02-idle")

    page.click('#tile1 button[data-a="start"][data-m="60"]')
    pump(page, 1.6)
    shot(page, "03-hour")

    page.click('#tile2 button[data-a="start"][data-m="120"]')
    pump(page, 1.2)
    page.click('#tile3 button[data-a="start"][data-m="open"]')
    pump(page, 1.8)
    shot(page, "04-open")

    # من / إلى: من دلوقتي لحد بعد 4 دقايق -> هيدخل في تنبيه الـ5 دقايق
    now = datetime.datetime.now()
    page.click('#tile4 button[data-a="range"]')
    page.wait_for_timeout(400)
    page.fill("#mFrom", now.strftime("%H:%M"))
    page.fill("#mTo", (now + datetime.timedelta(minutes=4)).strftime("%H:%M"))
    page.wait_for_timeout(300)
    shot(page, "05-range-modal")
    page.click("#mGo")
    # جلسة قصيرة على جهاز 5 بتقفل لوحدها بعد ~6 ثواني
    api("/api/start", {"screen": 5, "minutes": 0.1})
    pump(page, 2.2)
    shot(page, "06-warning")     # جهاز 4 أحمر + البانر
    pump(page, 6.5)              # جهاز 5 بيقفل لوحده
    shot(page, "07-ended")

    link = page.query_selector("#tile5 a.printlink")
    print("print link:", link.get_attribute("href") if link else None)
    if link:
        rp = ctx.new_page()
        rp.goto(BASE + link.get_attribute("href"), wait_until="networkidle")
        rp.wait_for_timeout(700)
        shot(rp, "08-receipt")
        rp.close()

    page.click('#tabR')
    pump(page, 2.2)
    shot(page, "09-report")
    page.click('#tabS')
    pump(page, 1.6)
    shot(page, "10-final")
    print("JS errors:", errs)
    print("beeps:", page.evaluate("window.__beeps||0"))
    print("banner visible:", page.eval_on_selector("#banner", "e => e.style.display"))
    browser.close()

srv.terminate()
srv.wait(timeout=10)
print("frames:", n[0])
