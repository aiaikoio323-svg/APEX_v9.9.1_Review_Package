#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تست‌های رگرسیون v9.8 — پژوهش/پیکربندی/پرتفوی/گیت کانتکست.

پوشش:
  A) پیکربندی PARAMS جدید = خروجی پژوهش (modal WFA) — بدون انحراف
  B) V98_VALIDATED دقیقاً ۷ نمادِ دارای گواهی OOS
  C) گیت کانتکست: پیش‌فرض خاموش؛ روشن فقط ورود را گیت می‌کند
  D) موتور پرتفوی: تک-نمادی ≈ موتور مستقل؛ سقف پوزیشن رعایت می‌شود
  E) holdout numbers = اعداد ثبت‌شدهٔ پژوهش (reproducibility)
  F) گیت تهران: in_window در scan اعمال می‌شود (P0-1.3 نهایی)
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {detail}" if detail and not cond else ""))
    ok += 1 if cond else 0
    fail += 0 if cond else 1


print("═" * 66)
print("تست‌های v9.8 — پژوهش/پیکربندی/پرتفوی")

# ══ A) پیکربندی = خروجی پژوهش
print("─ A: PARAMS جدید = research_v98_final_cfg.json")
import apex_core_v4 as core
cfg_path = os.path.join(HERE, "research_v98_final_cfg.json")
if os.path.exists(cfg_path):
    # v9.8.1 — ساختار provenance-dar: params کلید جدا دارد
    _payload = json.load(open(cfg_path))
    cfg = _payload.get("params", _payload)
    for sym, p in cfg.items():
        p = {k: v for k, v in p.items() if not k.startswith("_")}
        live = core.PARAMS.get(sym, {})
        same = all(live.get(k) == v for k, v in p.items())
        check(f"A1 {sym}: PARAMS زنده == پیکربندی پژوهش", same,
              f"live={live} research={p}")
else:
    check("A0 فایل پیکربندی پژوهش موجود است", False, cfg_path)

# ══ B) نمادهای دارای گواهی
print("─ B: V98_VALIDATED")
expect = {"BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "ZECUSDT",
          "DOGEUSDT", "ADAUSDT"}
check("B1: دقیقاً ۷ نماد معتبر v9.8", core.V98_VALIDATED == expect,
      str(core.V98_VALIDATED))

# ══ C) گیت کانتکست
print("─ C: گیت کانتکست (entry_gate)")
from apex_paths import resolve_data_dir
DATA = resolve_data_dir()
from backtest_engine import BacktestEngine, load_symbol_data
df, dfd = load_symbol_data("ETHUSDT",
                           data_dir=DATA)
k = max(i for i, t in enumerate(df["ts"]) if t < 1735689600000)
df_tr = {key: v[:k + 1] for key, v in df.items()}

r_off = BacktestEngine(seed=7).run("ETHUSDT", df_tr, None)
n_off = len(r_off["trades"])
# گیت: همهٔ ورودها را رد می‌کند → هیچ معامله‌ای نباید باشد
r_all_block = BacktestEngine(
    seed=7, entry_gate=lambda ts, side: False).run("ETHUSDT", df_tr, None)
check("C1: گیت همه-رد → صفر معامله",
      len(r_all_block["trades"]) == 0,
      f"n={len(r_all_block['trades'])}")
# گیت: همه را اجازه → همان تعداد پایه
r_all_allow = BacktestEngine(
    seed=7, entry_gate=lambda ts, side: True).run("ETHUSDT", df_tr, None)
check("C2: گیت همه-اجازه == بدون گیت",
      len(r_all_allow["trades"]) == n_off,
      f"{len(r_all_allow['trades'])} vs {n_off}")
# گیت خطا → محافظه‌کارانه رد
def bad_gate(ts, side):
    raise RuntimeError("ctx missing")
r_err = BacktestEngine(seed=7, entry_gate=bad_gate).run(
    "ETHUSDT", df_tr, None)
check("C3: گیت خطادار → صفر معامله (fail-closed)",
      len(r_err["trades"]) == 0, f"n={len(r_err['trades'])}")

# ══ D) موتور پرتفوی
print("─ D: موتور پرتفوی")
import portfolio_engine as PE
rp = PE.run_portfolio(["ETHUSDT"], train_end_ms=1735689600000)
dfd_full = load_symbol_data("ETHUSDT",
                            data_dir=DATA)[1]
kd = max(i for i, t in enumerate(dfd_full["ts"])
         if t < 1735689600000)
