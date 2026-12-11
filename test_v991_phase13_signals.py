#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_v991_phase13_signals.py — v9.9.2 PHASE 13 (دستور کاربر).

کانال سیگنال ۶-سطری + آیدی یکتا + پایش TP/SL/تریل + ارسال
دومسیره + لاگ. هر چک رفتار واقعی را می‌سنجد (نه متن سورس).
"""
import json
import os
import re
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from signal_channel import (  # noqa: E402
    SignalRegistry, build_signal_from_card, make_signal_id,
    render_signal, render_update, SIG_ID_RE)

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}"
          + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


print("═" * 66)
print("PHASE 13 — کانال سیگنال ۶-سطری + آیدی یکتا + پایش + دومسیره")

# ── P13-1: قالب ۶-سطری دقیق
print("P13-1) قالب پیام: تیتر/افق/احتمال/جفت/اعداد/هشتگ")
card = {"symbol": "BTCUSDT", "tf": "4h", "price": 100000.0,
        "trigger_long": 101000.0, "exit_long": 98000.0,
        "stop_long": 96000.0, "trigger_short": 99000.0,
        "exit_short": 102000.0, "stop_short": 104000.0}
s = build_signal_from_card(card, "LONG", None)
txt = render_signal(s)
lines = txt.split("\n")
check("۶ سطر دقیقاً", len(lines) == 6, f"n={len(lines)}")
check("سطر ۱: تیتر خرید", "خرید" in lines[0])
check("سطر ۲: افق معامله‌گری", lines[1].startswith("افق"))
check("سطر ۳: احتمال موفقیت", lines[2].startswith("احتمال"))
check("سطر ۴: جفت‌ارز", lines[3].startswith("جفت‌ارز")
      and "BTC/USDT" in lines[3])
check("سطر ۵: تارگت/حد سود/حد ضرر",
      "تارگت" in lines[4] and "حد سود" in lines[4]
      and "حد ضرر" in lines[4])
check("سطر ۶: هشتگ آیدی یکتا",
      bool(SIG_ID_RE.fullmatch(lines[5].strip())), lines[5])

# ── P13-2: فروش
s2 = build_signal_from_card(card, "SHORT", None)
t2 = render_signal(s2)
check("فروش: تیتر فروش + اعداد جهت‌دار",
      "فروش" in t2.split("\n")[0] and "104٬000" in t2)

# ── P13-3: آیدی یکتا + جست‌وجوپذیر
i1 = make_signal_id("BTCUSDT")
i2 = make_signal_id("ETHUSDT")
check("آیدی شامل تاریخ+زمان+نماد",
      bool(SIG_ID_RE.fullmatch(i1)) and "BTC" in i1)
check("آیدی نمادهای مختلف → متفاوت", i1 != i2)
# یکتایی در دقیقهٔ همان نماد → publish دوباره = رد
with tempfile.TemporaryDirectory() as td:
    reg = SignalRegistry(td, notifier=lambda t: None)
    s["id"] = make_signal_id("BTCUSDT")
    r1 = reg.publish(s)
    r2 = reg.publish(s)          # همان آیدی → None (تکراری)
    check("publish تکراری → None (ضد تکرار)",
          r1 is not None and r2 is None)

# ── P13-4: احتمال موفقیت — صادقانه
from signal_channel import probability_label  # noqa: E402
p1 = probability_label(card, {"win_rate": 0.62})
p2 = probability_label(card, None)
check("با win_rate واقعی: ~۶۲٪ بک‌تست", "~62٪" in p1)
check("بدون آمار: برچسب «تخمینی» صریح (نه عدد جعلی قطعی)",
      "تخمینی" in p2 and "قطعی نیست" in p2)

# ── P13-5: پایش — برخورد TP → اعلان با همان آیدی
print("P13-5) پایش: TP/SL/تریل/انقضا")
sent = []
with tempfile.TemporaryDirectory() as td:
    reg = SignalRegistry(td, notifier=sent.append)
    s = build_signal_from_card(card, "LONG", None)
    # قیمت ورود ۱۰۰k؛ TP=101k؛ SL=96k
    reg.publish(s)
    sid = s["id"]
    # قیمت بالا می‌رود → تریل فعال ولی هنوز TP نه (100.5k)
    evs = reg.monitor({"BTCUSDT": 100500.0})
    check("سود مؤقت → تریل (نه TP)",
          any(e["kind"] == "signal_trail" for e in evs)
          and not any("tp" in e["kind"] for e in evs))
    # برخورد TP
    evs = reg.monitor({"BTCUSDT": 101200.0})
    check("برخورد TP → signal_hit_tp",
          any(e["kind"] == "signal_hit_tp" for e in evs))
    reg.notify_events(evs)
    check("اعلان با همان هشتگ سیگنال (ردیابی)",
          any(sid in t for t in sent))
    check("وضعیت سیگنال: TP + پایان",
          reg.signals[sid]["state"] == "TP")
    # TP دوباره شمرده نمی‌شود
    evs2 = reg.monitor({"BTCUSDT": 101300.0})
    check("پس از TP: بدون رخداد تکراری", not evs2)

# ── P13-6: برخورد SL
sent.clear()
with tempfile.TemporaryDirectory() as td:
    reg = SignalRegistry(td, notifier=sent.append)
    s = build_signal_from_card(card, "LONG", None)
    reg.publish(s)
    evs = reg.monitor({"BTCUSDT": 95000.0})     # زیر SL=96k
    check("برخورد SL → signal_hit_sl",
          any(e["kind"] == "signal_hit_sl" for e in evs))
    reg.notify_events(evs)
    check("اعلان SL با هشتگ",
          any(s["id"] in t and "حد ضرر" in t for t in sent))

# ── P13-7: تریل فقط بالا می‌رود (خرید)
with tempfile.TemporaryDirectory() as td:
    reg = SignalRegistry(td, notifier=lambda t: None)
    s = build_signal_from_card(card, "LONG", None)
    reg.publish(s)
    reg.monitor({"BTCUSDT": 100500.0})   # تریل → 97485
    t1 = reg.signals[s["id"]]["trail_stop"]
    reg.monitor({"BTCUSDT": 100200.0})   # افت ولی هنوز سود
    t2 = reg.signals[s["id"]]["trail_stop"]
    check("تریل یک‌رحلتی (فقط بالا، هرگز پایین)",
          t1 == t2 and t1 > 96000.0, f"{t1}→{t2}")

# ── P13-8: انقضا ۱۴ روز
with tempfile.TemporaryDirectory() as td:
    reg = SignalRegistry(td, notifier=lambda t: None)
    s = build_signal_from_card(card, "LONG", None)
    reg.publish(s)
    reg.signals[s["id"]]["created"] = time.time() - 15 * 86400
    evs = reg.monitor({"BTCUSDT": 100000.0})
    check("سیگنال >۱۴ روز → signal_expired",
          any(e["kind"] == "signal_expired" for e in evs))

# ── P13-9: پایداری بین restart + ژورنال + state آنلاین
with tempfile.TemporaryDirectory() as td:
    reg = SignalRegistry(td, notifier=lambda t: None)
    s = build_signal_from_card(card, "LONG", None)
    reg.publish(s)
    reg.write_online_state(os.path.join(td, "signal_state.json"))
    # restart:
    reg2 = SignalRegistry(td, notifier=lambda t: None)
    check("restart: سیگنال ACTIVE پایدار",
          s["id"] in reg2.signals
          and reg2.signals[s["id"]]["state"] == "ACTIVE")
    j = open(os.path.join(td, "signal_journal.jsonl"),
             encoding="utf-8").read().splitlines()
    kinds = {json.loads(x)["kind"] for x in j}
    check("ژورنال رخدادها: signal_published ثبت شد",
          "signal_published" in kinds)
    st = json.load(open(os.path.join(td, "signal_state.json"),
                        encoding="utf-8"))
    check("state آنلاین: active/چک‌های آمادگی live",
          "active" in st and "ready_for_live_autotrade" in st
          and "NOT READY" in st["ready_for_live_autotrade"]["verdict"])

# ── P13-10: win_rate مشاهده‌شده پس از بسته‌شدن‌ها
with tempfile.TemporaryDirectory() as td:
    reg = SignalRegistry(td, notifier=lambda t: None)
    a = build_signal_from_card(card, "LONG", None)     # BTC → TP
    b = build_signal_from_card(dict(card, symbol="ETHUSDT"),
                               "LONG", None)            # ETH → SL
    reg.publish(a); reg.publish(b)
    # ETH با قیمت بالای stop_short نمی‌خورد؛ باید زیر SL بخورد:
    reg.monitor({"BTCUSDT": 101200.0, "ETHUSDT": 95000.0})
    st = reg.export_state()
    check("win_rate مشاهده‌شده = ۰٫۵ (۱TP/۱SL)",
          st["win_rate_observed"] == 0.5,
          f"closed={st['closed_summary']}")

# ── P13-11: ترکیب engine — scan_once با سیگنال → publish واقعی
print("P13-11) ترکیب TradeEngine.scan_once با کانال")
from auto_trader import TradeEngine  # noqa: E402
os.environ["APEX_TEST_NET_GUARD"] = "1"
with tempfile.TemporaryDirectory() as td:
    eng = TradeEngine(None, td, cfg={
        "assets": ["BTCUSDT"], "auto_trade": False,
        "dry_run": True, "mode": "spot",
        "permissions": ["spot_buy"], "risk_pct": 2.0,
        "equity": 10000.0, "max_open_positions": 1,
        "max_exposure_pct": 60.0, "max_order_pct": 25.0,
        "max_leverage": 5, "scan_interval_min": 30})
    sent = []
    reg = SignalRegistry(eng.state_dir, notifier=sent.append)
    eng.signal_registry = reg
    # کارت مصنوعی «سالم»: تریگر خرید بالاتر از قیمت → فقط انتشار
    fake = {"symbol": "BTCUSDT", "tf": "4h",
            "price": 100000.0, "trigger_long": 101000.0,
            "exit_long": 98000.0, "stop_long": 96000.0,
            "trigger_short": 99000.0, "exit_short": 102000.0,
            "stop_short": 104000.0}
    eng._publish_and_monitor_signal("BTCUSDT", fake, "LONG")
    check("scan→publish: پیام ۶-سطری ارسال شد",
          len(sent) == 1 and "خرید" in sent[0]
          and "#APX-" in sent[0],
          f"n={len(sent)}" + ("" if not sent else
                              " | " + sent[0].split(chr(10))[0]))
    check("signal_state.json نوشته شد",
          os.path.exists(os.path.join(eng.state_dir,
                                      "signal_state.json")))
    # چرخهٔ بعدی: قیمت جدید → تریل
    fake2 = dict(fake, price=100600.0)
    sent.clear()
    eng._publish_and_monitor_signal("BTCUSDT", fake2, "LONG")
    check("چرخهٔ بعد: پایش با قیمت تازه (تریل) — بدون انتشار مجدد",
          not sent or all("تریل" in t or "حد ضرر" in t
                          for t in sent))

print("─" * 66)
print(f"نتیجهٔ PHASE 13: {ok} چک موفق / {fail} ناموفق")
sys.exit(0 if fail == 0 else 1)
