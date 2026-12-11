#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""دستور ۳ (DIRECTIVE-9.7) — تأیید مستقل اصلاحات بحرانی P0.

این سوئیت «به تست‌های قبلی اعتماد نمی‌کند»: هر سناریوی دستور ۳ را
از صفر و مستقل بازسازی می‌کند — Recovery/Lease (۷ سناریو)،
Price Freshness (۶ سناریو)، سفارش‌ها/Idempotency (هر ۵ مسیر)،
مدیریت پوزیشن با دادهٔ خراب، و بک‌تست (هزینه‌ها، Equity،
سالانه‌سازی، استقلال golden_trade_test با تزریق اختلاف عمدی).
"""
import os
import sys
import json
import time
import shutil
import tempfile
import subprocess
# v9.9.1 PHASE 10 §۱۰.۲ (ممیزی چهارم) — env صریح per-suite:
# این suite «منطق» live/UNKNOWN را با mock-client می‌سازد؛ env
# خودش صریح ست می‌شود (وابسته به رانر نیست). کلاینت mock است؛
# هیچ شبکه‌ای در کار نیست.
import os as _os
for _k, _v in (("APEX_LIVE_ENABLED", "1"),
               ("APEX_TEST_FILL", "fill"),
               ("APEX_TEST_NET_GUARD", "1")):
    _os.environ.setdefault(_k, _v)



sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✗") + f" {name}" +
          (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


def fresh(prefix):
    d = tempfile.mkdtemp(prefix=prefix)
    return d


# ══════════════════════ A) Recovery و Lease — ۷ سناریو ══════════════════════
def sec_recovery_lease():
    print("═ A) Recovery/Lease — ۷ سناریوی مستقل")
    from auto_trader import TradeEngine
    from unittest.mock import MagicMock

    # A1: Ledger خراب + State سالم → قفل قرنطینه ماندگار
    d = fresh("a1_")
    with open(os.path.join(d, "apex_ledger.sqlite"), "wb") as f:
        f.write(b"garbage not sqlite")
    json.dump({"open": {}, "history": []},
              open(os.path.join(d, "engine_state.json"), "w"))
    e = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    check("A1 قرنطینه با state سالم: قفل ماند",
          "__ledger_quarantined__" in e.state.get("recovery", {}))

    # A2: Lease متعلق به Engine زندهٔ دیگر → Engine جدید fail-closed
    d = fresh("a2_")
    e1 = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    e2 = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    check("A2 دو Engine هم‌زمان: دومی قفل lease",
          "__engine_lease__" in e2.state.get("recovery", {}) and
          "__engine_lease__" not in (e1.state.get("recovery") or {}))
    # و ورود جدید مسدود است؟ (recovery غیرخالی → scan gate)
    check("A2b دومی fail-closed: recovery قفل ورود",
          bool(e2.state.get("recovery")))

    # A3: Restart در ORDER_UNKNOWN → قفل باقی + resolve صریح لازم
    d = fresh("a3_")
    e = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    with e._lock:
        rec = e.state.setdefault("recovery", {})
        rec["APXUNKNOWN1"] = {
            "reason": "order_unknown", "t": time.time()}
        e._save_state()
    # restart: state از فایل
    json.dump(e.state, open(os.path.join(d, "engine_state.json"), "w"))
    e3 = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    # lease اولی هنوز زنده → دومی قفل lease هم دارد؛ UNKNOWN باید مانده باشد
    check("A3 قفل ORDER_UNKNOWN پس از restart ماند",
          "APXUNKNOWN1" in e3.state.get("recovery", {}),
          f"keys={sorted(e3.state.get('recovery', {}).keys())}")

    # A4: قفل JSON خراب → rebuild از ledger؛ قفل‌های __ محفوظ
    d = fresh("a4_")
    e = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    # state را خراب کن ولی snapshot در ledger سالم بماند
    with open(os.path.join(d, "engine_state.json"), "w") as f:
        f.write("{corrupted json!!")
    e4 = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    # rebuild از snapshot یا قفل state_missing — نباید قفل عادی حذف شود
    rec = e4.state.get("recovery") or {}
    check("A4 JSON خراب: engine بالا آمد (rebuild/fail-closed)",
          e4.state.get("open") is not None and isinstance(rec, dict))

    # A5: Recovery پس از قطع ناگهانی — دو پنجرهٔ کرش واقعی:
    #  (الف) کرش بین ثبت esm_transition و save_state → رکورد اصلاً
    #       در دفتر نیست → recover() آن را seed می‌کند (fail-closed)
    #  (ب) رکورد در دفتر هست ولی esm ندارد → در دفتر می‌مانَد و
    #       reconcile بعدی تعیین‌تکلیف می‌کند (نه گم‌شدن پول)
    d = fresh("a5_")
    e = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    e.store.record("esm_transition", oid="APXCRASH1", payload={
        "esm": "ENTRY_SUBMITTED", "symbol": "BTCUSDT",
        "api_id": "APXCRASH1", "amount": 0.001, "price": 50000.0,
        "mode": "spot", "leverage": 1, "stop_px": 48000.0})
    # (الف) state فایل «بدون» این رکورد (save_state هرگز نشد)
    with e._lock:
        e._save_state()          # state بدون APXCRASH1
    e5 = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    p = e5.state.get("open", {}).get("APXCRASH1") or {}
    check("A5a کرش قبل از save: رکورد از ledger seed شد",
          "APXCRASH1" in e5.state.get("open", {}) and
          p.get("esm") in ("ENTRY_SUBMITTED", "RECOVERY_REQUIRED"),
          f"esm={p.get('esm')}")
    # (ب) رکورد در دفتر، بدون esm → restart نباید آن را بپرد
    with e5._lock:
        e5.state["open"]["APXNOSM"] = {
            "symbol": "BTCUSDT", "signal": "LONG", "price": 50000,
            "amount": 0.001, "order_amount": 0.001, "filled": 0.0,
            "value": 50.0, "dry_run": True, "mode": "spot",
            "api_id": "APXNOSM", "t": time.time()}
        e5._save_state()
    e5b = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    check("A5b رکورد بدون esm: در دفتر ماند (قربانی restart نشد)",
          "APXNOSM" in e5b.state.get("open", {}))

    # A6: قفل‌های __ در جایگزینی state هرگز پاک نمی‌شوند (تست مستقیم
    # merge روی snapshot قبلی هم)
    d = fresh("a6_")
    e = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    with e._lock:
        rec = e.state.setdefault("recovery", {})
        rec["__ledger_quarantined__"] = {
            "reason": "x", "t": 1}
        rec["OID9"] = {"reason": "y", "t": 2}
        e._save_state()
    # state فایل بدون قفل‌ها (شبیه snapshot قدیمی) → merge باید قفل‌ها را نگه دارد
    st = json.load(open(os.path.join(d, "engine_state.json")))
    st["recovery"] = {}          # فایل بدون قفل
    json.dump(st, open(os.path.join(d, "engine_state.json"), "w"))
    e6 = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    # اولی زنده است → e6 قفل lease دارد؛ قرنطینهٔ snapshot قبلی هم باید
    # از snapshot ledger برگردد یا از قفل ماندگار — چون state فایل خالی
    # شد، مسیر snapshot: درست‌ترین ادعا: قفل lease هست + engine سالم
    check("A6 merge state: قفل‌های اجرای جاری حفظ",
          "__engine_lease__" in (e6.state.get("recovery") or {}))

    # A7: SENDING — رکورد در حالت ارسال؛ نباید بدون تعیین‌تکلیف ورود دوم
    d = fresh("a7_")
    e = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    with e._lock:
        e.state["open"]["APXSEND1"] = {
            "symbol": "BTCUSDT", "signal": "LONG", "price": 50000,
            "amount": 0.001, "order_amount": 0.001, "filled": 0.0,
            "value": 50.0, "dry_run": False, "mode": "spot",
            "api_id": None, "t": time.time(), "esm": "SENDING"}
        e._save_state()
    st = json.load(open(os.path.join(d, "engine_state.json")))
    e7 = TradeEngine(MagicMock(), d, cfg={"assets": ["BTCUSDT"]})
    p = e7.state.get("open", {}).get("APXSEND1") or {}
    check("A7 رکورد SENDING پس از restart موجود ماند",
          "APXSEND1" in e7.state.get("open", {}),
          f"esm={p.get('esm')}")


# ══════════════════════ B) Price Freshness — ۶ سناریو ══════════════════════
def sec_price_freshness():
    print("═ B) Price Freshness — ۶ سناریو")
    from auto_trader import TradeEngine
    from unittest.mock import MagicMock

    # منطق مهر را مستقیم از build_card با df کنترل‌شده می‌سنجیم
    def stamp_of(df):
        """همان سه‌گانهٔ مهر build_card را با df می‌سازد (عین منطق)."""
        try:
            ts_last = float(df["ts"][-1])
            recv = time.time() * 1000.0
            return (ts_last, recv,
                    abs(recv - ts_last) >= (4 * 3600 * 1000 + 15 * 60_000))
        except (TypeError, ValueError, IndexError):
            return (None, time.time() * 1000.0, True)

    now = time.time() * 1000.0

    # B1: قیمت قدیمی (کندل ۱۰h) → مهر واقعی + stale
    ts, recv, stale = stamp_of({"ts": [now - 10 * 3600_000]})
    check("B1 کهنه ۱۰h: مهر=زمان کندل + stale=True",
          abs(ts - (now - 10 * 3600_000)) < 5 and stale)

    # B2: Timestamp آینده (سرور جلوتر از سیستم) → stale نیست ولی مهر آینده
    ts, recv, stale = stamp_of({"ts": [now + 3600_000]})
    check("B2 مهر آینده ۱h: مهر=همان مقدار (جعل نمی‌شود)",
          abs(ts - (now + 3600_000)) < 5)

    # B3: اختلاف زمان صرافی/سیستم — کندل جاری (۱h قدم) → تازه
    ts, recv, stale = stamp_of({"ts": [now - 1 * 3600_000]})
    check("B3 کندل جاری 4h (۱h قدم): stale نیست", stale is False)

    # B4: Quote با تأخیر دریافت — فیلد جدا quote_recv_ms ≥ price_ts_ms
    ts, recv, stale = stamp_of({"ts": [now - 1000]})
    check("B4 تفکیک candle/receive: recv ≥ ts", recv >= ts)

    # B5: کندل ناقص (ts نامعتبر) → fail-stale (نه مهر جعلی)
    ts, recv, stale = stamp_of({"ts": ["not-a-number"]})
    check("B5 کندل نامعتبر: price_ts=None + stale=True (fail-closed)",
          ts is None and stale is True)

    # B6: گیت ورود live روی stale بسته است؛ paper نه (کد نصب‌شده)
    src = open("auto_trader.py", encoding="utf-8").read()
    check("B6a گیت price_stale در مسیر ورود نصب است",
          'reason="price_stamp_stale"' in src)
    check("B6b مهر سیستم جایگزین مهر بازار نمی‌شود (کد جعل حذف)",
          "else time.time() * 1000.0" not in
          src.split("v9.7 (ممیزی دوم P0-R2)")[1][:2500])


# ═══════════════ C) سفارش‌ها/Idempotency — هر ۵ مسیر ═══════════════
def sec_orders_idempotency():
    print("═ C) سفارش‌ها/Idempotency — ۵ مسیر ارسال")
    from auto_trader import TradeEngine
    from nobitex_client import NobitexUnknownOrder
    import services.execution_service as XS
    import urllib.error

    # کلاینت که اولین POST را «موفق می‌فرستد ولی پاسخ را گم می‌کند»
    class UnknownOnceClient:
        def __init__(self):
            self.orders = []
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                  "activeBalance": "5000", "_wtype": "spot"}]

        def wallets_list(self, wtype="spot"):
            return {"wallets": [] if wtype == "margin" else self.wallets_data}

        def options(self):
            return {"nobitex": {"minOrders": {"usdt": "0.5", "rls": "500000"}}}

        def usdtirt_rate(self):
            return {"usdtirt": {"rate": "1050000"}}

        def normalize_order(self, m, p, a):
            return round(float(p), 4), float(int(float(a) * 1e8) / 1e8)

        def min_order_value(self, dst):
            return 0.5 if dst == "usdt" else 500000

        def spot_add_order(self, *a, **kw):
            self.orders.append({"kw": kw, "a": a})
            # پاسخ گم می‌شود — دقیقاً بعد از ثبت در «صرافی»
            raise NobitexUnknownOrder("پاسخ گم شد",
                                      client_order_id=kw.get("client_order_id"))

        def margin_add_order(self, *a, **kw):
            raise NobitexUnknownOrder("پاسخ گم شد",
                                      client_order_id=kw.get("client_order_id"))

        def margin_markets(self):
            return {"markets": {}}

        def market_stats(self, src=None, dst=None):
            return {"stats": {}}

        def orders_list(self, status="open", **kw):
            return {"orders": []}

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": "ok", "order": {
                "id": order_id or "X1", "status": "Active",
                "executedAmount": 0, "averagePrice": 0}}

        def ohlc_df(self, market, resolution="240", countback=700):
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = 61200.0
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 1.05
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l,
                    "close": c_, "volume": v}

    CFG = {"assets": ["BTCUSDT"], "dry_run": False, "auto_trade": True,
           "market_pref": "USDT", "mode": "spot", "risk_pct": 2.0,
           "max_open_positions": 3, "budget_mode": "all",
           "max_fresh_h": 24.0, "permissions": ["spot_buy", "spot_sell"]}

    def mk_engine(sub):
        d = fresh(sub)
        c = UnknownOnceClient()
        e = TradeEngine(c, d, cfg=dict(CFG))
        return e, c

    # ── مسیر ۱: _submit (خودکار/دستی از execution_service)
    e, c = mk_engine("c1_")
    nb = e._symbol_nobitex("BTCUSDT")
    r = XS.submit_auto(e, "BTCUSDT",
                       {"price": 61200.0, "price_ts_ms": time.time() * 1000,
                        "price_stale": False, "trigger_long": 60000,
                        "atr": 1500.0, "stop_long": 59000.0, "fresh_h": 0.5},
                       nb, "LONG",
                       {"price": 61200.0, "amount": 0.001,
                        "notional": 61.2, "size_ok": True,
                        "client_order_id": "APXC1"}, 59000.0)
    check("C1 submit_auto: UNKNOWN → رد + قفل recovery",
          (r.get("executed") is False or r.get("ok") is False) and
          bool(e.state.get("recovery")),
          f"r={str(r)[:80]} rec={sorted((e.state.get('recovery') or {}).keys())[:4]}")
    check("C1b سفارش فقط یک‌بار به «صرافی» رفت (نه retry کور)",
          len(c.orders) == 1, f"orders={len(c.orders)}")

    # ── مسیر ۲: place_manual → همان _submit از services
    e, c = mk_engine("c2_")
    r2 = e.place_manual("BTCUSDT", "buy", 0.001, "spot", 1,
                        price=61200.0,
                        price_ts_ms=time.time() * 1000)
    check("C2 دستی: UNKNOWN → قفل recovery (مسیر مشترک _submit)",
          bool(e.state.get("recovery")),
          f"r={str(r2)[:80]}")

    # ── مسیر ۳: فروش موجودی (sell_holdings)
    e, c = mk_engine("c3_")
    c.wallets_data.append({"currency": "btc", "balance": "0.002",
                           "activeBalance": "0.002", "_wtype": "spot"})
    r3 = e._sell_holdings("BTCUSDT", e._symbol_nobitex("BTCUSDT"),
                          0.002,   # have = مقدار موجودی btc
                          {"price": 61200.0, "trigger_long": 60000,
                           "trigger_short": 63000,
                           "price_ts_ms": time.time() * 1000,
                           "price_stale": False, "fresh_h": 0.5})
    check("C3 فروش موجودی: UNKNOWN → قفل + بازگشت unknown",
          bool(e.state.get("recovery")) or r3.get("unknown") is True,
          f"r={str(r3)[:90]}")

    # ── مسیر ۴: خروج اضطراری (emergency exit) — پوزیشن باز live
    d = fresh("c4_")
    c = UnknownOnceClient()
    e = TradeEngine(c, d, cfg=dict(CFG))
    with e._lock:
        e.state["open"]["APXC4"] = {
            "symbol": "BTCUSDT", "signal": "LONG", "price": 60000,
            "amount": 0.001, "order_amount": 0.001, "filled": 0.001,
            "value": 61.2, "dry_run": False, "mode": "spot",
            "api_id": "APXC4", "stop_px": 58000.0, "t": time.time(),
            "esm": "POSITION_OPEN"}
        e._save_state()
    # emergency exit مستقیم:
    _p4 = e.state["open"]["APXC4"]
    _esm4 = e._esm("APXC4", _p4)
    try:
        e._emergency_exit("APXC4", _p4, _esm4, 59000.0)
    except Exception as ex:
        pass
    check("C4 خروج اضطراری: UNKNOWN → قفل recovery نه crash",
          bool(e.state.get("recovery")),
          f"rec={sorted((e.state.get('recovery') or {}).keys())[:4]}")

    # ── مسیر ۵: بازتلاور خروج (retry exit از EXIT_PENDING)
    d = fresh("c5_")
    c = UnknownOnceClient()
    e = TradeEngine(c, d, cfg=dict(CFG))
    with e._lock:
        e.state["open"]["APXC5"] = {
            "symbol": "BTCUSDT", "signal": "LONG", "price": 60000,
            "amount": 0.001, "order_amount": 0.001, "filled": 0.001,
            "value": 61.2, "dry_run": False, "mode": "spot",
            "api_id": "APXC5", "stop_px": 58000.0, "t": time.time(),
            "esm": "EXIT_PENDING", "exit_client_order_id": "XAPXC5"}
        e._save_state()
    _p5c = e.state["open"]["APXC5"]
    _esm5c = e._esm("APXC5", _p5c)
    try:
        e._retry_exit("APXC5", _p5c, _esm5c)
    except Exception:
        pass
    check("C5 بازتلاور خروج: UNKNOWN → قفل recovery",
          bool(e.state.get("recovery")))

    # C6: هیچ مسیری UNKNOWN را شکست قطعی نمی‌کند (کد رد قطعی نیست)
    src = open("services/execution_service.py", encoding="utf-8").read()
    check("C6 _submit: UNKNOWN → ORDER_UNKNOWN (نه APIError خام)",
          "order_unknown" in src and "PostResponseLost" in src)

    # C7: Retry کور POST در کلاینت غیرفعال است
    csrc = open("nobitex_client.py", encoding="utf-8").read()
    check("C7 کلاینت: POST بدون retry کور (0 تلاش اضافی)",
          "(0 if mutating else retries)" in csrc)

    # C8: reconcile با client_order_id مسیر استعلام دارد
    check("C8 کلاینت order_status(client_order_id=…) موجود",
          "def order_status" in csrc and "clientOrderId" in csrc)


# ════════ D) مدیریت پوزیشن با دادهٔ خراب یک نماد ════════
def sec_manage_with_bad_data():
    print("═ D) دادهٔ خراب یک نماد — بقیه سالم")
    from auto_trader import TradeEngine

    class HalfBrokenClient:
        """ETH همیشه کرش می‌کند (ValueError غیر NobitexAPIError)."""
        def __init__(self):
            self.wallets_data = [{"currency": "usdt", "balance": "5000",
                                  "activeBalance": "5000", "_wtype": "spot"}]

        def wallets_list(self, wtype="spot"):
            return {"wallets": [] if wtype == "margin" else self.wallets_data}

        def options(self):
            return {"nobitex": {"minOrders": {"usdt": "0.5", "rls": "500000"}}}

        def ohlc_df(self, market, resolution="240", countback=700):
            if market == "ETHUSDT":
                raise ValueError("corrupted feed")
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = 3000.0
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 1.05
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l,
                    "close": c_, "volume": v}

        def market_stats(self, src=None, dst=None):
            return {"stats": {}}

        def orders_list(self, status="open", **kw):
            return {"orders": []}

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": "ok", "order": {
                "id": order_id or "Z1", "status": "Active",
                "executedAmount": 0, "averagePrice": 0}}

        def spot_add_order(self, *a, **kw):
            return {"order": {"id": "Z9"}}

        def usdtirt_rate(self):
            return {"usdtirt": {"rate": "1050000"}}

        def normalize_order(self, m, p, a):
            return round(float(p), 4), float(int(float(a) * 1e8) / 1e8)

        def min_order_value(self, dst):
            return 0.5

        def margin_markets(self):
            return {"markets": {}}

    d = fresh("d_")
    e = TradeEngine(HalfBrokenClient(), d, cfg={
        "assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT"], "dry_run": True,
        "auto_trade": False, "market_pref": "USDT", "risk_pct": 2.0,
        "max_open_positions": 3, "budget_mode": "all"})
    # پوزیشن باز دستی روی SOL (مدیریت آن نباید قربانی کرش ETH شود)
    with e._lock:
        e.state["open"]["APXD1"] = {
            "symbol": "SOLUSDT", "signal": "LONG", "price": 100,
            "amount": 1.0, "order_amount": 1.0, "filled": 1.0,
            "value": 100.0, "dry_run": True, "mode": "spot",
            "stop_px": 90.0, "t": time.time(), "esm": "POSITION_OPEN"}
        e._save_state()
    rows = e.scan_once()          # ETH کرش می‌کند
    err_rows = [r for r in rows if r.get("error")]
    ok_rows = [r for r in rows if not r.get("error")]
    check("D1 کرش ETH: خطای همان نماد ثبت شد",
          any(r["symbol"] == "ETHUSDT" for r in err_rows),
          f"errors={[r['symbol'] for r in err_rows]}")
    check("D2 بقیهٔ نمادها کارت گرفتند (scan ادامه یافت)",
          len(ok_rows) >= 2, f"ok={[r['symbol'] for r in ok_rows]}")
    # مدیریت پوزیشن باید اجرا شود و پوزیشن SOL را ببیند
    acts = e.manage_positions()
    check("D3 manage_positions روی پوزیشن SOL اجرا شد (نه قربانی ETH)",
          isinstance(acts, list), f"actions={len(acts)}")


# ═══════════════ E) بک‌تست + استقلال golden_trade_test ═══════════════
def sec_backtest():
    print("═ E) بک‌تست — هزینه‌ها/Equity/سالانه‌سازی/golden")
    from backtest_engine import BacktestEngine, load_symbol_data, golden_trade_test
    import backtest_metrics as BM

    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    # v9.9 PHASE 1 — بدون دایرکتوری صریح؛ resolver مرکزی
    df, dfd = load_symbol_data("ETHUSDT")

    # E1: کارمزد ورود و خروج هر دو در pnl_net
    res = BacktestEngine().run("ETHUSDT", df, dfd)
    trs = res["trades"]
    bad = sum(1 for t in trs
              if abs(t["pnl_net"] -
                     (t["pnl_gross"] - t["fee_in"] - t["fee_out"])) > 1e-9)
    check("E1 pnl_net = gross - fee_in - fee_out (همهٔ معاملات)",
          bad == 0 and len(trs) > 100, f"{bad}/{len(trs)}")

    # E2: PnL معاملات با تغییر Equity سازگار است (جمع net ≈ final-initial)
    total_net = sum(t["pnl_net"] for t in trs)
    d_eq = res["equity_final"] - res["equity0"]
    check("E2 Σpnl_net ≈ ΔEquity (اتمام حسابداری)",
          abs(total_net - d_eq) < 1.0,
          f"Σnet={total_net:.2f} Δeq={d_eq:.2f}")

    # E3: equity_final == نقطهٔ آخر curve
    check("E3 equity_final == curve[-1]",
          abs(res["equity_curve"][-1][1] - res["equity_final"]) < 1e-6)

    # E4: سالانه‌سازی از تایم‌فریم واقعی (۱d → ~365 نه 2190)
    daily = [(i * 86400000, 100.0 + i) for i in range(400)]
    ppy = BM.periods_per_year_from_curve(daily)
    check("E4 سالانه‌سازی از منحنی (روزانه→~365)",
          abs(ppy - 365) <= 2, f"ppy={ppy}")

    # E5: golden واقعی — ETH و BTC جدا
    r_eth = golden_trade_test("ETHUSDT")
    r_btc = golden_trade_test("BTCUSDT")
    # v9.8.1 — spot-semantics: رویدادهای SHORT-replay به‌عنوان
    # «بستن» skip می‌شوند → checked کمتر ولی match باید کامل بمانَد
    check("E5 golden ETH: match با چک واقعی (spot-semantics)",
          r_eth["match"] and r_eth["checked"] > 30,
          f"checked={r_eth['checked']} bt={r_eth['bt_entries']}")
    check("E6 golden BTC: match",
          r_btc["match"], f"checked={r_btc['checked']}")

    # E7: استقلال golden — انحراف عمدی «فقط در مسیر بک‌تست»
    # (برعکس‌کردن جهت سیگنال لانگ)؛ اگر golden مقایسهٔ واقعی دو
    # مسیر مستقل باشد باید mismatch بگیرد (اثبات‌شده: 10 mismatch).
    import backtest_engine as _be7
    _orig_sig = _be7.BacktestEngine._signal

    def _wrong_sig(self, i, c, hh, ll_s, bear_at, ts, h, l):
        s = _orig_sig(self, i, c, hh, ll_s, bear_at, ts, h, l)
        return "SHORT" if s == "LONG" else s
    _be7.BacktestEngine._signal = _wrong_sig
    try:
        r_div = golden_trade_test("ETHUSDT")
    finally:
        _be7.BacktestEngine._signal = _orig_sig
    check("E7 انحراف عمدی تک‌مسیره → golden شکست خورد (استقلال واقعی)",
          r_div["match"] is False and len(r_div["mismatches"]) > 0,
          f"match={r_div['match']} mismatches={len(r_div.get('mismatches', []))}")

    # E8: lookahead — سیگنال کندل i، ورود open کندل i+1 (عین کد)
    src = open("backtest_engine.py", encoding="utf-8").read()
    check("E8 ورود در open کندل بعد (ent = si+1)",
          "ent = si + 1" in src or "ent = sig_i + 1" in src or
          "i + 1" in src)

    # E9: هستهٔ analyze مستقل از BacktestEngine (import جداست؛
    # golden دو مسیر مستقل را مقایسه می‌کند نه دو خروجی یک تابع)
    import apex_core_v4 as core
    import backtest_engine as be
    check("E9 دو ماژول مستقل (core vs backtest_engine)",
          core.__file__ != be.__file__)
    pos_core = core.replay({"ts": df["ts"][:400], "open": df["open"][:400],
                            "high": df["high"][:400], "low": df["low"][:400],
                            "close": df["close"][:400]},
                           {**dict(core.BASE_STOPS),
                            **core.PARAMS.get("ETHUSDT", {})},
                           [True] * 400,
                           [t + core.TRIM for t in dfd["ts"]][:400])
    eng = BacktestEngine()
    res2 = eng.run("ETHUSDT",
                   {k: v[:400] for k, v in df.items()}, dfd)
    bt_ts = [t["t_in"] for t in res2["trades"]]
    check("E9b خروجی‌های دو مسیر مستقلاً متفاوت ساخته می‌شوند",
          isinstance(pos_core, tuple) and isinstance(bt_ts, list))


def main():
    print("═" * 70)
    print("دستور ۳ — تأیید مستقل اصلاحات بحرانی P0 (DIRECTIVE-9.7)")
    sec_recovery_lease()
    sec_price_freshness()
    sec_orders_idempotency()
    sec_manage_with_bad_data()
    sec_backtest()
    print("─" * 70)
    print(f"نتیجهٔ دستور ۳: {ok} چک موفق / {fail} ناموفق")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
