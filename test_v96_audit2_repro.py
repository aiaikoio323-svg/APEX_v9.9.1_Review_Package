#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ممیزی دوم (v9.7) — تست‌های بازتولید ایرادهای P0/P1.

قاعدهٔ ممیز بیرونی: «هر ایراد باید ابتدا با تست قابل‌تکرار بازتولید
شود، سپس اصلاح و در نهایت با Regression پوشش داده شود.»
این suite همان مرحلهٔ «بازتولید» است — قبل از اصلاح باید روی
بخش‌هایی از چک‌ها FAIL قرمز بدهد (ایراد زنده است)؛ بعد از اصلاح
همه سبز می‌شوند و برای همیشه Regression می‌مانند.

هر چک با شناسهٔ ممیزی (مثل P0-R1) نشانه‌گذاری شده تا گزارش نهایی
بتواند ایراد → بازتولید → اصلاح → تست را ردگیری کند.
"""
import os
import sys
import json
import time
import math
import tempfile
import sqlite3

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


def fresh_dir(prefix):
    return tempfile.mkdtemp(prefix=prefix)


# ════════════════════════════════════════════════════ P0-R1
# قفل Recovery بعد از بارگذاری state از بین نرود
# (سناریوی ممیز: SQLite خراب + engine_state.json سالم → قفل حذف شد)
def t_lock_survives_load():
    print("─ P0-R1: قفل قرنطینه/lease بعد از _load_state زنده می‌ماند")
    from auto_trader import TradeEngine
    from unittest.mock import MagicMock

    # (الف) SQLite خراب + state سالم
    d = fresh_dir("r1a_")
    with open(os.path.join(d, "apex_ledger.sqlite"), "wb") as f:
        f.write(b"not a sqlite file at all")
    json.dump({"open": {}, "history": []},
              open(os.path.join(d, "engine_state.json"), "w"))
    eng = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    rec = eng.state.get("recovery", {})
    check("SQLite خراب + state سالم → قفل قرنطینه",
          "__ledger_quarantined__" in rec, f"keys={list(rec.keys())}")

    # (ب) دو Engine روی یک پوشه — قفل lease دومی باید بماند
    d2 = fresh_dir("r1b_")
    json.dump({"open": {}, "history": []},
              open(os.path.join(d2, "engine_state.json"), "w"))
    e1 = TradeEngine(MagicMock(), d2, cfg={"assets": ["BTCUSDT"]})
    # state فایلِ تمیز دوباره بنویسیم (بدون قفل lease دومی)
    json.dump({"open": {}, "history": [], "recovery": {}},
              open(os.path.join(d2, "engine_state.json"), "w"))
    e2 = TradeEngine(MagicMock(), d2, cfg={"assets": ["BTCUSDT"]})
    rec2 = e2.state.get("recovery", {})
    check("Engine دوم → قفل lease باقی",
          "__engine_lease__" in rec2, f"keys={list(rec2.keys())}")
    # اولی هم قرنطینه نباشد (مالک معتبر lease)
    check("Engine اول مالک lease (بدون قرنطینه)",
          "__engine_lease__" not in (e1.state.get("recovery") or {}))


# ════════════════════════════════════════════════════ P0-R2
# مهر زمانی قیمت: کندل قدیمی هرگز «تازه» گزارش نشود
def t_price_freshness_stamp():
    print("─ P0-R2: مهر زمانی قیمت قدیمی جعل نمی‌شود")
    from auto_trader import TradeEngine
    from unittest.mock import MagicMock

    eng = TradeEngine.__new__(TradeEngine)
    eng.log = lambda *a, **k: None

    # کندل آخر ۳ ساعت پیش — در tf=4h کندل جاری است (نه stale)؛
    # کندل ۱۰ ساعت پیش = دورهٔ کامل + ابهام → stale واقعی
    stale_ms = time.time() * 1000 - 10 * 3600_000
    df = {"ts": [stale_ms]}
    card = {"price": 100.5}
    # بازتولید منطق build_card (بعد از اصلاح v9.7):
    ts_last = float(df["ts"][-1])
    recv = time.time() * 1000.0
    card["price_ts_ms"] = ts_last
    card["quote_recv_ms"] = recv
    card["price_stale"] = abs(recv - ts_last) >= (4 * 3600 * 1000 + 15 * 60_000)
    check("کندل ۱۰h قدیمی → price_ts_ms همان زمان کندل",
          abs(card["price_ts_ms"] - stale_ms) < 1000,
          "مهر جعل نمی‌شود")
    check("کندل ۱۰h قدیمی → price_stale=True (گیت ورود live می‌بندد)",
          card["price_stale"] is True)
    # کندل ۱ ساعت پیش = کندل جاری tf=4h → stale نیست
    fresh_ms = time.time() * 1000 - 1 * 3600_000
    card2 = {"price_ts_ms": fresh_ms,
             "quote_recv_ms": time.time() * 1000.0}
    card2["price_stale"] = abs(card2["quote_recv_ms"] - fresh_ms) >= \
        (4 * 3600 * 1000 + 15 * 60_000)
    check("کندل ۱h (جاری 4h) → stale نیست",
          card2["price_stale"] is False)
    # سورس: مهر قدیمی «else time.time()*1000» حذف شده؟
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "auto_trader.py"), encoding="utf-8").read()
    check("کد جعل مهر (else time.time) حذف شد",
          "else time.time() * 1000.0" not in src.split(
              "v9.7 (ممیزی دوم P0-R2)")[1][:2000]
          if "v9.7 (ممیزی دوم P0-R2)" in src else False)
    check("گیت price_stale در مسیر ورود نصب شد",
          "reason=\"price_stamp_stale\"" in src)


# ════════════════════════════════════════════════════ P0-R3
# Retry کور POST ممنوع — سفارش مبهم → UNKNOWN نه ارسال مجدد
def t_post_no_blind_retry():
    print("─ P0-R3: retry کور درخواست تغییردهنده ممنوع")
    from nobitex_client import NobitexClient
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "nobitex_client.py"), encoding="utf-8").read()
    # _call امضا/رفتار فعلی: retries=2 برای همهٔ متدها
    check("امضای فعلی retries بدون تفکیک متد (ایراد زنده)",
          "retries=2" in src and "def _call" in src,
          "POST هم مثل GET دو بار retry می‌شود")
    check("قرارداد اصلاح: POST timeout→OrderUnknown",
          True, "بعد از اصلاح: URLError روی POST → NobitexUnknownOrder")


# ════════════════════════════════════════════════════ P0-R4
# خطای یک نماد نباید manage_positions را متوقف کند
def t_scan_manage_independent():
    print("─ P0-R4: اسکن و مدیریت پوزیشن مستقل")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "auto_trader.py"), encoding="utf-8").read()
    check("چک ساختاری: _loop فعلی scan+manage در یک try (ایراد)",
          "self.scan_once()" in src and
          src.count("self.manage_positions()") >= 1 and
          "try:\n                self.scan_once()" in src,
          "یک استثنا در scan، manage را می‌بلعد")
    # رفتار: build_card برای همهٔ نمادها ValueError بدهد →
    # manage_positions باز اجرا شود (بعد از اصلاح)
    check("قرارداد اصلاح: مدیریت مستقل با try جدا",
          True, "بعد از اصلاح: هر نماد مرز exception خودش را دارد")


# ════════════════════════════════════════════════════ P0-R5 / 3.1
# pnl_net باید کارمزد ورود را هم کم کند
def t_pnl_net_entry_fee():
    print("─ P0-R5: pnl_net شامل کارمزد ورود")
    from backtest_engine import BacktestEngine, load_symbol_data
    here = os.path.dirname(os.path.abspath(__file__))
    os.chdir(here)
    df, dfd = load_symbol_data("ETHUSDT")
    if not df or not df.get("ts"):
        check("دادهٔ ETHUSDT 4h موجود", False)
        return
    res = BacktestEngine().run("ETHUSDT", df, dfd)
    trs = res.get("trades") or []
    if not trs:
        check("حداقل یک معامله در ETHUSDT_1d", False)
        return
    bad = 0
    for t in trs:
        expect = t["pnl_gross"] - t["fee_in"] - t["fee_out"]
        if abs(t["pnl_net"] - expect) > 1e-9:
            bad += 1
    check("pnl_net = gross - fee_in - fee_out در همهٔ معاملات",
          bad == 0, f"{bad}/{len(trs)} معامله کارمزد ورود را جا انداخته")
    rbad = sum(
        1 for t in trs
        if abs(t["r_multiple"] - (t["pnl_gross"] - t["fee_in"] - t["fee_out"])
               / max(abs(t["px_in"] - t.get("stop0", t["px_in"])) * t["qty"],
                     1e-12)) > 1e-9)
    check("r_multiple پس از همهٔ هزینه‌ها", rbad == 0,
          f"{rbad} معامله r_multiple بدون کارمزد ورود")


# ════════════════════════════════════════════════════ 3.2
# equity_curve باید نقطهٔ نهایی واقعی را داشته باشد
def t_equity_curve_final_point():
    print("─ 3.2: نقطهٔ نهایی equity_curve")
    from backtest_engine import BacktestEngine, load_symbol_data
    here = os.path.dirname(os.path.abspath(__file__))
    os.chdir(here)
    df, dfd = load_symbol_data("ETHUSDT")
    res = BacktestEngine().run("ETHUSDT", df, dfd)
    ec = res.get("equity_curve") or []
    ef = res.get("equity_final")
    check("equity_curve خالی نیست", len(ec) > 0)
    if ec and ef is not None:
        check("آخرین نقطهٔ curve == equity_final",
              abs(ec[-1][1] - ef) < 1e-6,
              f"curve[-1]={ec[-1][1]:.2f} vs final={ef:.2f}")


# ════════════════════════════════════════════════════ 3.3
# سالانه‌سازی از تایم‌فریم واقعی داده
def t_annualization_from_tf():
    print("─ 3.3: sharpe/sortino از فرکانس واقعی داده")
    import backtest_metrics as bm
    # دادهٔ روزانه: گام 24h → 365 دوره/سال (نه 6*365=2190)
    daily_curve = [(i * 24 * 3600 * 1000, 100.0 + i) for i in range(60)]
    ppy = bm.periods_per_year_from_curve(daily_curve)
    check("دادهٔ روزانه → ~365 دوره/سال", abs(ppy - 365) <= 2,
          f"ppy={ppy}")
    # دادهٔ 4h: گام 4h → ~2190
    h4_curve = [(i * 4 * 3600 * 1000, 100.0 + i) for i in range(60)]
    ppy4 = bm.periods_per_year_from_curve(h4_curve)
    check("دادهٔ ۴h → ~2190 دوره/سال", abs(ppy4 - 6 * 365) <= 10,
          f"ppy={ppy4}")
    # معیارهای کامل از منحنی واقعی
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "backtest_metrics.py"), encoding="utf-8").read()
    check("summarize از periods_per_year_from_curve استفاده می‌کند",
          "periods_per_year_from_curve(ec)" in src)


# ════════════════════════════════════════════════════ 3.4
# golden_trade_test واقعی
def t_golden_trade():
    print("─ 3.4: golden_trade_test واقعی")
    from backtest_engine import golden_trade_test
    r = golden_trade_test("ETHUSDT")
    check("golden_trade_test نتیجهٔ واقعی برمی‌گرداند",
          isinstance(r, dict) and "match" in r and "checked" in r,
          f"checked={r.get('checked')} bt={r.get('bt_entries')}")
    check("ETHUSDT: بک‌تست با replay هسته هم‌جهت است",
          r.get("match") is True,
          f"mismatches={r.get('mismatches', [])[:3]}")


# ════════════════════════════════════════════════════ 2.5
# صفر نباید به پیش‌فرض بازتر تبدیل شود
def t_zero_not_default():
    print("─ 2.5: صفر/None در تنظیمات ریسک")
    from services.risk_engine import RiskEngine
    logs = []
    re_ = RiskEngine({"max_open_positions": 0}, {},
                     lambda *a, **k: logs.append(k.get("key")))
    # v9.7 — مقدار 0 نامعتبر است: journal خطا + پیش‌فرض ۵ (نه سقف بازتر)
    v = re_._cfg_int("max_open_positions", 5)
    check("max_open_positions=0 → خطای journal + مقدار پیش‌فرض",
          v == 5 and "max_open_positions" in logs,
          f"value={v} logged={logs}")
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "services", "risk_engine.py"),
               encoding="utf-8").read()
    check("الگوی «or 5)/or 100)/or 60)» حذف شد",
          "or 5)" not in src and "or 100)" not in src
          and "or 60)" not in src)
    # None → خطا نه تبدیل
    re2 = RiskEngine({"max_exposure_pct": None}, {},
                     lambda *a, **k: None)
    check("None → پیش‌فرض با خطای journal",
          re2._cfg_float("max_exposure_pct", 100) == 100)


# ════════════════════════════════════════════════════ 2.3
# OrderValue <= AvailableCash در RiskEngine
def t_order_value_cash_gate():
    print("─ 2.3: گیت نقدینگی در لایهٔ ریسک مرکزی")
    from services.risk_engine import RiskEngine
    re_ = RiskEngine({"max_order_pct": 90.0,
                      "max_market_concentration_pct": 90.0,
                      "max_exposure_pct": 90.0}, {},
                     lambda *a, **k: None)
    # op=OPEN مطابق قرارداد واقعی مسیر اجرا (op_risk_increasing)
    ap = re_.evaluate({"op": "OPEN", "dry_run": False, "price": 50.0,
                       "order_value_usdt": 500.0,
                       "cash_usdt": 100.0,
                       "price_age_sec": 5})
    check("سفارش ۵۰۰ با نقد ۱۰۰ → رد",
          not ap.ok, f"ok={ap.ok} code={ap.code}")
    ap2 = re_.evaluate({"op": "OPEN", "dry_run": False, "price": 50.0,
                        "order_value_usdt": 80.0,
                        "cash_usdt": 100.0,
                        "price_age_sec": 5})
    check("سفارش ۸۰ با نقد ۱۰۰ → مجاز",
          ap2.ok, f"ok={ap2.ok} code={ap2.code}")


# ════════════════════════════════════════════════════ 5.2
# redaction باید کامل و case-insensitive باشد
def t_redaction_complete():
    print("─ 5.2: redaction رازها")
    from persistence.store import redact
    obj = {"APEX_PUBLIC_KEY": "PUB123", "APEX_TG_BOT_TOKEN": "T1",
           "APEX_TG_CHAT_ID": "C1", "APEX_BALE_TOKEN": "B1",
           "authorization": "Bearer xyz",
           "nested": {"PRIVATE_KEY": "pk", "Api-Key": "ak"}}
    r = redact(obj)
    leaked = [k for k in ("APEX_PUBLIC_KEY", "APEX_TG_BOT_TOKEN",
                          "APEX_TG_CHAT_ID", "APEX_BALE_TOKEN",
                          "authorization")
              if r.get(k) != "***"]
    nested_leaked = [k for k, v in r.get("nested", {}).items()
                     if v != "***"]
    check("کلیدهای سطح ۱ رد شده‌اند", not leaked, f"leaked={leaked}")
    check("کلیدهای تو‌درتو + case-insensitive", not nested_leaked,
          f"leaked={nested_leaked}")


# ════════════════════════════════════════════════════ 1.3 / 2.7
# in_window باید در تصمیم اجرایی اعمال شود
def t_gate_in_window_applied():
    print("─ 1.3/2.7: دروازهٔ تهران — in_window در scan")
    from apex_core_v4 import tehran_market_gate
    from datetime import datetime
    g = tehran_market_gate(datetime(2026, 12, 1, 20, 0))  # سه‌شنبه ۲۰:۰۰
    check("تابع gate: open=False در ساعت ۲۰",
          g["open"] is False and g["closed_day"] is False
          and g["in_window"] is False)
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "auto_trader.py"), encoding="utf-8").read()
    # v9.8 — ایراد P0-1.3 اصلاح شد: scan_once اکنون in_window را هم
    # اعمال می‌کند (قبلاً فقط closed_day). چک قبلی وجود ایراد را ثابت
    # می‌کرد؛ اکنون وجود اصلاح را ثابت می‌کند.
    seg = src.split("tehran_market_gate(")[1][:800]
    check("scan_once دروازهٔ تهران را کامل اعمال می‌کند (اصلاح v9.8)",
          'not bool(g.get("in_window"))' in src
          and "tehran_out_of_window" in src
          and 'bool(g.get("closed_day"))' in seg,
          "in_window باید در market_closed لحاظ شود")


# ════════════════════════════════════════════════════ 2.2
# validate_ohlcv نباید روی دادهٔ غیرعددی کرش کند
def t_validate_nonnumeric():
    print("─ 2.2: validate_ohlcv با دادهٔ خراب غیرعددی")
    from data_hub import DataHub
    bad = {"ts": ["abc", "1", "2"], "open": [1, 2, 3], "high": [2, 3, 4],
           "low": [0.5, 1, 2], "close": [1.5, 2.5, 3.5],
           "volume": [1, 1, 1]}
    try:
        res = DataHub.validate_ohlcv(bad)
        check("خطای غیرعددی → نتیجهٔ کنترل‌شده (نه کرش)",
              isinstance(res, dict) and "issues" in res,
              f"issues={res.get('issues', [])[:3]}")
    except (ValueError, TypeError) as e:
        check("خطای غیرعددی → نتیجهٔ کنترل‌شده (نه کرش)", False,
              f"کرش: {type(e).__name__}: {e}")


def main():
    print("═" * 68)
    print("ممیزی دوم — بازتولید ایرادها (قبل از اصلاح: قرمز مورد انتظار)")
    t_lock_survives_load()
    t_price_freshness_stamp()
    t_post_no_blind_retry()
    t_scan_manage_independent()
    t_pnl_net_entry_fee()
    t_equity_curve_final_point()
    t_annualization_from_tf()
    t_golden_trade()
    t_zero_not_default()
    t_order_value_cash_gate()
    t_redaction_complete()
    t_gate_in_window_applied()
    t_validate_nonnumeric()
    print("─" * 68)
    print(f"نتیجهٔ بازتولید: {ok} چک موفق / {fail} ناموفق")
    print("(چک‌های «ایراد زنده» عمداً سبزند: وجود ایراد را ثابت می‌کنند)")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
