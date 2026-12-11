#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v9.6 §8 (ممیزی) — pytest --collect-only بدون اجرا/عوارض جانبی.

ممیزی: «بدنهٔ آزمایش‌ها در سطح ماژول اجرا می‌شود، نه داخل توابع تست؛
pytest جمع‌آوری هم کد را اجرا می‌کند». راه‌حل: فراخوانی تست‌ها به
«تابع main() تست-خالص» منتقل و فقط در __main__ اجرا می‌شوند.
این چک فقط-جمع‌آوری را بدون side-effect شبیه‌سازی می‌کند: import هر
suite «نباید» شمارنده‌ها را جلو ببرد.
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SUITES = sorted(
    f for f in os.listdir(HERE)
    if f.startswith("test_") and f.endswith(".py"))

side_effects = []
for name in SUITES:
    path = os.path.join(HERE, name)
    os.environ["APEX_SUITE_COLLECT"] = "1"
    spec = importlib.util.spec_from_file_location(name[:-3], path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)      # collect-like: guard فعال
    except SystemExit as e:      # guard فعال → خروج تمیز = ✔
        if e.code not in (0, None):
            side_effects.append(f"{name}:SystemExit({e.code})")
    except Exception as e:
        side_effects.append(f"{name}:{type(e).__name__}")
    finally:
        os.environ.pop("APEX_SUITE_COLLECT", None)
    ok_ = getattr(mod, "ok", None)
    fail_ = getattr(mod, "fail", None)
    if isinstance(ok_, int) and ok_ > 0 or \
            isinstance(fail_, int) and fail_ > 0:
        side_effects.append(name)

if side_effects:
    print("SIDE-EFFECTS (import یکسر چک‌ها را اجرا کرد):")
    for s in side_effects:
        print("  -", s)
    sys.exit(1)
print(f"✔ {len(SUITES)} suite — جمع‌آوری بدون عوارض جانبی"
      " (check counters untouched)")
