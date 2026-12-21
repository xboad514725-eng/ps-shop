# PS Shop — local screen timer for a PlayStation café

A small local server that runs on the shop laptop (or a Raspberry Pi), switches 7 PlayStation 5 screens on and off through Wi-Fi smart plugs, keeps the time on the server, prices every session per started minute, and prints a receipt for each session.

- **Local first.** No internet, no cloud, no accounts. The page talks to the server; the server drives the plugs (Sonoff / ESP32 / simulation).
- **Server-side timers.** Closing the page, the phone or the Wi-Fi does not stop a session; the server closes the screen when the time is up.
- **Per-started-minute pricing.** 30 EGP/hour = 0.50 EGP per minute. 1h 1m costs 30.50.
- **Arabic, RTL, mobile first.** Built for a phone in the shop.

## Features

- PIN login (cookie session, 30 days, survives a server restart).
- 7 devices, config-driven count, name, tier and hourly price.
- Start options per device: one hour, two hours, open (no end time), or a manual "from → to" range.
- Live countdown, live running price, elapsed clock for open sessions.
- Last 5 minutes: the card turns red and pulses, a red banner appears, a beep sounds (Web Audio) and a browser notification fires if notifications are allowed.
- Automatic stop at zero, per-screen "print receipt" button as soon as a session ends.
- Receipt page: shop name first line, device number, per-minute price, minutes, total, reprint button.
- Reports: today's revenue, session count, busiest device, busiest hour, average length, last 7 days, CSV export.
- Simulation driver (`"driver": "sim"`) so the whole thing can be tested without any hardware.

## Requirements

Python 3.8+ only. No third-party packages, no `pip install`.

## Run

```bash
cp config.example.json config.json     # then set your PIN
python server.py                       # http://localhost:5000
```

Windows: double-click `start.bat`. Linux/Pi: `./start.sh`, or install `ps-shop.service` with systemd.

Open `http://localhost:5000` on the laptop, or `http://<laptop-ip>:5000` from a phone on the same Wi-Fi.

## Configuration

`config.json` (not committed; start from `config.example.json`):

| key | meaning |
| --- | --- |
| `shop_name` | printed as the first line of the receipt |
| `pin` | login PIN for the web UI |
| `port` | HTTP port |
| `driver` | `sim`, `sonoff` or `esp32` |
| `price_per_hour` | default hourly price |
| `screens[]` | `num`, `name`, `tier`, `price_per_hour`, `plug_ip`, `plug_deviceid` |

`config.json`, `shop.db`, `device.log` and any service-account file are git-ignored.

## HTTP API

All routes except `/api/health`, `/api/me`, `/api/login` require the session cookie.

| method | path | body |
| --- | --- | --- |
| GET | `/api/health` | — |
| POST | `/api/login` | `{"pin": "1234"}` |
| POST | `/api/logout` | — |
| GET | `/api/state` | — |
| POST | `/api/start` | `{"screen":1,"minutes":60}` or `{"screen":1,"mode":"open"}` or `{"screen":1,"mode":"range","start":"20:00","end":"21:00"}` |
| POST | `/api/extend` | `{"screen":1,"minutes":60}` |
| POST | `/api/stop` | `{"screen":1}` |
| GET | `/api/report` | — |
| GET | `/api/export.csv?date=all` | — |
| GET | `/receipt/<id>` | — |

## Layout

```
server.py            HTTP server, routing, auth
core.py              config, SQLite store, device drivers, sessions, reports, receipt
static/index.html    the whole UI (no build step, no external assets)
config.example.json  template
tests/smoke_test.py  45 end-to-end checks against a running server
tests/demo.py        drives the UI in headless Chrome and captures screenshots
supabase/            optional cloud schema for a later stage (not used by the server)
docs/                Arabic setup notes
```

## Security

- Every API route and the receipt page require a session; the PIN is rate-limited (5 failures → 60 s lockout).
- Session tokens are random, HttpOnly, SameSite=Lax, and stored server-side.
- No secrets in the repo: `config.json` is ignored and `config.example.json` ships with a placeholder PIN.
- The server is meant for a trusted shop LAN; it has no TLS.

## Roadmap

Sonoff DIY mode / ESP32 relay firmware, thermal printer, camera view, optional Supabase sync for reports from outside the shop.

## Mains wiring

Not covered here. Connecting smart plugs and screens to 220 V must be done by an electrician.
