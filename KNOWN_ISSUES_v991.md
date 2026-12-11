# Known Issues — APEX v9.9.1 (2026-12-09)

1. **توکن GitHub (MANUAL_ACTION_REQUIRED):** PAT فعال در تاریخچهٔ
   ۲ کامیت؛ کد sanitize شد اما revocation فقط دستی:
   github.com/settings/tokens (باید خودتان باطل کنید).
2. Windows «تست واقعی» اجرا نشد — قفل چندسکویی شبیه‌سازی
   ImportError در تست ۶.۶ (O_EXCL)؛ اجرای native Windows = UNVERIFIED.
3. Suite CI (phase15) فقط در مخزن CI معنا دارد — در بستهٔ آفلاین SKIP.
4. paper_fill مدل OHLCV-محور است (بدون order-book واقعی — مستند).
5. پاک‌سازی تاریخچهٔ git (filter-repo) به کاربر واگذار شد.
