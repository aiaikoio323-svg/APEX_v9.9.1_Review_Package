#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۱ — soak طولانی: ۱۰ seed × ۱۰۰۰ چرخه (۵× فاز ۱۰).

همان harness فاز ۱۰ با invariant جدید iv6 (بدون بسته‌شدن کاذب با
residual) و گیت‌های سخت‌تر خروج جزئی (۵۰٪ بیشتر فشار partial).
"""
import sys

import fuzz_v94_phase10_soak as FZ

if __name__ == "__main__":
    viol = []
    for s in range(100, 110):
        v = FZ.run_seed(s, cycles=1000)
        if v:
            viol.extend(v)
            print(f"seed {s}: {len(v)} نقض")
        else:
            print(f"seed {s}: clean")
    print("══════")
    print(f"کل نقض‌ها: {len(viol)}")
    if viol:
        from collections import Counter
        print("توزیع:", dict(Counter(v.split("] ")[1].split(":")[0]
                                    for v in viol)))
    sys.exit(1 if viol else 0)
