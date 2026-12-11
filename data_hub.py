#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9.3 Stabilization — دیتاهاب: همگام‌سازی همهٔ دیتای نوبیتکس.

عمومی + احرازشده، thread-امن، نرخ محترم، خطای per-item بدون کرش کل.

تقویت v9.3 (فاز ۴ پرامپت):
- فرادادهٔ هر منبع در `source_meta`: last_ok/last_try/latency/freshness/
  error/retries — خطاها دیگر «قفل از کد قبلی» نیستند و
  last_sync فقط پس از موفقیت واقعی معنی دارد.
- snapshot(): کپی عمیق غیرقابل‌تغییر (consumers رفرنس mutable داخلی
  نمی‌گیرند).
- validate_ohlcv(): کیفیت داده (قیمت مثبت، OHLC سازگار، تایم‌سری صعودی،
  کندل تکراری/آینده، حجم معتبر) — دادهٔ ردشده گزارش می‌شود، «ساخته»
  نمی‌شود (هیچ ترمیم مالی معنا-آفرین).
"""

import copy
import math
import threading
import time

from nobitex_client import NobitexAPIError

SOURCES = ("profile", "wallets_spot", "wallets_margin", "pnl_weekly",
           "open_orders", "positions", "margin_markets", "options",
           "market_stats")


class DataHub:
    def __init__(self, client, state_dir):
        self.client = client
        self.state_dir = state_dir
        self._lock = threading.RLock()
        self.data = {"profile": None, "wallets_spot": [], "wallets_margin": [],
                     "pnl_weekly": [], "open_orders": [], "positions": [],
                     "margin_markets": {}, "options": None, "usdtirt": 0.0,
                     "market_stats_all": {}, "last_sync": 0.0, "errors": {}}
        self.assets = []
        # v9.3 — سلامت هر منبع (جای برچسب کهنه/خطای paste شده)
        self.source_meta = {k: {"last_ok": 0.0, "last_try": 0.0,
                                "latency_ms": 0.0, "error": None,
                                "retries": 0}
                            for k in SOURCES}

    # ─── helpers
    def _err(self, key, e):
        """ثبت خطای منبع در فراداده + errors (بدون پاک‌شدن سایر بخش‌ها)."""
        m = self.source_meta.setdefault(
            key, {"last_ok": 0.0, "last_try": 0.0, "latency_ms": 0.0,
                  "error": None, "retries": 0})
        m["error"] = f"[{getattr(e, 'code', '?')}] {getattr(e, 'message', e)}"[:180]
        m["retries"] = int(m.get("retries", 0)) + 1
        self.data["errors"][key] = m["error"]

    def _ok(self, key, t0):
        m = self.source_meta.setdefault(
            key, {"last_ok": 0.0, "last_try": 0.0, "latency_ms": 0.0,
                  "error": None, "retries": 0})
        m["last_ok"] = time.time()
        m["latency_ms"] = round((time.time() - t0) * 1000.0, 1)
        m["error"] = None
        m["retries"] = 0
        self.data["errors"].pop(key, None)

    def _try(self, key, fn):
        """اجرای یک منبع با زمان‌سنجی و فراداده — نتیجه یا None."""
        t0 = time.time()
        self.source_meta.setdefault(
            key, {}).setdefault("retries", 0)
        self.source_meta[key]["last_try"] = t0
        try:
            r = fn()
        except NobitexAPIError as e:
            self._err(key, e)
            return None
        self._ok(key, t0)
        return r

    @staticmethod
    def _f(x):
        try:
            return float(x or 0)
        except (TypeError, ValueError):
            return 0.0

    # ─── sync
    def sync(self, assets=None):
        """همهٔ دیتاها را تازه می‌کند؛ هر بخش مستقل، خطا باقی را نمی‌برد."""
        if assets is not None:
            self.assets = [a.strip().upper() for a in assets if a and a.strip()]
        with self._lock:
            # پروفایل
            r = self._try("profile", self.client.profile)
            if r is not None:
                self.data["profile"] = r.get("profile") or r
            # کیف‌ها
            for wtype, key in (("spot", "wallets_spot"), ("margin", "wallets_margin")):
                r = self._try(key, lambda w=wtype: self.client.wallets_list(wtype=w))
                if r is not None:
                    ws = r.get("wallets", []) or []
                    for w in ws:
                        w["_wtype"] = wtype
                    self.data[key] = ws
            # سود/زیان هفتگی
            r = self._try("pnl_weekly", self.client.portfolio_weekly)
            if r is not None:
                self.data["pnl_weekly"] = r.get("data", []) or []
            # سفارش‌های باز
            r = self._try("open_orders",
                          lambda: self.client.orders_list(status="open", details=2))
            if r is not None:
                self.data["open_orders"] = r.get("orders", []) or []
            # موقعیت‌های فعال
            r = self._try("positions",
                          lambda: self.client.positions_list(status="active"))
            if r is not None:
                self.data["positions"] = r.get("positions", []) or []
            # بازارهای مجاز تعهدی
            r = self._try("margin_markets", self.client.margin_markets)
            if r is not None:
                self.data["margin_markets"] = r.get("markets", {}) or {}
            # گام‌ها/حداقل‌ها
            r = self._try("options", self.client.options)
            if r is not None:
                self.data["options"] = r
            # stats همهٔ بازارها (عمومی) + نرخ تتر از همان پاسخ
            t0 = time.time()
            self.source_meta.setdefault("market_stats", {}).setdefault("retries", 0)
            try:
                r = self.client.market_stats()
                st = r.get("stats") or {}
                self.data["market_stats_all"] = st
                self.data["usdtirt"] = self._f(
                    (st.get("usdt-rls") or {}).get("latest"))
                self._ok("market_stats", t0)
                # last_sync فقط وقتی هستهٔ بازار (stats) موفق بود
                self.data["last_sync"] = time.time()
            except (NobitexAPIError, ValueError) as e:
                self._err("usdtirt", e)
        return self.snapshot()

    # ─── snapshot (v9.3) — کپی غیرقابل‌تغییر برای مصرف‌کننده
    def snapshot(self):
        """کپی عمیق دادهٔ فعلی + فرادادهٔ منابع — consumers رفرنس داخلی نمی‌گیرند."""
        with self._lock:
            snap = copy.deepcopy(self.data)
            snap["source_meta"] = {k: dict(v) for k, v in
                                   self.source_meta.items()}
            now = time.time()
            for m in snap["source_meta"].values():
                m["age_sec"] = round(now - (m.get("last_ok") or 0), 1)
                m["fresh"] = (m.get("last_ok") or 0) > 0 and \
                    m["age_sec"] <= 300.0
        return snap

    def source_health(self):
        """سلامت منابع برای GUI/runner — [{'key','ok','age_sec','error'}]"""
        with self._lock:
            now = time.time()
            out = []
            for k, m in self.source_meta.items():
                out.append({
                    "key": k,
                    "ok": bool(m.get("last_ok")),
                    "age_sec": round(now - (m.get("last_ok") or 0), 1),
                    "latency_ms": m.get("latency_ms", 0.0),
                    "retries": m.get("retries", 0),
                    "error": m.get("error"),
                })
            return out

    # ─── اعتبارسنجی کیفیت OHLC (v9.3) — بدون ترمیم مالی
    @staticmethod
    def validate_ohlcv(df, now_ms=None):
        """اعتبارسنجی کندل‌ها — خروجی: dict(issues, rows_ok, clean).

        قواعد: ts صعودی و یکتا؛ ts آینده نه؛ قیمت‌های مثبت؛
        low ≤ open/close ≤ high (کندل ناقص = رد ردیف)؛ حجم منفی نه.
        v9.4 Phase15 (P0-3/P0-4):
          - دادهٔ ragged (طول نابرابر ستون‌ها) → issue بدون کرش؛
          - «clean»: ماسک بولی ردیف‌های سالم؛ تحلیل باید فقط روی
            این ردیف‌ها اجرا شود (validator شناسایی می‌کند ولی
            حذف نمی‌کرد — ممیزی بیرونی). ردیف سالم = تمام فیلدها
            موجود و مجاز. هیچ مقداری «اصلاح/ساخته» نمی‌شود.
        """
        issues = []
        if not isinstance(df, dict) or not df.get("ts"):
            return {"issues": ["no_data"], "rows_ok": 0, "clean": []}
        n = len(df["ts"])
        now_ms = now_ms or time.time() * 1000
        # v9.7 (ممیزی دوم 2.2) — تبدیل غیرعددی باید نتیجهٔ کنترل‌شده
        # بدهد نه ValueError/TypeError که کل اسکن را بکشد (بازتولید
        # ممیز: float('abc') → کرش). ردیف غیرعددی = dirty و ماسک False.
        ts = []
        non_numeric = 0
        for x in df["ts"]:
            try:
                ts.append(float(x))
            except (TypeError, ValueError):
                non_numeric += 1
                ts.append(float("nan"))
        if non_numeric:
            issues.append(f"non_numeric_ts:{non_numeric}")
        # یکتایی/ترتیب
        dup = sum(1 for i in range(1, n) if ts[i] == ts[i - 1])
        if dup:
            issues.append(f"duplicate_ts:{dup}")
        back = sum(1 for i in range(1, n) if ts[i] < ts[i - 1])
        if back:
            issues.append(f"out_of_order:{back}")
        fut = sum(1 for t in ts if t > now_ms + 600_000)
        if fut:
            issues.append(f"future_ts:{fut}")
        bad_px = bad_ohlc = bad_vol = ragged = 0
        o = df.get("open") or [0] * n
        h = df.get("high") or [0] * n
        l = df.get("low") or [0] * n
        c_ = df.get("close") or [0] * n
        v = df.get("volume") or [0] * n
        # Phase15 (P0-3) — طول نابرابر ستون‌ها: نه کرش، نه سکوت؛
        # ردیف‌هایی که فیلدشان نیست «ragged» شمرده می‌شوند.
        if not all(len(a) == n for a in (o, h, l, c_, v)):
            issues.append("ragged_columns")
            ragged = n
        # Phase15 (P0-4) — ماسک موقعیتی هم‌طول ts: True = ردیف سالم
        mask = [False] * n
        for i in range(n):
            if ragged and any(i >= len(a) for a in (o, h, l, c_, v)):
                continue
            # v9.7 (ممیزی دوم 2.2) — ردیف با ts غیرعددی (nan) dirty است
            try:
                if math.isnan(ts[i]):
                    continue
            except (TypeError, ValueError, IndexError):
                continue
            oi, hi, li, ci, vi = (o[i], h[i], l[i], c_[i], v[i])
            if min(oi, hi, li, ci) <= 0:
                bad_px += 1
                continue
            if not (li <= oi <= hi and li <= ci <= hi):
                bad_ohlc += 1
                continue
            if vi < 0:
                bad_vol += 1
                continue
            mask[i] = True
        rows_ok = sum(mask)
        if bad_px:
            issues.append(f"nonpositive_price:{bad_px}")
        if bad_ohlc:
            issues.append(f"ohlc_inconsistent:{bad_ohlc}")
        if bad_vol:
            issues.append(f"negative_volume:{bad_vol}")
        return {"issues": issues, "rows_ok": rows_ok,
                "rows_total": n, "clean_mask": mask}

    # ─── خلاصه‌های آمادهٔ مصرف (رفتار عینی حفظ شده)
    def margin_allowed(self, market):
        m = (self.data.get("margin_markets") or {}).get(market.upper()) or {}
        return bool(m.get("buyEnabled")), bool(m.get("sellEnabled")), \
            int(self._f(m.get("maxLeverage")) or 1)

    def brief(self, engine=None):
        """خلاصهٔ وضعیت برای ربات (فارسی ساده)."""
        usdtirt = self._f(self.data.get("usdtirt"))
        spot_rls = sum(self._f(w.get("balance")) if (w.get("currency") or "").lower() == "rls"
                      else 0 for w in self.data.get("wallets_spot", []))
        n_pos = len(self.data.get("positions") or [])
        n_ord = len(self.data.get("open_orders") or [])
        L = ["📊 وضعیت حساب شما:"]
        L.append(f"• کیف‌های اسپات: {len(self.data.get('wallets_spot') or [])} عدد"
                 f" | کیف تعهدی: {len(self.data.get('wallets_margin') or [])} عدد")
        if usdtirt:
            L.append(f"• دلار آزاد (تتر): {usdtirt:,.0f} ریال")
        L.append(f"• سفارش باز: {n_ord} | موقعیت تعهدی باز: {n_pos}")
        age = time.time() - (self.data.get("last_sync") or 0)
        L.append("• آخرین همگام‌سازی: " + ("همین حالا" if age < 120 else
                 f"{int(age // 60)} دقیقه پیش"))
        if self.data.get("errors"):
            L.append(f"⚠ {len(self.data['errors'])} بخش دیتا خطا داشت (ژورنال را ببین)")
        return "\n".join(L)

    def suggestions(self, engine):
        """پیشنهادهای اخیر خرید/فروش از آخرین اسکن موتور — برای منوی دستی ربات."""
        cards = (getattr(engine, "state", {}) or {}).get("last_cards") or {}
        out = []
        for c in (cards.values() if isinstance(cards, dict) else cards):
            sig = c.get("signal")
            if sig not in ("LONG", "SHORT"):
                continue
            out.append({
                "symbol": c.get("symbol", ""),
                "action": "buy" if sig == "LONG" else "sell",
                "label": ("خرید" if sig == "LONG" else "فروش") + " " + c.get("symbol", ""),
                "price": c.get("price"),
                "stop": c.get("stop"),
                "entry": c.get("entry"),
            })
        return out
