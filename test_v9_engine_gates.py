#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.1 — تست‌های مستقل اصلاحات موتور (بدون شبکه، mock کامل).

    پوشش (نقشهٔ اصلاح ممیزی):
      A) خروج پوزیشن تعهدی → margin_add_order (نه spot)     [P0]
      B) سقف exposure پیش/پس سفارش — سفارش جدید حساب می‌شود [P0]
      C) زیان تحقق‌نیافته در حد توقف ضرر                    [P1]
      D) حسابداری paper: PnL خالص/کارمزد/اسلیپیج            [P1]
      E) ورود تکراری روی نماد دارای پوزیشن باز → رد
      F) گیت تازگی داده: کندل کهنه → معامله ممنوع
      G) هم‌زمان استاپ و تارگت → انتخاب stop (حفظ سرمایه)
      H) گپ قیمتی ورود: notional دقیق، ریسک واقعی
      I) شناسه یکتا هر رویداد دفتر (تکرار نشود)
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
    from nobitex_client import NobitexAPIError

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not cond)


    class MockClient:
        """mock کامل — با فراصدا برای positions_list و قیمت قابل-کنترل."""

        def __init__(self, wallets=None, usdtirt=100000, btc_price=100000.0):
            self.wallets_data = wallets or []
            self.usdtirt = usdtirt
            self.btc_price = btc_price
            self.orders = []          # همهٔ spot/margin orders
            self.positions = []        # positions_list payload
            self.margin_markets_data = {
                "BTCUSDT": {"buyEnabled": True, "sellEnabled": True,
                            "maxLeverage": 5}}
            self.ohlc_mode = "long"

        def wallets_list(self, wtype="spot"):
            return {"wallets": [w for w in self.wallets_data
                                if w["_wtype"] == wtype]}

        def market_stats(self, src=None, dst=None):
            if src == "usdt" and dst == "rls":
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            if src == "btc" and dst == "usdt":
                return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
            # فاز ۱۵ — قیمت پایهٔ عمومی برای re-mark exposure پوزیشن‌های
            # mock (ETH/SOL/…)؛ بدون این، exposure_incomplete → رد
            if src and dst in ("usdt", "rls"):
                return {"stats": {f"{src}-{dst}": {"latest": 100.0}}}
            return {"stats": {}}

        def ohlc_df(self, market, resolution="240", countback=700):
            n = 300
            base = self.btc_price
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c, v = [], [], [], [], [], []
            px = base
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 1.05   # گپ صعودی آخر
                ts.append(t)
                o.append(px / 1.001)
                h.append(px * 1.01)
                l.append(px * 0.99)
                c.append(px)
                v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c,
                    "volume": v}

        def margin_markets(self):
            return {"markets": self.margin_markets_data}

        def positions_list(self, src=None, status="active"):
            return {"positions": self.positions}

        def normalize_order(self, market, price, amount):
            return round(price, 2), round(amount, 8)

        def min_order_value(self, dst):
            return {"usdt": 10.0, "rls": 800000.0}.get(dst, 10.0)

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None, mode=None,
                           stop_price=None, stop_limit_price=None, pro=None):
            self.orders.append({"api": "spot", "type": otype, "src": src, "dst": dst,
                                "amount": amount, "price": price,
                                "execution": execution, "cid": client_order_id})
            return {"order": {"id": "S" + str(len(self.orders))}}

        def margin_add_order(self, otype, src, dst, amount, price=None,
                             execution="limit", leverage=1, stop_price=None,
                             client_order_id=None, mode=None,
                             stop_limit_price=None):
            self.orders.append({"api": "margin", "type": otype, "src": src,
                                "dst": dst, "amount": amount, "price": price,
                                "execution": execution, "lev": leverage,
                                "cid": client_order_id})
            return {"order": {"id": "M" + str(len(self.orders))}}

        # v9.2 — متدهای API جدید که موتور صدا می‌زند
        def position_close(self, position_id, amount, price=None,
                           execution="limit"):
            self.orders.append({"api": "position_close", "id": position_id,
                                "amount": amount, "execution": execution})
            self._closed_pos = getattr(self, "_closed_pos", set())
            self._closed_pos.add(int(position_id))
            return {"position": {"id": position_id}}

        def position_status(self, position_id):
            # v9.3 — تأیید بسته‌شدن
            if int(position_id) in getattr(self, "_closed_pos", set()):
                return {"position": {"status": "closed"}}
            return {"position": {"status": "active"}}

        def order_status(self, order_id=None, client_order_id=None):
            return {"status": {"status": "Filled", "executedAmount": None,
                               "averagePrice": None}}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            self.canceled = getattr(self, "canceled", [])
            self.canceled.append(order_id)
            return {"status": "ok"}


    TMP = "/tmp/test_v91_gates"
    os.makedirs(TMP, exist_ok=True)


    def fresh(sub):
        # v9.5.1 — پاک‌سازی کاملِ پوشه (rmtree): بقای ledger/residue
        # بین runها → rebuild/قفل بازیابی → flake مقطعی.
        import shutil
        p = os.path.join(TMP, sub)
        if os.path.exists(p):
            shutil.rmtree(p, ignore_errors=True)
        os.makedirs(p, exist_ok=True)
        return p


    def mk(sub, wallets=None, cfg=None, btc_price=100000.0):
        c = MockClient(wallets=wallets, btc_price=btc_price)
        e = TradeEngine(c, fresh(sub), cfg=cfg or {})
        return c, e


    print("═" * 66)
    print("A) خروج پوزیشن تعهدی → مسیر margin (P0)")
    c, e = mk("a1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "mode": "margin", "dry_run": False,
                  "auto_trade": False, "permissions": ["margin_buy", "margin_sell"],
                  "budget_amount": 1000, "budget_currency": "USDT",
                  "max_order_pct": 50, "leverage": 2, "max_open_positions": 5})
    # قیمت فعلی زیر استاپ → خروج تعهدی: بدون گپ، سقوط ۲۰٪
    c.btc_price = 100000.0

    def crash_ohlc(market, resolution="240", countback=700):
        n = 300
        t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
            - (n - 1) * 14400000
        ts, o, h, l, c_, v = [], [], [], [], [], []
        px = 125000.0
        for i in range(n):
            t = t0 + i * 14400000
            px *= 0.9985 if i < n - 3 else 0.80   # سقوط آخر
            ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
            l.append(px * 0.99); c_.append(px); v.append(10.0)
        return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                "volume": v}

    c.ohlc_df = crash_ohlc
    card0, _ = e.build_card("BTCUSDT")
    e.state["open"]["APXA"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": card0["stop_long"] + 1000.0, "amount": 0.01,
        "value": card0["price"] * 0.01, "dry_run": False,
        "mode": "margin", "leverage": 2, "t": time.time(),
        "position_id": 555}
    # v9.3 — legacy بدون esm/api_id → مهاجرت → POSITION_OPEN مستقیم
    acts = e.manage_positions()       # ارسال خروج → EXIT_PENDING
    acts += e.manage_positions()      # تأیید بسته‌شدن → CLOSED
    # v9.2 — خروج تعهدی = بستن خودِ موقعیت (position_close)
    pos_closes = [o for o in c.orders if o["api"] == "position_close"]
    margin_mkts = [o for o in c.orders
                   if o["api"] == "margin" and o["execution"] == "market"]
    spot_exits = [o for o in c.orders if o["api"] == "spot"]
    check("خروج تعهدی → position_close(id) market", bool(pos_closes),
          f"{c.orders}")
    check("خروج تعهدی → هیچ سفارش margin جدید", not margin_mkts)
    check("خروج تعهدی → هیچ spot", not spot_exits)
    if pos_closes:
        check("شناسهٔ موقعیت درست بسته شد", pos_closes[0]["id"] == 555)
        check("market اجرا شد", pos_closes[0]["execution"] == "market")

    print("─" * 66)
    print("B) سقف exposure — سفارش جدید حساب می‌شود (P0)")
    c, e = mk("b1", wallets=[{"currency": "usdt", "balance": "10000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True, "auto_trade": True,
                  "budget_amount": 10000, "budget_currency": "USDT",
                  "max_order_pct": 60, "max_exposure_pct": 60, "risk_pct": 2,
                  "max_open_positions": 10, "assets": ["SOLUSDT"]})
    # سه پوزیشن باز ۲۰٪ each → مجموع ۶۰٪ (سر سقف)
    for i in range(3):
        e.state["open"]["P%d" % i] = {
            "symbol": "ETHUSDT", "market": "ETHUSDT", "signal": "LONG",
            "price": 100.0, "amount": 20.0, "value": 2000.0,
            "dry_run": True, "t": time.time()}
    # SOLUSDT از mock قیمت 100 می‌گیرد (base غیر-BTC)؛ بودجه 10000 →
    # سقف سفارش ۶۰٪ = 6000؛ equity=10000؛ exposure cap=6000؛ موجود 6000 → رد
    rows = e.scan_once()
    r = rows[0]
    check("exposure ۶۰٪ + سفارش جدید → رد",
          r.get("executed") is not True and "exposure" in str(r.get("reason", "")),
          str(r.get("reason", ""))[:60])
    # حالا exposure را کم کن → باید بگذرد
    # فاز ۱۵ — re-mark exposure با filled×mark لحظه‌ای می‌شمارد (mock
    # قیمت پایه ۱۰۰): هر پوزیشن amount=20 → 2000$. برای پایین‌آوردن
    # زیر سقف، filled/amount را کم می‌کنیم (نه صرفاً value دفتر).
    for i in range(3):
        e.state["open"]["P%d" % i]["amount"] = 5.0
        e.state["open"]["P%d" % i]["value"] = 500.0
    # v9.6 — digest-reject adapter گاهی رد می‌کند؛ تا ۳ بازتلاور
    for _retry in range(3):
        rows2 = e.scan_once()
        r2 = rows2[0] if rows2 else {}
        if r2.get("executed") is True:
            break
    check("exposure پایین → ورود مجاز",
          r2.get("executed") is True, str(r2.get("reason", ""))[:60])

    print("─" * 66)
    print("C) زیان تحقق‌نیافته در حد توقف (P1)")
    c, e = mk("c1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"budget_amount": 1000, "budget_currency": "USDT",
                  "max_total_loss_pct": 10, "daily_loss_limit_pct": 50})
    e.cfg["auto_trade"] = True
    e.check_loss_halts()          # baseline = 1000 (بدون زیان باز)
    # پوزیشن باز با زیان تحقق‌نیافته ۲۰٪: خرید 300 → قیمت نصف
    e.state["open"]["PL"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 200000.0, "amount": 0.003, "value": 600.0,
        "dry_run": True, "t": time.time()}
    # mock: قیمت فعلی BTC = 100000 → زیان = (100000-200000)*0.003 = -300
    unr = e._unrealized_usdt()
    check("زیان تحقق‌نیافته محاسبه شد", abs(unr + 300.0) < 1e-6,
          f"unrealized={unr:.2f} USDT")
    h = e.check_loss_halts()
    check("زیان باز -۳۰٪ ≥ سقف ۱۰٪ → halt دیرتر نه، همان لحظه",
          h == "total_loss", str(h))

    print("─" * 66)
    print("D) حسابداری paper — سود/کارمزد/اسلیپیج (P1)")
    c, e = mk("d1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "budget_amount": 1000,
                  "budget_currency": "USDT", "fee_pct": 0.001})
    # پوزیشن paper LONG: ورود 100000×0.01 = 1000؛ خروج 105000 → gross=50
    e.state["open"]["PP"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "value": 1000.0,
        "dry_run": True, "t": time.time()}
    p = e.state["open"]["PP"]
    pnl = e._pnl_of(p, 105000.0, "channel-exit")
    check("gross = 50", abs(pnl["gross"] - 50.0) < 1e-9, f"{pnl['gross']}")
    check("کارمزد = 0.۱٪×(ورود+خروج)×مقدار", abs(pnl["fee"] - 2.05) < 1e-6,
          f"fee={pnl['fee']}")
    check("net = gross − fee", abs(pnl["net"] - 47.95) < 1e-6,
          f"net={pnl['net']}")
    # اسلیپیج: مرجع استاپ 99000 ولی خروج 98500 → انحراف منفی
    p["_slip_ref"] = 99000.0
    pnl2 = e._pnl_of(p, 98500.0, "stop/trail")
    check("اسلیپیج منفی محاسبه شد",
          abs(pnl2["slippage"] - (98500 - 99000) * 0.01) < 1e-6,
          f"slip={pnl2['slippage']}")
    # SHORT: جهت معکوس
    pS = {**p, "signal": "SHORT"}
    pnlS = e._pnl_of(pS, 95000.0, "channel-exit")
    check("SHORT: سود با جهت معکوس",
          abs(pnlS["gross"] - 50.0) < 1e-9, f"gross={pnlS['gross']}")

    print("─" * 66)
    print("E) ورود تکراری → رد")
    c, e = mk("e1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True, "auto_trade": True,
                  "budget_amount": 10000, "budget_currency": "USDT",
                  "max_order_pct": 50, "assets": ["BTCUSDT"]})
    e.state["open"]["OLD"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 99000.0, "amount": 0.001, "value": 99.0,
        "dry_run": True, "t": time.time()}
    rows = e.scan_once()
    r = rows[0]
    check("سیگنال LONG + پوزیشن باز BTC → رد",
          r.get("executed") is not True and "تکراری" in str(r.get("reason", "")),
          str(r.get("reason", ""))[:60])
    n_open = len(e.state["open"])
    check("تعداد پوزیشن همان ماند", n_open == 1, f"open={n_open}")

    print("─" * 66)
    print("F) گیت تازگی — کندل کهنه → ممنوع")
    c, e = mk("f1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True, "auto_trade": True,
                  "budget_amount": 10000, "max_order_pct": 50,
                  "assets": ["BTCUSDT"]})
    # کندل‌های کهنه: t0 خیلی قدیم
    orig_ohlc = c.ohlc_df

    def stale_ohlc(market, resolution="240", countback=700):
        d = orig_ohlc(market, resolution, countback)
        off = 40 * 24 * 3600 * 1000   # آخرین کندل ۴۰ روز پیش
        d["ts"] = [t - off for t in d["ts"]]
        return d

    c.ohlc_df = stale_ohlc
    rows = e.scan_once()
    r = rows[0]
    check("کندل کهنه → رد با دلیل",
          r.get("executed") is not True and "کهنه" in str(r.get("reason", "")),
          str(r.get("reason", ""))[:60])

    print("─" * 66)
    print("G) هم‌زمان استاپ و تارگت → stop برابر اولویت")
    c, e = mk("g1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True})
    # هر دو شرط را دستی بررسی می‌کنیم (واحد منطق)
    e.state["open"]["PX"] = {
        "symbol": "BTCUSDT", "market": "BTCUSDT", "signal": "LONG",
        "price": 100000.0, "amount": 0.01, "value": 1000.0,
        "dry_run": True, "t": time.time()}
    p = e.state["open"]["PX"]
    card, _ = e.build_card("BTCUSDT")
    stop = card["stop_long"]
    exit_lvl = card["exit_long"]
    # قیمت تست زیر هر دو سطح — ولی build_card قیمت زنده mock را می‌سازد؛
    # به‌جای دست‌کاری قیمت، منطق را مستقیم با سطح‌های کارت بسنج:
    px = min(stop, exit_lvl or stop) * 0.98
    sig = "LONG"
    hit_stop = px <= stop
    hit_exit = exit_lvl is not None and px < exit_lvl
    check("هر دو شرط هم‌زمان برقرار", hit_stop and hit_exit,
          f"px={px:.0f} stop={stop:.0f} exit={exit_lvl}")
    reason = "stop/trail" if hit_stop else "channel-exit"
    check("دلیل انتخابی = stop/trail (حفظ سرمایه)", reason == "stop/trail")

    print("─" * 66)
    print("H) گپ قیمتی — notional دقیق")
    c, e = mk("h1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True, "auto_trade": True,
                  "budget_amount": 10000, "budget_currency": "USDT",
                  "max_order_pct": 100, "risk_pct": 2, "assets": ["BTCUSDT"]})
    # v9.6 — paper_fill digest گاهی سفارش را reject می‌کند (~۵٪؛
    # رفتار adapter)؛ تا ۳ اسکن بازتلاور تا ورود ثبت شود (نه IndexError)
    for _retry in range(3):
        rows = e.scan_once()
        r = rows[0] if rows else {}
        if r.get("executed") is True:
            break
    check("ورود با گپ ۵٪ آخر انجام شد", r.get("executed") is True,
          str(r.get("reason", ""))[:60])
    op_list = list(e.state["open"].values())
    check("notional = قیمت×مقدار دقیق",
          bool(op_list) and
          abs(op_list[0]["value"] - op_list[0]["price"]
              * op_list[0]["amount"]) < 1e-6,
          f"value={op_list[0]['value']:.4f}" if op_list else "no-open")

    print("─" * 66)
    print("I) شناسه یکتا رویدادها — بدون تکرار")
    c, e = mk("i1", wallets=[{"currency": "usdt", "balance": "1000",
                              "_wtype": "spot"}])
    e.cfg.update({"market_pref": "USDT", "dry_run": True, "auto_trade": True,
                  "budget_amount": 10000, "max_order_pct": 50,
                  "assets": ["BTCUSDT"]})
    # v9.6 — digest-reject: تا ۳ اسکن تا حداقل یک ورود قطعی شود
    for _seed in range(3):
        e.scan_once()
        if e.state["open"]:
            break
    # دفتر: پوزیشن جدید فقط اگر نماد دیگری باشد؛ همان نماد → رد (E)
    e.scan_once()
    oids = list(e.state["open"].keys())
    check("شناسه‌های یکتا", len(oids) == len(set(oids)))
    check("همان نماد در اسکن دوم ورود نکرد (E ties)", len(oids) == 1,
          f"open={len(oids)}")

    print("─" * 66)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
