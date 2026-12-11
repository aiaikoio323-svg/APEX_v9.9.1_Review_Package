#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تست‌های رگرسیون v9.8.1 — پاسخ به ممیزی دوم (Round 2).

پوشش الزامات P0/P1 ممیزی:
  P0-1  گیت تهران: fail-closed + per-symbol (فقط دارایی‌های تهران)
  P0-2  رژیم روزانهٔ یکسان در WFA/holdout (dfd در همهٔ مسیرها)
  P0-3  معناشناسی spot: شورت خالی ممنوع؛ SHORT=بستن لانگ
  P0-4  final_cfg = خروجی build_final_cfg از stage2 (provenance)
  P0-5  پرتفوی MTM: زیان شناور در منحنی؛ سقف‌ها real
  P0-6  apex_config: منبع واحد؛ migration؛ validate؛ hash
  P1-1  holdout ledger ثبت‌شده + dataset/config hash
  P1-2  مونت‌کارلو block-bootstrap + ruin باریکی مسیر + ES
  P1-3  paper fill: spread/impact/limit-unfilled/delay
"""
import json
import os
import sys
import tempfile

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
print("v9.8.1 — تست‌های پاسخ ممیزی دوم")

# ══ P0-6: apex_config
print("─ P0-6: منبع واحد پیکربندی")
import apex_config as AC
# v9.9.1 PHASE 10 §۱۰.۲ (ممیزی چهارم) — env صریح per-suite:
# این suite «منطق» live/UNKNOWN را با mock-client می‌سازد؛ env
# خودش صریح ست می‌شود (وابسته به رانر نیست). کلاینت mock است؛
# هیچ شبکه‌ای در کار نیست.
import os as _os
for _k, _v in (("APEX_LIVE_ENABLED", "1"),
               ("APEX_TEST_FILL", "fill"),
               ("APEX_TEST_NET_GUARD", "1")):
    _os.environ.setdefault(_k, _v)


check("P0-6a DEFAULTS: سقف ۲ + ۷ نماد",
      AC.DEFAULTS["max_open_positions"] == 2
      and len(AC.DEFAULTS["assets"]) == 7)
cfg_m, mig = AC.migrate({"max_open_positions": 3,
                         "assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT",
                                    "XRPUSDT"]})
check("P0-6b مهاجرت v1→v9.8.1 ثبت می‌شود",
      cfg_m["max_open_positions"] == 2 and len(cfg_m["assets"]) == 7
      and len(mig) == 2)
try:
    AC.validate({"mode": "margin"})
    check("P0-6c margin fail-fast", False)
except ValueError:
    check("P0-6c margin fail-fast (apex_config)", True)
try:
    AC.validate({"assets": ["FAKEUSDT"]})
    check("P0-6d نماد ناشناخته رد", False)
except ValueError:
    check("P0-6d نماد ناشناخته رد", True)
h1 = AC.config_hash()
check("P0-6e config_hash پایدار", AC.config_hash() == h1
      and len(h1) == 64)
# سه مسیر اجرا از منبع واحد می‌خوانند
srcs = {f: open(os.path.join(HERE, f), encoding="utf-8").read()
        for f in ("auto_trader.py", "apex_runner.py",
                  "apex_terminal_v7.py")}
check("P0-6f سه مسیر ← apex_config (بدون هاردکد قدیمی)",
      all("apex_config" in s for s in srcs.values())
      and not any('"max_open_positions": 3' in s
                  or '"BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"'
                  in s for s in srcs.values()))

# ══ P0-1: گیت تهران
print("─ P0-1: گیت تهران fail-closed per-symbol")
from apex_core_v4 import ASSET_META, tehran_market_gate
tehran_syms = {s for s, m in ASSET_META.items() if m[1] == "tehran"}
check("P0-1a گیت فقط برای دارایی‌های تهران",
      tehran_syms == {"USD_TMN", "GOLD18_TMN"})
atsrc = open(os.path.join(HERE, "auto_trader.py"),
             encoding="utf-8").read()
check("P0-1b خطای گیت → fail-closed (نه fail-open)",
      "tehran_gate_error" in atsrc
      and "_tehran_closed.add(apex_sym)" in atsrc
      and "market_closed = False" not in atsrc.split(
          "v9.8.1 (ممیزی دوم P0-1)")[1][:2000])
# integration واقعی: scan_once با گیت خطادار → نماد تهران بدون سیگنال
from auto_trader import TradeEngine
from unittest import mock


class MockNB:
    def market_stats(self, *a, **k): return {}
    def wallets(self, *a, **k): return []
    def wallets_list(self, wtype=None, *a, **k):
        return {"status": "ok", "wallets": []}
    def ohlc(self, *a, **k):
        return {"ts": [], "open": [], "high": [], "low": [],
                "close": [], "volume": []}
    def usdtirt_rate(self, *a, **k): return 100000.0
    def normalize_order(self, m, p, a): return p, a
    def min_order_value(self, d): return 10.0


d = tempfile.mkdtemp()
e = TradeEngine(MockNB(), d, cfg={"assets": ["BTCUSDT", "USD_TMN"],
                                  "dry_run": True, "auto_trade": True})
import apex_core_v4 as core
with mock.patch.object(core, "tehran_market_gate",
                       side_effect=RuntimeError("gate-down")):
    e.scan_once()
    check("P0-1c خطای گیت → USD_TMN بسته می‌ماند (fail-closed)",
          "USD_TMN" in e._tehran_closed
          and "BTCUSDT" not in e._tehran_closed)
g20 = tehran_market_gate(
    __import__("datetime").datetime(2026, 12, 1, 20, 0))
check("P0-1d تابع گیت ساعت ۲۰ بسته", g20["open"] is False)

# ══ P0-2: رژیم روزانه یکسان
print("─ P0-2: رژیم روزانهٔ یکسان در همهٔ مسیرها")
from apex_paths import resolve_data_dir
DATA = resolve_data_dir()
from backtest_engine import BacktestEngine, load_symbol_data
df, dfd = load_symbol_data("ETHUSDT",
                           data_dir=DATA)
k = max(i for i, t in enumerate(df["ts"]) if t < 1735689600000)
df_t = {key: v[:k + 1] for key, v in df.items()}
kd = max(i for i, t in enumerate(dfd["ts"]) if t < 1735689600000)
dfd_t = {key: v[:kd + 1] for key, v in dfd.items()}
r_dfd = BacktestEngine(seed=7, short_semantics="margin").run(
    "ETHUSDT", df, dfd)
r_none = BacktestEngine(seed=7, short_semantics="margin").run(
    "ETHUSDT", df, None)
# نکتهٔ v9.8.1: در spot_close رژیم bear فقط گیت شورت بود و شورت خالی
# ممنوع شده → dfd بر لانگ‌های خالص اثر ندارد (خوبی حذف منبع تفاوت).
# در مسیر margin (پژوهشی) رژیم روزانهٔ واقعی همچنان اثر دارد و
# باید در WFA همان مسیر استفاده شود — تفاوت واقعی اینجا اثبات می‌شود.
t_dfd = {(t["side"], t["t_in"]) for t in r_dfd["trades"]}
t_none = {(t["side"], t["t_in"]) for t in r_none["trades"]}
check("P0-2a رژیم 1d≠4h واقعی است (مسیر پژوهشی margin)",
      len(t_dfd ^ t_none) > 50,
      f"diff={len(t_dfd ^ t_none)}")
harness_src = open(os.path.join(HERE, "research_v98_harness.py"),
                   encoding="utf-8").read()
check("P0-2b WFA اکنون dfd را در IS و OOS پاس می‌دهد",
      "is_dfd" in harness_src and "oos_dfd" in harness_src
      and "run_with_params(symbol, is_df, None" not in harness_src)
port_src = open(os.path.join(HERE, "portfolio_engine.py"),
                encoding="utf-8").read()
check("P0-2c پرتفوی dfd کامل پاس می‌دهد",
      "eng.run(sym, df, dfd)" in port_src)

# ══ P0-3: معناشناسی spot
print("─ P0-3: SHORT در اسپات")
r_spot = BacktestEngine(seed=7).run("ETHUSDT", df, dfd)
sides = {}
for t in r_spot["trades"]:
    sides[t["side"]] = sides.get(t["side"], 0) + 1
check("P0-3a پیش‌فرض spot_close: هیچ SIDE=SHORT ثبت نمی‌شود",
      sides.get("SHORT", 0) == 0, str(sides))
r_margin = BacktestEngine(
    seed=7, short_semantics="margin").run("ETHUSDT", df, dfd)
s2 = {}
for t in r_margin["trades"]:
    s2[t["side"]] = s2.get(t["side"], 0) + 1
check("P0-3b semantics=margin (پژوهشی) شورت واقعی می‌سازد",
      s2.get("SHORT", 0) > 0, str(s2))
close_on_short = [t for t in r_spot["trades"]
                  if t.get("reason") == "spot_close_on_short"]
# v9.9 (ممیزی سوم §۵.۴) — assertion صوری «or len>=0» حذف شد.
# چک رفتاری: رویدادهای موجود باید LONG-بسته باشند؛ تعداد صفر
# به‌طور صریح گزارش می‌شود (نه عبور بی‌شرط)
# ETH در دادهٔ فعلی رویداد ندارد؛ SOLUSDT دارد — سناریو باید
# واقعاً رخ بدهد وگرنه assertion معنادار نیست (v9.9 §۵.۴)
_df_sol, _dfd_sol = load_symbol_data("SOLUSDT")
_r_sol = BacktestEngine(seed=7).run("SOLUSDT", _df_sol, _dfd_sol)
_sol_ev = [t for t in _r_sol["trades"]
           if t.get("reason") == "spot_close_on_short"]
check("P0-3c سناریوی close-on-short در داده رخ می‌دهد (SOL)",
      len(_sol_ev) > 0, f"SOL={len(_sol_ev)} ETH={len(close_on_short)}")
check("P0-3c سیگنال SHORT روی لانگِ باز → خروج (بستن موجودی)",
      all(t["side"] == "LONG" for t in _sol_ev),
      f"{len(_sol_ev)} رویداد")
check("P0-3d پیکربندی زنده اجازه margin نمی‌دهد",
      AC.validate({**AC.DEFAULTS}) is True)

# ══ P0-4: final_cfg مستقل
print("─ P0-4: استخراج مستقل پیکربندی")
cfg_payload = json.load(open(os.path.join(
    HERE, "research_v98_final_cfg.json"), encoding="utf-8"))
check("P0-4a ساختار provenance-dar (params+provenance+rules)",
      {"params", "provenance", "rules"}.issubset(cfg_payload))
check("P0-4b هر نماد provenance کامل دارد",
      all(sym in cfg_payload["provenance"] and
          "entry_n" in cfg_payload["provenance"][sym]
          for sym in cfg_payload["params"]))
# PARAMS == final_cfg
for sym, p in cfg_payload["params"].items():
    live_p = core.PARAMS.get(sym, {})
    same = all(live_p.get(kk) == vv for kk, vv in p.items()
               if not kk.startswith("_"))
    check(f"P0-4c PARAMS[{sym}] == final_cfg", same,
          f"{live_p} vs {p}")

# ══ P0-5: پرتفوی MTM
print("─ P0-5: موتور پرتفوی MTM")
import portfolio_engine as PE
# تست مصنوعی الزامی ممیزی: افت عمیق شناور + بسته‌شدن با سود
px = ([100.0 + (0.1 if i % 2 else -0.1) for i in range(210)] +
      [121.0] * 2 + [116.0 - 1.3 * i for i in range(1, 41)] +
      [64.0 + 1.5 * i for i in range(1, 41)] + [124.0] * 60)
n = len(px)
ts_l = df["ts"][:n]
df_fake = {"ts": ts_l, "open": px[:], "high": [p * 1.002 for p in px],
           "low": [p * 0.998 for p in px], "close": px[:],
           "volume": [10.0] * n}
orig_load = PE.load_symbol_data
PE.load_symbol_data = (lambda sym, data_dir=None:
                       (df_fake, None) if sym in ("SYMA", "SYMB")
                       else orig_load(sym, data_dir=data_dir))
saved_a = core.PARAMS.get("SYMA")
for s in ("SYMA", "SYMB"):
    core.PARAMS[s] = dict(entry_n=5, exit_n=200, s_entry_n=5,
                          s_exit_n=5, stop_mult=12.0, trail_mult=12.0)
try:
    res = PE.run_portfolio(["SYMA", "SYMB"], equity0=10000.0,
                           max_open=2, max_order_pct=80.0)
finally:
    # پاک‌سازی: نمادهای مصنوعی حذف؛ SYMA اگر از قبل بود برگردد
    for s in ("SYMA", "SYMB"):
        if s != "SYMA" or saved_a is None:
            core.PARAMS.pop(s, None)
    if saved_a is not None:
        core.PARAMS["SYMA"] = saved_a
    PE.load_symbol_data = orig_load
eqs = [e for _, e in res["curve"]]
peak, mdd = eqs[0], 0.0
for e_v in eqs:
    peak = max(peak, e_v)
    mdd = max(mdd, (peak - e_v) / peak)
check("P0-5a زیان شناور عمیق در equity ثبت می‌شود (>3%)",
      mdd > 0.03, f"MDD={100 * mdd:.2f}%")
check("P0-5b معامله با سود بسته می‌شود",
      eqs[-1] > 10000, f"final={eqs[-1]:.0f}")
check("P0-5c exposure سری محاسبه می‌شود",
      len(res["exposure_series"]) == len(res["curve"]))
check("P0-5d ترتیب قطعی نمادها (sorted)",
      "sorted(symbols)" in port_src)
check("P0-5e سقف exposure واقعی",
      "max_exposure_pct" in port_src
      and res["max_exposure_notional"] > 0)

# ══ P1-1: holdout ledger
print("─ P1-1: ledger مصرف holdout")
led = json.load(open(os.path.join(HERE, "holdout_ledger.json"),
                     encoding="utf-8"))
check("P1-1a ledger حداقل یک مصرف ثبت دارد",
      len(led) >= 1 and led[-1].get("dataset_sha256"))
check("P1-1b هش کامل ۶۴ کاراکتری",
      all(len(r["dataset_sha256"]) == 64
          and len(r["config_sha256"]) == 64 for r in led))
check("P1-1c carry_positions صریح ثبت شده",
      led[-1].get("carry_positions") is False)
check("P1-1d تعداد آزمون مؤثر از فایل واقعی",
      led[-1]["effective_trials"]["total"] >= 200)

# ══ P1-2: مونت‌کارلو
print("─ P1-2: مونت‌کارلو block-bootstrap")
mc = json.load(open(os.path.join(HERE, "research_v981_montecarlo.json"),
                    encoding="utf-8"))
b = mc["base"]
check("P1-2a block bootstrap (block_len ثبت)",
      b.get("block_len", 0) >= 4)
check("P1-2b ruin باریکیِ مسیر (hit_30/40/50)",
      all(k in b for k in ("prob_hit_30pct", "prob_hit_40pct",
                           "prob_hit_50pct")))
check("P1-2c expected shortfall ثبت",
      b.get("expected_shortfall_5pct") is not None)
check("P1-2d underwater ثبت",
      "underwater_p95_trades" in b)

# ══ P1-3: paper fill
print("─ P1-3: مدل پرشدگی paper")
from services.execution_service import paper_fill
class _E: pass
order = {"price": 100.0, "amount": 1.0}
from collections import Counter
cnt = Counter()
bad_slip = 0
_saved_tf = os.environ.pop("APEX_TEST_FILL", None)   # مدل واقعی
for i in range(2000):
    sim = paper_fill(_E(), f"oid-p13-{i}", None, "LONG", order, None)
    cnt[sim["status"]] += 1
    if sim["status"] == "Filled" and \
            sim["averagePrice"] < 100.0 * (1 - 6e-4):
        bad_slip += 1
if _saved_tf:
    os.environ["APEX_TEST_FILL"] = _saved_tf
check("P1-3a توزیع کامل/جزئی/رد/limit-پرنشده",
      cnt["Filled"] > 1000 and cnt["PartiallyFilled"] > 100
      and cnt["Rejected"] > 50 and cnt["New"] > 20, str(dict(cnt)))
check("P1-3b لغزش لانگ همیشه در ضرر (اسپرد+ایمپکت)",
      bad_slip == 0, f"{bad_slip} لغزش منفی غیرمجاز")
check("P1-3c fill_delay_ms ثبت",
      all("fill_delay_ms" in paper_fill(
          _E(), f"oid-d{i}", None, "LONG", order, None)
          for i in range(5)))  # env test-fill هم delay دارد

# ══ جمع
print("─" * 66)
print(f"نتیجهٔ v9.8.1: {ok} موفق / {fail} ناموفق")
sys.exit(1 if fail else 0)
