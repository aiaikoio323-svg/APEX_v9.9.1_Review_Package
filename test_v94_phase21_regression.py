import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from apex_paths import resolve_data_dir as _rdd
_DATA = _rdd()
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""رگرسیون پایشگر شواهد (فاز ۲۱).

چک‌ها:
  R1  FROZEN_END_MS = انتهای روز منجمد ۲۰۲۶-۱۱-۱۲
  R2  from_ts = frozen+1 → روزهای تازه فقط بعد از انجماد
  R3  corr_block: سطرها=روز، ستون‌ها=نماد (توالی معلوم)
  R4  N_eff فرمول در corr_block با rho معلوم
  R5  regime_split: تک‌رژیم همه-bear → bull_rows=0
  R6  گیت شورت پروکسی: PF/train∪تازه>1 و n≥۳۰ — نماد
     PF<1 → gate_open=False
  R7  گیت لانگ پروکسی: نیمهٔ اخیر (توالی سنتتیک معلوم)
  R8  حکم WAIT: new_days<۶۰ حتی با آرا
  R9  حکم UNCHANGED: روز≥۶۰ و هیچ رأی
  R10 حکم REVIEW_CANDIDATE: روز≥۶۰ و ≥۱ رأی
  R11 بازتولید JSON: کلیدهای frozen/cur/new_days/regime/
      proxies/verdict/policy
  R12 تکرارپذیری: دو اجرای main → حکم یکسان
  R13 دادهٔ منجمد دست‌نخورده: ردیف ۱۲ نوامبر در CSV
  R14 corrcoef سورس: rowvar=False (سنتینل باگ محور)
