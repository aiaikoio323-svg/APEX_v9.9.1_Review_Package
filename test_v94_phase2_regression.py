#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase2 — Regression: F2 (اکسپوژر واقعی + گیت مسیر دستی).

    همهٔ تست‌ها آفلاین با mock قطعی و fault-injection؛ هیچ تماس واقعی.

    اجرا:
        cd APEX_v9_4_PHASE1 && python3 test_v94_phase2_regression.py
    خروج: ۰ = همهٔ چک‌ها سبز؛ ۱ = چک قرمز.
    """
    import os
    import sys
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    import execution_sm as ESM
    # v9.4 Phase22 (P0-2) — تست‌های live-sim قیمتِ تازهٔ معتبر تزریق
    # می‌کنند (گیت تازگی قیمت دیگر با None دور نمی‌شود):
    from test_common_v94 import card_with_fresh_ts, fresh_price_ts_ms

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MockClient:
        """mock فاز۲ — کیف/نرخ/قیمت قابل‌کنترل؛ سفارش‌ها لحظه‌ای پر می‌شوند."""

        def __init__(self, wallets=None, usdtirt=100000.0, btc_price=100000.0):
            self.wallets_data = wallets or [{"currency": "usdt",
                                             "balance": "5000",
                                             "_wtype": "spot"}]
            self.usdtirt = usdtirt
            self.btc_price = btc_price
            self.orders = []
            self.order_states = {}
            self.positions = []
            self.pos_states = {}
            self.closed = []
            self.canceled = []
            self._n = 500
            # fault knobs
            self.usdtirt_fail = False       # نرخ USDT/IRT → خطا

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
            base = self.btc_price if (market or "").startswith("BTC") else 100.0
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
            return {"markets": {"BTCUSDT": {"buyEnabled": True,
                                             "sellEnabled": True,
                                             "maxLeverage": 5}}}

        def positions_list(self, src=None, status="active"):
            return {"positions": [p for p in self.positions
                                  if p.get("status", "active") == "active"]}

        def position_status(self, position_id):
            return {"position": self.pos_states.get(int(position_id),
                                                     {"status": "active"})}

        def normalize_order(self, market, price, amount):
            return round(price, 2), round(amount, 8)

        def min_order_value(self, dst):
            return 10.0

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, **kw):
            self.orders.append({"api": "spot", "type": otype,
                                "execution": execution, "amount": amount,
                                "price": price,
                                "client_order_id": client_order_id})
            oid = self._id()
            if execution == "stop_market":
                self.order_states[oid] = {"status": "Active",
                                          "executedAmount": 0,
                                          "averagePrice": 0}
            else:
                self.order_states[oid] = {"status": "Filled",
                                          "executedAmount": amount,
                                          "averagePrice": price or
                                          self.btc_price}
            return {"order": {"id": oid}}

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            self.canceled.append(int(order_id) if order_id else order_id)
            return {"status": "ok"}


    TMP = "/tmp/test_v94_phase2"


    def fresh(sub):
        p = os.path.join(TMP, sub)
        os.makedirs(p, exist_ok=True)
        for f in ("engine_state.json", "engine_journal.jsonl",
                  "apex_ledger.sqlite"):
            fp = os.path.join(p, f)
            if os.path.exists(fp):
                os.remove(fp)
        return p


    def mk(sub, **over):
        c = MockClient(wallets=over.pop("wallets", None),
                       usdtirt=over.pop("usdtirt", 100000.0))
        e = TradeEngine(c, fresh(sub), cfg={
            "market_pref": "USDT", "dry_run": False, "mode": "spot",
            "auto_trade": True, "assets": ["BTCUSDT"],
            "permissions": ["spot_buy", "spot_sell", "margin_buy",
                            "margin_sell"],
            "budget_amount": 5000, "budget_currency": "USDT",
            "max_order_pct": 60, "max_exposure_pct": 60.0,
            "max_market_concentration_pct": 60.0,
            "max_open_positions": 10, "equity_override": 5000,
            "allow_manual": True})
        e.cfg.update(over)
        return c, e


    def pos(oid, market, dst, value, amount=0.01, price=100000.0):
        """رکورد پوزیشن باز دستی برای snapshot (symbol = نماد واقعی)."""
        px = price if dst == "usdt" else value / amount
        return {oid: {
            "symbol": market, "market": market, "signal": "LONG",
            "price": px, "amount": amount, "value": value,
            "dst": dst, "mode": "spot", "t": time.time(),
            "esm": "POSITION_OPEN",
            "stop_guard_id": 9000 + abs(hash(oid)) % 97}}


    from services import execution_service as XS

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("F2 — اکسپوژر واقعی: محاسبه + گیت مسیر دستی/خودکار")
    # ════════════════════════════════════════════════════════════════

    print("F2-1) snapshot خالص → صفر؛ single → همان مقدار")
    c, e = mk("f2_1")
    snap = XS.exposure_snapshot(e)
    check("دفتر خالی → اکسپوژر صفر، کامل",
          snap == {"exposure_usdt": 0.0, "incomplete": False}, str(snap))
    e.state["open"].update(pos("A", "BTCUSDT", "usdt", 1000.0))
    snap = XS.exposure_snapshot(e)
    check("تک‌پوزیشن USDT → ۱۰۰۰",
          abs(snap["exposure_usdt"] - 1000.0) < 1e-9 and
          not snap["incomplete"], str(snap))

    print("F2-2) نرمال‌سازی IRT — نرخ موجود / غایب (fail-closed)")
    c, e = mk("f2_2", usdtirt=100000.0)
    e.state["open"].update(pos("R", "BTCIRT", "rls", 100_000_000.0))
    snap = XS.exposure_snapshot(e)
    check("IRT با نرخ ۱۰۰k → معادل ۱۰۰۰ USDT",
          abs(snap["exposure_usdt"] - 1000.0) < 1e-9 and
          not snap["incomplete"], str(snap))
    c.usdtirt_fail = True
    snap = XS.exposure_snapshot(e)
    check("نرخ غایب → incomplete=True (نه صفرِ ساده)",
          snap["incomplete"] and snap["exposure_usdt"] == 0.0, str(snap))
    c.usdtirt_fail = False

    print("F2-3) مخلوط IRT/USDT جمع صحیح + تفکیک بازار")
    c, e = mk("f2_3")
    # v9.4 Phase9: اکسپوژر re-mark شده (mark×amount)؛ value ها با
    # amount سازگار شده‌اند تا انتظار عددی همان بمانَد
    e.state["open"].update(pos("U1", "BTCUSDT", "usdt", 1000.0))
    e.state["open"].update(pos("U2", "BTCUSDT", "usdt", 500.0,
                                amount=0.005))
    e.state["open"].update(pos("R1", "BTCIRT", "rls", 100_000_000.0))
    snap = XS.exposure_snapshot(e)
    check("کل = ۲۵۰۰ (IRT نرمال شده)",
          abs(snap["exposure_usdt"] - 2500.0) < 1e-9, str(snap))
    snap_m = XS.exposure_snapshot(e, market="BTCUSDT")
    check("بازار BTCUSDT فقط ۱۵۰۰",
          abs(snap_m["exposure_usdt"] - 1500.0) < 1e-9, str(snap_m))
    snap_r = XS.exposure_snapshot(e, market="BTCIRT")
    check("بازار BTCIRT فقط ۱۰۰۰",
          abs(snap_r["exposure_usdt"] - 1000.0) < 1e-9, str(snap_r))

    print("F2-4) سناریوی ممیزی — ۳ پوزیشن روی سقف؛ ورود ۴ رد")
    c, e = mk("f2_4")
    for i in range(3):
        e.state["open"].update(pos(f"L{i}", "BTCUSDT", "usdt", 1000.0))
    e._save_state()
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("ورود چهارم دستی → رد max_exposure",
          (not r.get("ok")) and r.get("code") == "max_exposure",
          str(r.get("err", ""))[:40])
    check("هیچ سفارشی ارسال نشد", len(c.orders) == 0)

    print("F2-5) همان سناریو در مسیر خودکار (submit_auto)")
    c, e = mk("f2_5")
    for i in range(3):
        e.state["open"].update(pos(f"L{i}", "BTCUSDT", "usdt", 1000.0))
    e._save_state()
    nb = e._symbol_nobitex("BTCUSDT")
    r = XS.submit_auto(e, "BTCUSDT", card_with_fresh_ts(None), nb, "LONG",
                       {"price": 100000.0, "amount": 0.01,
                        "notional": 1000.0, "client_order_id": "APXT5"},
                       95000.0)
    check("ورود چهارم خودکار → risk:max_exposure",
          (not r.get("executed")) and
          r.get("reason") == "risk:max_exposure", str(r.get("reason")))

    print("F2-6) زیر سقف → مجاز (گیت نباید بیش‌ازحد ببندد)")
    c, e = mk("f2_6")
    e.state["open"].update(pos("L0", "BTCUSDT", "usdt", 1500.0))
    e._save_state()
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.005, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("۲۵۰+۱۵۰۰ < سقف ۳۰۰۰ → ok",
          r.get("ok") is True, str(r.get("err", ""))[:40])

    print("F2-7) تمرکز بازار (concentration) در مسیر دستی فعال شد")
    c, e = mk("f2_7")
    # سقف اکسپوژر ۸۰٪ → کل بعد ۳۹۰۰ < ۴۰۰۰ عبور؛ تمرکز ۶۰٪ → ۳۹۰۰ >
    # ۳۰۰۰ رد — فقط گیت تمرکز فعال
    e.cfg.update({"max_exposure_pct": 80.0,
                  "max_market_concentration_pct": 60.0})
    e.state["open"].update(pos("L0", "BTCUSDT", "usdt", 2900.0,
                                amount=0.029))
    e._save_state()
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("تمرکز > ۶۰٪ → رد concentration (نه max_exposure)",
          (not r.get("ok")) and r.get("code") == "concentration",
          str(r.get("code")))

    print("F2-8) نرخ غایب + سفارش IRT → رد قطعی (نه عبور خام)")
    c, e = mk("f2_8", usdtirt=0.0)
    c.usdtirt_fail = False
    e.cfg.update({"market_pref": "IRT"})
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.001, "spot", 1,
                         10_000_000.0, price_ts_ms=fresh_price_ts_ms())
    check("IRT بدون نرخ → code=no_usdtirt",
          (not r.get("ok")) and r.get("code") == "no_usdtirt",
          str(r.get("code")))

    print("F2-9) incomplete (پوزیشن ریالی موجود، نرخ غایب) → رد")
    c, e = mk("f2_9")
    e.state["open"].update(pos("R", "BTCIRT", "rls", 100_000_000.0))
    c.usdtirt_fail = True
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("اکسپوژر ناقص → رد exposure_incomplete",
          (not r.get("ok")) and r.get("code") == "exposure_incomplete",
          str(r.get("code")))

    print("F2-10) فروش/کاهش با incomplete مسدود نمی‌شود (خروج آزاد)")
    c, e = mk("f2_10")
    e.state["open"].update(pos("R", "BTCIRT", "rls", 100_000_000.0))
    c.usdtirt_fail = True
    r = XS.submit_manual(e, "BTCUSDT", "sell", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("فروش با نرخ غایب مسدود نشد (کاهش ریسک)",
          r.get("ok") is True or r.get("code") != "exposure_incomplete",
          str(r.get("code")))

    print("F2-11) paper هم شمرده می‌شود — سقف روی paper معنا دارد")
    c, e = mk("f2_11")
    e.state["open"].update(pos("P0", "BTCUSDT", "usdt", 3000.0,
                                amount=0.03))
    e.state["open"]["P0"]["dry_run"] = True
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("paper در سقف شمرده شد → رد",
          (not r.get("ok")) and r.get("code") == "max_exposure",
          str(r.get("code")))

    print("F2-12) رکورد RECOVERY هم شمرده می‌شود (محافظه‌کارانه)")
    c, e = mk("f2_12")
    e.state["open"].update(pos("K0", "BTCUSDT", "usdt", 3000.0,
                                amount=0.03))
    e.state["open"]["K0"]["esm"] = ESM.RECOVERY_REQUIRED
    r = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("RECOVERY در اکسپوژر شمرده شد (به‌علاوه قفل فاز۱)",
          not r.get("ok"), str(r.get("code")))

    print("F2-13) رکورد بدون value → از price×amount محاسبه می‌شود")
    c, e = mk("f2_13")
    p = pos("V0", "BTCUSDT", "usdt", 0.0)["V0"]
    p.pop("value", None)
    e.state["open"]["V0"] = p
    snap = XS.exposure_snapshot(e)
    check("fallback قیمت×مقدار = ۱۰۰۰",
          abs(snap["exposure_usdt"] - 1000.0) < 1e-9, str(snap))

    print("F2-14) بسته‌شدن پوزیشن → اکسپوژر آزاد (live رفتار)")
    c, e = mk("f2_14")
    e.state["open"].update(pos("L0", "BTCUSDT", "usdt", 1000.0))
    e.state["open"].update(pos("L1", "BTCUSDT", "usdt", 1000.0))
    e.state["open"].update(pos("L2", "BTCUSDT", "usdt", 1000.0))
    r0 = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("قبل از بستن → رد", not r0.get("ok"))
    e.state["open"].pop("L2", None)
    r1 = XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0, price_ts_ms=fresh_price_ts_ms())
    check("بعد از بستن یکی → مجاز",
          r1.get("ok") is True, str(r1.get("err", ""))[:40])

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase2: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
