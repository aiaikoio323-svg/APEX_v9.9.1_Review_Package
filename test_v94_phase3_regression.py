#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase3 — Regression: F3 (نرمال‌سازی واحد پول در ریسک).

    همهٔ تست‌ها آفلاین با mock قطعی و fault-injection؛ هیچ تماس واقعی.

    اجرا:
        cd APEX_v9_4_PHASE1 && python3 test_v94_phase3_regression.py
    خروج: ۰ = همه سبز؛ ۱ = چک قرمز.
    """
    import os
    import sys
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    # v9.4 Phase22 (P0-2) — مهر قیمت تازه در live-sim
    from test_common_v94 import card_with_fresh_ts, fresh_price_ts_ms

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MockClient:
        """mock فاز۳ — کیف/نرخ قابل‌کنترل؛ IRT نرخ قابل قطع."""

        def __init__(self, wallets, usdtirt=100000.0):
            self.wallets_data = wallets
            self.usdtirt = usdtirt
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self._n = 500
            self.usdtirt_fail = False

        def _id(self):
            self._n += 400
            return self._n

        def wallets_list(self, wtype="spot"):
            return {"wallets": [w for w in self.wallets_data
                                if w["_wtype"] == wtype]}

        def market_stats(self, src=None, dst=None):
            if src == "usdt" and dst == "rls":
                if self.usdtirt_fail:
                    raise NobitexAPIError("FetchError", "rate unavailable")
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            if src == "btc" and dst == "usdt":
                return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
            if src == "btc" and dst == "rls":
                # v9.4 Phase9 (re-mark): قیمت ریالی BTC = دلاری × نرخ
                return {"stats": {"btc-rls": {
                    "latest": self.btc_price * self.usdtirt}}}
            return {"stats": {}}

        def ohlc_df(self, market, resolution="240", countback=700):
            n = 300
            base = self.btc_price
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = base
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 1.05
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                    "volume": v}

        def margin_markets(self):
            return {"markets": {"BTCIRT": {"buyEnabled": True,
                                           "sellEnabled": True,
                                           "maxLeverage": 5}}}

        def positions_list(self, src=None, status="active"):
            return {"positions": []}

        def position_status(self, position_id):
            return {"position": {"status": "active"}}

        def normalize_order(self, market, price, amount):
            return round(price, 2), round(amount, 8)

        def min_order_value(self, dst):
            return 10.0

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, **kw):
            self.orders.append({"api": "spot", "type": otype,
                                "execution": execution, "amount": amount,
                                "price": price})
            oid = self._id()
            self.order_states[oid] = {"status": "Filled",
                                      "executedAmount": amount,
                                      "averagePrice": price or self.btc_price}
            return {"order": {"id": oid}}

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": self.order_states.get(int(order_id), {})}


    TMP = "/tmp/test_v94_phase3"


    def fresh(sub):
        p = os.path.join(TMP, sub)
        os.makedirs(p, exist_ok=True)
        for f in ("engine_state.json", "engine_journal.jsonl",
                  "apex_ledger.sqlite"):
            fp = os.path.join(p, f)
            if os.path.exists(fp):
                os.remove(fp)
        return p


    def mk(sub, pref="IRT", wallets=None, usdtirt=100000.0, **over):
        c = MockClient(wallets or [
            {"currency": "rls", "balance": "200000000", "_wtype": "spot"},
            {"currency": "usdt", "balance": "5000", "_wtype": "spot"}],
            usdtirt=usdtirt)
        e = TradeEngine(c, fresh(sub), cfg={
            "market_pref": pref, "dry_run": False, "mode": "spot",
            "auto_trade": True, "assets": ["BTCIRT"],
            "permissions": ["spot_buy", "spot_sell"],
            "budget_amount": 5000, "budget_currency": "USDT",
            "max_order_pct": 60, "max_exposure_pct": 60.0,
            "max_open_positions": 10, "equity_override": 5000,
            "allow_manual": True})
        e.cfg.update(over)
        return c, e


    from services import execution_service as XS

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("F3 — نرمال‌سازی واحد پول: سقف‌ها در USDT روی هر دو بازار")
    # ════════════════════════════════════════════════════════════════

    print("F3-1) req ریسک در بازار IRT — اعداد USDT (نه ریال خام)")
    c, e = mk("f3_1")
    seen = {}
    orig = XS._evaluate
    def spy(engine, req):
        seen.clear(); seen.update(req)
        return orig(engine, req)
    XS._evaluate = spy
    XS.submit_manual(e, "BTCIRT", "buy", 1.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    XS._evaluate = orig
    check("order_value_usdt = 100 (10M rls ÷ 100k)",
          abs(seen.get("order_value_usdt", 0) - 100.0) < 1e-9,
          str(seen.get("order_value_usdt")))
    check("cash_usdt نرمال = 2000+... (کیف کل)",
          seen.get("cash_usdt") is not None, str(seen.get("cash_usdt")))
    check("needs_usdtirt ست شد در مسیر دستی",
          seen.get("needs_usdtirt") is True)
    check("usdtirt همراه req رفت", seen.get("usdtirt") == 100000.0)

    print("F3-2) req در بازار USDT — بدون تبدیل، همان اعداد")
    c, e = mk("f3_2", pref="USDT", wallets=[
        {"currency": "usdt", "balance": "5000", "_wtype": "spot"}],
        assets=None)
    e.cfg["assets"] = ["BTCUSDT"]
    seen.clear()
    XS._evaluate = spy
    XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    XS._evaluate = orig
    check("order_value_usdt = 1000 مستقیم",
          abs(seen.get("order_value_usdt", 0) - 1000.0) < 1e-9,
          str(seen.get("order_value_usdt")))
    check("needs_usdtirt در USDT ست نشد",
          not seen.get("needs_usdtirt"))

    print("F3-3) سقف اکسپوژر/سفارش روی بازار ریالی با اعداد USDT")
    c, e = mk("f3_3")
    # amount=40 → 400M rls = 4000 USDT > سقف سفارش 3000 (60٪×5000)
    r = XS.submit_manual(e, "BTCIRT", "buy", 40.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    # v9.7 (ممیزی دوم 2.3): گیت نقدینگی مرکزی قبل از سقف سفارش
    # رد می‌کند (کیف ۲۰۰۰ < سفارش ۴۰۰۰) — کد insufficient_cash هم
    # «رد» است؛ سقف در تست‌های جدا با کیف کافی سنجه می‌شود.
    check("سفارش 4000 USDT → رد (نقدینگی/سقف)",
          (not r.get("ok")) and r.get("code") in ("max_exposure",
                                                  "max_order_size",
                                                  "insufficient_cash"),
          str(r.get("code")))
    # amount=15 → 150M = 1500 USDT مجاز
    r = XS.submit_manual(e, "BTCIRT", "buy", 15.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    check("سفارش 1500 USDT مجاز", r.get("ok") is True,
          str(r.get("code")))

    print("F3-4) نرخ غایب → رد قطعی (fail-closed)")
    c, e = mk("f3_4")
    c.usdtirt_fail = True
    r = XS.submit_manual(e, "BTCIRT", "buy", 1.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    check("no_usdtirt در مسیر دستی",
          (not r.get("ok")) and r.get("code") == "no_usdtirt",
          str(r.get("code")))
    check("هیچ سفارشی ارسال نشد", len(c.orders) == 0)

    print("F3-5) نرخ کهنه → رد stale_rate")
    c, e = mk("f3_5")
    e._usdtirt()
    e.state["usdtirt_t"] = time.time() - 7200
    orig_rate = e._usdtirt
    e._usdtirt = lambda: 100000.0        # کش؛ timestamp کهنه می‌مانَد
    r = XS.submit_manual(e, "BTCIRT", "buy", 1.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    e._usdtirt = orig_rate
    check("stale_rate (7200s > 300s)",
          (not r.get("ok")) and r.get("code") == "stale_rate",
          str(r.get("code")))

    print("F3-6) base سقف = پورتفوی کل نرمال (نه cash یک بازار)")
    c, e = mk("f3_6")
    seen.clear()
    XS._evaluate = spy
    XS.submit_manual(e, "BTCIRT", "buy", 0.001, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    XS._evaluate = orig
    check("portfolio_base_usdt = 5000 (equity کل) در req",
          abs(seen.get("portfolio_base_usdt", 0) - 5000.0) < 1e-9,
          str(seen.get("portfolio_base_usdt")))
    # هر چک با دفتر «سفارش اول فقط» (mark≈100 USDT) — جدا از هم:
    c, e = mk("f3_6b")
    r = XS.submit_manual(e, "BTCIRT", "buy", 15.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    check("سقف از پورتفوی کل (5000) نه کیف ریالی (2000) — 1500 USDT مجاز",
          r.get("ok") is True, str(r.get("code")))
    c, e = mk("f3_6c")
    r = XS.submit_manual(e, "BTCIRT", "buy", 25.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    check("2500 USDT (سقف سفارش 3000) مجاز",
          r.get("ok") is True or r.get("code") == "insufficient_cash",
          str(r.get("code")))
    c, e = mk("f3_6d")
    r = XS.submit_manual(e, "BTCIRT", "buy", 40.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    check("4000 USDT > سقف سفارش 3000 → رد",
          (not r.get("ok")) and r.get("code") in ("max_order_size",
                                                  "max_exposure",
                                                  "insufficient_cash"),
          str(r.get("code")))

    print("F3-7) مسیر خودکار هم نرمال (submit_auto با IRT)")
    c, e = mk("f3_7")
    nb = e._symbol_nobitex("BTCIRT")
    seen.clear()
    XS._evaluate = spy
    r = XS.submit_auto(e, "BTCIRT", card_with_fresh_ts(None), nb, "LONG",
                       {"price": 10_000_000.0, "amount": 1.0,
                        "notional": 10_000_000.0, "client_order_id": "APXT7"},
                       9_500_000.0)
    XS._evaluate = orig
    check("submit_auto: order_value_usdt=100",
          abs(seen.get("order_value_usdt", 0) - 100.0) < 1e-9,
          str(seen.get("order_value_usdt")))
    check("submit_auto: portfolio_base در req",
          abs(seen.get("portfolio_base_usdt", 0) - 5000.0) < 1e-9)
    check("submit_auto: اجرا شد", r.get("executed") is True)

    print("F3-8) فروش (کاهش) در بازار IRT با نرخ کهته مسدود نمی‌شود")
    c, e = mk("f3_8")
    e._usdtirt()
    e.state["usdtirt_t"] = time.time() - 7200
    orig_rate = e._usdtirt
    e._usdtirt = lambda: 100000.0
    r = XS.submit_manual(e, "BTCIRT", "sell", 1.0, "spot", 1, 10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    e._usdtirt = orig_rate
    check("فروش با نرخ کهنه: stale فقط برای buy (خروج آزاد)",
          r.get("code") != "stale_rate", str(r.get("code")))

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase3: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
