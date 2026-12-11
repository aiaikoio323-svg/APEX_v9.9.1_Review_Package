#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v8 — توصیهٔ ساده (advisory).

از آخرین اسکن موتور APEX (خروجی v4.1) یک جملهٔ خیلی ساده و بدون اصطلاح فنی
می‌سازد که در پایِ همهٔ پیام‌های ربات می‌آید:

  LONG  → «💡 توصیهٔ ساده: الان وقت خرید است.»
  SHORT → «💡 توصیهٔ ساده: الان وقت فروش است (سودت را بگیر).»
  هیچ   → «💡 توصیهٔ ساده: الان صبر کن، خرید/فروش نکن.»

قواعد محتاطانه: سیگنال‌های متناقض → صبر؛ دادهٔ کهنه (بیش از MAX_AGE_H) → صبر؛
هیچ داده → صبر. هیچ عدد/اصطلاح فنی در جمله نیست.
"""

import time

MAX_AGE_H = 12.0

BUY = "💡 توصیهٔ ساده: الان وقت **خرید** است."
SELL = "💡 توصیهٔ ساده: الان وقت **فروش** است (سودت را بگیر)."
WAIT = "💡 توصیهٔ ساده: الان **صبر کن**، خرید/فروش نکن."


def _valid_scan(engine):
    """آخرین اسکن موتور اگر تازه باشد — کارت‌ها dict v9 یا لیست v8."""
    st = getattr(engine, "state", {}) or {}
    ts = st.get("last_scan_ts") or 0
    cards = st.get("last_cards") or []
    if isinstance(cards, dict):
        cards = list(cards.values())
    if not cards or (ts and time.time() - ts > MAX_AGE_H * 3600):
        return None
    return cards


def simple_advice(engine):
    """جملهٔ توصیهٔ ساده بر اساس آخرین کارت‌های اسکن موتور."""
    cards = _valid_scan(engine)
    if not cards:
        return WAIT + " (دادهٔ تازه ندارم)"
    buys = [c for c in cards if c.get("signal") == "LONG"]
    sells = [c for c in cards if c.get("signal") == "SHORT"]
    if not buys and not sells:
        return WAIT
    if buys and sells:
        return WAIT + " (علائم مخلوث است)"
    if buys:
        who = "، ".join(sorted({c.get("symbol", "").replace("USDT", "").replace("IRT", "")
                                for c in buys if c.get("symbol")}))[:40]
        return BUY + (f" (برای {who})" if who else "")
    who = "، ".join(sorted({c.get("symbol", "").replace("USDT", "").replace("IRT", "")
                            for c in sells if c.get("symbol")}))[:40]
    return SELL + (f" (برای {who})" if who else "")


def with_advice(engine, text):
    """پاورقی توصیهٔ ساده به هر پیام."""
    foot = simple_advice(engine)
    if not text.endswith("\n"):
        text += "\n"
    return text + "\n" + foot
