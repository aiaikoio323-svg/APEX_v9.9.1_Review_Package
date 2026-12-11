#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9 — تست integration موتور: ویزارد روی TradeEngine اعمال و اجرا می‌شود.

    با کلاینت mock (بدون شبکه): بودجه/مجوز/سقف سفارش/توقف ضرر/فروش موجودی/
    last_cards/dst خروج — همه چک می‌شوند.
    """
    import json
    import os
    import sys
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    # v9.5.1 — زمان-مستقل‌سازی: گیت تهران روی «باز»
    from test_common_v94 import patch_tehran_open
    patch_tehran_open()
    from auto_trader import TradeEngine
    import wizard as WZ

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not cond)

    def row_of(rows, sym="BTCUSDT"):
        """v9.5.1 — scan_once ردیف اجرا (executed/reason) را فقط برای
        submit شده‌ها می‌دهد؛ ردیف اولِ نماد می‌تواند گزارش-وان باشد.
        این انتخابگر: ردیف executed دار؛ وگرنه اولین ردیف نماد."""
        cand = [x for x in rows if x.get("symbol") == sym
                and ("executed" in x or "reason" in x)]
        return (cand[0] if cand
                else ([x for x in rows if x.get("symbol") == sym] or [{}])[0])


    # ─── mock client
    class MockClient:
        """شبیه‌ساز NobitexClient — بدون شبکه."""

        def __init__(self, wallets=None, usdtirt=100000, prices=None, ohlc_sig="long"):
            self.wallets_data = wallets or []
            self.usdtirt = usdtirt
            self.prices = prices or {"btc-usdt": 100000.0, "eth-usdt": 4000.0,
                                     "sol-usdt": 150.0}
            self.ohlc_sig = ohlc_sig
            self.orders = []
            self.margin_markets_data = {
                "BTCUSDT": {"buyEnabled": True, "sellEnabled": True,
                            "maxLeverage": 5},
            }

        # دیتا
        def wallets_list(self, wtype="spot"):
            ws = [w for w in self.wallets_data if w["_wtype"] == wtype]
            return {"wallets": ws}

        def market_stats(self, src=None, dst=None):
            if src == "usdt" and dst == "rls":
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            key = f"{src}-{dst}"
            if src and dst and (src != "usdt" or dst != "rls"):
                # قیمت src به dst
                if dst == "usdt":
                    p = self.prices.get(f"{src}-usdt", 0)
                    return {"stats": {key: {"latest": p}}}
            return {"stats": {}}

        def ohlc_df(self, market, resolution="240", countback=700):
            # رشد آرام + گپ صعودی آخر: قیمت از سقف دونچیان N کندل قبل عبور می‌کند
            import math
            n = 300
            base = 100000.0 if market.startswith("BTC") else 100.0
            ts, o, h, l, c, v = [], [], [], [], [], []
            # v9.1: کندل‌های تازه — آخرین کندل همین حالا بسته شود
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 - (n - 1) * 14400000
            px = base
            for i in range(n):
                t = t0 + i * 14400000
                if self.ohlc_sig == "long":
                    # گپ صعودی در ۳ کندل آخر — شکست سقف دونچیان
                    px *= 1.0005 if i < n - 3 else 1.05
                else:
                    # گپ نزولی در ۳ کندل آخر — شکست کف + برای SHORT باید bear_regime
                    px *= 0.9995 if i < n - 3 else 0.90
                ts.append(t)
                o.append(px / 1.001)
                h.append(px * 1.01)
                l.append(px * 0.99)
                c.append(px)
                v.append(10.0)
            # برای SHORT: کل روند نزولی بلندمدت تا EMA200 زیر قیمت فعلی
            if self.ohlc_sig != "long":
                # بازتولید نزولی برای bear_regime (EMA200 روزانه پایین‌تر)
                px = base * 3.0
                ts, o, h, l, c, v = [], [], [], [], [], []
                for i in range(n):
                    t = t0 + i * 14400000
                    px *= 0.9975 if i < n - 3 else 0.90
                    ts.append(t)
                    o.append(px / 1.001)
                    h.append(px * 1.01)
                    l.append(px * 0.99)
                    c.append(px)
                    v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c, "volume": v}

        def margin_markets(self):
            return {"markets": self.margin_markets_data}

        # سفارش‌ها
        def normalize_order(self, market, price, amount):
            return round(price, 2), round(amount, 8)

        def min_order_value(self, dst):
            return {"usdt": 10.0, "rls": 800000.0}.get(dst, 10.0)

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, mode=None,
                           stop_price=None, stop_limit_price=None, pro=None):
            self.orders.append({"type": otype, "src": src, "dst": dst,
                                "amount": amount, "price": price,
                                "execution": execution, "cid": client_order_id})
            return {"order": {"id": "M" + str(len(self.orders))}}

        def margin_add_order(self, otype, src, dst, amount, price=None,
                             execution="limit", leverage=1, stop_price=None,
                             client_order_id=None, mode=None,
                             stop_limit_price=None):
            self.orders.append({"type": otype, "src": src, "dst": dst,
                                "amount": amount, "price": price, "lev": leverage,
                                "execution": execution, "cid": client_order_id,
                                "margin": True})
            return {"order": {"id": "M" + str(len(self.orders))}}


    def mk_engine(tmp, wallets=None, sig="long", cfg=None):
        c = MockClient(wallets=wallets, ohlc_sig=sig)
        e = TradeEngine(c, tmp, cfg=cfg or {})
        return c, e


    TMP = "/tmp/test_v9_engine"
    os.makedirs(TMP, exist_ok=True)


    def fresh(sub):
        p = os.path.join(TMP, sub)
        # v9.5.1 — پاک‌سازی کامل: JSON + ledger SQLite + ژورنال.
        # بقای ledger قبلی → rebuild_state روی run بعدی → intentهای
        # غیرنهایی → قفل بازیابی → «سفارش نمی‌رود» بی‌دلیل و مقطعی.
        if os.path.exists(p):
            import shutil
            shutil.rmtree(p, ignore_errors=True)
        os.makedirs(p, exist_ok=True)
        return p


    print("═" * 66)
    print("۱) apply_wizard → cfg موتور")
    c, e = mk_engine(fresh("w1"))
    errs = e.apply_wizard({"assets": "BTC,ETH", "budget_amount": 1000,
                           "budget_currency": "USDT", "permissions":
                           ["spot_buy", "spot_sell"], "horizon": "daily",
                           "max_total_loss_pct": 8, "daily_loss_limit_pct": 4})
    check("apply بدون خطا", not errs, str(errs))
    check("assets اعمال شد", e.cfg["assets"] == ["BTCUSDT", "ETHUSDT"])
    check("افق daily → res D", e.cfg["horizon_res"] == "D" and e.cfg["entry_n"] == 24)
    check("سقف ضرر اعمال", e.cfg["max_total_loss_pct"] == 8.0)

    print("─" * 66)
    print("۲) بودجه — fixed USDT")
    c, e = mk_engine(fresh("w2"))
    e.apply_wizard({"budget_amount": 500, "budget_currency": "USDT"})
    check("budget_usdt = 500", abs(e.budget_usdt() - 500) < 1e-9)
    print("۲ب) بودجه — IRT")
    e.apply_wizard({"budget_amount": 100000000, "budget_currency": "IRT"})
    check("IRT→USDT با usdtirt=100000 → 1000",
          abs(e.budget_usdt() - 1000) < 1e-6, f"{e.budget_usdt():.2f}")

    print("۲ج) بودجه — کل موجودی")
    wallets = [
        {"currency": "usdt", "balance": "300", "_wtype": "spot"},
        {"currency": "rls", "balance": "10000000", "_wtype": "spot"},   # 100 USDT
        {"currency": "btc", "balance": "0.5", "_wtype": "spot"},        # 50000
    ]
    c, e = mk_engine(fresh("w3"), wallets=wallets)
    e.apply_wizard({"budget_mode": "all"})
    b = e.budget_usdt()
    check("کل موجودی = 300+100+50000", abs(b - 50400) < 1e-6, f"{b:,.0f}")

    print("─" * 66)
    print("۳) سقف ٪ بودجه در compute_order")
    c, e = mk_engine(fresh("w4"))
    e.apply_wizard({"budget_amount": 1000, "budget_currency": "USDT",
                    "max_order_pct": 25, "risk_pct": 50, "market_pref": "USDT"})
    e.cfg["market_pref"] = "USDT"
    card, _fr = e.build_card("BTCUSDT")
    nb = e._symbol_nobitex("BTCUSDT")
    o = e.compute_order(card, nb, "LONG")
    # v9.8 — تلورانس نسبی گردکردن mock (round(amount,8)): notional
    # واقعی 250.00012 → 4.8e-7 نسبی بالای سقف؛ عبور از سقف نیست.
    check("سایز ≤ سقف ۲۵٪ بودجه",
          o["notional"] <= 250 * (1 + 1e-5),
          f"notional={o['notional']:.6f}")

    print("۴) سقف نقدی کیف در خرید اسپات")
    wallets = [{"currency": "usdt", "balance": "100", "_wtype": "spot"}]
    c, e = mk_engine(fresh("w5"), wallets=wallets)
    e.apply_wizard({"budget_amount": 100000, "budget_currency": "USDT",
                    "max_order_pct": 100, "market_pref": "USDT"})
    o = e.compute_order(card, nb, "LONG")
    check("notional ≤ نقدی 100 USDT", o["notional"] <= 100 * 1.01,
          f"notional={o['notional']:.2f}")

    print("─" * 66)
    print("۵) مجوزهای ویزارد — رد نوع معامله")
    c, e = mk_engine(fresh("w6"), sig="long",
                     wallets=[{"currency": "usdt", "balance": "1000",
                               "_wtype": "spot"}])
    e.cfg["market_pref"] = "USDT"
    e.apply_wizard({"budget_amount": 100000000, "budget_currency": "IRT",
                    "permissions": ["spot_buy"]})
    e.cfg["auto_trade"] = True
    e.cfg["dry_run"] = False
    rows = e.scan_once()
    r = row_of(rows)
    check("سیگنال LONG با مجوز spot_buy → سفارش رفت",
          r.get("executed") is True, str(r.get("reason", ""))[:50])
    c2, e2 = mk_engine(fresh("w7"), sig="long")
    # ویزارد فقط-فروش نامعتبر است (validate می‌گیرد) → مستقیم cfg موتور را
    # روی حالت «فقط فروش» می‌گذاریم تا رد سیگنال LONG را ببینیم
    e2.cfg["permissions"] = ["spot_sell"]
    e2.apply_wizard({"budget_amount": 100000000, "budget_currency": "IRT"})
    e2.cfg["permissions"] = ["spot_sell"]
    e2.cfg["auto_trade"] = True
    e2.cfg["dry_run"] = False
    rows2 = e2.scan_once()
    r2 = row_of(rows2)
    check("LONG ولی فقط spot_sell مجاز → رد",
          r2.get("executed") is not True and "مجاز نیست" in str(r2.get("reason", "")),
          str(r2.get("reason", ""))[:60])

    print("۶) مجوز تعهدی")
    c3, e3 = mk_engine(fresh("w8"), sig="long",
                        wallets=[{"currency": "usdt", "balance": "1000",
                                  "_wtype": "spot"}])
    e3.cfg["market_pref"] = "USDT"
    e3.apply_wizard({"budget_amount": 100000000, "budget_currency": "IRT",
                     "permissions": ["margin_buy"], "horizon": "daily"})
    e3.cfg["auto_trade"] = True
    e3.cfg["dry_run"] = False
    e3.cfg["mode"] = "margin"
    rows3 = e3.scan_once()
    r3 = row_of(rows3)
    check("margin_buy live (dry_run=False) در v9.8.1 رد می‌شود (مدل لیکوییداسیون ناقص)",
          not r3.get("executed"),
          str(r3.get("reason", ""))[:60])

    print("─" * 66)
    print("۷) توقف ضرر کل + روشن‌شدن مجدد ممنوع")
    wallets_dn = [{"currency": "usdt", "balance": "1000", "_wtype": "spot"}]
    c4, e4 = mk_engine(fresh("w9"), wallets=wallets_dn)
    e4.apply_wizard({"budget_amount": 1000, "max_total_loss_pct": 10,
                     "daily_loss_limit_pct": 5})
    e4.cfg["auto_trade"] = True
    e4.check_loss_halts()   # baseline = 1000
    # شبیه‌سازی افت ۱۵٪: کیف به 850
    c4.wallets_data = [{"currency": "usdt", "balance": "850", "_wtype": "spot"}]
    c4._wallets_cache = None
    e4._wallets_cache = None
    e4._wallets_ts = 0
    h = e4.check_loss_halts()
    check("افت ۱۵٪ ≥ ۱۰٪ → halt total_loss", h == "total_loss")
    check("auto_trade خودکار خاموش شد", e4.cfg["auto_trade"] is False)
    r = e4.set_auto_trade(True)
    check("روشن‌کردن دوباره بعد از halt → رد", r is False)
    e4.reset_halt()
    check("ریست → روشن‌شدن مجاز", e4.set_auto_trade(True) is True)

    print("۸) توقف ضرر روزانه")
    c5, e5 = mk_engine(fresh("w10"), wallets=wallets_dn)
    e5.apply_wizard({"budget_amount": 1000, "max_total_loss_pct": 50,
                     "daily_loss_limit_pct": 5})
    e5.cfg["auto_trade"] = True
    e5.check_loss_halts()
    # افت ۶٪: فقط کش کیف موتور را باطل کن (بدون دست‌کاری state)
    e5._wallets_cache = None
    e5._wallets_ts = 0
    c5.wallets_data = [{"currency": "usdt", "balance": "940", "_wtype": "spot"}]
    h2 = e5.check_loss_halts()
    check("افت روزانه ۶٪ ≥ ۵٪ → halt daily_loss", h2 == "daily_loss",
          str(h2))

    print("─" * 66)
    print("۹) فروش از موجودی (سیگنال فروش اسپات + دارایی در کیف)")
    # کندل نزولی → سیگنال SHORT؛ btc در کیف
    wallets_btc = [{"currency": "btc", "balance": "0.2", "_wtype": "spot"},
                   {"currency": "usdt", "balance": "50", "_wtype": "spot"}]
    c6, e6 = mk_engine(fresh("w11"), wallets=wallets_btc, sig="short")
    e6.cfg["market_pref"] = "USDT"
    e6.apply_wizard({"budget_amount": 100000000, "budget_currency": "IRT",
                     "permissions": ["spot_buy", "spot_sell"]})
    e6.cfg["auto_trade"] = True
    e6.cfg["dry_run"] = False
    rows6 = e6.scan_once()
    r6 = row_of(rows6)
    sell_orders = [o for o in c6.orders if o["type"] == "sell"
                   and not o.get("margin")]
    check("سیگنال فروش + موجودی 0.2 BTC → سفارش sell",
          bool(sell_orders) and r6.get("executed") is True,
          str(r6.get("reason", ""))[:60])
    if sell_orders:
        check("مقدار فروش = موجودی کیف",
              abs(sell_orders[0]["amount"] - 0.2) < 1e-6,
              f"amt={sell_orders[0]['amount']}")

    print("۹ب) سیگنال فروش بدون موجودی → شورت خالی نمی‌رود (v9.1: تکراری/شورت واقعی نه)")
    wallets_nobtc = [{"currency": "usdt", "balance": "500", "_wtype": "spot"}]
    c7, e7 = mk_engine(fresh("w12"), wallets=wallets_nobtc, sig="short")
    e7.apply_wizard({"budget_amount": 1000, "permissions":
                     ["spot_buy", "spot_sell"], "market_pref": "USDT"})
    e7.cfg["auto_trade"] = True
    e7.cfg["dry_run"] = False
    rows7 = e7.scan_once()
    r7 = row_of(rows7)
    spot_sells = [o for o in c7.orders if o["type"] == "sell" and not o.get("margin")]
    # v9.1 واقعی: اسپات شورتِ خالی ممنوع — نه سفارش buy نه sell باید برود
    check("بدون موجودی + اسپات → هیچ سفارشی نمی‌رود",
          not spot_sells and r7.get("executed") is not True,
          str(r7.get("reason", ""))[:60])

    print("─" * 66)
    print("۱۰) last_cards بعد از اسکن")
    cards = e.state.get("last_cards") or {}
    check("last_cards با BTCUSDT پر شد", "BTCUSDT" in (cards or {}))
    if "BTCUSDT" in cards:
        check("last_cards سیگنال دارد",
              cards["BTCUSDT"].get("signal") in ("LONG", "SHORT", None))

    print("۱۱) خروج اسپات به dst درست")
    c8, e8 = mk_engine(fresh("w13"), sig="short")
    e8.apply_wizard({"budget_amount": 1000, "market_pref": "IRT"})
    e8.cfg["auto_trade"] = True
    e8.cfg["dry_run"] = False
    e8.cfg["mode"] = "spot"
    # پوزیشن LONG با ورود خیلی بالا؛ کندل نزولی → قیمت زیر استاپ → خروج
    e8.state["open"]["APXTEST1"] = {
        "symbol": "BTCUSDT", "market": "BTCIRT", "signal": "LONG",
        "price": 10**11, "amount": 0.01, "value": 10**9,
        "dry_run": False, "t": time.time()}
    acts = e8.manage_positions()
    exit_orders = [o for o in c8.orders if o["execution"] == "market"]
    if exit_orders:
        check("خروج market با dst=rls (بازار IRT)",
              exit_orders[0]["dst"] == "rls", f"dst={exit_orders[0]['dst']}")
    else:
        check("خروج market با dst درست (سفارش رفت)", False, "سفارش خروج نرفت")

    print("─" * 66)
    print("۱۲) place_manual — سقف فروش از موجودی")
    c9, e9 = mk_engine(fresh("w14"), wallets=wallets_btc)
    e9.cfg["dry_run"] = False
    e9.cfg["market_pref"] = "USDT"   # بازار USDT — قیمت mock موجود
    res = e9.place_manual("BTCUSDT", "sell", amount=999.0, mode="spot")
    sell_m = [o for o in c9.orders if o["type"] == "sell"]
    check("فروش دستی > موجودی → clamp به 0.2",
          res.get("ok") and sell_m and abs(sell_m[-1]["amount"] - 0.2) < 1e-6,
          f"amt={sell_m[-1]['amount'] if sell_m else '—'}")
    # واقعی: کیف را خالی کن و فروش بدون موجودی را بزن — باید رد شود
    c9.wallets_data = [w for w in c9.wallets_data
                       if w["currency"] != "btc"]
    e9._wallets_cache = None
    e9._wallets_ts = 0
    res3 = e9.place_manual("BTCUSDT", "sell", amount=0.5, mode="spot")
    check("کیف BTC خالی → فروش دستی رد",
          res3.get("ok") is False and "موجودی" in str(res3.get("err", "")),
          str(res3.get("err", ""))[:60])

    print("─" * 66)
    print("۱۳) dry-run پیش‌فرض روشن")
    c10, e10 = mk_engine(fresh("w15"))
    check("dry_run پیش‌فرض True", e10.cfg["dry_run"] is True)
    check("auto_trade پیش‌فرض False", e10.cfg["auto_trade"] is False)

    print("─" * 66)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
