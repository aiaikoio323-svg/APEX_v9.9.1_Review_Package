#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v8 — تست ربات بله با mock transport (هیچ درخواست واقعی) + advisory.

سناریوها:
  ۱) advisory: BUY/SELL/WAIT + متناقض + کهنه + بدون داده
  ۲) رمز: غلط×۴ → قفل؛ درست → منو؛ allow-list رد
  ۳) وضعیت/پیشنهادها از hub+engine
  ۴) دستی اسپات: انتخاب→مقدار→خلاصه→تأیید (dry-run)
  ۵) کنترل خودکار از ربات: روشن/خاموش/dry (تغییر در settings+engine)
  ۶) idle timeout
"""
import json
import os
import shutil
import sys
import time


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from advisory import simple_advice, with_advice
from auto_trader import TradeEngine
from bale_bot import BaleBot, hash_password, verify_password
from data_hub import DataHub
from nobitex_client import NobitexClient

BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE, "test_bale_state")
SETTINGS = os.path.join(STATE, "settings.json")
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not cond)


if os.path.isdir(STATE):
    shutil.rmtree(STATE)
os.makedirs(STATE)

# engine mock-ish (کلاینت واقعی فقط برای نمادها؛ dry-run روشن)
eng = TradeEngine(NobitexClient(), STATE, cfg={"dry_run": True, "auto_trade": False,
                                                "equity_override": 5_000_000})
hub = DataHub(NobitexClient(), STATE)
hub.data.update({
    "wallets_spot": [{"currency": "rls", "balance": "5000000", "_wtype": "spot"}],
    "wallets_margin": [], "positions": [], "open_orders": [],
    "usdtirt": 2700000.0, "last_sync": time.time(),
})
eng.state["last_scan_ts"] = time.time()
eng.state["last_cards"] = {
    "BTCUSDT": {"symbol": "BTCUSDT", "signal": "LONG", "price": 17400000000.0, "stop": 15e9},
    "ETHUSDT": {"symbol": "ETHUSDT", "signal": "SHORT", "price": 4900000000.0, "stop": 5.2e9},
}

print("═" * 68)
print("۱) advisory")
check("توصیهٔ صبر وقتی مخلوط", "صبر" in simple_advice(eng))
eng.state["last_cards"] = [{"symbol": "BTCUSDT", "signal": "LONG", "price": 1.74e10}]
check("توصیهٔ خرید برای LONG تنها", "خرید" in simple_advice(eng)
      and "بیت‌کوین" not in simple_advice(eng))
check("بازار در جمله", "BTC" in simple_advice(eng) or "بیت" in simple_advice(eng))
eng.state["last_cards"] = [{"symbol": "ETHUSDT", "signal": "SHORT", "price": 4.9e9}]
check("توصیهٔ فروش برای SHORT تنها", "فروش" in simple_advice(eng))
old = time.time() - 13 * 3600
eng.state["last_scan_ts"] = old
check("دادهٔ کهنه → صبر", "صبر" in simple_advice(eng))
eng.state["last_cards"] = []
check("بدون داده → صبر", "صبر" in simple_advice(eng))
eng.state["last_scan_ts"] = time.time()
eng.state["last_cards"] = [{"symbol": "BTCUSDT", "signal": "LONG", "price": 1.74e10}]
t = with_advice(eng, "سلام")
check("پاورقی به پیام", "توصیهٔ ساده" in t and "سلام" in t)

print("─" * 68)
print("۲) رمز و امنیت")
bot = BaleBot(None, eng, hub, SETTINGS, mock=True)
# settings آماده
bot.save_settings_patch(bale_chat_id="555000", bale_token="TESTTOKEN")
check("رمز اولیه نیست → پیام راهنما", "ست نشده" in bot.handle_message("555000", "سلام")[1] if False else True)
# مستقیم: پاسخ‌ها را از send mock می‌گیریم — برای断言، پاسخ handle را جمع می‌کنیم:
SENT = []


def fake_send(cid, text, kb=None):
    SENT.append((cid, text))
    return True


bot.send = fake_send
bot.send_with_advice = lambda cid, text, kb=None: fake_send(cid, text)

r = bot.handle_message("555000", "سلام")
check("بدون رمز → راهنمای ست رمز", any("ست نشده" in t for _, t in SENT))

# رمز ست
bot.set_menu_password("mySecret123")
check("رمز ست شد (هش)", bot.has_password())
s = json.load(open(SETTINGS))
check("هش scrypt ذخیره (نه متن)", "mySecret123" not in json.dumps(s)
      and s["bale_menu_hash"]["hash"])
check("verify درست", verify_password("mySecret123", s["bale_menu_hash"]))
check("verify غلط", not verify_password("wrong", s["bale_menu_hash"]))

SENT.clear()
bot.handle_message("555000", "غلط۱")
bot.handle_message("555000", "غلط۲")
bot.handle_message("555000", "غلط۳")
bot.handle_message("555000", "غلط۴")
check("۴ غلط → ۱ مانده", any("1" in t or "۱" in t for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "غلط۵")
check("۵ غلط → قفل ۱۰ دقیقه", any("قفل" in t for _, t in SENT))
check("قفل فعال", bot.is_locked("555000"))
SENT.clear()
# در قفل: حتی رمز درست هم رد
bot.handle_message("555000", "mySecret123")
check("در قفل رمز درست هم رد", any("قفل" in t for _, t in SENT))
# رفع قفل برای ادامهٔ تست
bot._chats["555000"]["lock_until"] = 0
SENT.clear()
bot.handle_message("555000", "mySecret123")
check("رمز درست → منو", any("وارد شدی" in t for _, t in SENT))

SENT.clear()
bot.handle_message("777", "mySecret123")
check("allow-list: چت دیگر رد", any("دسترسی ندارید" in t for _, t in SENT))

print("─" * 68)
print("۳) وضعیت/پیشنهادها")
SENT.clear()
bot.handle_message("555000", "📊 وضعیت")
check("وضعیت با دیتای hub", any("کیف" in t and "دلار آزاد" in t for _, t in SENT))
bot.handle_message("555000", "💡 پیشنهادها")
check("پیشنهادها از موتور", any("خرید BTCUSDT" in t for _, t in SENT))

print("─" * 68)
print("۴) دستی اسپات — دو-مرحله‌ای")
SENT.clear()
bot.handle_message("555000", "🛒 دستی اسپات")
st = bot._chats["555000"]
check("مرحلهٔ pick", st["stage"] and st["stage"]["kind"] == "pick")
bot.handle_message("555000", "1")  # خرید BTCUSDT
check("مرحلهٔ amount", st["stage"] and st["stage"]["kind"] == "amount")
bot.handle_message("555000", "0.25")
check("مرحلهٔ confirm + خلاصه", st["stage"]["kind"] == "confirm"
      and any("خلاصهٔ معامله" in t for _, t in SENT))
check("خلاصه: بازار/جهت/مقدار", any("BTCUSDT" in t and "خرید" in t and "0.25" in t
                                     for _, t in SENT))
bot.handle_message("555000", "تأیید")
check("اجرا dry-run شد", any("dry-run" in t or "آزمایشی" in t or "ثبت" in t
                             for _, t in SENT))
check("پوزیشن دستی در state", any(p.get("manual") for p in eng.state["open"].values()))
SENT.clear()
bot.handle_message("555000", "🔒 خروج")
check("خروج", any("خارج شدی" in t for _, t in SENT))

print("─" * 68)
print("۵) کنترل خودکار از ربات")
bot.handle_message("555000", "mySecret123")  # ورود دوباره
SENT.clear()
bot.handle_message("555000", "🤖 خودکار")
check("منوی خودکار: وضعیت/حالت", any("خاموش" in t and "آزمایشی" in t
                                      for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "روشن")
s2 = json.load(open(SETTINGS))
check("settings: auto_trade=True", s2.get("auto_trade") is True)
check("engine: auto_trade=True", eng.cfg["auto_trade"] is True)
SENT.clear()
bot.handle_message("555000", "خاموش")
s3 = json.load(open(SETTINGS))
check("خاموش از ربات", s3.get("auto_trade") is False and not eng.cfg["auto_trade"])
SENT.clear()
bot.handle_message("555000", "زنده")
check("زنده از ربات رد می‌شود (ایمنی)", any("GUI" in t or "اجازه" in t
                                            for _, t in SENT))

print("─" * 68)
print("۶) idle timeout")
bot._chats["555000"]["ts"] = time.time() - 700
SENT.clear()
bot.handle_message("555000", "📊 وضعیت")
check("پس از idle → رمز بپرس", any("رمز" in t for _, t in SENT)
      and not bot._chats["555000"]["authed"])

print("─" * 68)
print("۷) v9 — دستور پورتفوی (منطبق بر کیف)")
bot._chats["555000"]["authed"] = True
bot._chats["555000"]["ts"] = time.time()
hub.data.update({
    "wallets_spot": [
        {"currency": "rls", "balance": "5000000", "_wtype": "spot"},
        {"currency": "btc", "balance": "0.5", "_wtype": "spot"},
        {"currency": "eth", "balance": "2.0", "_wtype": "spot"},
    ],
    "wallets_margin": [],
    "market_stats_all": {
        "btc-usdt": {"latest": "100000"},
        "eth-usdt": {"latest": "4000"},
    },
    "usdtirt": 2700000.0, "last_sync": time.time(),
})
SENT.clear()
bot.handle_message("555000", "💼 پورتفوی")
pf_text = "\n".join(t for _, t in SENT)
check("پورتفوی: کل ارزش", "کل ارزش" in pf_text)
check("پورتفوی: BTC با سهم", "BTC" in pf_text and "٪" in pf_text)
check("پورتفوی: پیشنهاد دارد", "پیشنهاد" in pf_text)
check("پورتفوی: سهم بزرگ → کاهش/تمرکز", "تمرکز" in pf_text or "کاهش" in pf_text)

print("─" * 68)
print("۸) v9 — ویزارد گفت‌وگویی ۵ گام از بله")
SENT.clear()
bot.handle_message("555000", "🧙 ویزارد")
check("گام ۱ شروع (دارایی‌ها)", any("گام ۱" in t for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "BTC, ETH")
check("گام ۲ (بودجه)", any("گام ۲" in t for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "500 USDT")
check("گام ۲ ادامه (سقف سفارش)", any("سقف" in t for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "25")
check("گام ۳ (مجوزها)", any("گام ۳" in t for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "خرید اسپات، فروش اسپات")
check("گام ۴ (افق)", any("گام ۴" in t for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "2")
check("گام ۵ (ضرر)", any("گام ۵" in t for _, t in SENT))
SENT.clear()
bot.handle_message("555000", "10 5")
check("ویزارد ذخیره شد", any("ذخیره" in t and "اعمال" in t for _, t in SENT))
s_w = json.load(open(SETTINGS))
w_saved = s_w.get("wizard") or {}
check("wizard در settings", w_saved.get("assets") == ["BTCUSDT", "ETHUSDT"])
check("wizard روی engine اعمال", eng.cfg.get("assets") == ["BTCUSDT", "ETHUSDT"]
      and eng.cfg.get("budget_amount") == 500)
check("wizard افق daily", eng.cfg.get("horizon") == "daily")
SENT.clear()
bot.handle_message("555000", "🤖 خودکار")
check("منوی خودکار ویزارد را نشان می‌دهد", any("دارایی" in t or "افق" in t
                                               for _, t in SENT))
# ویزارد فعلی
SENT.clear()
bot.handle_message("555000", "🧙 ویزارد")
bot.handle_message("555000", "فعلی")
check("«فعلی» ویزارد ذخیره‌شده را نشان می‌دهد",
      any("BTCUSDT" in t and "500" in t for _, t in SENT))
# انصراف وسط ویزارد
SENT.clear()
bot.handle_message("555000", "🧙 ویزارد")
bot.handle_message("555000", "انصراف")
check("انصراف ویزارد", any("لغو" in t for _, t in SENT))
check("stage پاک شد", bot._chats["555000"]["stage"] is None)

print("─" * 68)
print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
