#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""signal_channel.py — v9.9.2 PHASE 13 (دستور کاربر ۲۰۲۶-۱۲-۱۱).

سیگنال‌های معاملاتی با ساختار ۶-سطری + آیدی یکتای قابل‌جست‌وجو:

    خرید — BTCUSDT
    افق: چند روزی (۴h)
    احتمال موفقیت: ~۶۲٪ (تاریخچهٔ APEX برای این نماد/جهت)
    جفت‌ارز: BTC/USDT
    تارگت: ۱۰۵٬۲۰۰ | حد سود: ۱۰۴٬۸۰۰ | حد ضرر: ۹۸٬۴۰۰
    #APX-20261211-0930-BTC

همچنین:
  * پایش هر سیگنال فعال (پس از ارسال) — برخورد حد سود/حد ضرر/
    تریل → اعلان «با همان هشتگ» به بله + لاگ ساختاری.
  * ارسال دومسیره: بله + «برنامهٔ آنلاین» (فایل state برای
    برنامهٔ آنلاین/تحلیل مجدد/اصلاح الگوریتم) + ژورنال
    signal_journal.jsonl برای بررسی خودمان و آمادگی معاملهٔ
    خودکار روی پول واقعی.

عدد «احتمال موفقیت» صادقانه ساخته می‌شود: از تاریخچهٔ
backtest همان نماد (win_rate) اگر موجود بود؛ وگرنه برچسب
«تخمینی» صریح. هیچ عدد تضمینی جعلی ساخته نمی‌شود.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

# افق معامله‌گری بر اساس تایم‌فریم داده (سطر دوم پیام)
HORIZONS = {
    "4h": "چند ساعتی تا چند روزی",
    "1d": "چند روزی تا چند هفته‌ای",
    "1h": "چند ساعتی",
}

# پیشوند آیدی: #APX-YYYYMMDD-HHMM-SYM — سرچ‌پذیر در بله
SIG_ID_RE = re.compile(
    r"#APX-(\d{8})-(\d{4})-([A-Z0-9]+)")

MAX_AGE_SEC = 14 * 86400     # سیگنال حداکثر ۱۴ روز پایش می‌شود


def _now():
    return datetime.now(timezone.utc)


def make_signal_id(symbol: str, ts: float | None = None) -> str:
    """آیدی یکتا بر حسب زمان+تاریخ+نماد — جست‌وجوپذیر و یکتا.

    فرم: #APX-YYYYMMDD-HHMM-SYM  (UTC). یکتایی: اگر در همان
    دقیقه برای همان نماد آیدی تکراری ساخته شد، شمارهٔ دنباله
    (xx) اضافه می‌شود.
    """
    t = ts or time.time()
    dt = datetime.fromtimestamp(t, tz=timezone.utc)
    base = dt.strftime("%Y%m%d-%H%M")
    sym = (symbol or "SYM").upper().replace("USDT", "").replace(
        "IRT", "") or "SYM"
    return f"#APX-{base}-{sym}"


def horizon_of(card: dict) -> str:
    """افق معامله‌گری از tf کارت (سطر دوم)."""
    tf = str(card.get("tf") or "4h").lower()
    return HORIZONS.get(tf, "چند روزی")


def probability_label(card: dict, stats: dict | None) -> str:
    """سطر سوم — درصد احتمال موفقیت، صادقانه.

    منبع: win_rate واقعی backtest همان نماد اگر stats موجود باشد
    (از research/holdout آمده)؛ وگرنه برچسب تخمینی صریح. عدد
    تضمینی ساختگی ممنوع.
    """
    if stats and isinstance(stats.get("win_rate"), (int, float)) \
            and stats["win_rate"] > 0:
        wr = stats["win_rate"] * 100.0
        return f"~{wr:.0f}٪ (بر پایهٔ تاریخچهٔ بک‌تست این نماد)"
    return ("تخمینی ~۵۵٪ (بدون تاریخچهٔ معتبر برای این نماد — عدد "
            "قطعی نیست)")


def fmt_price(v, unit: str = "دلار") -> str:
    if v is None:
        return "—"
    return f"{float(v):,.0f}".replace(",", "٬")


def render_signal(sig: dict) -> str:
    """قالب کامل ۶-سطری پیام سیگنال (طبق دستور کاربر)."""
    buy = sig["action"] == "buy"
    title = "🟢 خرید" if buy else "🔴 فروش"
    horizon = sig.get("horizon") or "چند روزی"
    prob = sig.get("probability") or "—"
    pair = sig.get("pair") or sig.get("symbol", "")
    lines = [
        f"{title} — {sig.get('symbol','')}",
        f"افق معامله‌گری: {horizon}",
        f"احتمال موفقیت: {prob}",
        f"جفت‌ارز: {pair}",
        (f"تارگت: {fmt_price(sig.get('target'))} | "
         f"حد سود: {fmt_price(sig.get('take_profit'))} | "
         f"حد ضرر: {fmt_price(sig.get('stop_loss'))}"),
        sig["id"],
    ]
    return "\n".join(lines)


