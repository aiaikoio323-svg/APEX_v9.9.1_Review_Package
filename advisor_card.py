#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v8 — کارت مشاورهٔ چنددارایی (ادغام کامل اپ دسکتاپ v4 در ترمینال).

منابع داده: آفلاین (CSV جاسازی‌شده) + به‌روزرسانی اختیاری آنلاین فقط با کلیک کاربر
(Binance برای کریپتو/طلا، TGJu برای دلار آزاد تهران و طلای ۱۸ عیار).
هیچ داده‌ای به جایی ارسال نمی‌شود.
"""

import json
import os
import re
import shutil
import urllib.request

from apex_core_v4 import (ASSET_META, PARAMS, analyze, freshness,
                          read_csv_ohlcv, tehran_market_gate)


def load_card(symbol, data_dir, risk_pct=2.0, equity=10000.0):
    """کارت مشاورهٔ کامل یک دارایی از CSV محلی → (card, fresh_h) یا (None, دلیل)."""
    meta = ASSET_META.get(symbol)
    if not meta:
        return None, "دارایی شناخته نشده"
    tf = meta[2]
    df = read_csv_ohlcv(os.path.join(data_dir, f"{symbol}_{tf}.csv"))
    if df is None:
        return None, "داده‌ای برای این دارایی نیست (به‌روزرسانی یا CSV وارد کنید)"
    dfd = df
    if tf == "4h":
        dfd = read_csv_ohlcv(os.path.join(data_dir, f"{symbol}_1d.csv"))
        if dfd is None:
            dfd = df
    card = analyze(symbol, df, dfd, risk_pct=risk_pct, equity=equity)
    if card is None:
        return None, "دادهٔ ناکافی (<۶۰ کندل)"
    return card, freshness(df)


def gate():
    """گیت بازار تهران (ساعت/روز)."""
    return tehran_market_gate()


def fetch_update(symbol, data_dir, timeout=40):
    """به‌روزرسانی آنلاین یک دارایی — فقط با کلیک کاربر. True/False."""
    meta = ASSET_META.get(symbol)
    if not meta:
        return False
    fam, tf = meta[1], meta[2]
    if fam in ("crypto", "gold"):
        url = ("https://api.binance.com/api/v3/klines?symbol=" + symbol
               + "&interval=" + ("4h" if tf == "4h" else "1d") + "&limit=1000")
        req = urllib.request.Request(url, headers={"User-Agent": "apex-v8/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        os.makedirs(data_dir, exist_ok=True)
        p = os.path.join(data_dir, f"{symbol}_{tf}.csv")
        with open(p, "w", encoding="utf-8") as f:
            f.write("ts,open,high,low,close,volume\n")
            for k in d:
                f.write(",".join(str(x) for x in k[:6]) + "\n")
        return True
    if symbol in ("USD_TMN", "GOLD18_TMN"):
        tjsym = "price_dollar_rl" if symbol == "USD_TMN" else "geram18"
        url = (f"https://api.tgju.org/v1/market/indicator/summary-table-data/"
               f"{tjsym}?lang=fa&order_dir=asc")
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())

        def cn(s):
            return float(re.sub(r"[^0-9.]", "", str(s)))

        import time as _t
        rows = []
        for rec in d.get("data") or []:
            if len(rec) < 8:
                continue
            try:
                dg = str(rec[6]).replace("\\/", "-").replace("/", "-")
                ts = int(_t.mktime(_t.strptime(dg, "%Y-%m-%d")) * 1000)
                rows.append([ts, cn(rec[0]), cn(rec[2]), cn(rec[1]), cn(rec[3]), 0.0])
            except Exception:
                continue
        if not rows:
            return False
        rows.sort(key=lambda x: x[0])
        os.makedirs(data_dir, exist_ok=True)
        p = os.path.join(data_dir, f"{symbol}_1d.csv")
        with open(p, "w", encoding="utf-8") as f:
            f.write("ts,open,high,low,close,volume\n")
            for r_ in rows:
                f.write(",".join(str(x) for x in r_) + "\n")
        return True
    return False


def import_csv_index(path, data_dir):
    """واردکردن CSV شاخص هم‌وزن بورس (TSETMC فقط از IP ایران). → تعداد کندل."""
    df = read_csv_ohlcv(path)
    if df is None or len(df["ts"]) < 60:
        return 0
    os.makedirs(data_dir, exist_ok=True)
    shutil.copy(path, os.path.join(data_dir, "EW_INDEX_1d.csv"))
    ASSET_META["EW_INDEX"] = ("شاخص کل هم‌وزن بورس", "tehran", "1d", "واحد")
    PARAMS["EW_INDEX"] = dict(entry_n=24, exit_n=18, s_entry_n=8, s_exit_n=12)
    return len(df["ts"])
