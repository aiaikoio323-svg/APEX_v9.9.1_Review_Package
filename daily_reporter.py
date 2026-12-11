#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v7 — گزارشگر پایان روز.

در پایان هر روز (پیش‌فرض ۲۳:۵۰ تهران) این گزارش تهیه و «به ربات» تحویل داده می‌شود:
  ۱) کل دارایی پرتفوی اسپات + تعهدی (کیف‌ها + سود/زیان باز موقعیت‌های تعهدی)
  ۲) ارزش کل به ریال (و تومان) و به دلار (تتر) + تغییر مطلق و درصدی نسبت به دیروز
  ۳) معاملات باز: سفارش‌های باز بازار + موقعیت‌های تعهدی باز + پوزیشن‌های موتور

تحویل چندکاناله:
  - نمایش در برگهٔ «گزارش روزانه» برنامه
  - ذخیرهٔ فایل روزانه: gov-data/daily/YYYY-MM-DD.json + .md
  - ارسال تلگرام (اگر توکن ربات و chat_id در تنظیمات وارد شود)
  - تزریق equity واقعی به موتور معامله (سایز سفارش‌ها بر اساس دارایی واقعی)

ارزش‌گذاری: هر رمزارز با قیمت لحظه‌ای بازار خودش (coin-rls و coin-usdt از
/market/stats)؛ ریال با نرخ USDTIRT به دلار تبدیل می‌شود؛ سود/زیان باز
موقعیت‌ها به ارز مقصد بازار است و با نرخ مناسب تبدیل می‌شود.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from nobitex_client import NobitexAPIError

TEH_TZ = timezone(timedelta(hours=3, minutes=30))
TG_API = "https://api.telegram.org/bot{token}/sendMessage"


def fmt(x, dec=0):
    try:
        return f"{float(x):,.{dec}f}"
    except (TypeError, ValueError):
        return "—"


def fmt_sign(x, dec=0):
    try:
        v = float(x)
        return ("+" if v >= 0 else "−") + f"{abs(v):,.{dec}f}"
    except (TypeError, ValueError):
        return "—"


