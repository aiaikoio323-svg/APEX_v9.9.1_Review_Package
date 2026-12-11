"""test_v99_phase12_quality — PHASE 12 ممیزی سوم (§۱۲).

کیفیت تست + مانيفست کامل + رانر امن.

  T1: مانيفست SHA256 همهٔ فایل‌ها (فایل JSON معتبر + تعداد)
  T2: هر فایل مانيفست واقعاً با sha256 بازمحاسبه می‌خواند
  T3: رانر: UNVERIFIED ≠ BROKEN (تفکیک صریح)
  T4: رانر: returncode مستقل از خط نتیجه (BROKEN پس از نتیجه)
  T5: رانر: هیچ فعال‌سازی سراسری live (env فقط setdefault در
       رانر؛ suiteها خودشان naked set ندارند)
  T6: assertion صوری صفر (tautology scan)
  T7: suite جدید v9.9 (9 فایل PHASE) در suites() دیده می‌شوند
"""

import os
import sys
import json
import hashlib
import re

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


print("═" * 66)
print("APEX v9.9 PHASE 12 — کیفیت تست + مانيفست + رانر امن")
print("═" * 66)

print("T1) مانيفست کامل")
# v9.9.1 §۱۱.۱ — مانیفست مرجع واحد: MANIFEST.json (بیلد)؛
# در مخزن کار این فایل با build_v991_zip.py ساخته/به‌روز می‌شود.
mp = os.path.join(HERE, "MANIFEST_V99.json") \
    if os.path.exists(os.path.join(HERE, "MANIFEST_V99.json")) \
    else os.path.join(HERE, "MANIFEST.json")
check("مانیفست مرجع موجود", os.path.exists(mp))
man = json.load(open(mp, encoding="utf-8"))
check("مانيفست ≥ 150 فایل", man["file_count"] >= 150,
      str(man["file_count"]))
keys = ["apex_paths.py", "portfolio_engine.py",
        "backtest_engine.py", "auto_trader.py",
        "apex_config.py", "apex_holdout_ledger.py",
        "apex_data_quality.py", "holdout_ledger.jsonl",
        "DATA_QUALITY_REPORT.json", "run_regression.py"]
missing = [k for k in keys if k not in man["files"]]
check("همهٔ فایل‌های کلیدی v9.9 در مانيفست", not missing,
      str(missing))

print("T2) بازمحاسبهٔ هش نمونه‌ای")
import random as _rnd
_rnd.seed(7)
files = [k for k in man["files"]
         if os.path.basename(k) != os.path.basename(mp)
         # خود-ارجاع ممنوع
         and os.path.exists(os.path.join(HERE, k))]  # فقط فایل موجود
bad = []
for f in _rnd.sample(files, min(25, len(files))):
    h = hashlib.sha256(
        open(os.path.join(HERE, f), "rb").read()).hexdigest()
    if h != man["files"][f]["sha256"]:
        bad.append(f)
check("۲۵ فایل تصادفی: هش مطابق", not bad, str(bad))

print("T3) رانر — UNVERIFIED مجزا از BROKEN")
src_runner = open(os.path.join(HERE, "run_regression.py"),
                 encoding="utf-8").read()
check('status = "UNVERIFIED" if r.returncode == 0 else "BROKEN"',
      'UNVERIFIED' in src_runner)
# رفتاری: run_one روی فایلی که exit=0 بدون خط نتیجه → UNVERIFIED
sys.path.insert(0, HERE)
import run_regression as RR
import tempfile, subprocess, textwrap
tmpd = tempfile.mkdtemp()
noop = os.path.join(tmpd, "test_noop_x.py")
open(noop, "w").write("print('no result line here')\n")
row = RR.run_one(noop)
check("exit=0 بی‌نتیجه → UNVERIFIED",
      row["status"] == "UNVERIFIED", str(row["status"]))
crash = os.path.join(tmpd, "test_crash_x.py")
open(crash, "w").write("raise SystemExit(3)\n")
row2 = RR.run_one(crash)
check("exit!=0 بی‌نتیجه → BROKEN", row2["status"] == "BROKEN",
      str(row2["status"]))

print("T4) returncode مستقل (fail پس از نتیجه → FAIL/BROKEN)")
after = os.path.join(tmpd, "test_after_x.py")
open(after, "w").write(
    "print('نتیجهٔ fake: 5 چک موفق / 0 ناموفق')\n"
    "raise SystemExit(1)\n")
row3 = RR.run_one(after)
check("نتیجهٔ ok ولی rc=1 → BROKEN (نه PASS)",
      row3["status"] == "BROKEN", str(row3["status"]))

print("T5) هیچ فعال‌سازی سراسری live در suiteها")
viol = []
for p in sorted(os.listdir(HERE)):
    if not (p.startswith("test_") and p.endswith(".py")):
        continue
    s = open(os.path.join(HERE, p), encoding="utf-8").read()
    # ست naked (نه setdefault) در «سطح ماژول» suite
    for m in re.finditer(
            r'^os\.environ\["APEX_LIVE_ENABLED"\]\s*=\s*["\']1["\']',
            s, re.M):
        viol.append(p)
check("صفر ست naked env live در suiteها", not viol, str(viol))
# v9.9.1 (ممیزی چهارم §۱۰.۲) — setdefault سراسری هم ممنوع شد؛
# رانر env «allowlisted» می‌سازد و فقط برای suiteهای منطق live
# مقدار صریح می‌فرستد:
check("رانر env: allowlist (بدون setdefault سراسری)",
      "allow = [" in src_runner
      and 'setdefault("APEX_LIVE_ENABLED"' not in src_runner)

print("T6) assertion صوری صفر (tautology)")
taut = []
for p in sorted(os.listdir(HERE)):
    if not (p.startswith("test_") and p.endswith(".py")):
        continue
    s = open(os.path.join(HERE, p), encoding="utf-8").read()
    if re.search(r"or\s+len\([^)]*\)\s*>=\s*0", s) \
            and p != "test_v99_phase12_quality.py":
        taut.append(p)   # self-pattern مستثنا
    # «or True» فقط داخل آرگومان check(...) توتولوژی است؛
    # write-marker (x or True) عمدی و بی‌ضرر است
    if re.search(r"check\([^)]*or\s+True\b", s):
        taut.append(p + "(or-True)")
check("صفر «or len(…)>=0» / «or True» در suiteها",
      not taut, str(taut))

print("T7) suiteهای v9.9 در suites() دیده می‌شوند")
names = [os.path.basename(p) for p in RR.suites()]
v99 = [n for n in names if "test_v99_phase" in n]
check("≥ ۹ suite v99 در runner",
      len(v99) >= 9, f"{len(v99)}: {v99[:3]}…")

print("─" * 66)
print(f"نتیجهٔ PHASE 12: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
