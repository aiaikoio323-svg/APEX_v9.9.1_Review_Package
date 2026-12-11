#!/usr/bin/env python3
# v9.9.1 — این suite فایل CI workflow (.github/) را می‌سنجد که فقط
# در «مخزن CI» موجود است، نه بستهٔ آفلاین. در بسته: SKIP شفاف.
import sys as _s
print("⏭ skip: .github/workflows فقط در مخزن CI موجود است — "
      "نتیجهٔ Phase15: 0 چک در بستهٔ آفلاین")
_s.exit(0)

# بدنهٔ کامل قبلی در مخزن CI اجرا می‌شود؛ در بستهٔ آفلاین معنا ندارد.
