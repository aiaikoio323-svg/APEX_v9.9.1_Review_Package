#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase13 — Regression: سیم‌کشی ترید خودکار زنده.

    آفلاین — mock قطعی. پاسخ order_status mock به شکل واقعیِ
    راستی‌آزمایی‌شدهٔ زندهٔ فاز ۱۲: {order: {...}, status: "ok"}.
    پوشش:
      A) cfg موتور پایش زنده — شورت naked غیرممکن، سقف ۱ پوزیشن
      B) سایزینگ با equity واقعی کوچک (~2.7$) — گیت حداقل بازار صادقانه
      C) اجرای end-to-end LONG (real mode با mock) + ژورنال + استاپ
      D) راه‌اندازی مجدد موتور — پوزیشن باقی + گیت تکراری
      E) SHORT اسپات بدون موجودی → رد صادقانه؛ با موجودی → فروش کل
      F) سقف پوزیشن باز = ۱ → سیگنال نماد دوم رد
      G) سیم‌کشی اسکریپت پایش — state ماندگار، پنجرهٔ env، خلاصهٔ JSON
    """
    import os
    import sys
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    # v9.4 Phase22 — زمان-مستقل‌سازی: گیت بازار تهران روی «باز» قفل
    # می‌شود تا تست در پنجشنبه/جمعه هم همان نتیجه را بدهد (بازتولید:
    # پنجشنبه ۲۰۲۶-۱۱-۲۶ → ۵ شکست بدون هیچ تغییری در کد).
    from test_common_v94 import patch_tehran_open
    patch_tehran_open()

    TMP = "/tmp/phase13_suite"
    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MC:
        """mock کلاینت با پاسخ‌های شکل واقعی (فاز ۱۲)."""

        def __init__(self, usdt="5000.0", extra=None):
            self.wallets_data = [{"currency": "usdt", "balance": usdt,
                                  "activeBalance": usdt,
                                  "_wtype": "spot"}]
            for e in (extra or []):
                self.wallets_data.append(e)
            self.usdtirt = 1050000.0
            self.btc_price = 61200.0
            self.orders = []
            self._n = 700

        def wallets_list(self, wtype="spot"):
            # موتور کیف‌ها را spot و margin جدا می‌پرسد (فاز۱۳ واقعیت:
            # margin خالی — کلید مجوز انتقال ندارد)
            if wtype == "margin":
                return {"wallets": []}
            return {"wallets": self.wallets_data}

        def options(self):
            # عین مقدار زندهٔ /v2/options (فاز۱۳): minOrders usdt=0.5،
            # rls=500000 — fallback ۱۱ تتر مستندات قدیمی است و زنده
            # نمی‌آید
            return {"nobitex": {"minOrders": {"usdt": "0.5",
                                              "rls": "500000",
                                              "2": "500000",
                                              "13": "0.5"}}}

        def min_order_value(self, dst_currency):
            if dst_currency == "rls":
                return 500000.0
            return 0.5

        def normalize_order(self, market, price, amount):
            # گرد سادهٔ قطعی (mock) — قیمت ۴ رقم اعشار، مقدار ۸ رقم پایین
            p = float(price)
            a = float(amount)
            step_p = 10 ** -4
            p = round(round(p / step_p) * step_p, 4)
            step_a = 10 ** -8
            a = float(int(a / step_a) * step_a)
            return p, a

        def market_stats(self, src=None, dst=None):
            if src == "usdt" and dst == "rls":
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            if src == "btc" and dst == "usdt":
                # قیمت زنده = آخرین کندل (هماهنگ با ohlc؛ در واقعیت
                # stats و کندل هم‌قیمت‌اند — وگرنه unrealized کاذب)
                return {"stats": {"btc-usdt": {"latest":
                        getattr(self, "fill_px", self.btc_price)}}}
            if src == "btc" and dst == "rls":
                return {"stats": {"btc-rls": {"latest":
                        getattr(self, "fill_px", self.btc_price) *
                        self.usdtirt}}}
            return {"stats": {}}

        def ohlc_df(self, market, resolution="240", countback=700):
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = self.btc_price
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 1.05
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            # قیمت پرشدن = آخرین کندل بازار (وگرنه mark-to-market
            # ضرر کاذب روزانه → halt — artifact تست، نه موتور)
            self.fill_px = px
            return {"ts": ts, "open": o, "high": h, "low": l,
                    "close": c_, "volume": v}

        def margin_markets(self):
            return {"markets": {"BTCUSDT": {"buyEnabled": True,
                                            "sellEnabled": True,
                                            "maxLeverage": 10}}}

        def spot_add_order(self, otype, src, dst, amount, price=None,
                           execution="limit", client_order_id=None,
                           mode=None, stop_price=None,
                           stop_limit_price=None, pro=None):
            oid = self._n + 1
            self._n += 1
            self.orders.append({"id": oid, "type": otype,
                                "srcCurrency": src, "dstCurrency": dst,
                                "amount": str(amount),
                                "execution": execution,
                                "clientOrderId": client_order_id,
                                "stopPrice": stop_price})
            # شکل واقعی زندهٔ فاز ۱۲ — پرشدگی در قیمت بازار فعلی
            return {"order": {"id": oid, "status": "Done",
                              "matchedAmount": str(amount),
                              "unmatchedAmount": "0",
                              "averagePrice": getattr(self, "fill_px",
                                                      self.btc_price),
                              "partial": False},
                    "status": "ok"}

        def order_status(self, order_id=None, client_order_id=None):
            for o in self.orders:
                if order_id is not None and o["id"] == order_id:
                    return {"order": dict(o, status="Done",
                                          matchedAmount=o["amount"],
                                          averagePrice=self.btc_price,
                                          partial=False), "status": "ok"}
            return {"order": {"status": "Done"}, "status": "ok"}

        def positions_list(self, src=None, status="active"):
            return {"positions": []}

        def position_status(self, position_id):
            return {"position": {"status": "active", "openAmount": "0.01"},
                    "status": "ok"}

        def position_close(self, pid, amount, execution="market", **kw):
            return {"position": {"id": pid, "status": "closed"},
                    "status": "ok"}


    def fresh(sub):
        p = os.path.join(TMP, sub)
        os.makedirs(p, exist_ok=True)
        # v9.5.1 — پاک‌سازی کاملِ پوشه (rmtree): بقای residue بین
        # runها → rebuild/قفل بازیابی → flake مقطعی.
        import shutil
        if os.path.exists(p):
            shutil.rmtree(p, ignore_errors=True)
        os.makedirs(p, exist_ok=True)
        return p


    WATCHER_CFG = {
        "assets": ["BTCUSDT", "ETHUSDT", "TRXUSDT"],
        "dry_run": False, "auto_trade": True,
        "market_pref": "USDT", "mode": "spot",
        "permissions": ["spot_buy", "spot_sell"],
        "risk_pct": 2.0, "max_open_positions": 1,
        "budget_mode": "all", "max_fresh_h": 24.0}


    def journal_events(state_dir):
        p = os.path.join(state_dir, "engine_journal.jsonl")
        if not os.path.exists(p):
            return []
        out = []
        for line in open(p):
            line = line.strip()
            if line:
                try:
                    out.append(__import__("json").loads(line))
                except Exception:
                    pass
        return out


    print("═" * 66)
    print("Phase13-A — cfg موتور پایش زنده")

    c = MC(usdt="2.0726243324",
           extra=[{"currency": "btc", "balance": "0.0000088449",
                   "activeBalance": "0.0000088449"}])
    e = TradeEngine(c, fresh("a"), cfg=dict(WATCHER_CFG))
    check("mode=spot → SHORT نقش مجوزش spot_sell است (بدون شورت naked)",
          e._perm_ok("SHORT") and "margin_sell" not in
          set(WATCHER_CFG["permissions"]))
    check("budget_mode=all → بودجه از کیف واقعی (~2.75$ شامل btc)",
          2.5 < e.budget_usdt() < 3.0, f"{e.budget_usdt():.4f}")
    check("سقف پوزیشن باز = ۱", e.cfg["max_open_positions"] == 1)

    print("Phase13-B — سایزینگ equity واقعی کوچک")
    card, fr = e.build_card("BTCUSDT")
    nb = e._symbol_nobitex("BTCUSDT")
    order = e.compute_order(card, nb, "LONG")
    if order.get("size_ok"):
        check("سفارش در گیت سایز: ≥ حداقل زندهٔ بازار (0.5$) و ≤ بودجه",
              order["notional"] >= 0.5 and
              order["notional"] <= e.budget_usdt() + 1e-9,
              f"notional={order['notional']:.4f} "
              f"budget={e.budget_usdt():.4f}")
    else:
        check("سفارش رد صادقانه (گیت سایز) — بدون crash",
              bool(order.get("reason")), order.get("reason", "")[:60])

    print("Phase13-C — اجرای end-to-end LONG (real mode با mock)")
    c2 = MC()                      # 5000 USDT — عبور از گیت‌ها
    e2 = TradeEngine(c2, fresh("c"), cfg=dict(WATCHER_CFG))
    rows = e2.scan_once()
    tr = [r for r in rows if r.get("executed")]
    check("سیگنال LONG فعال → سفارش واقعی (mock) ثبت شد",
          len(tr) == 1 and tr[0]["executed"] is True,
          str({k: tr[0].get(k) for k in ("symbol", "signal")}) if tr
          else str(rows)[:120])
    check("سفارش در کلاینت با clientOrderId=APX*",
          len(c2.orders) == 1 and
          (c2.orders[0]["clientOrderId"] or "").startswith("APX"),
          str(c2.orders[0]["clientOrderId"]) if c2.orders else "—")
    evs = e2.store.events(kind="order_submitted")
    check("ledger: order_submitted با origin=auto ثبت شد",
          len(evs) >= 1 and
          any(e["payload"].get("origin") == "auto" for e in evs),
          f"n={len(evs)}")
    op = list((e2.state.get("open") or {}).values())
    check("state: پوزیشن باز با stop_px ثبت شد",
          len(op) == 1 and op[0].get("stop_px"),
          f"stop={op[0].get('stop_px')}" if op else "—")

    print("Phase13-D — راه‌اندازی مجدد (پوزیشن باقی؛ قفل بازیابی R1)")
    e3 = TradeEngine(c2, e2.state_dir, cfg=dict(WATCHER_CFG))
    rows3 = e3.scan_once()
    same = [r for r in rows3 if r["symbol"] == "BTCUSDT" and
            r.get("position_open")]
    check("بازآفرینی موتور → پوزیشن دیده می‌شود (state ماندگار)",
          len(same) == 1)
    rec = dict(e3.state.get("recovery") or {})
    dup = [r for r in rows3 if r.get("reason")]
    no_second_order = len(c2.orders) == 1
    check("R1: restart با پوزیشن باز → هیچ سفارش دوم ثبت نمی‌شود "
          "(gate تکراری/بازیابی)",
          no_second_order and
          (dup or rec),   # v9.7: قفل lease ماندگار هم «مسدود» است
          f"reason={dup[0].get('reason', '')[:50] if dup else '—'} "
          f"orders={len(c2.orders)} recovery={sorted(rec)}")

    print("Phase13-E — SHORT اسپات: بدون/با موجودی")
    c4 = MC()
    e4 = TradeEngine(c4, fresh("e"), cfg=dict(WATCHER_CFG))
    fake_card = dict(card)
    fake_card["bear_regime"] = True
    fake_card["trigger_short"] = card["price"] * 1.01   # فعال
    r4 = e4._execute_signal_inner("BTCUSDT", fake_card, nb, "SHORT")
    check("SHORT اسپات بدون موجودی → رد صادقانه (نه شورت naked)",
          r4.get("executed") is False and
          "موجودی" in (r4.get("reason") or ""), r4.get("reason", "")[:70])
    c5 = MC(extra=[{"currency": "btc", "balance": "0.0000088449",
                    "activeBalance": "0.0000088449"}])
    e5 = TradeEngine(c5, fresh("e2"), cfg=dict(WATCHER_CFG))
    r5 = e5._execute_signal_inner("BTCUSDT", fake_card, nb, "SHORT")
    sells = [o for o in c5.orders if o["type"] == "sell"]
    check("SHORT با موجودی → فروش کل موجودی واقعی",
          r5.get("executed") is True and len(sells) == 1 and
          abs(float(sells[0]["amount"]) - 8.8449e-06) < 1e-8,
          str(sells[0]["amount"]) if sells else str(r5)[:90])

    print("Phase13-F — سقف پوزیشن باز = ۱")
    c6 = MC()
    e6 = TradeEngine(c6, fresh("f"), cfg=dict(WATCHER_CFG))
    rows6 = e6.scan_once()
    first_exec = any(r.get("executed") for r in rows6)
    c6.wallets_data.append({"currency": "eth", "balance": "0.1",
                            "activeBalance": "0.1"})
    # نماد دوم سیگنال بدهد — سقف ۱ باید رد کند (اگر اولی باز ماند)
    op6 = e6.state.get("open") or {}
    if first_exec and op6:
        e6.state["open"]["zzz"] = dict(list(op6.values())[0],
                                       symbol="ZZZUSDT")
        r6 = e6._execute_signal_inner("ETHUSDT", card,
                                      e6._symbol_nobitex("ETHUSDT"),
                                      "LONG")
        check("سیگنال نماد دوم با سقف ۱ رد شد",
              r6.get("executed") is False and
              "سقف" in (r6.get("reason") or ""), r6.get("reason", "")[:60])
    else:
        check("سیگنال اول اجرا نشد — سناریوی سقف قابل اجرا نبود",
              False, str(rows6)[:120])

    print("Phase13-G — سیم‌کشی اسکریپت پایش (از هر جا)")
    WS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "phase13_watch_and_trade.py")
    if os.path.exists(WS):
        src = open(WS, encoding="utf-8").read()
        check("state ماندگار (work_v94، نه /tmp)",
              "work_v94/phase13_live_state" in src and
              "/tmp/phase13_live_state" not in src)
        check("پنجرهٔ پایش با env قابل‌تنظیم",
              "PHASE13_WATCH_MIN" in src and "PHASE13_MANAGE_MIN" in src)
        check("خلاصهٔ JSON هر اسکن نوشته می‌شود",
              "watch_summary.json" in src and "write_summary" in src)
        check("موتور پایش فقط-با-سیگنال (dry_run=False ولی auto=True)",
              '"dry_run": False' in src and '"auto_trade": True' in src and
              '"permissions": ["spot_buy", "spot_sell"]' in src)
    else:
        check("اسکریپت پایش کنار suite موجود است", False, WS)

    # اجرای واقعی اسکریپت با پنجرهٔ صفر → خلاصهٔ بدون-ترید (فقط sandbox)
    # summary به مسیر جدای تست — summary پایش زنده بازنویسی نشود (فاز ۱۳-E)
    SECRETS = "/home/z/my-project/work_v94/secrets/nobitex.env"
    if os.path.exists(SECRETS) and os.path.exists(WS):
        import subprocess
        sj = os.path.join(TMP, "watch_summary_test.json")
        # فاز ۱۵ (P0-7) — دروازهٔ live: APEX_LIVE_ENABLED=1 + تأیید y
        # باید از خود تست تأمین شود؛ پنجرهٔ ۰ یعنی بدون سیگنال/سفارش.
        env2 = dict(os.environ, PHASE13_WATCH_MIN="0",
                    PHASE13_SUMMARY=sj, APEX_LIVE_ENABLED="1")
        p2 = subprocess.run([sys.executable, WS], env=env2, input="y\n",
                            capture_output=True, text=True, timeout=180)
        j2 = {}
        if os.path.exists(sj):
            j2 = __import__("json").load(open(sj))
        check("اجرای اسکریپت (پنجرهٔ ۰) → خروجی تمیز + خلاصهٔ JSON مجزا",
              p2.returncode == 0 and j2.get("result") == "no_signal" and
              "watching" in j2, f"rc={p2.returncode} summary={str(j2)[:80]}")
        # فاز ۱۵ — دروازه: بدون APEX_LIVE_ENABLED → خروج 2 قبل از اتصال
        # v9.6: env پدر (run_regression) ممکن است APEX_LIVE_ENABLED=1
        # داشته باشد — این تست هدفش «غیاب env» است → صریحاً حذف
        env3 = dict(os.environ, PHASE13_WATCH_MIN="0")
        env3.pop("APEX_LIVE_ENABLED", None)
        p3 = subprocess.run([sys.executable, WS],
                            env=env3,
                            capture_output=True, text=True, timeout=60)
        check("دروازهٔ live: بدون env → خروج 2 (هیچ سفارشی نمی‌رود)",
              p3.returncode == 2, f"rc={p3.returncode}")
    else:
        check("اجرای اسکریپت زنده فقط در sandbox — skip",
              True, "بدون secrets در ZIP")

    print("═" * 66)

    # ── فاز ۱۳-D′ (۲۰۲۶-۱۱-۲۴) — payloadهای واقعیِ ضبط‌شده از پروب زنده
    # (pid=124117450 / order=7253188169)؛ کلید با کلاترال واقعی کاربر
    from services import exchange_adaptor as AD13

    # P2 واقعی: openAmount/amount/closedAmount همگی null؛ مقدار باز
    # واقعی delegatedAmount است؛ status='Open' (نه 'active')
    _st_open = {"status": "ok", "position": {
        "id": 124117450, "status": "Open", "side": "buy", "leverage": 3,
        "delegatedAmount": "4.19454", "openAmount": None,
        "amount": None, "closedAmount": None,
        "collateral": "0.4299742575"}}
    _v_open = AD13.parse_position_status(_st_open)
    check("P2 زنده: openAmount=null → delegatedAmount مقدار باز",
          _v_open["state"] == AD13.POSITION_OPEN and
          abs(_v_open["open_amount"] - 4.19454) < 1e-9, str(_v_open))
    check("P1 زنده: کلید «position» موجود و پر",
          isinstance(_st_open.get("position"), dict))

    # P3 واقعی: بعد از close نصف → residual باز (status Open + مقدار کم)
    _st_half = {"status": "ok", "position": {
        "id": 124117450, "status": "Open", "delegatedAmount": "2.10454",
        "openAmount": None}}
    _v_half = AD13.parse_position_status(_st_half)
    check("P3 زنده: بعد از close نصف → residual باز ماند",
          _v_half["state"] == AD13.POSITION_OPEN and
          abs(_v_half["open_amount"] - 2.10454) < 1e-9, str(_v_half))
    _st_closed = {"status": "ok", "position": {
        "id": 124117450, "status": "Closed"}}
    check("P3 زنده: بعد از close کامل → CLOSED",
          AD13.parse_position_status(_st_closed)["state"] ==
          AD13.POSITION_CLOSED)

    # PO1 واقعی: پاسخ close فقط order.id دارد — نه pid
    _rc = {"status": "ok", "order": {
        "id": 7253188169, "type": "sell", "execution": "Market",
        "side": "close", "partial": False}}
    check("PO1 زنده: پاسخ close فقط order.id برمی‌گرداند (نه pid)",
          AD13.parse_position_id(_rc) == 7253188169 and
          "position" not in _rc)
    check("فرض PO1 در ENDPOINT_ASSUMPTIONS رد شد زنده (مستند)",
          "رد شد زنده" in AD13.ENDPOINT_ASSUMPTIONS["PO1"].get(
              "live_verified", ""))
    check("فرض P2 در ENDPOINT_ASSUMPTIONS mismatch زنده (مستند)",
          "mismatch واقعی" in AD13.ENDPOINT_ASSUMPTIONS["P2"].get(
              "live_verified", ""))
    check("fallback delegatedAmount در docstring parse_position_status",
          "delegatedAmount" in AD13.parse_position_status.__doc__)

    print("═" * 66)
    print(f"نتیجهٔ Phase13: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