class DailyReporter:
    def __init__(self, client, state_dir, engine=None,
                 tg_token="", tg_chat="", report_h=23, report_m=50,
                 bale=None):
        self.client = client
        self.engine = engine
        self.bale = bale  # ربات بله (اختیاری): DailyReporter متن + توصیهٔ ساده می‌فرستد
        self.state_dir = state_dir
        self.daily_dir = os.path.join(state_dir, "daily")
        os.makedirs(self.daily_dir, exist_ok=True)
        self.journal_path = os.path.join(state_dir, "daily_journal.jsonl")
        self.tg_token = (tg_token or "").strip()
        self.tg_chat = (tg_chat or "").strip()
        self.report_h = int(report_h)
        self.report_m = int(report_m)
        self.last_text = ""
        self.last_error = ""
        self.last_report_date = ""
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.RLock()
        self._scan_saved_dates()

    # ───────────────────────── ابزارها
    def log(self, kind, **kw):
        rec = {"t": datetime.now(timezone.utc).isoformat(), "kind": kind, **kw}
        try:
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _scan_saved_dates(self):
        dates = []
        if os.path.isdir(self.daily_dir):
            for fn in os.listdir(self.daily_dir):
                if fn.endswith(".json") and "_DEMO" not in fn:
                    d = fn[:-5]
                    if len(d) == 10 and d[4] == "-":
                        dates.append(d)
        self._saved_dates = sorted(dates)
        if self._saved_dates:
            self.last_report_date = self._saved_dates[-1]

    def tehran_now(self):
        return datetime.now(TEH_TZ)

    # ───────────────────────── قیمت‌ها (عمومی — بدون احراز)
    def price_maps(self, coins):
        """قیمت لحظه‌ای هر ارز به ریال و تتر + نرخ USDTIRT."""
        coins = sorted({c.lower() for c in coins if c and c.lower() not in ("rls",)})
        prls, pusdt = {}, {}
        if coins:
            srcs = ",".join(coins)
            for dst, table in (("rls", prls), ("usdt", pusdt)):
                try:
                    r = self.client.market_stats(src=srcs, dst=dst)
                    for k, v in (r.get("stats") or {}).items():
                        if k == "global" or "-" not in k:
                            continue
                        table[k.split("-")[0]] = float(v.get("latest") or 0)
                except NobitexAPIError as e:
                    self.log("price_error", dst=dst, code=e.code, msg=e.message)
        try:
            ru = self.client.market_stats(src="usdt", dst="rls")
            usdtirt = float((ru.get("stats") or {}).get("usdt-rls", {})
                            .get("latest") or 0)
        except (NobitexAPIError, ValueError):
            usdtirt = 0.0
        return prls, pusdt, usdtirt

    # ───────────────────────── ارزش‌گذاری کیف‌ها
    def value_wallets(self, wallets, prls, pusdt, usdtirt):
        """مجموع ریالی/دلاری کیف‌ها به تفکیک اسپات/تعهدی + جدول ریز."""
        agg = {"spot_rls": 0.0, "spot_usdt": 0.0,
               "margin_rls": 0.0, "margin_usdt": 0.0}
        rows = []
        for w in wallets:
            cur = (w.get("currency") or "").lower()
            bal = float(w.get("balance") or 0)
            wtype = w.get("_wtype", "spot")
            if cur == "rls":
                v_rls = bal
                v_usdt = (bal / usdtirt) if usdtirt else 0.0
            elif cur == "usdt":
                v_usdt = bal
                v_rls = bal * usdtirt if usdtirt else 0.0
            else:
                v_rls = bal * prls.get(cur, 0.0)
                pu = pusdt.get(cur)
                if pu:
                    v_usdt = bal * pu
                else:
                    v_usdt = (v_rls / usdtirt) if usdtirt else 0.0
            agg["spot_rls" if wtype == "spot" else "margin_rls"] += v_rls
            agg["spot_usdt" if wtype == "spot" else "margin_usdt"] += v_usdt
            rows.append({"currency": cur, "type": wtype, "balance": bal,
                         "value_rls": v_rls, "value_usdt": v_usdt})
        rows.sort(key=lambda r: r["value_rls"], reverse=True)
        return agg, rows

    # ───────────────────────── معاملات باز
    def open_trades(self):
        """سفارش‌های باز + موقعیت‌های تعهدی باز (از API)."""
        orders, positions = [], []
        try:
            r = self.client.orders_list(status="open", details=2)
            orders = r.get("orders", []) or []
        except NobitexAPIError as e:
            self.log("orders_error", code=e.code, msg=e.message)
            self.last_error = f"سفارش‌ها: [{e.code}] {e.message}"
        try:
            rp = self.client.positions_list(status="active")
            positions = rp.get("positions", []) or []
        except NobitexAPIError as e:
            self.log("positions_error", code=e.code, msg=e.message)
            self.last_error = f"موقعیت‌ها: [{e.code}] {e.message}"
        return orders, positions

    def _position_pnl(self, p, usdtirt):
        """سود/زیان باز موقعیت به ریال (مقصد rls مستقیم؛ usdt با نرخ)."""
        try:
            pnl = float(p.get("unrealizedPNL") or 0)
        except (TypeError, ValueError):
            return 0.0
        dst = (p.get("dstCurrency") or "rls").lower()
        if dst == "usdt" and usdtirt:
            return pnl * usdtirt
        return pnl

    # ─────────────────........ اسنپ‌شات
    def snapshot(self, demo=False):
        now = self.tehran_now()
        date = now.strftime("%Y-%m-%d")
        if demo:
            wallets = self._demo_wallets()
        else:
            wallets = []
            for wtype in ("spot", "margin"):
                try:
                    r = self.client.wallets_list(wtype=wtype)
                    for w in r.get("wallets", []):
                        w["_wtype"] = wtype
                        wallets.append(w)
                except NobitexAPIError as e:
                    self.log("wallets_error", wtype=wtype, code=e.code,
                             msg=e.message)
                    self.last_error = f"کیف {wtype}: [{e.code}] {e.message}"
        coins = [w.get("currency") for w in wallets]
        prls, pusdt, usdtirt = self.price_maps(coins)
        agg, rows = self.value_wallets(wallets, prls, pusdt, usdtirt)
        if demo:
            orders, positions = self._demo_trades()
        else:
            orders, positions = self.open_trades()
        pnl_rls = sum(self._position_pnl(p, usdtirt) for p in positions)
        total_rls = agg["spot_rls"] + agg["margin_rls"] + pnl_rls
        total_usdt = agg["spot_usdt"] + agg["margin_usdt"] + (
            pnl_rls / usdtirt if usdtirt else 0.0)
        snap = {"date": date, "generated_at": now.isoformat(),
                "demo": demo, "usdtirt": usdtirt,
                "spot_rls": agg["spot_rls"], "spot_usdt": agg["spot_usdt"],
                "margin_rls": agg["margin_rls"], "margin_usdt": agg["margin_usdt"],
                "positions_pnl_rls": pnl_rls,
                "total_rls": total_rls, "total_usdt": total_usdt,
                "wallets": rows,
                "open_orders": [{"id": o.get("id"),
                                 "market": f"{o.get('srcCurrency','')}"
                                           f"{o.get('dstCurrency','')}".upper(),
                                 "type": o.get("type"),
                                 "execution": o.get("execution"),
                                 "price": o.get("price"),
                                 "amount": o.get("amount"),
                                 "status": o.get("status")} for o in orders],
                "open_positions": [{"id": p.get("id"),
                                    "market": f"{p.get('srcCurrency','')}"
                                              f"{p.get('dstCurrency','')}".upper(),
                                    "side": p.get("side"),
                                    "leverage": p.get("leverage"),
                                    "entry": p.get("openingPrice") or p.get("entryPrice"),
                                    "liq": p.get("liquidationPrice"),
                                    "pnl": p.get("unrealizedPNL"),
                                    "pnl_pct": p.get("unrealizedPNLPercent"),
                                    "status": p.get("status")} for p in positions],
                "engine_open": dict(self.engine.state["open"])
                if self.engine else {}}
        return snap

    def _demo_wallets(self):
        return [
            {"currency": "btc", "balance": 0.05, "_wtype": "spot"},
            {"currency": "eth", "balance": 1.2, "_wtype": "spot"},
            {"currency": "usdt", "balance": 300.0, "_wtype": "spot"},
            {"currency": "rls", "balance": 500_000_000.0, "_wtype": "spot"},
            {"currency": "rls", "balance": 200_000_000.0, "_wtype": "margin"},
        ]

    def _demo_trades(self):
        orders = [{
            "id": 1001, "srcCurrency": "btc", "dstCurrency": "rls", "type": "buy",
            "execution": "limit", "price": "17000000000", "amount": "0.01",
            "status": "Active"}]
        positions = [{
            "id": 2002, "srcCurrency": "btc", "dstCurrency": "rls", "side": "sell",
            "leverage": "3", "openingPrice": "17800000000",
            "liquidationPrice": "23000000000", "unrealizedPNL": "56000000",
            "unrealizedPNLPercent": "2.8", "status": "active"}]
        return orders, positions

    # ─────────────────........ ذخیره/بازیابی
    def save_snapshot(self, snap):
        d = snap["date"] + ("_DEMO" if snap.get("demo") else "")
        jp = os.path.join(self.daily_dir, d + ".json")
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False, indent=1)
        if not snap.get("demo"):
            if snap["date"] not in self._saved_dates:
                self._saved_dates.append(snap["date"])
                self._saved_dates.sort()
            self.last_report_date = snap["date"]
        return jp

    def load_previous(self, today):
        prevs = [d for d in self._saved_dates if d < today]
        if not prevs:
            return None
        p = os.path.join(self.daily_dir, prevs[-1] + ".json")
        try:
            return json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            return None

    # ─────────────────........ دلتا
    @staticmethod
    def delta(snap, prev):
        if not prev:
            return None
        out = {}
        for k, lab in (("total_rls", "rls"), ("total_usdt", "usdt")):
            a = float(snap.get(k, 0.0))
            b = float(prev.get(k, 0.0))
            out[lab] = a - b
            out[lab + "_pct"] = ((a - b) / b * 100.0) if b else None
        out["prev_date"] = prev.get("date")
        return out

    # ─────────────────........ متن گزارش (فارسی)
    def build_text(self, snap, prev, dlt, demo=False):
        L = []
        head = "📊 گزارش پایان روز — APEX v7"
        if demo:
            head += " (نمایشی — دادهٔ شبیه‌سازی، قیمت‌ها واقعی)"
        L.append(head)
        L.append(f"📅 {snap['date']} — ساعت {self.tehran_now().strftime('%H:%M')} تهران")
        L.append("")
        L.append("💠 کل دارایی (اسپات + تعهدی):")
        L.append(f"   • {fmt(snap['total_rls'])} ریال ≈ {fmt(snap['total_rls'] / 10)} تومان")
        L.append(f"   • {fmt(snap['total_usdt'], 2)} دلار (تتر)"
                 + (f" — نرخ تتر: {fmt(snap['usdtirt'])} ریال" if snap["usdtirt"] else ""))
        L.append("")
        L.append("📁 تفکیک:")
        L.append(f"   • اسپات: {fmt(snap['spot_rls'])} ریال | {fmt(snap['spot_usdt'], 2)} دلار")
        L.append(f"   • تعهدی (کیف): {fmt(snap['margin_rls'])} ریال | "
                 f"{fmt(snap['margin_usdt'], 2)} دلار")
        L.append(f"   • سود/زیان باز موقعیت‌ها: {fmt_sign(snap['positions_pnl_rls'])} ریال")
        L.append("")
        if dlt:
            L.append("📈 تغییر نسبت به روز قبل"
                     f" ({dlt.get('prev_date', '')}):")
            L.append(f"   • ریالی: {fmt_sign(dlt['rls'])} ریال"
                     + (f" ({fmt_sign(dlt['rls_pct'], 2)}٪)" if dlt["rls_pct"] is not None else ""))
            L.append(f"   • دلاری: {fmt_sign(dlt['usdt'], 2)} دلار"
                     + (f" ({fmt_sign(dlt['usdt_pct'], 2)}٪)" if dlt["usdt_pct"] is not None else ""))
        else:
            L.append("📈 تغییر نسبت به روز قبل: اولین گزارش — مبنای مقایسه ثبت شد")
        L.append("")
        if snap["wallets"]:
            L.append("💰 کیف‌ها (به ترتیب ارزش):")
            for r in snap["wallets"][:12]:
                L.append(f"   • {r['currency'].upper()} [{r['type']}]: "
                         f"{fmt(r['balance'], 8).rstrip('0').rstrip('.')} ≈ "
                         f"{fmt(r['value_rls'])} ریال")
            if len(snap["wallets"]) > 12:
                L.append(f"   • و {len(snap['wallets']) - 12} کیف دیگر…")
            L.append("")
        orders = snap["open_orders"]
        L.append(f"🔁 سفارش‌های باز ({len(orders)}):")
        if orders:
            for o in orders[:10]:
                side = "خرید" if o.get("type") == "buy" else "فروش"
                L.append(f"   • [{o.get('id')}] {side} {o.get('market')} — "
                         f"{fmt(o.get('amount'), 6)} @ {fmt(o.get('price'))} ({o.get('status')})")
            if len(orders) > 10:
                L.append(f"   • و {len(orders) - 10} سفارش دیگر…")
        else:
            L.append("   • سفارش بازی ندارید" + (" (نمایشی: —)" if demo else ""))
        L.append("")
        positions = snap["open_positions"]
        L.append(f"🧭 موقعیت‌های تعهدی باز ({len(positions)}):")
        if positions:
            for p in positions[:10]:
                side = "فروش" if p.get("side") == "sell" else "خرید"
                L.append(f"   • [{p.get('id')}] {side} {p.get('market')} اهرم "
                         f"{p.get('leverage')} — ورود {fmt(p.get('entry'))} | "
                         f"لیکویید {fmt(p.get('liq'))} | سود/زیان {fmt(p.get('pnl'))} "
                         f"({p.get('pnl_pct')}٪)")
            if len(positions) > 10:
                L.append(f"   • و {len(positions) - 10} موقعیت دیگر…")
        else:
            L.append("   • موقعیت تعهدی بازی ندارید")
        eng = snap.get("engine_open") or {}
        L.append("")
        L.append(f"⚙ معاملات باز موتور APEX ({len(eng)}):")
        if eng:
            for oid, p in list(eng.items())[:10]:
                sig = "خرید" if p.get("signal") == "LONG" else "فروش"
                mode = "آزمایشی" if p.get("dry_run") else "زنده"
                L.append(f"   • {sig} {p.get('market')} {fmt(p.get('amount'), 6)} @ "
                         f"{fmt(p.get('price'))} ({mode})")
        else:
            L.append("   • پوزیشن بازی در موتور نیست")
        if self.last_error and not demo:
            L.append("")
            L.append(f"⚠ هشدار داده: {self.last_error}")
        return "\n".join(L)

    # ─────────────────........ تلگرام
    def telegram_send(self, text):
        if not (self.tg_token and self.tg_chat):
            self.last_error = "تلگرام تنظیم نشده (توکن ربات/chat_id خالی است)"
            return False
        url = TG_API.format(token=self.tg_token)
        body = json.dumps({"chat_id": self.tg_chat, "text": text[:4000]}).encode()
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "TraderBot/APEXv7")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read().decode())
                ok = bool(out.get("ok"))
                if not ok:
                    self.last_error = str(out.get("description", ""))[:200]
                return ok
        except urllib.error.HTTPError as e:
            try:
                desc = json.loads(e.read().decode()).get("description", "")
            except Exception:
                desc = ""
            self.last_error = f"تلگرام HTTP {e.code}: {desc}"[:250]
            return False
        except (urllib.error.URLError, OSError) as e:
            self.last_error = f"تلگرام شبکه: {e}"[:250]
            return False

    # ─────────────────........ خط اصلی
    def run_now(self, demo=False):
        """تهیهٔ کامل گزارش: اسنپ‌شات → دلتا → متن → ذخیره → تلگرام → سینک equity."""
        with self._lock:
            snap = self.snapshot(demo=demo)
            prev = None if demo else self.load_previous(snap["date"])
            dlt = self.delta(snap, prev)
            text = self.build_text(snap, prev, dlt, demo=demo)
            self.last_text = text
            if not demo:
                jp = self.save_snapshot(snap)
                mp = jp[:-5] + ".md"
                with open(mp, "w", encoding="utf-8") as f:
                    f.write(text + "\n")
                # سینک equity واقعی به موتور (سایز سفارش‌ها بر پایهٔ دارایی واقعی)
                if self.engine and snap["total_rls"] > 0:
                    self.engine.cfg["equity_override"] = snap["total_rls"]
                    self.engine.log("equity_sync", total_rls=snap["total_rls"],
                                    total_usdt=snap["total_usdt"])
                sent = self.telegram_send(text)
                # ارسال به بله + پاورقی توصیهٔ ساده (advisory)
                bale_sent = False
                if self.bale is not None:
                    try:
                        from advisory import with_advice
                        bale_text = with_advice(self.engine, text)
                        bale_sent = self.bale.send_with_advice(
                            self.bale.allowed_chat, bale_text)
                    except Exception as e:
                        self.log("bale_report_error", err=str(e)[:140])
                self.log("daily_report", demo=False, date=snap["date"],
                         total_rls=snap["total_rls"], total_usdt=snap["total_usdt"],
                         orders=len(snap["open_orders"]),
                         positions=len(snap["open_positions"]),
                         telegram=sent, bale=bale_sent, file=jp)
            else:
                jp = os.path.join(self.daily_dir, snap["date"] + "_DEMO.md")
                with open(jp, "w", encoding="utf-8") as f:
                    f.write(text + "\n")
                self.log("daily_report_demo", date=snap["date"])
            return text

    # ─────────────────........ زمان‌بند پایان روز
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self.log("reporter_start", hour=self.report_h, minute=self.report_m)

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self):
        while not self._stop.wait(60):
            try:
                now = self.tehran_now()
                today = now.strftime("%Y-%m-%d")
                due = (now.hour, now.minute) >= (self.report_h, self.report_m)
                if due and self.last_report_date != today:
                    self.run_now()
            except Exception as e:
                self.log("reporter_loop_error", err=f"{type(e).__name__}: {e}")
                time.sleep(60)