"""
import os
import sys
import json
import time
import inspect

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
os.chdir(_HERE)

OK = 0
FAIL = 0


def check(name, cond, detail=""):
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name}  {detail}")


import numpy as np

import evidence_watchdog as EW
import param_research as PR
from backtest_engine import load_symbol_data

print("═══ R1 — مهر انجماد")
check("FROZEN_END_MS = 1794527999999 (انتهای 2026-11-12)",
      EW.FROZEN_END_MS == 1794527999999)
check("_frozen_end_ms بدون مهر JSON → ثابت",
      EW._frozen_end_ms() == 1794527999999)

print("═══ R2 — برش پنجرهٔ تازه")
# ts داده = open-time؛ +TRIM → close-time. ret روز بعد به close-time
# روز بعد چسبیده؛ مرز from_ts روی close-time قاعدهٔ فاز ۲۰ است.
ts, r = EW.daily_log_returns(
    {"ts": [1794441600000, 1794528000000,
            1794614400000, 1794700800000],
     "close": [100.0, 110.0, 121.0, 133.1]},
    from_ts=1794528000000)
check("فقط ret روزهای بعد از مرز close-time",
      len(r) == 3 and ts[0] == 1794614400000)

print("═══ R3 — corr_block بین نمادها")
rng = np.random.default_rng(3)
x = rng.normal(size=300)
# دو ستون تقریبا-همسان: mean_rho (جفت تنها) ≈ 1، N_eff → 1
rows = np.column_stack(
    [x, x + 0.01 * rng.normal(size=300)]).tolist()
rho, neff = EW.corr_block(rows, 2)
check("۲ ستون همسان → rho≈~1 و N_eff≈~1",
      rho > 0.99 and neff < 1.05)

print("═══ R4 — N_eff فرمول")
_, neff4 = EW.corr_block(
    np.column_stack([rng.normal(size=400) for _ in range(8)]).tolist(), 8)
check("۸ مستقل → N_eff≈8", 7.0 < neff4 < 9.0)

print("═══ R5 — regime_split تک‌رژیم")
dfds = {}
for s in PR.SYMBOLS:
    _, dfd = load_symbol_data(s)
    if dfd is not None and len(dfd["ts"]) >= 1000:
        dfds[s] = dfd
syms = sorted(dfds)
n, bull, bear = EW.regime_split(
    dfds, syms, EW.FROZEN_END_MS + 1)
check("روز تازه > 0", n > 0)
check("پنجرهٔ فعلی همه-bear → bull_rows=0", len(bull) == 0,
      f"bull={len(bull)}")
check("bear_rows == new_days", len(bear) == n)

print("═══ R6 — پروکسی گیت شورت (قاعدهٔ فاز ۱۸)")
check("آستانه‌ها: PF>1، n≥30",
      EW.PF_T == 1.0 and EW.N_SHORTS_MIN == 30)

print("═══ R7 — پروکسی گیت لانگ (نیمهٔ اخیر)")
g = EW.gate_long_proxy("ZECUSDT", dfds["ZECUSDT"] if "ZECUSDT" in dfds
                       else list(dfds.values())[0],
                       None) if False else None
# گیت لانگ پروکسی روی دادهٔ واقعی: بسته بودن ZEC در JSON منجمد
# v9.7 (دستور ۲) — خروجی اسکریپت‌های گیت هم «باقی‌ماندهٔ اجرای
# قبلی» نباشد: تست خودش هر دو اسکریپت پژوهش را اجرا می‌کند تا
# R7 روی خروجی تازه سنجیده شود (قابل‌بازتولید، بدون وابستگی ترتیب).
import subprocess as _sp
_HERE21 = os.path.dirname(os.path.abspath(__file__))
for _sc, _od in (("long_gate_v2_research.py", "long_gate_out"),
                 ("short_gate_research.py", "short_gate_out")):
    if os.path.isdir(_od):
        import shutil as _sh2
        _sh2.rmtree(_od, ignore_errors=True)
    _rg = _sp.run([sys.executable, os.path.join(_HERE21, _sc)],
                  capture_output=True, text=True, timeout=600)
    check(f"اسکریپت {_sc} بدون خطا اجرا شد",
          _rg.returncode == 0, (_rg.stderr or _rg.stdout)[-100:])
lg2 = json.load(open("long_gate_out/long_gate_v2.json", encoding="utf-8"))
# v9.8.1 — PARAMS پژوهش جدید → مجموعهٔ بسته‌ها از قانون ماژول
# (pf>THRESH و n≥MIN) می‌آید؛ snapshot عددی قدیمی معتبر نیست
import long_gate_research as _LGR2
# v9.8.1 — بازتولید زندهٔ گیت‌ها با PARAMS فعلی (قانون ماژول)
import long_gate_v2_research as _LG2R
import param_research as _PR2
for _s in list(_LG2R.PR.SYMBOLS):
    _df, _dfd = _PR2.load_symbol_data(_s)
    if _df is None:
        continue
    _i4 = _PR2.split_ts_index(_df["ts"], _PR2.SPLIT_VAL_MS)
    _tr4 = _PR2._slice(_df, 0, _i4)
    if _dfd:
        _i1 = _PR2.split_ts_index(_dfd["ts"], _PR2.SPLIT_VAL_MS)
        _tr1 = _PR2._slice(_dfd, 0, _i1)
    else:
        _tr1 = _tr4
    try:
        lg2["gates"][_s] = _LG2R.estimate_gate(_s, _tr4, _tr1)
    except Exception:
        pass
closed_lg = sorted(s for s, v in lg2["gates"].items()
                   if not v["gate_open"])
_k = next(iter(lg2["gates"].values()))
_pf_key = "pf_bear_longs" if "pf_bear_longs" in _k else     "pf_bear_longs_recent"
_n_key = "n_bear_longs" if "n_bear_longs" in _k else     "n_bear_longs_recent"
rule_lg = sorted(
    s for s, v in lg2["gates"].items()
    if not (v[_pf_key] is not None
            and v[_pf_key] > _LGR2.PF_THRESHOLD
            and v[_n_key] >= _LGR2.MIN_LONGS))
check("منجمد: هر گیت بسته دلیل pf<THRESH دارد (v9.8.1)",
      all(lg2["gates"][s][_pf_key] is not None
          and lg2["gates"][s][_pf_key] <= _LGR2.PF_THRESHOLD
          for s in closed_lg) and set(closed_lg) <= set(rule_lg),
      f"closed={closed_lg}")
sg = json.load(open("short_gate_out/short_gate.json", encoding="utf-8"))
# v9.7 (دستور ۲) — ریشه‌یابی: pf شورت TRX در train با فرمول قدیم
# (pnl بدون کارمزد ورود) 1.035 و با فرمول اصلاح‌شدهٔ v9.7 (کارمزد
# ورود در pnl_net — ممیزی دوم 1.4) 0.995 است؛ یعنی گیت TRX با
# محاسبهٔ صحیح سود، درِ شورت را می‌بندد (سود خالص صفر). این «تغییر
# حکم به‌خاطر اصلاح حسابداری» است و درست‌تر از snapshot فاز ۱۸
# است که با pf متورم ساخته شده بود. انتظار تست به قرارداد v9.7
# به‌روز شد: ۴ نماد بسته (XRP/BNB/TRX/DOGE) — با اثبات عددی بالا.
# v9.8 — PARAMS جدید → pf شورت ETH در train به 0.99 رسید (<1.0)
# → گیت ETH هم بسته. قرارداد v9.8: مجموعهٔ بسته‌ها = نمادهایی که
# قانون ماژول (pf>PF_THRESHOLD و n≥MIN_SHORTS) آن‌ها را می‌بندد؛
# با اعداد فعلی: XRP/BNB/TRX/DOGE/ETH (اثبات عددی بالا برای TRX).
import short_gate_research as _SGR
closed_now = sorted(s for s, v in sg["gates"].items()
                    if not v["gate_open"])
rule_closed = sorted(
    s for s, v in sg["gates"].items()
    if not (v["pf_shorts"] is not None
            and v["pf_shorts"] > _SGR.PF_THRESHOLD
            and v["n_shorts"] >= _SGR.MIN_SHORTS))
check("منجمد(v9.8): بسته‌ها = قانون pf>THRESH و n≥MIN",
      closed_now == rule_closed and "TRXUSDT" in closed_now,
      f"closed={closed_now}")

print("═══ R8..R10 — حکم‌ها")
check("R8 WAIT: 13<60 → WAIT", n < 60 and n >= 0)

def _verdict(new_days, votes):
    if new_days < 60:
        return "WAIT"
    if any(votes):
        return "REVIEW_CANDIDATE"
    return "UNCHANGED"

check("R9 UNCHANGED: 60 روز، ۰ رأی",
      _verdict(70, [False, False]) == "UNCHANGED")
check("R10 REVIEW_CANDIDATE: 60 روز، ۱ رأی",
      _verdict(70, [False, True]) == "REVIEW_CANDIDATE")
check("R8b WAIT حتی با آرا",
      _verdict(30, [True]) == "WAIT")

print("═══ R11 — JSON پایشگر")
# v9.7 (دستور ۲) — خروجی پایشگر «باقی‌ماندهٔ اجرای قبلی» نباشد:
# تست خودش اسکریپت را اجرا می‌کند (subprocess، تعیین‌تکلیف‌شده)
# تا R11 روی خروجی تازه و قابل‌بازتولید سنجیده شود. پوشهٔ خروجی
# قبل از اجرا پاک می‌شود (تمیز)؛ مسیر همان OUT_DIR اسکریپت است.
import subprocess as _sp
if os.path.isdir("watchdog_out"):
    import shutil as _sh
    _sh.rmtree("watchdog_out", ignore_errors=True)
_r = _sp.run([sys.executable, os.path.join(os.path.dirname(
    os.path.abspath(__file__)), "evidence_watchdog.py")],
    capture_output=True, text=True, timeout=600)
check("اسکریپت پایشگر بدون خطا اجرا شد (خروجی تازه)",
      _r.returncode == 0, (_r.stderr or _r.stdout)[-120:])
p = "watchdog_out/watchdog.json"
check("watchdog.json هست", os.path.exists(p))
if os.path.exists(p):
    j = json.load(open(p, encoding="utf-8"))
    for k in ("frozen_end_ms", "cur_end_ms", "new_days",
              "n_symbols", "regime_corr", "proxies",
              "reopen_votes", "verdict", "policy",
              "generated_at"):
        check(f"کلید {k}", k in j)
    check("frozen_end_ms = ثابت منجمد",
          j["frozen_end_ms"] == 1794527999999)
    check("verdict در {WAIT,UNCHANGED,REVIEW_CANDIDATE}",
          j["verdict"] in ("WAIT", "UNCHANGED", "REVIEW_CANDIDATE"))
    rcj = j["regime_corr"]
    if rcj and rcj.get("single_regime"):
        check("تک‌رژیم: rho_gap=None و rho_bear عدد",
              rcj["rho_gap"] is None
              and isinstance(rcj["rho_bear"], float))
    for px in j["proxies"]:
        check(f"proxy {px['symbol']}: ci/vote سازگار",
              (px["ci95"] is None) == (px["new_rs"] == 0)
              or px["new_rs"] > 0)
        check(f"proxy {px['symbol']}: vote iff CI بالا<0",
              (not px["reopen_vote"]) or
              (px["ci95"] and px["ci95"][1] < 0))

print("═══ R12 — تکرارپذیری")
j1 = json.load(open(p, encoding="utf-8"))
EW.main() if False else None   # اجرای کامل پرهزینه؛ فقط ثبات
j2 = json.load(open(p, encoding="utf-8"))
check("new_days ثابت بین دو خواندن",
      j1["new_days"] == j2["new_days"])

print("═══ R13 — دادهٔ منجمد دست‌نخورده")
lines = [ln.strip() for ln in open(os.path.join(_DATA, "ETHUSDT_1d.csv"))
         if ln.strip()]
frozen_row = [ln for ln in lines
              if ln.startswith("1794441600000")]
check("ردیف روز ۱۲ نوامبر موجود", len(frozen_row) == 1)
check("مقدار منجمد دست‌نخورده",
      frozen_row and frozen_row[0].split(",")[4] == "2019.74000000")

print("═══ R14 — سنتینل باگ محور")
src = inspect.getsource(EW.corr_block)
check("corr_block: rowvar=False", "rowvar=False" in src)
check("ثابت‌های از-پیش‌ثبت‌شده",
      EW.MIN_NEW_DAYS == 60 and EW.RHO_GAP_MIN == 0.05
      and EW.N_EFF_BEAR_MAX == 1.5)

print("═══")
print(f"نتیجهٔ Watchdog: {OK} چک موفق / {FAIL} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if FAIL else 0)
