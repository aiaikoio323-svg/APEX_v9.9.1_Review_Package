#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۳ — موتور پایش: اولین موقعیت پیشِ رو را طبق استراتژی بگیر.

منطق صادقانه:
- هیچ ورود خارج از سیگنال APEX انجام نمی‌شود (trigger باید فعال شود).
- اسکن دوره‌ای همهٔ نمادهای قابل‌معامله؛ اولین سیگنال فعال →
  ترید خودکار با مسیر کامل موتور (سایز ریسک‌مدار → ESM → ژورنال).
- کوچک‌ترین اندازهٔ معتبر بازار USDT = 0.5$ (فقط چک؛ ریسک‌مدار
  خودش کوچک‌تر از آن را رد می‌کند → به همین دلیل equity ایزاک
  واقعی صرافی چک می‌شود).
- محدودیت زمان: تا ۴۵ دقیقه پایش؛ هر ۹۰ ثانیه اسکن.
"""
import json
import os
import sys
import time

sys.path.insert(0, __file__.rsplit("/", 1)[0] or ".")
vals = {}
for line in open("/home/z/my-project/work_v94/secrets/nobitex.env"):
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        vals[k] = v

from nobitex_client import NobitexClient
from auto_trader import TradeEngine

# ── فاز ۱۵ (P0-7) — دروازهٔ ایمنی اجرای live:
# اسکریپت live فقط با دو شرط مستقل اجرا می‌شود:
#   APEX_LIVE_ENABLED=1 (env صریح) + تأیید تعاملی y.
# بدون هر دو → خروج با کد 2 قبل از هر اتصال به صرافی.
if os.environ.get("APEX_LIVE_ENABLED") != "1":
    print("⛔ APEX_LIVE_ENABLED=1 تنظیم نشده — اجرای live ممنوع "
          "(پیش‌فرض ایمن). برای اجرا: APEX_LIVE_ENABLED=1 python "
          "... و سپس تأیید y.")
    raise SystemExit(2)
print("⚠️  اجرای LIVE با سرمایهٔ واقعی. تایپ y + Enter برای تأیید: ",
     end="", flush=True)
if input().strip().lower() != "y":
    print("رد شد — خارج می‌شویم بدون هیچ سفارشی.")
    raise SystemExit(2)

# فاز ۱۳-C — state ماندگار (خارج از /tmp؛ بازیافت sandbox state را
# نمی‌کشد) + پنجره‌ها با env قابل‌تنظیم + خلاصهٔ JSON در data/phase13
STATE = "/home/z/my-project/work_v94/phase13_live_state"
# فاز ۱۳-E — مسیر summary با env قابل‌جداسازی (تست G نباید summary
# پایش زنده را بازنویسی کند)
SUMMARY = os.environ.get("PHASE13_SUMMARY",
                         "/home/z/my-project/data/phase13/watch_summary.json")
WATCH_MIN = int(os.environ.get("PHASE13_WATCH_MIN", "75"))
MANAGE_MIN = int(os.environ.get("PHASE13_MANAGE_MIN", "60"))
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "TRXUSDT",
           "PAXGUSDT", "ADAUSDT", "BNBUSDT", "DOGEUSDT", "HYPEUSDT",
           "ZECUSDT"]


def write_summary(payload):
    os.makedirs(os.path.dirname(SUMMARY), exist_ok=True)
    payload["written_ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                          time.gmtime())
    with open(SUMMARY, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

client = NobitexClient(public_key=vals["NOBITEX_PUBLIC_KEY"],
                       private_key=vals["NOBITEX_PRIVATE_KEY"])
# equیتی واقعی صرافی: usdt + rls→usdt + btc→usdt (این‌بار واقعی، نه ۱۰۰۰۰)
eng = TradeEngine(client, state_dir=STATE,
                  cfg={"dry_run": False,        # واقعی — ولی فقط با سیگنال
                       "auto_trade": True,
                       "assets": SYMBOLS,
                       "market_pref": "USDT", "mode": "spot",
                       "permissions": ["spot_buy", "spot_sell"],
                       "risk_pct": 2.0,          # ریسک پایهٔ استراتژی
                       "max_open_positions": 1,
                       "budget_mode": "all",     # بودجه=کل کیف واقعی
                       "max_fresh_h": 24.0})

print(f"── پایش شروع (حداکثر {WATCH_MIN} دقیقه؛ اولین سیگنال → ترید واقعی)")
DEADLINE = time.time() + WATCH_MIN * 60
SCAN_EVERY = 90
last_scan = 0
traded = None
scans = 0
while time.time() < DEADLINE:
    if time.time() - last_scan < SCAN_EVERY:
        time.sleep(5)
        continue
    last_scan = time.time()
    scans += 1
    try:
        rows = eng.scan_once()
    except Exception as e:
        print("scan_error:", str(e)[:120])
        continue
    for row in rows:
        if row.get("error"):
            continue
        sig = row.get("signal")
        print(f"  {row['symbol']:>9s} px={row['price']:<10.4g} "
              f"{row['bucket']:<18s} sig={sig or '—'} "
              f"dist={row.get('dist_trigger')}% "
              f"exec={row.get('executed') or ''} {row.get('reason') or ''}")
        if row.get("executed"):
            traded = row
            break
    if traded:
        break
    write_summary({"phase": "13-C", "watching": True, "scans": scans,
                   "traded": False})

if not traded:
    print("── پایان پایش: هیچ سیگنالی فعال نشد "
          f"({WATCH_MIN} دقیقه، {scans} اسکن)")
    write_summary({"phase": "13-C", "watching": False,
                   "result": "no_signal", "scans": scans})
    sys.exit(0)

print("── ترید انجام شد:")
print(" ", {k: v for k, v in traded.items() if k != "error"})
open_pos = (eng.state.get("open") or {})
write_summary({"phase": "13-C", "watching": False, "traded": True,
               "trade": {k: v for k, v in traded.items()
                         if k not in ("error",)},
               "open_positions": open_pos})
# پس از ورود: مدیریت پوزیشن باز (استاپ/تریل) تا بسته شدن
print(f"── مدیریت پوزیشن تا بسته شدن (حداکثر {MANAGE_MIN} دقیقه)")
M_DEADLINE = time.time() + MANAGE_MIN * 60
while time.time() < M_DEADLINE:
    eng.manage_positions()
    open_pos = eng.state.get("open") or {}
    write_summary({"phase": "13-C", "watching": False, "traded": True,
                   "open_positions": open_pos})
    if not open_pos:
        print("  پوزیشن بسته شد ✓")
        break
    time.sleep(60)
else:
    print("  ⚠ پوزیشن هنوز باز است — مدیریت در اسکرین بعدی ادامه")
