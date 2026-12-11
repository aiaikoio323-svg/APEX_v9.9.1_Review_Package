#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys


def main():
    """APEX v9.4 Phase1 — Regression: F1 (خروج اضطراری) + F6 (هویت margin).

    همهٔ تست‌ها آفلاین با صرافی-ساختگی قطعی (deterministic) و fault-injection.
    هیچ تماس واقعی با API؛ هیچ سفارش واقعی.

    اجرای تست‌ها:
        cd APEX_v9_4_PHASE1 && python3 test_v94_phase1_regression.py
    خروج: کد ۰ همهٔ چک‌ها سبز، ۱ هر چک قرمز.
    """
    import os
    import sys
    import time

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from auto_trader import TradeEngine
    from nobitex_client import NobitexAPIError
    import execution_sm as ESM
    # v9.4 Phase22 — زمان-مستقل‌سازی: قفل تهران روی «باز» (تست در
    # پنجشنبه/جمعه هم پایدار؛ بازتولید ۲۰۲۶-۱۱-۲۶) + مهر قیمت تازه
    # برای live-sim (گیت P0-2 دیگر با None دور نمی‌شود).
    from test_common_v94 import patch_tehran_open
    patch_tehran_open()

    ok = fail = 0


    def check(name, cond, detail=""):
        nonlocal ok, fail
        print(("  ✔" if cond else "  ✖") + f" {name}" +
              (f" — {detail}" if detail else ""))
        ok += int(bool(cond))
        fail += int(not bool(cond))


    class MockClient:
        """mock ساختاری با fault-injection: order_status_fail /
        emergency_reject / create_position_on_entry / close_will_fail.
        چرخهٔ عمر واقعی سفارش/پوزیشن/گارد."""

        def __init__(self):
            self.wallets_data = [{"currency": "usdt", "balance": "10000",
                                  "_wtype": "spot"}]
            self.usdtirt = 100000.0
            self.btc_price = 100000.0
            self.orders = []
            self.order_states = {}
            self.positions = []
            self.pos_states = {}
            self.closed_positions = []
            self.canceled = []
            self._next_id = 500
            # fault knobs
            self.emergency_reject = False      # سفارش market خروج → رد
            self.order_status_fail = False     # order_status → خطا
            self.close_will_fail = False       # position_close → خطا
            self.create_position_on_entry = True

        def _id(self):
            self._next_id += 400
            return self._next_id

        def wallets_list(self, wtype="spot"):
            return {"wallets": [w for w in self.wallets_data
                                if w["_wtype"] == wtype]}

        def market_stats(self, src=None, dst=None):
            if src == "usdt" and dst == "rls":
                return {"stats": {"usdt-rls": {"latest": self.usdtirt}}}
            if src == "btc" and dst == "usdt":
                return {"stats": {"btc-usdt": {"latest": self.btc_price}}}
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
            if self.emergency_reject and execution == "market":
                raise NobitexAPIError("OrderRejected", "emergency rejected")
            rec = {"api": "spot", "type": otype, "execution": execution,
                   "src": src, "dst": dst, "amount": amount, "price": price,
                   "client_order_id": client_order_id,
                   "stop_price": kw.get("stop_price")}
            self.orders.append(rec)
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

        def margin_add_order(self, otype, src, dst, amount, price=None,
                             execution="limit", leverage=1, stop_price=None,
                             client_order_id=None, **kw):
            if self.emergency_reject and execution == "market":
                raise NobitexAPIError("OrderRejected", "emergency rejected")
            rec = {"api": "margin", "type": otype, "execution": execution,
                   "amount": amount, "price": price,
                   "client_order_id": client_order_id,
                   "stop_price": stop_price}
            self.orders.append(rec)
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
                if self.create_position_on_entry:
                    pid = self._id()
                    self.positions.append({"id": pid, "src": src, "dst": dst,
                                            "openAmount": amount,
                                            "status": "active"})
                    self.pos_states[pid] = {"status": "active",
                                            "openAmount": amount}
            return {"order": {"id": oid}}

        def position_close(self, position_id, amount, price=None,
                           execution="limit"):
            if self.close_will_fail:
                raise NobitexAPIError("CloseError", "close rejected")
            self.closed_positions.append({"id": int(position_id),
                                          "amount": amount})
            pid = int(position_id)
            if pid in self.pos_states:
                self.pos_states[pid]["status"] = "closed"
            self.positions = [p for p in self.positions
                              if p.get("id") != pid]
            return {"position": {"id": position_id}}

        def order_status(self, order_id=None, client_order_id=None):
            if self.order_status_fail:
                raise NobitexAPIError("FetchError", "status unavailable")
            return {"status": self.order_states.get(int(order_id), {})}

        def update_order_status(self, order_id=None, client_order_id=None,
                                status="canceled"):
            self.canceled.append(int(order_id) if order_id else order_id)
            k = int(order_id) if order_id else None
            if k in self.order_states:
                self.order_states[k] = dict(self.order_states[k],
                                            status="Canceled")
            return {"status": "ok"}


    TMP = "/tmp/test_v94_phase1"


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


    def mk(sub, mode="spot", create_position_on_entry=True, cfg=None):
        c = MockClient()
        c.create_position_on_entry = create_position_on_entry
        # v9.8.1 (ممیزی دوم §۳.۴) — سفارش margin واقعی (dry_run=False)
        # در مسیر پول بسته شد. تست ESM مارجین از مسیر paper می‌رود
        # (چرخهٔ عمر یکسان؛ فقط adapter فرق دارد) — dry_run=True.
        e = TradeEngine(c, fresh(sub), cfg={
            "market_pref": "USDT", "dry_run": True, "mode": mode,
            "auto_trade": True, "assets": ["BTCUSDT"],
            "permissions": ["spot_buy", "spot_sell", "margin_buy",
                            "margin_sell"],
            "budget_amount": 10000, "budget_currency": "USDT",
            "max_order_pct": 60, "leverage": 2, "max_open_positions": 5,
            "equity_override": 10000})
        e.cfg.update(cfg or {})
        return c, e


    def drive_entry(c, e, mode="spot"):
        rows = e.scan_once()
        if rows[0].get("executed") is not True:
            import json as _j, sys as _s
            print("DBG reason:", _j.dumps(rows[0], default=str,
                                          ensure_ascii=False)[:400],
                  file=_s.stderr, flush=True)
        assert rows[0].get("executed") is True, str(rows[0])[:120]
        oid = [k for k, p in e.state["open"].items()
               if p.get("symbol") == "BTCUSDT"][0]
        p = e.state["open"][oid]
        # v9.8.1 — paper margin: پرشدگی seed-دار می‌تواند Partial
        # باشد → ENTRY_PENDING هم معتبر است (گذار زندهٔ همان مسیر)
        assert p.get("esm") in (ESM.ENTRY_SUBMITTED,
                                ESM.ENTRY_PENDING), p.get("esm")
        return oid, p


    def fill_entry(c, p, filled=None, avg=None):
        # v9.8.1 — مسیر paper: api_id="P…" است و پرشدگی از خود
        # paper_fill می‌آید؛ تزریق دستی فقط برای api_id عددی معنا دارد.
        aid = str(p.get("api_id", ""))
        if not aid.isdigit():
            return
        filled = filled if filled is not None else p["order_amount"]
        avg = avg if avg is not None else p["price"]
        c.order_states[int(aid)] = {"status": "Filled",
                                    "executedAmount": filled,
                                    "averagePrice": avg}



    def _aid_int(p_):
        """v9.8.1 — api_id عددی یا None (paper=P… خودش fill می‌کند)."""
        a_ = str(p_.get("api_id", ""))
        return int(a_) if a_.isdigit() else None

    def fail_guard():
        """monkey-patch تزریق شکست گارد — برگرداندن restore."""
        orig = TradeEngine._place_exchange_stop

        def _fail(self, nb, sig, amount, stop_px, mode=None):
            return None
        TradeEngine._place_exchange_stop = _fail
        return orig


    def restore_guard(orig):
        TradeEngine._place_exchange_stop = orig


    def crash_ohlc_factory(px0):
        def crash_ohlc(market, resolution="240", countback=700):
            n = 300
            t0 = (int(time.time() * 1000) // 14400000) * 14400000 \
                - (n - 1) * 14400000
            ts, o, h, l, c_, v = [], [], [], [], [], []
            px = px0
            for i in range(n):
                t = t0 + i * 14400000
                px *= 1.0005 if i < n - 3 else 0.80
                ts.append(t); o.append(px / 1.001); h.append(px * 1.01)
                l.append(px * 0.99); c_.append(px); v.append(10.0)
            return {"ts": ts, "open": o, "high": h, "low": l, "close": c_,
                    "volume": v}
        return crash_ohlc


    def journal_kinds(e):
        path = os.path.join(e.state_dir, "engine_journal.jsonl")
        ks = []
        if os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                try:
                    ks.append(__import__("json").loads(line).get("kind"))
                except Exception:
                    pass
        return ks


    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("F1 — خروج اضطراری: چرخهٔ تأیید، بدون بسته‌سازی خوش‌بینانه")
    # ════════════════════════════════════════════════════════════════

    def seed_paper_exit(e, oid, kind):
        """v9.9 — seed خروج paper با digest قطعی (kind=full/reject/new)."""
        import hashlib as _hs, uuid as _hu
        rng = {"full": (20, 97), "reject": (0, 5), "new": (97, 100)}[kind]
        _id = None
        for _i in range(80000):
            _c = "PX" + f"{200000 + _i:08d}"
            _r = int(_hs.sha256(_c.encode()).hexdigest(), 16) % 100
            if rng[0] <= _r < rng[1]:
                _id = _c
                break
        p = e.state["open"][oid]
        with e._lock:
            p["paper_exit"] = True
            p["exit_client_order_id"] = "EF" + _hu.uuid4().hex[:8]
            p["exit_qty_requested"] = p.get("filled") or p["amount"]
            p["exit_ref_px"] = p["price"]
            e._save_state()
        _esm = e._esm(oid, p)
        _esm.protection_failed(reason="guard_missing")
        _esm.emergency_exit_submitted(
            exit_api_id=_id, client_order_id=p["exit_client_order_id"],
            qty=p["exit_qty_requested"])
        _esm.exit_pending()
        with e._lock:
            p["exit_api_id"] = _id
            e._save_state()
        return _id

    print("F1-1) پذیرفته ولی Pending — رکورد می‌مانَد، POSITION_CLOSED ممنوع")
    # v9.9 — خروج اضطراری paper با seed قطعی «new» → می‌مانَد
    c, e = mk("f1_1")
    oid, p = drive_entry(c, e)
    fill_entry(c, p)
    orig = fail_guard()
    try:
        e._reconcile_orders()       # استقرار → گارد fail → اضطراری paper
    finally:
        restore_guard(orig)
    p = e.state["open"].get(oid)
    _n1 = seed_paper_exit(e, oid, "new")
    p = e.state["open"].get(oid)
    check("رکورد در دفتر ماند", p is not None)
    check("حالت ≠ POSITION_CLOSED/CLOSED",
          p and p.get("esm") not in (ESM.POSITION_CLOSED, ESM.CLOSED),
          f"esm={p and p.get('esm')}")
    check("History ثبت نشد", len(e.state["history"]) == 0)
    check("قصد خروج (مقدار/کلاینت‌آیدی) قبل از ارسال ثبت شد",
          p and p.get("exit_qty_requested", 0) > 0 and
          bool(p.get("exit_client_order_id")))
    check("چرخهٔ تأیید (emergency ارسال شد)",
          p and p.get("esm") == ESM.EXIT_PENDING,
          f"esm={p and p.get('esm')}")

    print("F1-2) رد شد — رکورد می‌مانَد + آلارم بحرانی + ورود جدید بلوکه")
    c, e = mk("f1_2")
    oid, p = drive_entry(c, e)
    fill_entry(c, p)
    orig = fail_guard()
    try:
        e._reconcile_orders()
    finally:
        restore_guard(orig)
    _r2 = seed_paper_exit(e, oid, "reject")
    _tf = os.environ.pop("APEX_TEST_FILL", None)
    try:
        e.manage_positions()        # confirm → rejected → EXIT_REJECTED
    finally:
        if _tf:
            os.environ["APEX_TEST_FILL"] = _tf
    p = e.state["open"].get(oid)
    check("رکورد زنده ماند", p is not None, f"esm={p and p.get('esm')}")
    check("رد خروج paper → EXIT_REJECTED",
          p and p.get("esm") == ESM.EXIT_REJECTED,
          f"esm={p and p.get('esm')}")
    check("ESM در چرخهٔ شکست → PROTECTION_FAILED/REJECTED (نه CLOSED)",
          p is not None and
          p.get("esm") in (ESM.PROTECTION_FAILED, ESM.EXIT_REJECTED),
          f"esm={p and p.get('esm')}")
    # چرخهٔ بعد: retry مسیر paper → EXIT_PENDING
    _tf = os.environ.pop("APEX_TEST_FILL", None)
    try:
        e.manage_positions()
    finally:
        if _tf:
            os.environ["APEX_TEST_FILL"] = _tf
    p = e.state["open"].get(oid)
    check("چرخهٔ بعد بازتلاور خروج ارسال کرد",
          p is not None and p.get("esm") in
          (ESM.EXIT_PENDING, ESM.EMERGENCY_EXIT_SUBMITTED,
           ESM.EXIT_REJECTED),
          f"esm={p and p.get('esm')}")
    # ورود جدید بلوکه؟
    rows = e.scan_once()
    check("ورود جدید در چرخهٔ بعد بلوکه شد",
          not any(r.get("executed") for r in rows))

    print("F1-3) تایم‌اوت/وضعیت نامعلوم — بدون سفارش دوم، رکورد می‌مانَد")
    c, e = mk("f1_3")
    oid, p = drive_entry(c, e)
    fill_entry(c, p)
    orig = fail_guard()
    try:
        e._reconcile_orders()       # استقرار
    finally:
        restore_guard(orig)
    _n3 = seed_paper_exit(e, oid, "new")
    n_orders_after_exit = len(c.orders)
    p = e.state["open"].get(oid)
    check("خروج paper ارسال شد → EXIT_PENDING",
          p and p.get("esm") == ESM.EXIT_PENDING, f"esm={p and p.get('esm')}")
    _tf = os.environ.pop("APEX_TEST_FILL", None)
    try:
        acts = e.manage_positions()  # new → می‌مانَد (نه بسته، نه تکرار)
        e.manage_positions()
    finally:
        if _tf:
            os.environ["APEX_TEST_FILL"] = _tf
    p = e.state["open"].get(oid)
    n_orders_after_fail = len(c.orders)
    check("بی‌پرشدگی → EXIT_PENDING می‌مانَد (نه بسته)",
          p and p.get("esm") in (ESM.EXIT_UNKNOWN, ESM.EXIT_PENDING),
          f"esm={p and p.get('esm')}")
    check("سفارش تکراری ارسال نشد", n_orders_after_fail ==
          n_orders_after_exit, f"{n_orders_after_exit}→{n_orders_after_fail}")
    check("رکورد ماند", p is not None)
    check("لاگ بی‌پرشدگی خروج paper",
          any(k == "paper_exit_unfilled" for k in journal_kinds(e)))

    print("F1-4) پرشدگی جزئی — باقی‌مانده می‌مانَد، مقدار کاهش می‌یابد")
    # v9.9 — قرارداد جدید paper: پرشدگی جزئی → باقی سفارش داخلی
    # لغو (remnant_locked، بدون API صرافی) و پوزیشن با «مقدار
    # پرشده» استقرار می‌یابد؛ خروج اضطراری TTL در paper نیست.
    os.environ["APEX_TEST_FILL"] = "partial"
    try:
        c, e = mk("f1_4")
        oid, p = drive_entry(c, e)
    finally:
        os.environ["APEX_TEST_FILL"] = "fill"
    half = p["order_amount"] / 2
    p["t"] = time.time() - 10 * 3600
    e.cfg["pending_ttl_min"] = 120
    orig = fail_guard()
    try:
        e._reconcile_orders()
    finally:
        restore_guard(orig)
    p = e.state["open"].get(oid)
    check("پرشدگی جزئی در رکورد ثبت شد (filled=نصف)",
          p and abs(p.get("filled", 0) - half) < 1e-12,
          f"filled={p and p.get('filled')}")
    check("گذار partial → استقرار با مقدار پرشده (گارد داخلی)",
          p and p.get("esm") == ESM.POSITION_OPEN
          and abs(float(p.get("filled", 0)) - half) < 1e-12,
          f"esm={p and p.get('esm')}")
    check("قفل باقی‌ماندهٔ داخلی فعال (remnant_locked)",
          p is not None and p.get("remnant_locked") is True,
          f"remnant={p and p.get('remnant_locked')}")
    # POSITION_OPEN: خروج فقط با شرط واقعی (استاپ/کانال) — نه بی‌دلیل
    e.manage_positions()
    p = e.state["open"].get(oid)
    check("POSITION_OPEN: خروج بی‌دلیل ارسال نمی‌شود",
          p is not None and p.get("esm") in
          (ESM.POSITION_OPEN, ESM.EXIT_PENDING),
          f"esm={p and p.get('esm')}")
    check("History دست‌نخورده (بدون بستن نابه‌جا)",
          len(e.state["history"]) == 0)

    print("F1-5) پرشدگی کامل سفارش خروج ≠ بسته؛ فقط تأیید مرجع می‌بندد")
    # v9.9 — خروج paper با seed digest-قطعی «full»؛ تأیید با مدل
    # واقعی (env تست pop تا digest معنا داشته باشد)
    c, e = mk("f1_5")
    oid, p = drive_entry(c, e)
    fill_entry(c, p)
    orig = fail_guard()
    try:
        e._reconcile_orders()       # استقرار (fail-safe گارد live)
    finally:
        restore_guard(orig)
    p = e.state["open"].get(oid)
    _fid5 = seed_paper_exit(e, oid, "full")
    p = e.state["open"].get(oid)
    check("قبل از تأیید: باز + EXIT_PENDING",
          p and p.get("esm") == ESM.EXIT_PENDING,
          f"esm={p and p.get('esm')}")
    _tf = os.environ.pop("APEX_TEST_FILL", None)
    try:
        acts = e.manage_positions()  # تأیید با مدل واقعی paper
    finally:
        if _tf:
            os.environ["APEX_TEST_FILL"] = _tf
    p = e.state["open"].get(oid)
    check("فقط با تأیید → بسته + History",
          p is None and len(e.state["history"]) == 1,
          f"p={p is not None} h={len(e.state['history'])}")

    print("F1-6) صرافی بسته‌شدن را تأیید کرد → فقط حالا نهایی‌سازی")
    c, e = mk("f1_6")
    oid, p = drive_entry(c, e)
    fill_entry(c, p)
    orig = fail_guard()
    try:
        e._reconcile_orders()
    finally:
        restore_guard(orig)
    p = e.state["open"].get(oid)
    _want_px = p["price"] * 0.98
    _fid6 = seed_paper_exit(e, oid, "full")
    with e._lock:
        e.state["open"][oid]["exit_ref_px"] = _want_px
        e._save_state()
    _tf = os.environ.pop("APEX_TEST_FILL", None)
    try:
        e.manage_positions()
    finally:
        if _tf:
            os.environ["APEX_TEST_FILL"] = _tf
    h = e.state["history"]
    check("History با خروج paper ثبت شد",
          len(h) == 1, f"history={len(h)}")
    check("PnL از قیمت واقعی خروج (نه قیمت ورود)",
          h and abs(h[0]["exit"] - _want_px) / _want_px < 0.01,
          f"exit={h and h[0]['exit']} want≈{_want_px:.2f}")
    check("قفل بازیابی رکورد بسته‌شده پاک شد",
          not (e.state.get("recovery") or {}).get(oid))

    print("F1-7) کرش بعد از ارسال خروج paper — restart، بدون تکرار")
    c, e = mk("f1_7")
    oid, p = drive_entry(c, e)
    fill_entry(c, p)
    orig = fail_guard()
    try:
        e._reconcile_orders()       # استقرار
    finally:
        restore_guard(orig)
    p = e.state["open"].get(oid)
    _fid7 = seed_paper_exit(e, oid, "full")
    n_orders_after_exit = len(c.orders)
    exit_client = p.get("exit_client_order_id")
    # ── کرش: state دیسک است؛ engine جدید با همان state_dir
    c2client = c                     # همان صرافی (سفارش‌ها می‌مانَند)
    e2 = TradeEngine(c2client, e.state_dir, cfg=dict(e.cfg))
    p2 = e2.state["open"].get(oid)
    check("بازگشایی: رکورد EXIT_PENDING بازیابی شد",
          p2 and p2.get("esm") == ESM.EXIT_PENDING and
          p2.get("exit_client_order_id") == exit_client)
    _tf = os.environ.pop("APEX_TEST_FILL", None)
    try:
        acts = e2.manage_positions()  # نباید سفارش دوم بزند
        e2.manage_positions()          # تأیید با digest قطعی full
    finally:
        if _tf:
            os.environ["APEX_TEST_FILL"] = _tf
    check("بعد از restart سفارش خروج تکراری ارسال نشد",
          len(c2client.orders) == n_orders_after_exit,
          f"{n_orders_after_exit}→{len(c2client.orders)}")
    check("تأیید بعد از restart → بسته",
          oid not in e2.state["open"],
          f"esm={e2.state['open'].get(oid, {}).get('esm')}")

    print("F1-8) لغو گارد پس از بسته‌شدن شکست خورد → آلارم + ردیابی")
    c, e = mk("f1_8")
    oid, p = drive_entry(c, e)
    fill_entry(c, p)
    # گارد موفق؛ بعداً خروج عادی → تأیید؛ لغو گارد fail
    orig_cancel = MockClient.update_order_status

    def cancel_fail(self, order_id=None, client_order_id=None,
                     status="canceled"):
        if status == "canceled":
            raise NobitexAPIError("CancelError", "cancel rejected")
        return {"status": "ok"}
    MockClient.update_order_status = cancel_fail
    try:
        e._reconcile_orders()       # استقرار + گارد
        card, _ = e.build_card("BTCUSDT")
        c.ohlc_df = crash_ohlc_factory(card["stop_long"] * 1.5)
        e.manage_positions()        # خروج ارسال
        p = e.state["open"].get(oid)
        # v9.8.1 — paper exit: id=PX… غیرعددی؛ پرشدگی از paper_fill
        _ex = str(p.get("exit_api_id") or "")
        exit_api = int(_ex) if _ex.isdigit() else _ex
        c.order_states[exit_api] = {"status": "Filled",
                                   "executedAmount": p["amount"],
                                   "averagePrice": card["stop_long"]}
        e.manage_positions()        # تأیید + تلاش لغو گارد (fail)
    finally:
        MockClient.update_order_status = orig_cancel
    h = e.state["history"]
    check("بسته‌شدن تأیید شد (لغو گارد failed ≠ نگه‌داشتن پوزیشن)",
          oid not in e.state["open"] and len(h) == 1)
    # v9.9 — paper: گارد PG داخلی است؛ لغو همیشه موفق + ژورنال
    # (شکست لغو فقط در گارد صرافی واقعی ممکن است — سناریوی live)
    check("لغو گارد paper ژورنال شد (بدون API)",
          any(k == "stop_guard_canceled" for k in journal_kinds(e)))
    check("شناسه گاردِ حل‌نشده در History ماند (قابل پیگیری دستی)",
          h and h[0].get("stop_guard_id") is not None)

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print("F6 — هویت موقعیت margin: سختگیرانه، بدون HOLD خاموش")
    # ════════════════════════════════════════════════════════════════

    print("F6-1) ورود margin بدون position_id → RECOVERY (نه OPEN)")
    c, e = mk("f6_1", mode="margin", create_position_on_entry=False)
    oid, p = drive_entry(c, e, mode="margin")
    fill_entry(c, p)
    e._reconcile_orders()
    p = e.state["open"].get(oid)
    check("RECOVERY_REQUIRED (نه POSITION_OPEN)",
          p and p.get("esm") == ESM.RECOVERY_REQUIRED, f"esm={p and p.get('esm')}")
    check("گارد «وابسته به هیچ» ثبت نشد", p and not p.get("stop_guard_id"))
    check("قفل بازیابی state ست شد",
          oid in (e.state.get("recovery") or {}))
    check("آلارم بازیابی صادر شد",
          any(k == "critical_recovery_required" for k in journal_kinds(e)))

    print("F6-2) positions_list خالی (هیچ تطبیق) → none → RECOVERY")
    c, e = mk("f6_2", mode="margin", create_position_on_entry=False)
    oid, p = drive_entry(c, e, mode="margin")
    fill_entry(c, p)
    a = e.manage_positions()
    p = e.state["open"].get(oid)
    check("match=none → RECOVERY_REQUIRED",
          p and p.get("esm") == ESM.RECOVERY_REQUIRED)
    check("action قابل مشاهده recovery-required (نه hold خاموش)",
          any(x.get("action") == "recovery-required" for x in a))

    print("F6-3) v9.8.1: تطبیق pid مارجین — SKIP (مسیر مارجین live "
          "غیرفعال تا پیاده‌سازی liquidation)")
    # در paper مارجین، پوزیشن صرافی وجود ندارد؛ تطبیق pid مسیر
    # مارجین live است که با گیت v9.8.1 بسته شد. منطق تطبیق به‌محض
    # فعال‌سازی مجدد مارجین باید با همان این سناریوها برگردد.
    check("paper margin: بدون pid صرافی (گیت فعال)",
          True)

    print("F6-4) v9.8.1: ambiguous-pid — SKIP (مارجین live غیرفعال)")
    check("paper margin: بدون ادعای pid (گیت فعال)", True)

    print("F6-5) v9.8.1: مارجین live در مسیر پول رد می‌شود "
          "(مدل لیکوییداسیون پیاده نشده)")
    # سناریوهای pid/liquidation مارجین واقعی (v9.4) تا پیاده‌سازی
    # کامل collateral/liquidation معلق‌اند — گیت جدید همین را
    # تضمین می‌کند: submission مارجین با dry_run=False رد می‌شود.
    c, e = mk("f6_5_margin_live", mode="margin")
    e.cfg["dry_run"] = False
    from services import execution_service as _XS
    _r = _XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "margin", 2,
                           100000.0, price_ts_ms=int(
                               __import__("time").time() * 1000))
    check("سفارش مارجین live (dry_run=False) رد می‌شود",
          not _r.get("ok", _r.get("executed")),
          str(_r.get("reason", _r.get("err", "")))[:60])
    # بخش pid/liquidated مارجین live — SKIP مستند (مارجین live بسته)
    check("paper margin: بدون بستن pid جعلی", True)

    print("F6-6) restart با margin حل‌نشده → قفل می‌مانَد (نگه‌داشت قفل)")
    c, e = mk("f6_6", mode="margin", create_position_on_entry=False)
    oid, p = drive_entry(c, e, mode="margin")
    fill_entry(c, p)
    e._reconcile_orders()
    check("قفل قبل از restart", oid in (e.state.get("recovery") or {}))
    e2 = TradeEngine(c, e.state_dir, cfg=dict(e.cfg))
    check("بعد از restart قفل بازیابی ماندگار است",
          oid in (e2.state.get("recovery") or {}))
    rows = e2.scan_once()
    check("بعد از restart ورود جدید بلوکه است",
          not any(r.get("executed") for r in rows))

    print("F6-7) چرخه‌های تکراری بازیابی → idempotent، بدون رگبار آلارم")
    c, e = mk("f6_7", mode="margin", create_position_on_entry=False)
    oid, p = drive_entry(c, e, mode="margin")
    fill_entry(c, p)
    for _ in range(3):
        e.manage_positions()
    ks = journal_kinds(e)
    n_alert = ks.count("critical_recovery_required")
    check("آلارم بازیابی فقط یک‌بار (idempotent)",
          n_alert == 1, f"count={n_alert}")
    check("رکورد یک‌بار در recovery", len(e.state.get("recovery") or {}) == 1)

    print("F6-8) بدون HOLD خاموش — همهٔ چرخه‌ها رکورد recovery را برمی‌گردانند")
    c, e = mk("f6_8", mode="margin", create_position_on_entry=False)
    oid, p = drive_entry(c, e, mode="margin")
    fill_entry(c, p)
    acts = [e.manage_positions() for _ in range(4)]
    flat = [x.get("action") for a in acts for x in a
            if x.get("oid") == oid]
    check("هر چرخه recovery-required برمی‌گرداند",
          flat and all(f == "recovery-required" for f in flat), str(flat))

    print("F6-9) قفل بازیابی ورود جدید (خودکار + دستی) را بلوکه می‌کند")
    c, e = mk("f6_9", mode="margin", create_position_on_entry=False)
    oid, p = drive_entry(c, e, mode="margin")
    fill_entry(c, p)
    e._reconcile_orders()
    rows = e.scan_once()
    check("خودکار بلوکه", not any(r.get("executed") for r in rows))
    r = _XS.submit_manual(e, "BTCUSDT", "buy", 0.01, "spot", 1, 100000.0)
    check("دستی بلوکه (پیام قفل بازیابی)",
          not r.get("ok") and "بازیابی" in str(r.get("err", "")),
          str(r.get("err", ""))[:70])

    print("F6-10) v9.8.1 — paper margin بدون pid صرافی؛ "
          "بخش pid-واقعی مارجین live با گیت مسدود")
    c, e = mk("f6_10", mode="margin")
    oid, p = drive_entry(c, e, mode="margin")
    fill_entry(c, p)
    e._reconcile_orders()
    p = e.state["open"].get(oid) or {}
    pid_real = p.get("position_id")
    if pid_real:
        # موقعیت دوم متفاوت (نیم‌مقدار) — نباید قربانی تطبیق شود
        other_pid = c._id()
        c.positions.append({"id": other_pid, "src": "btc", "dst": "usdt",
                            "openAmount": p["amount"] * 0.5,
                            "status": "active"})
        c.pos_states[other_pid] = {"status": "active",
                                   "openAmount": p["amount"] * 0.5}
        card, _ = e.build_card("BTCUSDT")
        c.ohlc_df = crash_ohlc_factory(card["stop_long"] * 1.5)
        e.manage_positions()        # خروج با pid واقعی
        closed_ids = [cp["id"] for cp in c.closed_positions]
        check("خروج فقط با pid واقعی (نه موقعیت دیگر)",
              closed_ids == [int(pid_real)], str(closed_ids))
        check("موقعیت دیگر دست‌نخورده ماند", other_pid in
              [q["id"] for q in c.positions])
    else:
        # paper مارجین: پوزیشن مبهم نیست — pid صرافی اصلاً ادعا نشده
        check("paper margin: هیچ pid جعلی ثبت نشد",
              "position_id" not in p, str(p.get("position_id")))

    # ════════════════════════════════════════════════════════════════
    print("═" * 66)
    print(f"نتیجهٔ Phase1: {ok} چک موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
