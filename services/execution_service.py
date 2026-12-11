#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""services/execution_service.py — سرویس اجرای واحد APEX v9.3.

هر سفارش — خودکار (scan) یا دستی (GUI/بله) — فقط از این سرویس عبور
می‌کند. TradeEngine پیاده‌سازی detail (normalize/کیف/بازار) را دارد و
سرویس فقط پایداری چرخه را تضمین می‌کند:

  pre-checks → ریسک (risk_engine) → idempotency → ثبت ENTRY_SUBMITTED
  → ارسال به صرافی → استقرار/تأیید همان مسیر ESM موتور.

دو نقطهٔ ورود:
  submit_auto(engine, ...)  — از _execute_signal
  submit_manual(engine, ...) — از place_manual

idempotency: client_order_id (oid) همیشه موجود؛ submission تکراری با
oid فعال → denial بدون سفارش دوم.
"""

import time

try:
    from .exchange_adaptor import parse_order_id   # v9.4 Phase14 (P0-5)
    from .risk_engine import Approval      # import بسته‌ای
except ImportError:                          # اجرای مستقیم/تست از داخل services/
    from exchange_adaptor import parse_order_id
    from risk_engine import Approval


class Submission:
    __slots__ = ("oid", "side", "market", "amount", "price", "mode",
                 "leverage", "t")

    def __init__(self, oid, side, market, amount, price, mode, leverage):
        self.oid = oid
        self.side = side
        self.market = market
        self.amount = amount
        self.price = price
        self.mode = mode
        self.leverage = leverage
        self.t = time.time()


def _submission_active(engine, oid):
    """آیا oid در دفتر باز یا در حال اجراست؟ (idempotency)"""
    open_rec = (engine.state.get("open") or {}).get(oid)
    if open_rec:
        return True
    hist = engine.state.get("history") or []
    for h in hist:
        if h.get("client_order_id") == oid or h.get("oid") == oid:
            return True
    return False


def _recent_manual_duplicate(engine, symbol, action, amount, mode,
                             leverage, price, window_sec=30.0):
    """v9.4 Phase22 (P1 ممیزی) — idempotency مسیر دستی.

    ممیزی: «APXM+uuid در هر فراخوانی → دوبار کلیک/ارسال مجدد، دو
    سفارش مستقل». قفل مشترک فقط هم‌زمانی را می‌گیرد؛ این تابع پنجرهٔ
    dedupe را اضافه می‌کند: سفارش دستیِ همان امضا (نماد/جهت/مقدار/
    مود/اهرم/قیمت) که در window_sec گذشته ثبت شده → duplicate.
    منبع حقیقت: state["history"] + state["manual_recent"] (مهر
    submit) — هر دو پس از save_state ماندگار و پس از restart
    فعال. خروج: tuple(رکورد یا None، bool).
    """
    sig_ = (str(symbol), str(action), float(amount or 0),
            str(mode), int(leverage or 1),
            "MKT" if price is None else float(price or 0))
    now = time.time()
    recent = engine.state.get("manual_recent") or []
    for r in reversed(recent):
        if now - float(r.get("t") or 0) > window_sec:
            break                       # زمان‌مرتب — از دورتر بی‌خیال
        if tuple(r.get("sig") or ()) == sig_:
            return r, True
    # fallback: رکوردهای دستیِ اخیر history (پس از restart)
    hist = engine.state.get("history") or []
    for h in reversed(hist[-50:]):
        if h.get("origin") != "manual":
            continue
        if now - float(h.get("t_close") or h.get("t") or 0) > window_sec:
            break
        hsig = (str(h.get("symbol")), str(h.get("signal")),
                float(h.get("amount") or 0), str(h.get("mode") or "spot"),
                int(h.get("leverage") or 1),
                float(h.get("price") or 0))
        if hsig == sig_:
            return h, True
    return None, False


def _stamp_manual_submit(engine, sig_tuple):
    """ثبت امضای submit دستی برای پنجرهٔ dedupe (حداکثر ۲۰ رکورد)."""
    recs = engine.state.setdefault("manual_recent", [])
    recs.append({"sig": list(sig_tuple), "t": time.time()})
    if len(recs) > 20:
        del recs[:-20]


# v9.4 Phase8 (R4) — قفل مشترک اجرا per-engine: خودکار/دستی/GUI/بله
# هم‌زمان فقط یکی از دروازهٔ «ریسک → ثبت → ارسال» عبور می‌کند؛
# بقیه duplicate-submission رد می‌شوند (idempotency با oid متفاوت
# کافی نیست — دو thread دو oid متفاوت می‌سازند؛ قفل دفتر-level).
_ENGINE_SUBMIT_LOCKS = {}
_ENGINE_SUBMIT_METAS = {}     # engine_id → {"t", "origin"}


def _engine_submit_lock(engine):
    eid = id(engine)
    lk = _ENGINE_SUBMIT_LOCKS.get(eid)
    if lk is None:
        import threading
        lk = threading.Lock()
        _ENGINE_SUBMIT_LOCKS[eid] = lk
    return lk


def submit_guard(engine, origin, fn, *args, **kw):
    """پوشش قفل مشترک — کل چرخهٔ evaluate→register→send اتمیک.

    per-engine (نه per-oid): هر دو مسیر auto/manual از این گذر
    می‌کنند؛ هم‌زمانی دومی duplicate-submission می‌گیرد. non-blocking:
    اگر قفل گرفته بود، ورود دوم رد می‌شود (نه انتظار/دوبار-ارسال).
    کرش داخل fn → release (try/finally) تا نشتی نکند.
    """
    oid = kw.pop("oid", None)          # فقط برای guard؛ به fn نمی‌رود
    lk = _engine_submit_lock(engine)
    if not lk.acquire(blocking=False):
        engine.log("duplicate_submission", origin=origin,
                   oid=oid, concurrent=True)
        if origin == "manual":
            return {"ok": False, "err": "اجرای هم‌زمان سفارش دیگر در "
                                       "جریان است — دوباره تلاش کنید",
                    "code": "duplicate-submission"}
        return {"executed": False, "reason": "duplicate-submission",
                "oid": oid}
    try:
        _ENGINE_SUBMIT_METAS[id(engine)] = {"t": time.time(),
                                            "origin": origin, "oid": oid}
        return fn(*args, **kw)
    finally:
        _ENGINE_SUBMIT_METAS.pop(id(engine), None)
        lk.release()


def _evaluate(engine, req):
    """اجرای ریسک با roll-up داده از engine — یا Approval مستقیم.

    v9.5 Phase23 (§7.3 ممیزی) — Live بدون RiskEngine = رد قطعی
    (risk_engine_unavailable)؛ پیش‌تر fail-open بود. paper/dry_run
    سازگار قدیمی می‌ماند (موتورهای مینیمال تست).
    """
    risk = getattr(engine, "risk", None)
    if risk is None:
        if not bool(req.get("dry_run")):
            return Approval.no(
                "risk_engine_unavailable",
                "Risk Engine در دسترس نیست — در Live سفارش رد می‌شود")
        return Approval.yes()          # engine بدون risk (تست قدیمی paper)
    return risk.evaluate(req)


def exposure_snapshot(engine, market=None):
    """v9.4 Phase9 (re-mark) — اکسپوژرِ ریکونسیل‌شده با قیمت لحظه‌ای.

    v9.4 Phase2 اکسپوژر ایستا (value رکورد) می‌خواند: با رشد قیمت،
    سقف‌ها عبور می‌کردند بی‌آنکه ریسک ببیند (پوزیشن 1000$ در دفتر،
    واقعی 1500$). اکنون:
      - مقدار = filled (پرشدگی واقعی؛ نه amount سفارش‌شده)
      - قیمت = mark لحظه‌ای بازار خود نماد؛ غایب → fallback ارزش
        دفتر + incomplete=True (fail-closed در caller)
      - IRT: mark/usdtirt با نرخ لحظه‌ای؛ نرخ غایب → incomplete
      - paper و رکورد RECOVERY هم شمرده می‌شوند (محافظه‌کارانه)

    بازگشت: {"exposure_usdt": float, "incomplete": bool}
    (market=None → کل؛ اگر داده شود فقط همان بازار.)
    """
    snap = {"exposure_usdt": 0.0, "incomplete": False}
    usdtirt = None
    for p in (engine.state.get("open") or {}).values():
        if market is not None and (p.get("market") or "") != market:
            continue
        amt = float(p.get("filled") or p.get("amount") or 0)
        pd = (p.get("dst") or ("rls" if "IRT" in (p.get("market") or "")
                               else "usdt")).lower()
        # re-mark: قیمت لحظه‌ای از بازار خودِ نماد — جفت بر اساس
        # dst خود رکورد (نه market_pref): رکورد rls → src-rls؛
        # usdt → src-usdt. pref فقط برای نماد مبهم است.
        mark = None
        try:
            sym = p.get("symbol") or ""
            if sym:
                base = sym[:-4] if sym.upper().endswith("USDT") else sym
                base = base[:-3] if base.upper().endswith("IRT") else base
                if base and base.upper() not in ("USDT", "IRT"):
                    src_c = base.lower()
                    dst_c = pd if pd in ("usdt", "rls") else "usdt"
                    stats = engine.client.market_stats(src=src_c,
                                                       dst=dst_c)
                    st = (stats.get("stats") or {}).get(
                        f"{src_c}-{dst_c}", {})
                    mark = float(st.get("latest") or 0) or None
        except Exception:
            mark = None
        if pd in ("usdt", ""):
            if mark:
                snap["exposure_usdt"] += mark * amt
            elif p.get("value"):
                # mark غایب — نادیده‌گرفتن = سقف غیرواقعی؛ fallback
                # ارزش دفتر + فلگ تا caller رد کند
                snap["exposure_usdt"] += float(p.get("value") or 0)
                snap["incomplete"] = True
            else:
                snap["incomplete"] = True
        else:                       # rls → نرمال با نرخ لحظه‌ای
            if usdtirt is None:
                usdtirt = engine._usdtirt()
            if usdtirt and usdtirt > 0:
                v = (mark * amt) if mark else float(p.get("value") or 0)
                snap["exposure_usdt"] += v / usdtirt
                if not mark:
                    snap["incomplete"] = True
            else:
                snap["incomplete"] = True
    return snap


def _exposure_req_fields(engine, nb, val, manual):
    """فیلدهای اکسپوژر مشترک برای req ریسک — هر دو مسیر (F2).

    نرخ IRT غایب و سفارش در بازار ریالی → رد قطعی (fail-closed)؛
    در غیر این صورت snapshot نرمال + سقف بازار همان‌طور که
    risk_engine انتظار دارد (بازگشت None = «رد» با پیام).
    v9.4 Phase3 (F3): نرخ کهنه هم مثل غایب رد می‌شود (stale_rate).
    """
    snap = exposure_snapshot(engine)
    fields = {
        "exposure_usdt": snap["exposure_usdt"],
        "exposure_incomplete": snap["incomplete"],
        "market_exposure_usdt": exposure_snapshot(
            engine, market=nb["market"])["exposure_usdt"],
    }
    # v9.4 Phase3 (F3) — مرجع سقف‌ها: پورتفوی کل نرمال USDT، نه
    # cash یک بازار (کیف ریالی تنها → سقف‌ها را می‌شکست).
    try:
        fields["portfolio_base_usdt"] = float(engine._equity() or 0)
    except Exception:
        fields["portfolio_base_usdt"] = 0.0
    if (nb or {}).get("dst") == "rls":
        usdtirt, rate_age = usdtirt_rate(engine)
        fields["usdtirt"] = usdtirt
        fields["usdtirt_age_sec"] = rate_age
        fields["needs_usdtirt"] = True
        if not usdtirt or usdtirt <= 0:
            return None, ("no_usdtirt",
                          "نرخ تبدیل USDT/IRT در دسترس نیست — "
                          "سقف‌های ریسک قابل اعمال نیستند؛ سفارش رد شد")
        max_age = float((engine.cfg or {}).get("max_rate_age_sec", 300) or 300)
        if rate_age is not None and rate_age > max_age:
            return None, ("stale_rate",
                          f"نرخ تبدیل USDT/IRT کهنه است "
                          f"(سن {int(rate_age)}s > {int(max_age)}s) — "
                          "قابل اعمال نیست؛ سفارش رد شد")
    return fields, None


def usdtirt_rate(engine):
    """v9.4 Phase3 (F3) — نرخ USDT/IRT + سنش از cache خود engine.

    engine._usdtirt() فقط مقدار می‌دهد؛ سن نرخ را از آخرین timestamp
    قیمت/نرخ ثبت‌شدهٔ موتور می‌گیریم (اگر موجود نبود: None = تازه).
    جست‌وجوی cache جدا نه — تنها منبع موجود، بدون اختراع state.
    """
    usdtirt = engine._usdtirt()
    age = None
    with getattr(engine, "_lock", __import__("threading").Lock()):
        ts = (engine.state or {}).get("usdtirt_t")
    if ts:
        try:
            age = max(0.0, time.time() - float(ts))
        except (TypeError, ValueError):
            age = None
    return usdtirt, age


def normalize_usdt(nb, value, usdtirt):
    """v9.4 Phase3 (F3) — تبدیل صریح ارزش به USDT.

    بازار USDT → همان مقدار؛ بازار ریالی → value/usdtirt.
    (usdtirt باید توسط caller از قبل صحت‌سنجی شده باشد — نه صفر.)
    """
    if not value:
        return 0.0
    if (nb or {}).get("dst") == "rls":
        return value / (usdtirt or 0) if usdtirt else 0.0
    return float(value)


def submit_auto(engine, apex_sym, card, nb, sig, order, stop_px):
    """مسیر خودکار — به‌جای تکهٔ 'اجرای واقعی' _execute_signal.

    v9.4 Phase8 (R4): زیر قفل مشترک اجرا — هم‌زمانی GUI/بله/scan
    فقط یک submit عبور می‌کند.
    order: {"price","amount","notional"}؛ برگشتی همان قالب scan_once.
    """
    return submit_guard(engine, "auto", _submit_auto_impl,
                        engine, apex_sym, card, nb, sig, order, stop_px,
                        oid=order.get("client_order_id"))


def _submit_auto_impl(engine, apex_sym, card, nb, sig, order, stop_px):
    """پیاده‌سازی submit_auto (زیر قفل submit_guard)."""
    from nobitex_client import NobitexAPIError, NobitexUnknownOrder  # محلی؛ جلوگیری از حلقه import
    oid = order.get("client_order_id") or ("APX" + __import__("uuid").uuid4().hex[:10])
    if _submission_active(engine, oid):
        engine.log("duplicate_submission", oid=oid, origin="auto")
        return {"executed": False, "reason": "duplicate-submission",
                "oid": oid}
    cash = engine._wallet_balance(nb["dst"], "spot") if nb["dst"] != "rls" \
        else engine._wallet_balance("rls", "spot")
    # v9.4 Phase3 (F3) — واحد یکسان: val/cash به USDT نرمال قبل از
    # evaluate؛ سقف‌های USDT دیگر با ارقام ریالی خام مقایسه نمی‌شوند.
    val = order["notional"]
    exp_f, deny = _exposure_req_fields(engine, nb, val, False)
    # F3: رد نرخ (کهنه/غایب) فقط برای جهت افزایش‌دهنده — خروج/کاهش
    # هرگز مسدود نمی‌شود (sell usdt نقد می‌کند؛ اصل «خروج آزاد»)
    if deny and sig in ("LONG",):
        engine.log("risk_denied", oid=oid, code=deny[0], msg=deny[1],
                   origin="auto")
        return {"executed": False, "reason": f"risk:{deny[0]}",
                "detail": deny[1]}
    if deny:
        exp_f = {}          # SHORT: ادامه بدون فیلدهای نرخ‌محور
    val_usdt = normalize_usdt(nb, val, (exp_f or {}).get("usdtirt"))
    cash_usdt = normalize_usdt(nb, cash, (exp_f or {}).get("usdtirt"))
    # v9.4 Phase22 (P0-2 ممیزی) — تازگی واقعی قیمت: مهر کارت
    # (close-time آخرین کندل) → سن قیمت؛ قبلاً None هاردکد بود و
    # گیت تازگی در عمل اجرا نمی‌شد (قابل دور زدن).
    price_ts = (card or {}).get("price_ts_ms")
    req = {
        "symbol": apex_sym, "market": nb["market"], "side": sig,
        # v9.4 Phase14 (P0-1) — op صریح: LONG/SHORT هر دو «ورود» (OPEN)
        # هستند؛ شورت مارجین هم افزایش‌دهندهٔ ریسک است (لایهٔ
        # op_risk_increasing). mode از engine.cfg می‌آید.
        "op": "OPEN",
        "amount": order["amount"], "price": order["price"],
        "mode": engine.cfg["mode"], "leverage": engine.cfg.get("leverage", 1),
        "order_value_usdt": val_usdt,
        "open_count": len(engine.state.get("open") or {}),
        "cash_usdt": cash_usdt,
        # v9.6 §6 — ts آینده/نامعتبر → None (رد گیت تازگی)، نه سن صفر
        "price_age_sec": (max(0.0, (time.time() * 1000 - price_ts) / 1000.0)
        if price_ts and price_ts <= time.time() * 1000.0 + 500.0
        else None),
        "manual": False, "dry_run": bool(engine.cfg.get("dry_run")),
        "needs_usdtirt": nb["dst"] == "rls",
    }
    req.update(exp_f or {})
    ap = _evaluate(engine, req)
    if not ap.ok:
        engine.log("risk_denied", oid=oid, code=ap.code, msg=ap.message,
                   details=ap.details, origin="auto")
        return {"executed": False, "reason": f"risk:{ap.code}",
                "detail": ap.message}
    r = _submit(engine, oid, apex_sym, nb, sig, order, stop_px, ap)
    if r.get("executed") and getattr(engine, "store", None):
        engine.store.record("order_submitted", oid=oid, payload={
            "origin": "auto", "symbol": apex_sym, "market": nb["market"],
            "side": sig, "amount": order["amount"], "price": order["price"],
            "api_id": r.get("order_id"), "dry_run": r.get("dry_run")})
    return r


def submit_manual(engine, symbol, action, amount, mode, leverage, price,
                  price_ts_ms=None, intent_id=None):
    """مسیر دستی — به‌جای هستهٔ place_manual.

    v9.4 Phase8 (R4): زیر قفل مشترک اجرا (هم‌زمانی با scan/GUI/بله).
    پیش‌شرط‌های بازار/مقدار (جهت، مجوز تعهدی، سقف کیف) پیش از این
    در place_manual اعمال شده و مقدار نهایی این‌جا می‌آید.
    v9.4 Phase22 (P0-2): price_ts_ms اختیاری — مهر زمانی قیمت ورودی؛
    غایب → price_age_sec=None و ریسک در Live جهت OPEN را رد می‌کند
    (stale_price_unknown). GUI می‌تواند مهر لحظهٔ کاربر را بدهد.
    v9.5 Phase23 (§7.1 ممیزی): intent_id اختیاری — شناسهٔ Intent از
    سمت فراخوان (GUI/بله). همان intent_id در TTL ۱۲۰s → نتیجهٔ ثبت
    شده قبلی بازپخش می‌شود (نه سفارش دوم)؛ ماندگار در ledger meta و
    پس از restart هم فعال (idempotency صریح، مکمل dedupe امضا).
    """
    return submit_guard(engine, "manual", _submit_manual_impl,
                        engine, symbol, action, amount, mode,
                        leverage, price, price_ts_ms, intent_id)


def submit_close_position(engine, oid, card, reason="signal_reversal_spot_close"):
    """v9.9 PHASE 5 — بستن پوزیشن باز با سیگنال SHORT (spot close).

    هم‌ارز بک‌تست spot_close: سیگنال SHORT روی LONG باز = CLOSE_LONG.
    همان چرخهٔ ESM خروج استاندارد: exit_submitted → EXIT_PENDING؛
    بسته‌شدن/PnL/حذف دفتر فقط در _confirm_exit با تأیید adapter.
    شورت جدید ساخته نمی‌شود؛ مقدار = کل پرشدگی پوزیشن.
    """
    import uuid as _uuid

    def _impl(apex_sym, card, oid, reason):
        with engine._lock:
            p = engine.state["open"].get(oid)
        if p is None:
            return {"executed": False,
                    "reason": "پوزیشن دیگر باز نیست (بسته شده)"}
        qty = float(p.get("filled") or p.get("amount") or 0)
        if qty <= 0:
            return {"executed": False,
                    "reason": "پرشدگی صفر — چیزی برای بستن نیست"}
        sig = p.get("signal", "LONG")
        px = card.get("price") if card else None
        esm = engine._esm(oid, p)
        client_oid = p.get("exit_client_order_id") or \
            ("SC" + _uuid.uuid4().hex[:8])
        with engine._lock:
            p["exit_qty_requested"] = qty
            p["exit_client_order_id"] = client_oid
            p["exit_reason"] = reason
            engine._save_state()
        if p.get("paper_adapter"):
            exit_api = "PX" + _uuid.uuid4().hex[:10]
            p["paper_exit"] = True
        else:
            nb = engine._symbol_nobitex(p["symbol"])
            r = engine.client.spot_add_order(
                "sell" if sig == "LONG" else "buy",
                nb["src"], nb["dst"], qty, None,
                execution="market", client_order_id=client_oid)
            from services import exchange_adaptor as ADX
            exit_api = ADX.parse_order_id(r)
        esm.exit_submitted(exit_api_id=exit_api, partial=False)
        esm.exit_pending()
        with engine._lock:
            p["exit_api_id"] = exit_api
            engine._save_state()
        engine.log("close_position_submitted", oid=oid,
                   reason=reason, qty=qty, exit_api_id=exit_api)
        return {"executed": True, "oid": oid, "closed_qty": qty,
                "exit_api_id": exit_api, "reason": reason,
                "esm": "EXIT_PENDING"}

    return submit_guard(engine, "close_position", _impl,
                        card.get("symbol") if card else None,
                        card, oid, reason)


def submit_sell_holdings(engine, apex_sym, nb, have, card):
    """v9.4 Phase14 (P0-5) — فروش موجودی Spot از سرویس واحد.

    قبلاً _sell_holdings مستقیم spot_add_order می‌زد — بی‌ریسک،
    بی‌قفل، بی‌idempotency (ممیزی بیرونی). حالا:
      قفل submit_guard → ریسک (op=CLOSE: کاهش) → ارسال → ژورنال.
    مقدار=کل موجودی آن ارز؛ قیمت=limit کارت (همان رفتار قبل).
    """
    return submit_guard(engine, "sell_holdings", _submit_sell_impl,
                        engine, apex_sym, nb, have, card,
                        oid=None)


def _submit_sell_impl(engine, apex_sym, nb, have, card):
    """پیاده‌سازی فروش موجودی (زیر قفل submit_guard)."""
    from nobitex_client import NobitexAPIError, NobitexUnknownOrder  # محلی؛ مثل مسیر خودکار
    price = card["price"]
    # v9.4 Phase22 (P0-2) — مهر زمانی قیمت کارت برای سن واقعی.
    price_ts = (card or {}).get("price_ts_ms")
    oid = "APXS" + __import__("uuid").uuid4().hex[:8]
    if _submission_active(engine, oid):
        engine.log("duplicate_submission", oid=oid, origin="sell_holdings")
        return {"executed": False, "reason": "duplicate-submission"}
    try:
        price_n, amount_n = engine.client.normalize_order(
            nb["market"], price, have)
    except NobitexAPIError:
        return {"executed": False, "reason": "گرد‌سازی ناموفق"}
    minv = engine.client.min_order_value(nb["dst"])
    notional = price_n * amount_n
    if notional < minv:
        return {"executed": False,
                "reason": "موجودی کمتر از حداقل سفارش"}
    # ── ریسک: op=CLOSE (کاهش اکسپوژر) — گیت‌های افزایش‌دهنده اجرا
    # نمی‌شوند؛ فقط sanity های ساختاری (قیمت/حالت) از evaluate می‌آید.
    val_usdt = None
    try:
        exp_f, deny = _exposure_req_fields(engine, nb, notional, False)
        if deny:
            exp_f = {}       # نرخ نرمال‌ساز غایب: valuation تخمین نمی‌خورد
        val_usdt = normalize_usdt(nb, notional, (exp_f or {}).get("usdtirt"))
    except Exception:
        exp_f = {}
    req = {
        "symbol": apex_sym, "market": nb["market"], "side": "sell",
        "op": "CLOSE",
        "amount": amount_n, "price": price_n, "mode": "spot",
        "leverage": 1,
        "order_value_usdt": val_usdt or 0.0,
        "open_count": len(engine.state.get("open") or {}),
        "cash_usdt": 0.0,
        # v9.4 Phase22 (P0-2) — سن واقعی قیمت کارت (CLOSE؛ گیت‌های
        # افزایش‌دهنده اجرا نمی‌شوند ولی مهر برای ژورنال/بازرسی).
        # v9.6 §6 — ts آینده/نامعتبر → None (رد گیت تازگی)، نه سن صفر
        "price_age_sec": (max(0.0, (time.time() * 1000 - price_ts) / 1000.0)
        if price_ts and price_ts <= time.time() * 1000.0 + 500.0
        else None),
        "manual": False, "dry_run": bool(engine.cfg.get("dry_run")),
    }
    req.update(exp_f or {})
    ap = _evaluate(engine, req)
    if not ap.ok:
        engine.log("risk_denied", oid=oid, code=ap.code, msg=ap.message,
                   details=ap.details, origin="sell_holdings")
        return {"executed": False, "reason": f"risk:{ap.code}",
                "detail": ap.message}
    # ── ارسال (dry-run قبل از live — همان منطق قبلی)
    # فاز ۱۵ (P0-1) — intent-first همین‌جا هم: فروش live قبل از
    # فراخوانی API ثبت می‌شود؛ تایم‌اوت → UNKNOWN + قفل.
    st_s = getattr(engine, "store", None)
    if st_s is not None:
        st_s.record_intent(oid, "sell_holdings", apex_sym, nb["market"],
                           "sell", "CLOSE", "spot", amount_n, price_n,
                           notional)
    if engine.cfg.get("dry_run"):
        engine.log("sell_holdings_dryrun", symbol=apex_sym,
                   market=nb["market"], amount=amount_n, price=price_n,
                   client_order_id=oid)
        if st_s is not None:
            st_s.set_intent_state(oid, "SIMULATED", api_id=oid)
        return {"executed": True, "dry_run": True, "order_id": oid,
                "reason": "فروش موجودی (dry-run)", "amount": amount_n}
    try:
        r = engine.client.spot_add_order(
            "sell", nb["src"], nb["dst"], amount_n, price_n,
            execution="limit", client_order_id=oid)
        api_id = parse_order_id(r) or oid
        engine.log("sell_holdings_live", symbol=apex_sym,
                   market=nb["market"], amount=amount_n, price=price_n,
                   api_id=api_id, client_order_id=oid)
        if getattr(engine, "store", None):
            engine.store.record("order_submitted", oid=oid, payload={
                "origin": "sell_holdings", "symbol": apex_sym,
                "market": nb["market"], "side": "sell",
                "amount": amount_n, "price": price_n, "api_id": api_id,
                "dry_run": False})
        if st_s is not None:
            st_s.set_intent_state(oid, "SENT", api_id=api_id)   # P0-1
        return {"executed": True, "dry_run": False, "order_id": api_id,
                "reason": f"فروش موجودی {nb['src'].upper()}",
                "amount": amount_n}
    except NobitexAPIError as e:
        engine.log("order_error", symbol=apex_sym, code=e.code,
                   msg=e.message, client_order_id=oid)
        ambiguous = str(e.code) in (
            "NetworkError", "Unreachable", "Timeout") or \
            (isinstance(getattr(e, "http", None), int) and e.http >= 500)
        if st_s is not None:
            st_s.set_intent_state(
                oid, "ORDER_UNKNOWN" if ambiguous else "FAILED",
                detail=f"[{e.code}] {e.message}", bump_attempt=True)
        if ambiguous:
            with engine._lock:
                rec = engine.state.setdefault("recovery", {})
                if oid not in rec:
                    rec[oid] = {"reason": "order_unknown",
                                "code": e.code, "t": time.time()}
                    engine._save_state()
            return {"executed": False, "dry_run": False,
                    "reason": "ORDER_UNKNOWN — فروش ممکن است ثبت شده "
                              "باشد؛ تا reconcile قفل ورود فعال است",
                    "order_unknown": True, "client_order_id": oid,
                    "code": e.code}
        return {"executed": False, "reason": f"[{e.code}] {e.message}"}


def _submit_manual_impl(engine, symbol, action, amount, mode,
                        leverage, price, price_ts_ms=None,
                        intent_id=None):
    """پیاده‌سازی submit_manual (زیر قفل submit_guard)."""
    oid = "APXM" + __import__("uuid").uuid4().hex[:8]
    if _submission_active(engine, oid):
        engine.log("duplicate_submission", oid=oid, origin="manual")
        return {"ok": False, "err": "duplicate-submission"}
    # v9.5 Phase23 (§7.1 ممیزی) — idempotency صریح با intent_id:
    # نتیجهٔ intent ثبت‌شدهٔ تازه (TTL ۱۲۰s) بازپخش می‌شود؛ سفارش
    # دوم ساخته نمی‌شود — حتی پس از restart (ledger meta).
    st_int = getattr(engine, "store", None)
    # v9.5.1 P0-3 (ممیزی) — intent_id کاربر = کلید پایدار در
    # دیتابیس، رزرو «قبل از ارسال»: RESERVED → SENDING →
    # SENT/UNKNOWN → COMPLETED. قدم اول، رزرو تراکنشی؛ فقط
    # برندهٔ INSERT یکتا ادامه می‌دهد؛ بازگشت همان intent:
    #   - COMPLETED + meta → بازپخش نتیجه (TTL ۱۲۰s)
    #   - RESERVED/SENDING/SENT/UNKNOWN بدون meta → «وضعیت
    #     نامعلوم»: سفارش ممکن است روی صرافی باشد؛ سفارش دومی
    #     نمی‌سازیم — کاربر probe/reconcile را صدا بزند.
    if intent_id and st_int is not None:
        try:
            already, rec = st_int.reserve_user_intent(
                intent_id, oid, "manual", symbol, "", action,
                mode, amount, price, leverage)
        except Exception as e:
            engine.log("user_intent_reserve_error", intent_id=intent_id,
                       err=str(e)[:120])
            return {"ok": False,
                    "err": "رزرو intent در لجر شکست خورد — سفارش"
                           " ارسال نشد (fail-closed)",
                    "code": "intent-reserve-failed"}
        if already:
            # v9.6 P1-3 (ممیزی) — تفکیک حالت رکورد موجود:
            #   FAILED/COMPLETED(با نتیجه) → retry مجاز یا بازپخش؛
            #   UNKNOWN → خطای مبهم → وضعیت intent واقعی = UNKNOWN؛
            #   RESERVED/SENDING/SENT → احتمال وجود روی صرافی →
            # ابهام واقعی؛ پاسخ واحد intent-state-unknown با فیلد
            # intent_state که caller (GUI/بله) می‌تواند دقت نشان دهد.
            prev_state = (rec or {}).get("state")
            if prev_state in ("FAILED", "COMPLETED"):
                prev = st_int.get_meta(f"manual_intent:{intent_id}")
                if prev and time.time() - float(prev.get("t") or 0) <= 120.0:
                    engine.log("manual_intent_replay", intent_id=intent_id,
                               oid=prev.get("result", {}).get("oid"))
                    return dict(prev.get("result") or {}, replayed=True)
            engine.log("manual_intent_unknown", intent_id=intent_id,
                       oid=rec.get("oid"), state=prev_state)
            return {"ok": False,
                    "err": "این intent قبلاً ارسال شده ولی نتیجهٔ"
                           " قطعی ثبت نشده — ممکن است سفارش روی"
                           " صرافی باشد؛ با /probe وضعیتش را بگیر",
                    "code": "intent-state-unknown",
                    "intent_state": prev_state,
                    "prev_oid": rec.get("oid") if rec else None}
        st_int.set_user_intent_state(intent_id, "SENDING")
    ikey = f"manual_intent:{intent_id}" if intent_id else None
    if ikey and st_int is not None:
        prev = st_int.get_meta(ikey)
        if prev and time.time() - float(prev.get("t") or 0) <= 120.0:
            engine.log("manual_intent_replay", intent_id=intent_id,
                       oid=prev.get("result", {}).get("oid"))
            return dict(prev.get("result") or {},
                        replayed=True)
    # v9.4 Phase22 (P1 ممیزی) — پنجرهٔ dedupe دستی: همان امضا در
    # ۳۰ ثانیهٔ گذشته → سفارش دوم ساخته نمی‌شود (دوبار کلیک/ارسال
    # مجدد GUI). v9.5 Phase23: فراخوانی که intent_id صریح داد،
    # مسئولیت عملیات را اعلام کرده → پنجرهٔ امضای هیوریستیک دور
    # زده می‌شود (دو کلیک عمدی جدا با intent جدا مجاز).
    if not intent_id:
        # v9.5 Phase24 — قیمت لحظه‌ای (None) در امضا با marker «MKT»
        # نرمال می‌شود: دو submit لحظه‌ایِ هم‌بقیه، حتی با قیمت‌های
        # واردهٔ متفاوت از بازار، همان امضای dedupe را می‌گیرند.
        m_sig = (str(symbol), str(action), float(amount or 0),
                 str(mode), int(leverage or 1),
                 "MKT" if price is None else float(price or 0))
        dup, is_dup = _recent_manual_duplicate(
            engine, symbol, action, amount, mode, leverage, price)
        if is_dup:
            engine.log("duplicate_manual_submit", oid=oid,
                       sig=list(m_sig), matched=dup.get("oid")
                       or dup.get("client_order_id"))
            return {"ok": False, "err": "duplicate-submission",
                    "code": "duplicate-manual",
                    "detail": "همین سفارش دستی چند ثانیه پیش ثبت شد"}
    nb = engine._symbol_nobitex(symbol)
    if not nb:
        # v9.6 P1-3 — نماد نامعتبر هم باید intent را تعیین‌تکلیف کند
        if intent_id and st_int is not None:
            try:
                st_int.set_user_intent_state(
                    intent_id, "FAILED",
                    result={"reason": "نماد شناخته نشد"})
            except Exception:
                pass
        return {"ok": False, "err": "نماد شناخته نشد"}
    cash = engine._wallet_balance(nb["dst"], "spot") if nb["dst"] != "rls" \
        else engine._wallet_balance("rls", "spot")
    val = (price or 0) * amount
    # v9.4 Phase2 (F2) — همان اکسپوژر ریکونسیل‌شدهٔ مسیر خودکار؛
    # گیت max_exposure/concentration دیگر در مسیر دستی خاموش نیست.
    # v9.4 Phase3 (F3) — val/cash به USDT نرمال (بازار ریالی: /usdtirt).
    exp_f, deny = _exposure_req_fields(engine, nb, val, True)
    # F3: رد نرخ فقط برای خرید — فروش/کاهش هرگز مسدود نمی‌شود.
    # فروش با نرخ ناموجود: req بدون فیلدهای اکسپوژر می‌رود (گیت‌های
    # افزایش‌دهنده برای sell اصلاً اجرا نمی‌شوند؛ sell در spot نقد
    # می‌کند، سقف کیفش در place_manual چک شده)
    if deny and action == "buy":
        engine.log("risk_denied", oid=oid, code=deny[0], msg=deny[1],
                  origin="manual")
        # v9.6 P1-3 (ممیزی) — هر خروج از مسیر سفارش، Intent را
        # تعیین‌تکلیف می‌کند؛ ریسک-رد → FAILED (سفارش به صرافی
        # نرفته؛ retry کاربر آزاد). قبلاً intent در SENDING می‌ماند.
        if intent_id and st_int is not None:
            try:
                st_int.set_user_intent_state(
                    intent_id, "FAILED", result={"reason": deny[1],
                                                "code": deny[0]})
            except Exception:
                pass
        return {"ok": False, "err": f"ریسک: {deny[1]}", "code": deny[0]}
    if deny:
        exp_f = {}          # sell: ادامه بدون فیلدهای نرخ‌محور
    val_usdt = normalize_usdt(nb, val, (exp_f or {}).get("usdtirt"))
    cash_usdt = normalize_usdt(nb, cash, (exp_f or {}).get("usdtirt"))
    req = {
        "symbol": symbol, "market": nb["market"], "side": action,
        # v9.4 Phase14 (P0-1) — دستی هم op صریح: buy/لانگ = OPEN؛
        # sell اسپات = CLOSE (کاهش)؛ sell مارجین = OPEN (شورت!)
        "op": "CLOSE" if (mode == "spot" and action == "sell") else "OPEN",
        "amount": amount, "price": price or 0, "mode": mode,
        "leverage": leverage,
        "order_value_usdt": val_usdt,
        "open_count": len(engine.state.get("open") or {}),
        "cash_usdt": cash_usdt,
        # v9.4 Phase22 (P0-2 ممیزی) — قیمت دستی مهر زمانی ندارد؛
        # None می‌رود و ریسک در Live جهت OPEN را رد می‌کند
        # (stale_price_unknown)؛ paper و CLOSE (فروش موجودی)
        # مجازند — اصل خروج آزاد. مهر price_ts_ms اگر داده شد
        # (GUI: لحظهٔ کلید کاربر) سن واقعی محاسبه می‌شود.
        # v9.6 §6 (ممیزی) — مهر آینده/منفی نامعتبر است: سن صفرِ
        # ساختگی دورزدن گیت تازگی است؛ رد قطعی با کد صریح.
        "price_age_sec": (max(0.0, (time.time() * 1000
                                    - (price_ts_ms or 0)) / 1000.0)
        if price_ts_ms and price_ts_ms <= time.time() * 1000.0 + 500.0
        else None),
        "manual": True, "dry_run": bool(engine.cfg.get("dry_run")),
    }
    req.update(exp_f or {})
    ap = _evaluate(engine, req)
    if not ap.ok:
        engine.log("risk_denied", oid=oid, code=ap.code, msg=ap.message,
                  details=ap.details, origin="manual")
        # v9.6 P1-3 — رد ریسک: intent → FAILED (نه ماندن در SENDING)
        if intent_id and st_int is not None:
            try:
                st_int.set_user_intent_state(
                    intent_id, "FAILED",
                    result={"reason": ap.message, "code": ap.code})
            except Exception:
                pass
        return {"ok": False, "err": f"ریسک: {ap.message}",
                "code": ap.code}
    # v9.4 Phase22 (P1) — مهر dedupe فقط پس از عبور ریسک: ردِ سقف/
    # توقف نباید retry بلافاصلهِ بعد از رفع سقف را ببندد؛ «سفارش
    # ثبت‌شده» همان است که ریسک پاس کرده و به ارسال رسیده.
    # v9.5 Phase23: فقط فراخوانِ بدون intent_id مهر می‌شود (مسیر
    # intent_id با ledger meta مدیریت می‌شود).
    if not intent_id:
        _stamp_manual_submit(engine, m_sig)
    sig = "LONG" if action == "buy" else "SHORT"
    # v9.5.1 P0-1 (ممیزی) — ترد per-order: mode/leverage/op صریح
    # روی خود سفارش حمل می‌شوند (تک‌منبع حقیقت)؛ _submit دیگر از
    # engine.cfg حدس نمی‌زند. op همان تفسیر ریسک است (P1-3):
    # فروش اسپات = CLOSE (کاهش)؛ فروش مارجین = OPEN (شورت).
    op = "CLOSE" if (mode == "spot" and action == "sell") else "OPEN"
    order = {"price": price or 0, "amount": amount, "notional": val,
             "client_order_id": oid,
             "mode": mode, "leverage": leverage, "op": op,
             "origin": "manual", "intent_user": intent_id}
    stop_px = None
    try:
        card, _ = engine.build_card(symbol)
        if card:
            stop_px = card["stop_long"] if sig == "LONG" else card["stop_short"]
    except Exception:
        stop_px = None
    r = _submit(engine, oid, symbol, nb, sig, order, stop_px, ap,
                 price_ts_ms=price_ts_ms)
    if r.get("executed") and getattr(engine, "store", None):
        engine.store.record("order_submitted", oid=oid, payload={
            "origin": "manual", "symbol": symbol, "market": nb["market"],
            "side": action, "amount": amount, "price": price or 0,
            "mode": mode, "leverage": leverage,
            "dry_run": bool(r.get("dry_run"))})
    if r.get("executed"):
        result = {"ok": True, "dry_run": r.get("dry_run"),
                  "oid": r.get("order_id"),
                  "price": r.get("price"), "amount": r.get("amount")}
        # v9.5 Phase23 — فقط نتیجهٔ موفق ثبت می‌شود: intentِ ردشده
        # توسط ریسک سفارشی نساخته → retry باید آزاد بماند.
        # v9.5.1 P0-3 (ممیزی) — «except: pass» حذف شد: اگر ذخیرهٔ
        # نتیجه شکست بخورد، intent را به UNKNOWN می‌بریم (نه
        # COMPLETED) تا فراخوانی بعدی همان intent سفارش دومی
        # نسازد؛ کاربر پیام صریح می‌گیرد.
        if intent_id and st_int is not None:
            try:
                st_int.set_meta(ikey, {"t": time.time(),
                                       "result": result})
                st_int.set_user_intent_state(
                    intent_id, "COMPLETED",
                    api_id=r.get("order_id"), result=result)
            except Exception as e:
                engine.log("intent_result_store_failed",
                           intent_id=intent_id, err=str(e)[:120])
                try:
                    st_int.set_user_intent_state(intent_id, "UNKNOWN")
                except Exception:
                    pass
        return result
    # v9.5.1 P0-3 — ریسک/adapter رد کرد: intent آزاد می‌شود تا
    # retry کاربر (پس از رفع دلیل رد) بپذیرفته شود؛ FAILED ثبت
    # می‌شود برای ردپای ممیزی.
    # v9.6 P1-3 (ممیزی) — تفکیک حالت: خطای «مبهم» (ORDER_UNKNOWN
    # در _submit) به intent کاربر هم UNKNOWN می‌رود و پاسخ کاربر
    # صادق است: سفارش ممکن است روی صرافی باشد؛ نه «FAILED» گمراه‌کننده.
    if intent_id and st_int is not None:
        ambiguous = bool(r.get("order_unknown"))
        try:
            st_int.set_user_intent_state(
                intent_id, "UNKNOWN" if ambiguous else "FAILED",
                result={"reason": r.get("reason"),
                        "ambiguous": ambiguous,
                        "client_order_id": r.get("client_order_id")})
        except Exception:
            pass
    return {"ok": False, "err": r.get("reason", "خطای اجرا"),
            "order_unknown": bool(r.get("order_unknown")),
            "client_order_id": r.get("client_order_id"),
            "code": r.get("code")}


def paper_fill(engine, oid, nb, sig, order, stop_px):
    import os
    """v9.4 Phase4 (F4) — adapter پرشدگی paper با seed قطعی.

    رفتار با digest oid تعیین می‌شود (تکرارپذیر در تست):
      ~۸۰٪ fill کامل (slip کوچک ≤ ۰.۱٪)، ~۱۵٪ fill جزئی ۴۰–۸۰٪،
      ~۵٪ reject. خروجی مانند order_status صرافی:
      {"status": Filled/PartiallyFilled/Rejected, "executedAmount",
       "averagePrice"} — همان قرارداد live.

    v9.8.1 (ممیزی دوم P1-3) — مدل اجرای واقعی‌تر:
      - Spread: قیمت پرشدگی از میانهٔ bid/ask (نیم‌اسپرد ۰.۰۵٪ در
        ضرر سفارش‌گذار؛ نه قیمت وسط) — قبلاً limit هم گاهی بهتر از
        مید پر می‌شد.
      - Limit-بودن: سفارش limit «همیشه» پر نمی‌شود — اگر قیمت بعدی
        به سمت نامساعد حرکت کند (roll>=97) → limit اصلاً پر نمی‌شود
        (status=New→موجودیت صفر = همان Rejected قرارداد paper).
      - تأخیر: fill_delay_ms ثبت می‌شود (۰۰-۳۰۰ms) — برای پایش
        اسلیپیج زمانی در paper.
      - Market impact: سفارش‌های بزرگ (>۲۵٪ حجم کندل فرضی) ضریب
        لغزش اضافه می‌گیرند.

    v9.9.1 PHASE 3 (ممیزی چهارم §۳) — ایزوله‌سازی Paper Exchange:
      این adapter «شبیه‌ساز داخلی» است و هرگز نباید به صرافی واقعی
      ضربه بزند. در حالت تست (APEX_TEST_NET_GUARD=1) هر تماس
      outbound از طریق engine.client من حتی در این جا هم غیرمجاز
      تلقی می‌شود؛ ما خودش هیچ client call انجام نمی‌دهیم — فقط
      شبیه‌سازی ریاضی روی order/px داده‌شده (بدون هیچ I/O).
    """
    import hashlib
    # v9.9.1 PHASE 3 — شبیه‌ساز pure: هیچ تماس شبکه/صرافی در این
    # تابع مجاز نیست (تست نگهبان شبکه این را assert می‌کند).
    h = int(hashlib.sha256(oid.encode()).hexdigest(), 16)
    roll = (h % 100)
    # v9.8.1 — حالت تست: suiteهای ESM ورود قطعی لازم دارند
    # (رفتار production هیچ تغییری نمی‌کند؛ فقط env صریح تست)
    _tf = os.environ.get("APEX_TEST_FILL")
    if _tf == "fill":
        slip = 5e-4
        px = float(order["price"] or 0) * (1.0 + slip)
        return {"status": "Filled",
                "executedAmount": order["amount"],
                "averagePrice": px, "fill_delay_ms": 100,
                "model": "test-fill"}
    if _tf == "partial":
        # تست F1-4: نصف سفارش پر می‌شود (ادامه از paper_fill واقعی
        # با reconcile بعدی — TTL/expiry مسیر ESM)
        slip = 5e-4
        px = float(order["price"] or 0) * (1.0 + slip)
        return {"status": "PartiallyFilled",
                "executedAmount": order["amount"] * 0.5,
                "averagePrice": px, "fill_delay_ms": 120,
                "model": "test-partial"}
    # نیم‌اسپرد ۰.۰۵٪ همیشه در ضرر (bid برای sell، ask برای buy)
    half_spread = 5e-4
    # market impact: سفارش بزرگ → لغزش بیشتر (تقریب خطی)
    notional = float(order.get("price") or 0) * \
        float(order.get("amount") or 0)
    impact = 0.0
    if notional > 20000:
        impact = min(1e-3, (notional - 20000) / 20000 * 2e-4)
    if roll < 5:
        return {"status": "Rejected", "executedAmount": 0.0,
                "averagePrice": 0.0, "fill_delay_ms": 0,
                "model": "v981"}
    # v9.8.1 — limit بی‌پرشدگی: ~۳٪ سفارش‌های limit در حرکت
    # نامساعد اصلاً پر نمی‌شوند (نه‌پرشدگی واقعی limit)
    if roll >= 97:
        return {"status": "New", "executedAmount": 0.0,
                "averagePrice": 0.0, "fill_delay_ms": 0,
                "model": "v981-limit-unfilled"}
    slip = ((h >> 16) % 11 - 5) * 1e-4        # jitter -0.05%..+0.05%
    dir_ = 1 if sig == "LONG" else -1
    # قیمت پرشدگی: مید + نیم‌اسپرد(ضرر) + لغزش + ایمپکت
    px = float(order["price"] or 0) * \
        (1.0 + dir_ * (half_spread + impact) + slip * dir_)
    delay = (h >> 12) % 301                   # 0..300 ms
    if roll < 20:                              # پرشدگی جزئی ۴۰–۸۰٪
        frac = 0.4 + ((h >> 24) % 41) / 100.0
        return {"status": "PartiallyFilled",
                "executedAmount": order["amount"] * frac,
                "averagePrice": px, "fill_delay_ms": delay,
                "model": "v981-partial"}
    return {"status": "Filled", "executedAmount": order["amount"],
            "averagePrice": px, "fill_delay_ms": delay,
            "model": "v981-full"}


def _submit(engine, oid, apex_sym, nb, sig, order, stop_px, approval,
            price_ts_ms=None):
    """هستهٔ مشترک — همان چرخهٔ ESM v9.3 (بدون کپی منطق).

    v9.4 Phase4 (F4): paper هم همان ESM را طی می‌کند — adapter
    `paper_fill` وضعیت پرشدگی را تولید می‌کند و رکورد دقیقاً
    مثل live فیلدهای filled/order_amount/api_id دارد؛ سپس
    `_reconcile_orders` در چرخهٔ بعدی همان استقرار/گارد/تأیید را
    درایو می‌کند (چرخهٔ عمر Paper == Live، فقط لایهٔ اجرا فرق دارد).
    v9.5 Phase24: price_ts_ms مهر سن قیمت روی رکورد open ذخیره
    می‌شود (تازگی قیمت برای راستی‌آزمایی بعدی probe/audit).
    """
    import uuid
    from nobitex_client import NobitexAPIError, NobitexUnknownOrder
    # v9.4 Phase15 (P0-1) — intent-first: سفارش «قبل از ارسال» در
    # لجر دائمی ثبت می‌شود؛ تایم‌اوت/کرش بعد از ارسال → UNKNOWN،
    # نه «رد شده». اسکن بعدی intent های UNKNOWN را می‌بیند و
    # سفارش تکراری نمی‌فرستد (reconcile/قفل بازیابی).
    st_ = getattr(engine, "store", None)
    # v9.5.1 P0-1/P1-3/P2 (ممیزی) — ترد per-order: mode/leverage/
    # op/origin از خود سفارش (تک‌منبع حقیقت)؛ engine.cfg فقط
    # مقادیر پیش‌فرضِ مسیر خودکار است و مسیر دستی هرگز از آن
    # حدس زده نمی‌شود. op بدون بازتفسیر از sig به لجر می‌رود.
    order_mode = order.get("mode") or engine.cfg.get("mode", "spot")
    order_lev = order.get("leverage") or \
        (engine.cfg.get("leverage", 1) if order_mode == "margin" else 1)
    order_op = order.get("op") or \
        ("OPEN" if sig in ("LONG", "SHORT") else "?")
    order_origin = order.get("origin") or \
        approval.details.get("origin", "auto")
    if st_ is not None:
        st_.record_intent(oid, order_origin,
                          apex_sym, nb["market"], sig,
                          order_op,
                          order_mode, order["amount"],
                          order["price"], order.get("notional"),
                          stop_px,
                          order_lev)
    # v9.8.1 (P0-3/§۳.۴ ممیزی) — گیت مسیر پول: سفارش margin واقعی
    # (dry_run=False) ممنوع تا مدل وثیقه/لیکوییداسیون کامل شود؛
    # paper مارجین (تست ESM) مجاز می‌ماند.
    if order_mode == "margin" and not engine.cfg.get("dry_run", True):
        engine.log("order_rejected", oid=oid, symbol=apex_sym,
                   reason="margin_live_disabled_v981")
        # v9.9 PHASE 6 (P0-04) — رد قبل از ارسال = intent نهایی
        # (FAILED؛ سفارشی به صرافی نرفت تا UNKNOWN بماند)
        if st_ is not None:
            st_.set_intent_state(oid, "FAILED",
                                 detail="margin_live_disabled_v981")
            if order.get("intent_user"):
                st_.set_user_intent_state(order["intent_user"],
                                          "FAILED")
        return {"executed": False,
                "reason": "مارجین live در v9.8.1 غیرفعال است "
                          "(مدل لیکوییداسیون پیاده نشده)"}
    if engine.cfg.get("dry_run"):
        engine.log("submission_paper", oid=oid, symbol=apex_sym,
                   side=sig, amount=order["amount"], price=order["price"],
                   origin=order_origin)
        sim = paper_fill(engine, oid, nb, sig, order, stop_px)
        paper_id = "P" + oid[-8:]
        st = (sim.get("status") or "").lower()
        # v9.9 PHASE 6 (P0-04) — Intent در مسیرهای بی‌اجرا «نهایی»
        # می‌شود؛ قبلاً PENDING_SEND می‌ماند → بعد از restart به‌عنوان
        # intent نامعلوم بررسی می‌شد (recovery lock بی‌مورد).
        if st in ("rejected",):
            engine.log("paper_rejected", oid=oid,
                       reason="adapter-reject")
            if st_ is not None:
                # ردِ شبیه‌سازی‌شده = نهایی قطعی (سفارش هرگز به
                # صرافی واقعی نرفته — قفل بازیابی بی‌معنی است)
                st_.set_intent_state(oid, "REJECTED",
                                     detail="paper-adapter-reject")
                if order.get("intent_user"):
                    st_.set_user_intent_state(order["intent_user"],
                                              "REJECTED")
            return {"executed": False, "dry_run": True,
                    "reason": "paper:adapter-reject"}
        # v9.8.1 (P1-3) — limit بی‌پرشدگی: سفارش limit در حرکت
        # نامساعد پر نمی‌شود → رکورد ساخته نمی‌شود؛ اسکن بعدی
        # می‌تواند قیمت بهتری بگیرد (مثل رفتار live limit).
        if st == "new":
            engine.log("paper_limit_unfilled", oid=oid,
                       model=sim.get("model"))
            if st_ is not None:
                # بی‌پرشدگی limit در paper = نهایی (نه ارسال واقعی)؛
                # CANCELED چون سفارش واقعی روی صرافی وجود ندارد
                st_.set_intent_state(oid, "CANCELED",
                                     detail="paper-limit-unfilled")
                if order.get("intent_user"):
                    st_.set_user_intent_state(order["intent_user"],
                                              "CANCELED")
            return {"executed": False, "dry_run": True,
                    "reason": "paper:limit-unfilled (قیمت به سمت "
                              "نامساعد حرکت کرد)"}
        filled = float(sim.get("executedAmount") or 0)
        avg_px = float(sim.get("averagePrice") or order["price"] or 0)
        with engine._lock:
            engine.state["open"][oid] = {
                "symbol": apex_sym, "market": nb["market"], "signal": sig,
                "price": order["price"], "amount": order["amount"],
                "order_amount": order["amount"], "filled": filled,
                "avg_price": avg_px,
                "value": (order["price"] or 0) * order["amount"],
                "dry_run": True, "t": time.time(),
                "price_ts_ms": price_ts_ms,
                "mode": order_mode,
                "leverage": order_lev if order_mode == "margin" else 1,
                "dst": nb["dst"], "stop_px": stop_px,
                "api_id": paper_id, "paper_adapter": True,
                "manual": order_origin == "manual",
            }
            engine._save_state()
        esm = engine._esm(oid, engine.state["open"][oid])
        esm.entry_submitted(paper_id, order["amount"], order["price"],
                           order_mode,
                           order_lev if order_mode == "margin" else 1,
                           nb["dst"], stop_px, oid)
        # entry_submitted رکورد را بازنویسی می‌کند (filled=0) — فلگ‌های
        # adapter و پرشدگی seed-دار باید «بعد از» آن دوباره ثبت شوند
        with engine._lock:
            engine.state["open"][oid]["paper_adapter"] = True
        esm.fill_update(filled, avg_px)
        # adapter پرشدگی جزئی → همان گذار ENTRY_PENDING زنده
        if st == "partiallyfilled" and 0 < filled < order["amount"]:
            esm.entry_pending()
        with engine._lock:
            engine._save_state()
        engine.log("paper_order_recorded", oid=oid, paper_id=paper_id,
                   status=st, filled=filled, avg_price=avg_px)
        if st_ is not None:
            st_.set_intent_state(oid, "SIMULATED", api_id=paper_id)  # P0-1
            if order.get("intent_user"):
                st_.set_user_intent_state(order["intent_user"],
                                          "COMPLETED", api_id=paper_id)
        return {"executed": True, "dry_run": True, "order_id": paper_id,
                "price": avg_px, "amount": order["amount"]}
    try:
        stop_px = stop_px or engine._signal_stop(apex_sym, sig) \
            if hasattr(engine, "_signal_stop") else stop_px
        # v9.5.1 P0-1 (ممیزی) — مسیر API از mode خودِ سفارش:
        # انتخاب کاربر (GUI/بله) هرگز توسط cfg موتور بازتفسیر نمی‌شود
        if order_mode == "margin":
            otype = "buy" if sig == "LONG" else "sell"
            r = engine.client.margin_add_order(
                otype, nb["src"], nb["dst"], order["amount"], order["price"],
                execution="limit", leverage=order_lev,
                client_order_id=oid)
            o = r.get("order", {})
            oid_real = o.get("id")
        else:
            otype = "buy" if sig == "LONG" else "sell"
            r = engine.client.spot_add_order(
                otype, nb["src"], nb["dst"], order["amount"], order["price"],
                execution="limit", client_order_id=oid)
            o = r.get("order", {})
            oid_real = o.get("id") or oid
        with engine._lock:
            engine.state["open"][oid] = {
                "symbol": apex_sym, "market": nb["market"], "signal": sig,
                "price": order["price"], "amount": order["amount"],
                "order_amount": order["amount"], "filled": 0.0,
                "value": order["notional"], "dry_run": False,
                "price_ts_ms": price_ts_ms,
                "mode": order_mode,
                "leverage": order_lev if order_mode == "margin" else 1,
                "dst": nb["dst"], "stop_px": stop_px,
                "api_id": oid_real, "t": time.time(),
                "manual": order_origin == "manual"}
            engine._save_state()
        esm = engine._esm(oid, engine.state["open"][oid])
        esm.entry_submitted(oid_real, order["amount"], order["price"],
                           order_mode,
                           order_lev if order_mode == "margin" else 1,
                           nb["dst"], stop_px, oid)
        with engine._lock:
            engine._save_state()
        if st_ is not None:
            st_.set_intent_state(oid, "SENT", api_id=oid_real)  # P0-1
            # v9.5.1 P0-3 — intent کاربر تا SENT رسید؛ COMPLETED
            # در فراخوان (با نتیجهٔ نهایی) علامت می‌خورد
            if order.get("intent_user"):
                st_.set_user_intent_state(order["intent_user"],
                                          "SENT", api_id=oid_real)
        engine.log("order_live", symbol=apex_sym, market=nb["market"],
                   signal=sig, price=order["price"], amount=order["amount"],
                   api_id=oid_real, client_order_id=oid,
                   origin=order_origin)
        # v9.5.1 P2 (ممیزی) — پاسخ live مقدار/قیمت ورودی را هم
        # برمی‌گرداند (fallback) تا فراخوان (GUI/بله) خالی نگیرد
        return {"executed": True, "dry_run": False, "order_id": oid_real,
                "client_order_id": oid,
                "price": order["price"], "amount": order["amount"]}
    except NobitexUnknownOrder as e:
        # v9.7 (ممیزی دوم P0-R3) — POST تغییردهنده بدون retry کور:
        # پاسخ گم شد → وضعیت واقعاً نامعلوم است (نه APIError).
        # همان مسیر fail-closed بالای ORDER_UNKNOWN: قفل recovery +
        # intent ORDER_UNKNOWN؛ resolve فقط با استعلام client_order_id.
        engine.log("order_unknown", symbol=apex_sym,
                   client_order_id=oid, origin="service")
        if st_ is not None:
            st_.set_intent_state(oid, "ORDER_UNKNOWN",
                                 detail="post_response_lost",
                                 bump_attempt=True)
        with engine._lock:
            rec = engine.state.setdefault("recovery", {})
            if oid not in rec:
                rec[oid] = {"reason": "order_unknown",
                            "code": "PostResponseLost", "t": time.time()}
                engine._save_state()
        return {"executed": False, "dry_run": False,
                "reason": "ORDER_UNKNOWN — سفارش ممکن است ثبت شده "
                          "باشد؛ تا reconcile قفل ورود فعال است",
                "order_unknown": True, "client_order_id": oid,
                "code": "PostResponseLost"}
    except NobitexAPIError as e:
        engine.log("order_error", symbol=apex_sym, code=e.code, msg=e.message,
                   client_order_id=oid, origin="service")
        # v9.4 Phase15 (P0-1) — خطای شبکه بعد از ارسال ممکن است
        # یعنی سفارش روی صرافی ثبت شده ولی پاسخ گم شده (timeout/
        # NetworkError/Unreachable/5xx). این «UNKNOWN» است نه FAILED:
        # FAILED فقط وقتی صرافی صراحتاً رد کرده (رشتهٔ کد معلوم).
        ambiguous = str(e.code) in (
            "NetworkError", "Unreachable", "Timeout") or \
            (isinstance(getattr(e, "http", None), int) and e.http >= 500)
        if st_ is not None:
            st_.set_intent_state(
                oid, "ORDER_UNKNOWN" if ambiguous else "FAILED",
                detail=f"[{e.code}] {e.message}",
                bump_attempt=True)
        if ambiguous:
            # قفل بازیابی همان لحظه — ورود جدید تا resolve مسدود
            with engine._lock:
                rec = engine.state.setdefault("recovery", {})
                if oid not in rec:
                    rec[oid] = {
                        "reason": "order_unknown", "code": e.code,
                        "msg": e.message, "t": time.time()}
                    engine._save_state()
            return {"executed": False, "dry_run": False,
                    "reason": "ORDER_UNKNOWN — سفارش ممکن است ثبت شده "
                              "باشد؛ تا reconcile قفل ورود فعال است",
                    "order_unknown": True, "client_order_id": oid,
                    "code": e.code}
        return {"executed": False, "reason": f"[{e.code}] {e.message}"}
