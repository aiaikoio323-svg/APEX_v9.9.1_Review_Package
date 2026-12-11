#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۶ — CLI بک‌تست/واک-فوروارد/مونت‌کارلو + گزارش فارسی + نمودار.

اجرا:
  python backtest_cli.py --symbol ETHUSDT
  python backtest_cli.py --symbol ETHUSDT --walk-forward --monte-carlo
  python backtest_cli.py --all        (همهٔ نمادهای دیتای موجود)

خروجی‌ها در backtest_reports/:
  - گزارش MD فارسی (جدول معیارهای الزامی ممیز)
  - equity/drawdown/R-dist PNG (matplotlib + فونت فارسی)
  - trades.csv
"""
import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

from backtest_engine import BacktestEngine, load_symbol_data
from backtest_metrics import compute_all
from monte_carlo import from_backtest
from walk_forward import walk_forward, overfit_gap

OUT_DIR = os.path.join(_HERE, "backtest_reports")

FMT = lambda x: (f"{x:,.1f}" if isinstance(x, (int, float))
                 else str(x))


def _fa_num(x):
    """اعداد فارسی‌سازی برای نمایش."""
    try:
        s = f"{x:,.1f}" if isinstance(x, float) else f"{x:,}"
    except Exception:
        return str(x)
    fa = str.maketrans("0123456789.,", "۰۱۲۳۴۵۶۷۸۹٫،")
    return s.translate(fa)


def _setup_charts():
    import matplotlib.font_manager as fm
    # فاز ۱۶ — فونت فارسی Vazirmatn (گ/چ فارسی در NotoSansSC نیست)
    for p in (os.path.join(_HERE, "..", "fonts",
                           "Vazirmatn-Regular.ttf"),
              "/usr/share/fonts/truetype/vazirmatn/"
              "Vazirmatn-Regular.ttf"):
        if os.path.exists(p):
            fm.fontManager.addfont(p)
            break
    fm.fontManager.addfont(
        "/usr/share/fonts/truetype/chinese/NotoSansSC-Regular.ttf")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    # Vazirmatn اگر نبود → Noto fallback (اعداد انگلیسی می‌مانَد)
    have_vazir = any(f.name == "Vazirmatn"
                     for f in fm.fontManager.ttflist)
    plt.rcParams["font.sans-serif"] = (["Vazirmatn", "Noto Sans SC"]
                                       if have_vazir else ["Noto Sans SC"])
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def make_charts(symbol, m, bt, mc, out_prefix):
    """equity+drawdown و توزیع R — سه پنل (فشرده)."""
    plt = _setup_charts()
    ec = bt["equity_curve"]
    ts_d = [t / 1000 for t, _ in ec]
    eq = [e for _, e in ec]
    # drawdown series
    peak, dd = -1, []
    for e in eq:
        peak = max(peak, e)
        dd.append((peak - e) / peak * 100.0 if peak > 0 else 0.0)

    fig, axes = plt.subplots(3, 1, figsize=(11, 12),
                             constrained_layout=True)
    axes[0].plot(ts_d, eq, lw=1.2, color="#2563eb")
    axes[0].set_title(f"منحنی سرمایه — {symbol} "
                      f"({m['period_start']} تا {m['period_end']})",
                      fontsize=13)
    axes[0].set_ylabel("سرمایه (USDT)")
    axes[0].grid(alpha=0.3)

    axes[1].fill_between(ts_d, dd, 0, color="#dc2626", alpha=0.5)
    axes[1].set_title("افت سرمایه (٪)", fontsize=13)
    axes[1].grid(alpha=0.3)

    rs = sorted(t["r_multiple"] for t in bt["trades"])
    axes[2].hist(rs, bins=40, color="#16a34a", alpha=0.8)
    axes[2].axvline(m["avg_r"], color="#dc2626", ls="--",
                    label=f"میانگین R={m['avg_r']:.2f}")
    axes[2].set_title("توزیع R هر معامله", fontsize=13)
    axes[2].legend()
    p = f"{out_prefix}_curves.png"
    fig.savefig(p, dpi=110)
    plt.close(fig)
    return p


def report_markdown(symbol, m, mc=None, wf=None, charts=None,
                    n_paths=2000):
    L = []
    L.append(f"# گزارش بک‌تست — {symbol}\n")
    L.append(f"**دوره:** {m['period_start']} تا {m['period_end']}"
             f" ({_fa_num(round(m['years'], 1))} سال) · "
             f"**کندل:** ۴h · **کندل‌ها:** {m['bars']}\n")
    L.append("\n## جدول معیارها (۱۲+ الزامی)\n")
    L.append("| معیار | مقدار |")
    L.append("|---|---|")
    rows = [
        ("بازده کل (٪)", m["total_return_pct"]),
        ("CAGR (٪ سالانه)", m["cagr_pct"]),
        ("Max Drawdown (٪)", m["max_drawdown_pct"]),
        ("Sharpe", m["sharpe"]),
        ("Sortino", m["sortino"]),
        ("Calmar", m["calmar"]),
        ("Profit Factor", m["profit_factor"]),
        ("Expectancy (USDT)", m["expectancy"]),
        ("Win Rate (٪)", m["win_rate_pct"]),
        ("Average R", m["avg_r"]),
        ("Median R", m["median_r"]),
        ("Exposure (٪ زمان در بازار)", m["exposure_pct"]),
        ("Turnover (× سرمایه)", m["turnover_x"]),
        ("کارمزد پرداختی (USDT)", m["fee_paid"]),
        ("طولانی‌ترین DD (ساعت)", m["longest_dd_hours"]),
        ("تعداد معاملات", m["trades"]),
        ("بهترین/بدترین معامله (USDT)",
         f"{m['best_trade']:,.0f} / {m['worst_trade']:,.0f}"),
    ]
    for name, v in rows:
        L.append(f"| {name} | {_fa_num(round(v, 2) if isinstance(v, float) else v)} |")
    L.append("\n**تنظیمات اجرا:** کارمزد ۰.۱٪ · اسلیپیج ۰.۰۵٪ "
             "(حد) / ۲× در خروج اضطراری · ریسک ۲٪/معامله · "
             "سقف سفارش ۲۵٪ سرمایه.\n")
    if mc:
        L.append("\n## مونت‌کارلو (۲۰۰۰ مسیر، bootstrap همان R ها)\n")
        L.append("| معیار | مقدار |")
        L.append("|---|---|")
        for k, v in (
                ("Risk of Ruin (سقوط ≥۵۰٪)", mc["risk_of_ruin_pct"]),
                ("اکویتی P5", mc["final_equity_p5"]),
                ("اکویتی میانه (P50)", mc["final_equity_p50"]),
                ("اکویتی P95", mc["final_equity_p95"]),
                ("MDD میانه (٪)", mc["mdd_p50_pct"]),
                ("MDD بدترین ۵٪ (٪)", mc["mdd_p95_pct"]),
                ("احتمال زیان نهایی (٪)", mc["prob_loss_pct"])):
            L.append(f"| {k} | {_fa_num(round(v, 2))} |")
    if wf:
        L.append("\n## Walk-Forward (انتخاب IS → آزمون OOS)\n")
        L.append("| entry_n منتخب | CAGR IS | CAGR OOS | OOS معاملات |")
        L.append("|---|---|---|---|")
        for w in wf["windows"]:
            oos = w["oos"]
            if oos is None:
                # پنجرهٔ OOS کوتاه‌تر از حداقل کندل موتور — نامعتبر
                L.append(f"| {w['entry_n_live']}→"
                         f"{w['entry_n_chosen']} | "
                         f"{_fa_num(round(w['is_cagr_pct'], 1))} | "
                         f"پنجرهٔ کوتاه | ۰ |")
                continue
            L.append(f"| {w['entry_n_live']}→{w['entry_n_chosen']} | "
                     f"{_fa_num(round(w['is_cagr_pct'], 1))} | "
                     f"{_fa_num(round(oos['cagr_pct'], 1))} | "
                     f"{_fa_num(oos['trades'])} |")
        g = overfit_gap(wf)
        if g:
            L.append(f"\n**شکاف overfitting:** IS میانگین "
                     f"{_fa_num(round(g['is_cagr_avg'], 1))}٪ — "
                     f"OOS تجمیعی {_fa_num(round(g['oos_cagr'], 1))}٪ "
                     f"(شکاف {_fa_num(round(g['gap_pct'], 1))}٪ "
                     "سالانه). فقط اعداد OOS ملاک تصمیم‌اند.\n")
    L.append("\n## استدلال اعتبار\n")
    L.append("- بک‌تست همان ماژول‌های زنده را اجرا می‌کند "
             "(`apex_core_v4` دونچیان/ATR/EMA200/تریل)؛ تست طلایی: "
             "آخرین ورود بک‌تست == آخرین ورود `replay()` هسته در "
             "۳/۳ نماد.")
    L.append("- ضد lookahead: تریگر روی کندل بسته‌شده؛ اجرا روی "
             "open کندل بعد؛ اندیکاتورها فقط از پنجرهٔ گذشته "
             "(xs[i-n:i]).")
    L.append("- کارمزد/اسلیپیج در ورود و خروج اعمال می‌شود؛ خروج "
             "اضطراری ۲× اسلیپیج.")
    if charts:
        L.append(f"\n![equity/drawdown/R]({charts})")
    return "\n".join(L)


def run_symbol(symbol, walk=False, mc_n=0, seed=7):
    os.makedirs(OUT_DIR, exist_ok=True)
    df, dfd = load_symbol_data(symbol)
    if df is None:
        print(f"⛔ دیتای {symbol} نیست — skip")
        return None
    bt = BacktestEngine(seed=seed).run(symbol, df, dfd)
    m = compute_all(bt)
    mc = from_backtest(bt, n_paths=mc_n) if mc_n else None
    wf = walk_forward(symbol, df, dfd, n_windows=6, seed=seed) \
        if walk else None
    charts = make_charts(symbol, m, bt, mc,
                         os.path.join(OUT_DIR, symbol))
    md = report_markdown(symbol, m, mc=mc, wf=wf, charts=os.path.basename(charts))
    md_path = os.path.join(OUT_DIR, f"backtest_{symbol}.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md)
    # trades CSV
    import csv as csvmod
    tc = os.path.join(OUT_DIR, f"trades_{symbol}.csv")
    with open(tc, "w", newline="", encoding="utf-8") as f:
        w = csvmod.DictWriter(f, fieldnames=list(bt["trades"][0].keys()))
        w.writeheader()
        for t in bt["trades"]:
            w.writerow(t)
    print(f"✓ {symbol}: {m['trades']} معامله | بازده "
          f"{m['total_return_pct']:.1f}% | CAGR {m['cagr_pct']:.1f}% | "
          f"MDD {m['max_drawdown_pct']:.1f}% | PF "
          f"{m['profit_factor']:.2f}")
    if mc:
        print(f"  مونت‌کارلو: RoR={mc['risk_of_ruin_pct']:.1f}% "
              f"MDD95={mc['mdd_p95_pct']:.1f}%")
    if wf:
        g = overfit_gap(wf)
        if g:
            print(f"  WFA: IS {g['is_cagr_avg']:.1f}% → OOS "
                  f"{g['oos_cagr']:.1f}%")
    return {"metrics": m, "mc": mc, "wf": wf, "md": md_path,
            "charts": charts, "trades_csv": tc}


def main():
    ap = argparse.ArgumentParser(
        description="APEX v9.4 بک‌تست/واک-فوروارد/مونت‌کارلو")
    ap.add_argument("--symbol", default="ETHUSDT")
    ap.add_argument("--all", action="store_true",
                    help="همهٔ نمادهایی که 4h دارند")
    ap.add_argument("--walk-forward", action="store_true")
    ap.add_argument("--monte-carlo", type=int, default=0,
                    metavar="N_PATHS")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    symbols = []
    if a.all:
        symbols = [f[:-7] for f in os.listdir(
            os.path.join(_HERE, "data")) if f.endswith("_4h.csv")]
        symbols = sorted(set(symbols))
    else:
        symbols = [a.symbol]
    for s in symbols:
        run_symbol(s, walk=a.walk_forward, mc_n=a.monte_carlo,
                    seed=a.seed)


if __name__ == "__main__":
    main()
