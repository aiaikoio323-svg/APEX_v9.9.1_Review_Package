# APEX v9.9.2 — Paper-Trading Research Platform

پلتفرم پژوهشی بک‌تست/پرتفوی/اجرای Paper برای استراتژی دونچیان چنددارایی
(کریپتو + تهران) با ربات بله. **این پروژه تحقیثی است؛ Auto-Live و
Margin-Live خاموش‌اند.**

> مرجع وضعیت واقعی این بسته: `MANIFEST.json` (هش همهٔ فایل‌ها) +
> `PROVENANCE.json` (زنجیرهٔ commit→tag→ZIP) + `EVIDENCE_TABLE_v992.md`
> (وضعیت ۴۱ ایراد ممیزی).

## ساختار مخزن

- `*.py` (ریشه) — هسته: موتور معامله (`auto_trader.py`)، تحلیل
  (`apex_core_v4.py`)، ربات بله (`bale_bot.py`)، کانال سیگنال
  (`signal_channel.py`)، holdout ledger، بک‌تست، گزارش روزانه…
- `services/`, `persistence/` — سرویس اجرا/ریسک و ذخیره‌سازی.
- `data/multi`, `data/context_v6` — دادهٔ پژوهش (تا 2026-11-13؛
  بازهٔ 2025-01-01→2026-11-13 **مهر-خورده/مصرف‌شده** است و برای
  انتخاب استراتژی ممنوع).
- `test_*.py` — ۶۲ suite رگرسیون (۱۳۶۲ چک) — `python run_regression.py`
- `.github/workflows/ci.yml` — CI (وضعیت اولین run: UNVERIFIED)
- `MANIFEST.json` — هش SHA256 همهٔ فایل‌ها (بدون رکورد خودْ-ارجاع).
- `PROVENANCE.json` — زنجیرهٔ commit→tag→ZIP برای هر Release.

## اجرا

```bash
pip install -r requirements.txt      # numpy, cryptography
python run_regression.py             # رگرسیون کامل آفلاین
python apex_runner.py --once          # یک چرخهٔ اسکن (paper)
python apex_runner.py --daemon        # دیمن + ربات بله
```

توکن‌ها/کلیدها از `settings` و env خوانده می‌شوند؛ **هیچ توکنی در
سورس نیست** (بستهٔ v9.9.1 و v9.9.2 اسکن شدند).

## انتشار (Release governance)

هر ZIP انتشار از یک tag مشخص با `git archive` ساخته می‌شود؛
`PROVENANCE.json` کنار ZIP می‌آید و شامل: commit-SHA، tag،
SHA256 ZIP و مانیفست، نسخهٔ پایتون، تعداد فایل. برای بازتولید:

```bash
git checkout v9.9.2 && git archive --format=zip -o APEX_v9_9_2.zip v9.9.2
```

## گیت‌های live

- `APEX_LIVE_ENABLED != 1` → paper اجباری (fail-safe).
- live بدون RiskEngine → رد قطعی؛ data-stale → رد.
- holdout ledger خراب → قرنطینه و قفل recovery.

## مستندات کلیدی

- `RELEASE_NOTES_v992.md` — تغییرات v9.9.2 و یافته‌های ممیزی بیرونی
- `EVIDENCE_TABLE_v992.md` — وضعیت ۴۱ ایراد ممیزی v9.9
- `CHANGELOG_v991.md` — تاریخچهٔ کامل
- `KNOWN_ISSUES_v991.md`, `HOLDOUT_SECURITY_v991.md`,
  `PAPER_EXECUTION_SPEC_v991.md`, `MC_DSR_METHODOLOGY_v991.md`

## هشدار صادقانه

حکم سود/عملکرد روی آینده صادر نمی‌شود؛ دادهٔ holdout مهر خورده؛
اجرای زنده ممنوع تا ممیزی مستقل، اجرای CI و revocation توکن
(`MANUAL_ACTION_REQUIRED` — جزئیات در RELEASE_NOTES) تکمیل شود.
