#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9 — مشاور منطبق بر پورتفوی واقعی نوبیتکس.

برای هر داراییِ موجود در کیف اسپات/تعهدی:
  - قیمت لحظه‌ای + سیگنال APEX (خرید/فروش/صبر)
  - موجودی کیف + ارزش دلاری/ریالی + سهم از کل پورتفوی
  - پیشنهد نهایی منطبق بر موجودی: «خرید بیشتر / نگهدار / فروش / کاهش / صبر»

ورودی: دیتاهاب (کیف‌ها/نرخ‌ها) + کارت‌های سیگنال از آخرین اسکن موتور.
خروجی: لیست dict + متن فارسی — برای GUI (پرتفوی) و ربات بله (دستور «پورتفوی»).
"""
from data_hub import DataHub


class PortfolioAdvisor:
    def __init__(self, hub, engine):
        self.hub = hub          # DataHub
        self.engine = engine    # TradeEngine (برای قیمت‌ها و سیگنال‌ها)

    # ─── موجودی‌ها
    def _wallets(self):
        """(currency, balance, wtype) — فقط موجودی > صفر."""
        out = []
        for key, wtype in (("wallets_spot", "spot"), ("wallets_margin", "margin")):
            for w in (self.hub.data.get(key) or []):
                bal = _f(w.get("balance"))
                cur = (w.get("currency") or "").strip().lower()
                if bal > 0 and cur and cur not in ("rls", "usdt"):
                    out.append({"cur": cur, "balance": bal, "wtype": wtype})
        return out

    def _prices_usdt(self):
        """قیمت دلاری هر ارز از stats دیتاهاب (کلید «src-dst») — یا None."""
        st = self.hub.data.get("market_stats_all") or {}
        out = {}
        for mkt, s in st.items():
            try:
                key = str(mkt).lower()
                if not key.endswith("-usdt"):
                    # کلیدهای بدون خط تیره هم پذیرفته شوند (مثل btcusdt)
                    if key.endswith("usdt") and len(key) > 4:
                        src = key[:-4]
                        p = _f(s.get("latest"))
                        if p > 0 and src:
                            out[src] = p
                    continue
                src = key[:-5]  # حذف «-usdt»
                p = _f(s.get("latest"))
                if p > 0 and src:
                    out[src] = p
            except Exception:
                continue
        return out

    # ─── کارت سیگنال یک ارز
    def _signal_of(self, cur):
        cards = (getattr(self.engine, "state", {}) or {}).get("last_cards") or {}
        c = None
        if isinstance(cards, dict):
            c = cards.get(cur)
        elif isinstance(cards, list):
            # فرمت قدیمی (لیست) — جست‌وجو با نماد
            for x in cards:
                if isinstance(x, dict) and x.get("symbol", "").upper().startswith(
                        str(cur).upper()):
                    c = x
                    break
        return c

    # ─── توتال پورتفوی (USDT) — موجودی‌ها + ریال/تتر نقدی
    def totals_usdt(self):
        usdtirt = _f(self.hub.data.get("usdtirt")) or 0
        prices = self._prices_usdt()
        rows = self._wallets()
        # نقدی
        cash_rls = sum(_f(w.get("balance")) for w in
                       (self.hub.data.get("wallets_spot") or [])
                       if (w.get("currency") or "").lower() == "rls")
        cash_usdt_spot = sum(_f(w.get("balance")) for w in
                             (self.hub.data.get("wallets_spot") or [])
                             if (w.get("currency") or "").lower() == "usdt")
        cash_usdt_margin = sum(_f(w.get("balance")) for w in
                               (self.hub.data.get("wallets_margin") or [])
                               if (w.get("currency") or "").lower() == "usdt")
        total_usdt = cash_rls / usdtirt if usdtirt else 0.0
        total_usdt += cash_usdt_spot + cash_usdt_margin
        for r in rows:
            p = prices.get(r["cur"])
            if p:
                r["price_usdt"] = p
                r["value_usdt"] = p * r["balance"]
                total_usdt += r["value_usdt"]
        cash = {"rls": cash_rls, "usdt_spot": cash_usdt_spot,
                "usdt_margin": cash_usdt_margin, "usdtirt": usdtirt}
        return total_usdt, rows, prices, cash

    # ─── توصیهٔ یک دارایی
    def _recommend(self, r, card, total_usdt):
        """(code, متن پیشنهاد) — code: buy/hold/sell/reduce/wait."""
        sig = (card or {}).get("signal")
        share = (r["value_usdt"] / total_usdt * 100.0) if total_usdt else 0.0
        share = round(share, 1)
        # سهم بزرگ = ریسک تمرکز؛ توصیهٔ فروش/کاهش مستقل از سیگنال لحظه‌ای
        if sig == "SHORT":
            return "sell", ("سیگنال فروش فعال است — موجودی را بفروش/کاهش بده "
                            "(سود را قفل کن).")
        if sig == "LONG":
            if share >= 50:
                return "reduce", ("سیگنال خرید هست ولی سهم این دارایی از پورتفوی "
                                 f"{share:,.0f}٪ است — تمرکز زیاد؛ کمی کاهش بده.")
            return "buy", "سیگنال خرید فعال — در صورت بودجهٔ آزاد، خرید بیشتر مجاز است."
        # بدون سیگنال فعال
        if share >= 50:
            return "reduce", (f"سهم {share:,.0f}٪ از کل پورتفوی — تمرکز زیاد؛ "
                              "توصیه: کاهش تدریجی.")
        if share >= 25:
            return "hold", (f"سهم {share:,.0f}٪ — قابل قبول؛ نگهدار و منتظر "
                            "سیگنال بمان.")
        return "wait", "سیگنال فعالی نیست — نگهدار/صبر کن."

    # ─── API اصلی
    def advise(self):
        """لیست توصیه‌ها برای همهٔ دارایی‌های کیف (موجودی > صفر)."""
        total_usdt, rows, prices, cash = self.totals_usdt()
        out = []
        for r in rows:
            cur = r["cur"].upper()
            card = self._signal_of(r["cur"]) or {}
            value_usdt = r.get("value_usdt")
            if value_usdt is None:
                out.append({"cur": cur, "balance": r["balance"], "wtype": r["wtype"],
                            "value_usdt": None, "share_pct": None,
                            "signal": card.get("signal"),
                            "rec": "wait",
                            "rec_fa": "قیمت یافت نشد — بعداً دوباره ببین.",
                            "price": card.get("price")})
                continue
            code, fa = self._recommend(r, card, total_usdt)
            out.append({"cur": cur, "balance": r["balance"], "wtype": r["wtype"],
                        "value_usdt": value_usdt, "share_pct": round(
                            value_usdt / total_usdt * 100.0, 1) if total_usdt else 0,
                        "signal": card.get("signal"), "signal_fa":
                            {"LONG": "خرید", "SHORT": "فروش"}.get(card.get("signal"), "صبر"),
                        "price_usdt": r.get("price_usdt"),
                        "price": card.get("price"),
                        "rec": code, "rec_fa": fa})
        out.sort(key=lambda x: -(x.get("value_usdt") or 0))
        return {"total_usdt": total_usdt, "cash": cash, "rows": out}

    # ─── متن فارسی کامل (GUI/بله)
    def text_fa(self):
        a = self.advise()
        usdtirt = a["cash"].get("usdtirt") or 0
        L = ["💼 پورتفوی شما (منطبق بر کیف نوبیتکس):",
             f"• کل ارزش: {a['total_usdt']:,.0f} USDT"
             + (f" ≈ {a['total_usdt'] * usdtirt / 10:,.0f} تومان" if usdtirt else "")]
        if a["cash"]["rls"]:
            L.append(f"• نقد ریالی: {a['cash']['rls']:,.0f} ریال")
        if a["cash"]["usdt_spot"]:
            L.append(f"• نقد تتری (اسپات): {a['cash']['usdt_spot']:,.0f} USDT")
        if a["cash"]["usdt_margin"]:
            L.append(f"• نقد تتری (تعهدی): {a['cash']['usdt_margin']:,.0f} USDT")
        if not a["rows"]:
            L.append("• دارایی غیرنقدی نداری — فقط نقد.")
            return "\n".join(L)
        L.append("")
        L.append("دارایی‌ها:")
        for r in a["rows"]:
            v = r.get("value_usdt")
            if v is None:
                L.append(f"  • {r['cur']}: {r['balance']:,.4g} (قیمت ندارد)")
                continue
            sig = r.get("signal_fa", "صبر")
            L.append(f"  • {r['cur']}: {r['balance']:,.4g} ≈ {v:,.0f} USDT"
                     f" ({r['share_pct']:g}٪) | سیگنال: {sig}")
            L.append(f"      ↳ پیشنهاد: {r['rec_fa']}")
        return "\n".join(L)


def _f(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0
