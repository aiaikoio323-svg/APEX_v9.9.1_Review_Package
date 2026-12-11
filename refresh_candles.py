#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""واکشی کندل تازهٔ باینانس و الحاق امن به CSVهای data/.

یافتهٔ پشتیبان: CSVهای موجود عینِ ردیف‌های خام klines باینانس
اند (۱۲ فیلد، سرصفحهٔ ۶تایی؛ آخرین = ۲۰۲۶-۱۱-۱۴). این ابزار
هر بار آخرین کندل‌ها را از API باینانس می‌گیرد و فقط ردیف‌های
ts > آخرینِ فایل را اضافه می‌کند.

قواعد ایمنی:
  - «تداخل-تسخیر»: کندل ناقصِ در جریان (closeTime > now)
    حذف می‌شود — همان قاعدهٔ اعتبارسنجی هسته.
  - تداخل ts یا خروج عمودی → ردیف جدید رها می‌شود
    (ترجیح دادهٔ منجمد بر ناسازگار).
  - بدون شبکه → خروج کیوت با fallback=0؛ شبکهٔ داده‌ها
    دست‌نخورده می‌ماند (watchdog می‌تواند با دادهٔ موجود
    اجرا شود).

استفاده: python3 refresh_candles.py [--days N] [--tf 4h,1d]
"""
import os
import sys
import time
import json
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(_HERE, "data")
SYMBOLS = ["ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT",
           "ADAUSDT", "TRXUSDT", "DOGEUSDT", "ZECUSDT"]
BASE = "https://api.binance.com/api/v3/klines"
REQ_TF = {"4h": "4h", "1d": "1d"}
HDR = "ts,open,high,low,close,volume\n"


def fetch(symbol, tf, start_ms, end_ms, timeout=15):
    """صفحه‌بندی کندل‌های باینانس در بازهٔ (start_ms, end_ms]."""
    out, url_req = [], None
    cur = start_ms
    while cur < end_ms:
        u = (f"{BASE}?symbol={symbol}&interval={tf}"
             f"&startTime={cur}&endTime={end_ms}&limit=1000")
        url_req = urllib.request.Request(
            u, headers={"User-Agent": "apex-research/1.0"})
        with urllib.request.urlopen(url_req, timeout=timeout) as r:
            kl = json.loads(r.read().decode())
        if not kl:
            break
        out += kl
        cur = int(kl[-1][0]) + 1
        if len(kl) < 1000:
            break
    return out


def refresh_file(symbol, tf, now_ms):
    """الحاق ردیف‌های جدید به CSV — خروجی تعداد ردیف افزوده."""
    path = os.path.join(DATA, f"{symbol}_{tf}.csv")
    if not os.path.exists(path):
        return 0, "missing"
    with open(path, encoding="utf-8") as f:
        rows = [ln.rstrip("\n") for ln in f if ln.strip()]
    # آخرین ts عددی موجود
    last_ts = 0
    for ln in reversed(rows):
        if ln and ln != HDR.strip():
            try:
                last_ts = int(ln.split(",")[0])
                break
            except ValueError:
                continue
    kl = fetch(symbol, tf, last_ts + 1, now_ms)
    if not kl:
        return 0, "uptodate"
    added, skipped_overlap = 0, 0
    buf = []
    for k in kl:
        ts = int(k[0])
        if ts <= last_ts:           # تداخل → رها
            skipped_overlap += 1
            continue
        if int(k[6]) >= now_ms:     # کندل ناقص در جریان
            continue
        buf.append(",".join(str(x) for x in k))
        added += 1
    if buf:
        with open(path, "a", encoding="utf-8") as f:
            if not rows[-1].endswith("\n"):
                f.write("\n")      # ناگاتیوِ سرصفحهٔ بدون newline
            f.write("\n".join(buf) + "\n")
    return added, ("appended" if added else
                   "skipped" if skipped_overlap else "inprogress")


def main():
    now_ms = int(time.time() * 1000)
    tfs = ["1d", "4h"]
    report = {}
    for s in SYMBOLS:
        for tf in tfs:
            try:
                added, status = refresh_file(s, tf, now_ms)
            except Exception as e:
                added, status = 0, f"error:{type(e).__name__}"
            report[f"{s}_{tf}"] = {"added": added, "status": status}
            print(f"{s} {tf}: +{added} ({status})")
    out = {"refreshed_at": time.strftime(
               "%Y-%m-%d %H:%M:%S", time.gmtime()),
           "now_ms": now_ms, "files": report}
    os.makedirs(os.path.join(_HERE, "watchdog_out"), exist_ok=True)
    with open(os.path.join(_HERE, "watchdog_out",
              "refresh_report.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    total = sum(v["added"] for v in report.values())
    ok = sum(1 for v in report.values()
             if not v["status"].startswith("error"))
    print(f"─── {total} کندل افزوده، {ok}/{len(report)} فایل سالم")
    return 0 if ok == len(report) else 1


if __name__ == "__main__":
    sys.exit(main())
