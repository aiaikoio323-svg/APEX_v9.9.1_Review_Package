#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v8 — تست کارت مشاوره (ادغام v4): آفلاین از CSV جاسازی‌شده + گیت تهران + CSV ایمپورت."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import advisor_card as ac
from apex_core_v4 import ASSET_META, PARAMS

# v9.9.1 — مسیر داده از resolver مرکزی (خودش data/multi را
# برمی‌گرداند؛ HERE/data خام نه):
from apex_paths import resolve_data_dir as _rdd
DATA = _rdd()
# v9.9.2 (R02) — هش پایهٔ دادهٔ انتشار EW_INDEX برای گواه
# «دست‌نخوردگی»: قبل از هر سناریویی ثبت و آخر با آن مقایسه می‌شود.
import hashlib as _hl
_EW_SHA = ""
_ew_p = os.path.join(DATA, "EW_INDEX_1d.csv")
if os.path.exists(_ew_p):
    _EW_SHA = _hl.sha256(open(_ew_p, "rb").read()).hexdigest()
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


def main():
    print("═" * 68)
    print("کارت مشاورهٔ آفلاین از دیتای جاسازی‌شده")
    for sym, must_keys in (("BTCUSDT", {"trigger_long", "stop_long", "position",
                                        "bucket_fa", "qty_at_risk"}),
                           ("PAXGUSDT", {"trigger_long", "price"}),
                           ("USD_TMN", {"price"}),
                           ("GOLD18_TMN", {"price"})):
        card, fresh = ac.load_card(sym, DATA, risk_pct=2.0, equity=10000.0)
        check(f"کارت {sym}", card is not None, str(fresh)[:40] if card is None
              else f"قیمت={card['price']:,.0f} {card.get('unit','')}")
        if card is not None:
            missing = must_keys - set(card.keys())
            check(f"  فیلدهای کلیدی {sym}", not missing, str(missing))

    # تریگرها منطقی‌اند؟ خرید بالای قیمت فعلی
    card, _ = ac.load_card("BTCUSDT", DATA)
    check("تریگر خرید BTC بالای قیمت", card["trigger_long"] > card["price"])
    check("حد ضرر خرید زیر قیمت", card["stop_long"] < card["price"])

    print("─" * 68)
    print("گیت تهران")
    g = ac.gate()
    check("کلیدهای گیت", all(k in g for k in ("open", "closed_day", "tehran_now")),
          str(g)[:60])

    print("─" * 68)
    print("واردکردن CSV شاخص")
    # v9.9.2 (R02 بازتولید و رفع): این بخش قبلاً مستقیم روی
    # DATA واقعی (data/multi) می‌نوشت و EW_INDEX_1d.csv دادهٔ
    # انتشار را با ۱۰۰ کندل آزمایشی بازنویسی می‌کرد. اکنون
    # کل سناریو در tmpdir ایزوله اجرا می‌شود؛ دادهٔ انتشار
    # دست‌نخورده می‌ماند (گواه: md5 قبل/بعد در رگرسیون).
    import time
    import tempfile
    with tempfile.TemporaryDirectory(prefix="ew_test_") as ewd:
        rows = []
        px = 100.0
        t0 = int(time.time() * 1000) - 100 * 86400 * 1000
        for i in range(100):
            px *= 1.001 if i % 3 else 0.997
            ts = t0 + i * 86400 * 1000
            rows.append(f"{ts},{px:.2f},{px * 1.01:.2f},"
                        f"{px * 0.99:.2f},{px:.2f},0")
        tmp = os.path.join(ewd, "_test_ew.csv")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("ts,open,high,low,close,volume\n"
                    + "\n".join(rows) + "\n")
        n = ac.import_csv_index(tmp, ewd)
        check("EW_INDEX ثبت شد", n == 100 and "EW_INDEX" in ASSET_META,
              f"{n} کندل")
        card, fresh = ac.load_card("EW_INDEX", ewd, risk_pct=2.0,
                                   equity=10000.0)
        check("کارت EW_INDEX ساخته شد", card is not None,
              str(fresh)[:40])
        ASSET_META.pop("EW_INDEX", None)
        PARAMS.pop("EW_INDEX", None)
    # گواه عدم دستکاری: EW_INDEX_1d.csv واقعی اگر بود، همان می‌ماند
    ew_real = os.path.join(DATA, "EW_INDEX_1d.csv")
    if os.path.exists(ew_real):
        import hashlib
        h_after = hashlib.sha256(
            open(ew_real, "rb").read()).hexdigest()
        check("دادهٔ انتشار EW_INDEX دست‌نخورده ماند (R02)",
              h_after == _EW_SHA, h_after[:16])
    else:
        check("دادهٔ انتشار EW_INDEX دست‌نخورده ماند (R02)", True,
              "فایل موجود نبود — چیزی ساخته نشد")

    print("─" * 68)
    print("دارایی‌های شناخته‌شده")
    check("۱۳ دارایی پایه", len(ASSET_META) >= 13, f"{len(ASSET_META)} دارایی")
    check("طلا و دلار آزاد هستند", "PAXGUSDT" in ASSET_META and "USD_TMN" in ASSET_META
          and "GOLD18_TMN" in ASSET_META)

    print("─" * 68)
    print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
    return fail


if __name__ == "__main__":
    raise SystemExit(1 if main() else 0)