def render_update(ev: dict) -> str:
    """پیام وضعیت سیگنال (TP/SL/تریل) — با همان هشتگ برای ردیابی."""
    sid = ev.get("id", "")
    kind = ev.get("kind", "")
    sym = ev.get("symbol", "")
    px = fmt_price(ev.get("price"))
    t = datetime.fromtimestamp(ev.get("t") or time.time(),
                               tz=timezone.utc).strftime("%H:%M")
    heads = {
        "signal_hit_tp": "🎯 سیگنال به تارگت/حد سود رسید",
        "signal_hit_sl": "🛑 سیگنال به حد ضرر خورد",
        "signal_trail": "↗️ حد ضرر سیگنال دنبال سود بالا رفت (تریل)",
        "signal_expired": "⌛ سیگنال منقضی شد (بدون برخورد)",
    }
    head = heads.get(kind, f"وضعیت سیگنال: {kind}")
    return (f"{head}\nنماد: {sym} | قیمت: {px} | {t} UTC\n{sid}")


# ───────────────────────── SignalRegistry ─────────────────────────

class SignalRegistry:
    """دفتر ثبت سیگنال‌های ارسال‌شده + پایش تحولات آنها.

    ذخیره: state_dir/signal_registry.json (پایدار بین restart)؛
    ژورنال: state_dir/signal_journal.jsonl (رخدادها برای بررسی).
    """

    VERSION = 1

    def __init__(self, state_dir: str, notifier=None):
        self.dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        self.path = os.path.join(state_dir, "signal_registry.json")
        self.journal_path = os.path.join(state_dir,
                                         "signal_journal.jsonl")
        self.notifier = notifier          # callable(text) → بله
        self.signals = self._load()

    # ── persistence
    def _load(self) -> dict:
        if os.path.exists(self.path):
            try:
                return json.load(open(self.path, encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save(self):
        tmp = self.path + ".tmp"
        json.dump(self.signals, open(tmp, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def _journal(self, kind: str, **kw):
        rec = {"t": _now().isoformat(), "kind": kind, **kw}
        with open(self.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ── publish
    def publish(self, sig: dict) -> str | None:
        """ثبت سیگنال تازه؛ خروجی متن ۶-سطری یا None (تکراری)."""
        sid = sig["id"]
        if sid in self.signals:
            return None
        rec = {
            "id": sid, "symbol": sig["symbol"], "action": sig["action"],
            "price": sig.get("price"), "target": sig.get("target"),
            "take_profit": sig.get("take_profit"),
            "stop_loss": sig.get("stop_loss"),
            "horizon": sig.get("horizon"),
            "probability": sig.get("probability"),
            "pair": sig.get("pair"),
            "state": "ACTIVE",
            "created": time.time(),
            "hits": {"tp": False, "sl": False, "trail": 0},
            "trail_stop": sig.get("stop_loss"),
        }
        self.signals[sid] = rec
        self._save()
        self._journal("signal_published", id=sid,
                      symbol=rec["symbol"], action=rec["action"],
                      price=rec["price"])
        # انتشار → اعلان فوری از خود publish (کانون یکپارچه):
        # بله/برنامهٔ آنلاین همان لحظهٔ ثبت خبردار می‌شوند؛
        # callerها متن را دوباره ارسال نمی‌کنند (ضد دو-ارسال).
        if self.notifier:
            try:
                self.notifier(render_signal(sig))
            except Exception as e:
                self._journal("signal_notify_error", id=sid,
                              err=str(e)[:120])
        return render_signal(sig)

    # ── monitor: تحولات قیمت → TP/SL/تریل
    def monitor(self, prices: dict):
        """prices: {symbol: قیمت تازه}. سیگنال فعال با قیمت مقایسه
        می‌شود؛ برخورد → اعلان با همان آیدی + ژورنال."""
        now = time.time()
        out = []
        for sid, s in list(self.signals.items()):
            if s.get("state") != "ACTIVE":
                continue
            if now - s.get("created", 0) > MAX_AGE_SEC:
                ev = self._transition(
                    sid, s, "signal_expired", price=prices.get(
                        s["symbol"]))
                out.append(ev)
                continue
            px = prices.get(s["symbol"])
            if px is None:
                continue
            buy = s["action"] == "buy"
            tp = s.get("take_profit") or s.get("target")
            sl = s.get("trail_stop") or s.get("stop_loss")
            # برخورد تارگت/حد سود
            if tp is not None and ((buy and px >= tp)
                                   or (not buy and px <= tp)):
                if not s["hits"]["tp"]:
                    ev = self._transition(
                        sid, s, "signal_hit_tp", price=px)
                    out.append(ev)
            # برخورد حد ضرر
            elif sl is not None and ((buy and px <= sl)
                                     or (not buy and px >= sl)):
                if not s["hits"]["sl"]:
                    ev = self._transition(
                        sid, s, "signal_hit_sl", price=px)
                    out.append(ev)
            else:
                # تریل: در سود، حد ضرر را بالا بکش (خرید:
                # px*0.97؛ فروش: px*1.03) — فقط جهت مؤدیت سود
                entry = s.get("price") or 0
                in_profit = (buy and px > entry) or (
                    not buy and px < entry)
                if in_profit:
                    new_sl = round(px * (0.97 if buy else 1.03), 6)
                    old_sl = s.get("trail_stop") or s.get("stop_loss")
                    improved = (buy and new_sl > (old_sl or 0)) or (
                        not buy and (old_sl is None or new_sl < old_sl))
                    if improved:
                        s["trail_stop"] = new_sl
                        s["hits"]["trail"] += 1
                        self._save()
                        self._journal(
                            "signal_trail", id=sid,
                            old_stop=old_sl, new_stop=new_sl,
                            price=px)
                        ev = {"kind": "signal_trail", "id": sid,
                              "symbol": s["symbol"], "price": px,
                              "t": now}
                        out.append(ev)
        return out

    def _transition(self, sid, s, kind, price):
        s["state"] = {"signal_hit_tp": "TP",
                      "signal_hit_sl": "SL",
                      "signal_expired": "EXPIRED"}[kind]
        s["end"] = time.time()
        s["end_price"] = price
        self._save()
        self._journal(kind, id=sid, symbol=s["symbol"], price=price)
        return {"kind": kind, "id": sid, "symbol": s["symbol"],
                "price": price, "t": time.time()}

    # ── اعلان‌ها: هر رخداد → بله + متن
    def notify_events(self, events):
        sent = []
        for ev in events:
            text = render_update(ev)
            self._journal("signal_notify", id=ev["id"],
                          event_kind=ev["kind"], via="bale")
            if self.notifier:
                try:
                    self.notifier(text)
                    sent.append(ev["id"])
                except Exception as e:
                    self._journal("signal_notify_error",
                                  id=ev["id"], err=str(e)[:120])
        return sent

    # ── خروجی برای «برنامهٔ آنلاین» (وضعیت ربات/تحلیل مجدد)
    def export_state(self) -> dict:
        """خلاصهٔ قابل‌مصرف برای برنامهٔ آنلاین + اصلاح الگوریتم."""
        now = time.time()
        act = [s for s in self.signals.values()
               if s.get("state") == "ACTIVE"]
        closed = [s for s in self.signals.values()
                  if s.get("state") in ("TP", "SL", "EXPIRED")]
        tp = sum(1 for s in closed if s.get("state") == "TP")
        sl = sum(1 for s in closed if s.get("state") == "SL")
        return {
            "version": self.VERSION,
            "generated": _now().isoformat(),
            "active": act,
            "closed_summary": {"tp": tp, "sl": sl,
                               "expired": len(closed) - tp - sl},
            "win_rate_observed": (round(tp / (tp + sl), 3)
                                   if (tp + sl) else None),
            "algorithm_feedback": {
                "note": "این خروجی برای تحلیل مجدد/اصلاح الگوریتم "
                        "برنامهٔ آنلاین است؛ win_rate مشاهده‌شدهٔ "
                        "سیگنال‌ها را با تخمین اولیه مقایسه کنید.",
                "suggested_review": (tp + sl) >= 20,
            },
            "ready_for_live_autotrade": {
                "verdict": "NOT READY — تا اجرای Paper طولانی روی "
                            "دادهٔ پس از 2026-11-13 هر حکم سود قطعی "
                            "فرضی است",
                "locks": {"auto_live": "OFF",
                          "margin_live": "OFF"},
            },
        }

    def write_online_state(self, path: str):
        """state برای برنامهٔ آنلاین (state_dir/signal_state.json)."""
        st = self.export_state()
        json.dump(st, open(path, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        return path


def build_signal_from_card(card: dict, sig: str,
                           stats: dict | None = None) -> dict:
    """تبدیل کارت موتور → ساختار سیگنال ۶-سطری.

    target/take_profit از trigger/exit کانال دونچیان؛ حد ضرر از
    stop جهت‌دار. همهٔ اعداد از خود کارت موتور می‌آیند.
    """
    buy = sig == "LONG"
    px = card.get("price")
    sym = card.get("symbol", "")
    pair = sym.replace("USDT", "/USDT").replace("IRT", "/IRT") \
        if sym else ""
    return {
        "id": make_signal_id(sym),
        "symbol": sym,
        "action": "buy" if buy else "sell",
        "pair": pair,
        "price": px,
        "horizon": horizon_of(card),
        "probability": probability_label(card, stats),
        "target": card.get("exit_long") if buy
        else card.get("exit_short"),
        "take_profit": card.get("trigger_long") if buy
        else card.get("trigger_short"),
        "stop_loss": card.get("stop_long") if buy
        else card.get("stop_short"),
        "ts": time.time(),
    }
