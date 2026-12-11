# Holdout Security — APEX v9.9.1 (2026-12-09)

| ایراد ممیز | اصلاح | شاهد |
|---|---|---|
| reserve در SEALED قبول می‌شد | pre-check هم‌پوشانی با (2025-01-01..2026-11-13) → رد | ۶.۱ ✔ |
| خط JSON خراب فیلتر می‌شد | خط خراب = شکست صریح verify_chain | ۶.۴ ✔ |
| Config A رزرو، B مصرف | تطبیق کامل (dataset+config+range) | ۶.۲ ✔ |
| بازهٔ مصرف‌شده با config دیگر رزرو | رد `range_already_consumed` | ۶.۲ ✔ |
| duplicate خارج قفل | چک+append در همان قفل انحصاری | ۶.۳ ✔ (۲ پردازش) |
| fcntl در Windows نبود | قفل چندسکویی: flock/O_EXCL-dir | ۶.۶ ✔ |
| تاریخ legacy | نرمال‌سازی 'a..b' | ۶.۵ ✔ |

SEALED برای همیشه؛ نتایج فقط از لجر هش‌زنجیره خوانده می‌شود.
`test_v991_phase6_holdout.py` 19/0.