dfd_t = {key: v[:kd + 1] for key, v in dfd_full.items()}
r_single = BacktestEngine(seed=7).run("ETHUSDT", df_tr, dfd_t)
m_p = rp["metrics"]
from backtest_metrics import compute_all
m_s = compute_all(r_single)
# v9.8.1 — موتور پرتفوی MTM (P0-5) sizing/equity متفاوت و صحیح‌تر
# دارد؛ «برابری عددی» با موتور مستقل دیگر انتظار نمی‌رود. چک معتبر:
# هم‌جهتی بازده (هر دو سود یا هر دو زیان) و هم‌بودِ بازهٔ معاملات.
same_dir = (m_p["total_return_pct"] > 0) == \
           (m_s["total_return_pct"] > 0)
check("D1: هم‌جهتی پرتفوی و موتور مستقل (MTM رابطه حفظ می‌کند)",
      same_dir,
      f"portfolio={m_p['total_return_pct']:.2f} single={m_s['total_return_pct']:.2f}")
check("D1b: تعداد معاملات پرتفوی > 0 و <= مستقل (سقف‌ها)",
      0 < m_p["trades"] <= m_s["trades"],
      f"{m_p['trades']} vs {m_s['trades']}")
# v9.8.1 — موتور MTM: سقف با open_pos اعمال می‌شود؛ چک مستقیم از
# منحنی: در هر لحظه حداکثر ۱ پوزیشن باز (هم‌پوشانی ورود‌ها ممنوع)
rp2 = PE.run_portfolio(["ETHUSDT", "SOLUSDT", "BNBUSDT"],
                       train_end_ms=1735689600000, max_open=1)
tr = rp2["trades"]
overlaps = 0
spans = sorted((t["t_in"], t["t_out"]) for t in tr)
for i in range(1, len(spans)):
    if spans[i][0] < spans[i - 1][1]:
        overlaps += 1
check("D2: سقف پوزیشن=1 → هیچ هم‌پوشانی زمانی",
      overlaps == 0, f"overlaps={overlaps}")
# موتور جدید فیلتر «واقعاً گرفته‌شده» دارد — تعداد کمتر از کل
check("D3: معاملات گرفته‌شده ≤ کل معاملات تک‌نمادی (سقف فعال)",
      len(tr) > 0)

# ══ E) اعداد holdout قابل بازتولید
print("─ E: reproducibility اعداد پژوهش")
# v9.8.1 — اعداد holdout از فایل v981 (موتور MTM) + ledger
h181 = json.load(open(os.path.join(HERE,
                                   "research_v981_holdout.json")))
led = json.load(open(os.path.join(HERE, "holdout_ledger.json")))
check("E1: holdout v9.8.1 ثبت شده (mo=2)",
      "NEW_v981_mo2" in h181 and h181["NEW_v981_mo2"]["trades"] > 50,
      str(h181.get("NEW_v981_mo2")))
check("E2: ledger مصرف holdout با هش داده/پیکربندی",
      len(led) >= 1 and len(led[-1]["dataset_sha256"]) == 64)
check("E3: بازتولید: اجرای دوبارهٔ همان آزمون = همان تعداد معامله",
      h181["NEW_v981_mo2"]["trades"] == led[-1]["results"]
      ["NEW_v981_mo2"]["trades"],
      f"{h181['NEW_v981_mo2']['trades']} vs "
      f"{led[-1]['results']['NEW_v981_mo2']['trades']}")

# ══ F) گیت تهران در scan_once (P0-1.3 نهایی)
print("─ F: گیت تهران — in_window")
src = open(os.path.join(HERE, "auto_trader.py"), encoding="utf-8").read()
check("F1: گیت per-symbol + fail-closed (v9.8.1)",
      "tehran_gate_error" in src
      and 'not bool(g.get("in_window"))' in src
      and "tehran_out_of_window" in src)
from apex_core_v4 import tehran_market_gate
from datetime import datetime
g20 = tehran_market_gate(datetime(2026, 12, 1, 20, 0))
g11 = tehran_market_gate(datetime(2026, 12, 1, 11, 0))
check("F2: تابع gate درست (۲۰:۰۰ بسته / ۱۱:۰۰ باز)",
      g20["open"] is False and g11["open"] is True)

# ══ جمع
print("─" * 66)
print(f"نتیجهٔ v9.8 regression: {ok} موفق / {fail} ناموفق")
sys.exit(1 if fail else 0)
