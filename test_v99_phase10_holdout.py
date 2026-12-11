"""test_v99_phase10_holdout — PHASE 10 ممیزی سوم (§۱۰).

حاکمیت Holdout: لجر هش‌زنجیره append-only + قفل هم‌زمانی +
رزرو-قبل-از-اجرا + بازهٔ SEALED.

  H1: زنجیره هش معتبر است و دستکاری任何一个 رکورد کشف می‌شود
  H2: رزرو تکراری → رد (duplicate_reserve)
  H3: مصرف بدون رزرو → رد (no_reservation)
  H4: مصرف تکراری همان (dataset, range) → رد (already_consumed)
  H5: بازهٔ SEALED 2025-01→2026-11 → هر مصرفی رد (range_sealed)
  H6: قفل فایل: دو افزودن هم‌زمان → زنجیره سالم می‌مانَد
  H7: مهاجرت لجر قدیمی: ۲ رکورد legacy زنجیره معتبر
"""

import os
import sys
import json
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import apex_holdout_ledger as HL

OK = FAIL = 0


def check(name, cond, info=""):
    global OK, FAIL
    mark = "✔" if cond else "✖"
    print(f"  {mark} {name}" + (f" — {info}" if info and not cond else ""))
    OK += cond
    FAIL += not cond


def fresh():
    d = tempfile.mkdtemp(prefix="v99_p10_")
    return HL.HoldoutLedger(os.path.join(d, "ledger.jsonl"))


print("═" * 66)
print("APEX v9.9 PHASE 10 — حاکمیت Holdout (لجر هش‌زنجیره)")
print("═" * 66)

print("H1) زنجیره هش + کشف دستکاری")
lg = fresh()
lg.reserve("ds1", "cf1", ["2027-01-01", "2027-06-01"])
r = lg.consume("ds1", "cf1", ["2027-01-01", "2027-06-01"],
               {"cagr": 10.0})
check("رزرو + مصرف موفق", r.get("ok") is True)
ok, bad = lg.verify_chain()
check("زنجیرهٔ ۲ رکوردی معتبر", ok and bad is None)
# دستکاری: مقدار results را عوض کن
path = lg.path
lines = open(path, encoding="utf-8").read().strip().split("\n")
rec = json.loads(lines[-1])
rec["results"]["cagr"] = 99.0          # دستکاری!
lines[-1] = json.dumps(rec, sort_keys=True,
                      ensure_ascii=False,
                      separators=(",", ":"))
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
ok2, bad2 = lg.verify_chain()
# v9.9.1 — verify_chain عیب را «رشتهٔ توصیفی» برمی‌گرداند
# (hash_break@seqN)؛ قبلاً عدد seq بود.
check("دستکاری کشف شد (زنجیره شکست)",
      not ok2 and "hash_break" in str(bad2), f"{ok2}/{bad2}")

print("H2) رزرو تکراری → رد")
lg2 = fresh()
a = lg2.reserve("dsX", "cfX", ["2027-01-01", "2027-06-01"])
b = lg2.reserve("dsX", "cfX", ["2027-01-01", "2027-06-01"])
check("اولین رزرو ok", a.get("ok") is True)
check("رزرو دوم رد (duplicate_reserve)",
      b.get("ok") is False and b.get("reason") == "duplicate_reserve")

print("H3) مصرف بدون رزرو → رد")
lg3 = fresh()
r3 = lg3.consume("dsY", "cfY", ["2027-02-01", "2027-08-01"], {})
check("رد no_matching_reservation (v9.9.1 نام دقیق)",
      r3.get("reason") == "no_matching_reservation",
      str(r3))

print("H4) مصرف تکراری → رد")
lg4 = fresh()
lg4.reserve("dsZ", "cfZ", ["2027-03-01", "2027-09-01"])
c1 = lg4.consume("dsZ", "cfZ", ["2027-03-01", "2027-09-01"], {"r": 1})
c2 = lg4.consume("dsZ", "cfZ", ["2027-03-01", "2027-09-01"], {"r": 2})
check("مصرف اول ok", c1.get("ok") is True)
check("مصرف دوم رد (already_consumed)",
      c2.get("reason") == "already_consumed")

print("H5) بازهٔ SEALED 2025-01→2026-11")
lg5 = fresh()
lg5.reserve("dsS", "cfS", list(HL.SEALED_RANGE))
r5 = lg5.consume("dsS", "cfS", list(HL.SEALED_RANGE), {"r": 1})
check("مصرف در بازهٔ SEALED رد (range_sealed)",
      r5.get("reason") == "range_sealed",
      str(r5.get("reason")))
# حتی بازهٔ هم‌پوشان جزئی
lg5b = fresh()
r5b = lg5b.consume("dsS", "cfS", ["2026-01-01", "2027-05-01"], {})
check("هم‌پوشان با SEALED هم رد",
      r5b.get("reason") in ("range_sealed", "no_reservation"),
      str(r5b.get("reason")))

print("H6) قفل فایل — افزودن‌های هم‌زمان")
lg6 = fresh()
errs = []


def worker(i):
    try:
        lg6.reserve(f"dsC{i}", "cfC", ["2028-01-01", "2028-06-01"])
    except Exception as e:
        errs.append(str(e))


ts = [threading.Thread(target=worker, args=(i,))
       for i in range(8)]
for t in ts:
    t.start()
for t in ts:
    t.join()
ok6, _ = lg6.verify_chain()
n6 = len(lg6.read())
check("۸ رزرو هم‌زمان: همه ثبت شدند", n6 == 8, f"{n6}/8")
check("زنجیره پس از هم‌زمانی معتبر", ok6)
check("صفر خطای thread", not errs, str(errs[:2]))

print("H7) مهاجرت لجر قدیمی")
lg7 = fresh()
# لجر قدیمی مصنوعی با ۲ رکورد
legacy_path = lg7.path + ".legacy.json"
json.dump([
    {"ts": "2026-12-05T19:02:42+0000",
     "research_version": "v9.8.1-rerun",
     "dataset_sha256": "d1" * 32, "config_sha256": "c1" * 32,
     "results": {"x": 1}},
    {"ts": "2026-12-06T10:00:00+0000",
     "research_version": "v9.8.1-rerun",
     "dataset_sha256": "d2" * 32, "config_sha256": "c2" * 32,
     "results": {"x": 2}}],
    open(legacy_path, "w", encoding="utf-8"))
n = HL.migrate_legacy_json(legacy_path, lg7)
ok7, _ = lg7.verify_chain()
check("۲ رکورد مهاجرت شدند", n == 2, str(n))
check("زنجیرهٔ مهاجرت معتبر", ok7)
recs = lg7.read()
check("نوع consume_legacy + seq ۱و۲",
      [r["type"] for r in recs] == ["consume_legacy"] * 2
      and [r["seq"] for r in recs] == [1, 2])

print("H8) لجر واقعی پروژه زنجیرهٔ معتبر")
lgR = HL.HoldoutLedger(os.path.join(HERE, "holdout_ledger.jsonl"))
okR, badR = lgR.verify_chain()
recsR = [r for r in lgR.read() if not r.get("corrupt_line")]
check("لجر واقعی: زنجیره معتبر",
      okR and len(recsR) >= 2,
      f"ok={okR} n={len(recsR)}")

print("─" * 66)
print(f"نتیجهٔ PHASE 10: {OK} چک موفق / {FAIL} ناموفق")
sys.exit(1 if FAIL else 0)
