#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""APEX v9 — ربات بله (Bale): منوی رمزدار + دستی + خودکار + ویزارد + پورتفوی.

API بله (tapi.bale.ai) سازگار با Bot API تلگرام است:
  POST /bot<token>/sendMessage       {chat_id, text, reply_markup}
  GET  /bot<token>/getUpdates?offset=N&timeout=25
  POST /bot<token>/answerCallbackQuery

امنیت:
  - ورود به منو فقط با رمز (هش scrypt+salt در settings — هرگز متن ساده)
  - allow-list: فقط chat_id تنظیم‌شده پذیرفته می‌شود
  - ۵ تلاش غلط → قفل ۱۰ دقیقه‌ای chat_id
  - idle ۱۰ دقیقه → خروج خودکار از منو
  - پیام رمز کاربر هرگز در پاسخ‌ها/ژورنال تکرار نمی‌شود
همهٔ پاسخ‌ها فارسی ساده + پاورقی «توصیهٔ ساده» (advisory).

v9 — برابری کامل با GUI:
  - «پورتفوی»: توصیهٔ منطبق بر کیف واقعی نوبیتکس (موجودی/سهم/سیگنال/پیشنهاد)
  - «ویزارد»: تنظیم ۵-گامی معامله خودکار گفت‌وگویمی (عین GUI)
  - دستی اسپات/تعهدی + خودکار روشن/خاموش/dry (v8) باقی است.
"""

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request

from advisory import with_advice
from portfolio_advisor import PortfolioAdvisor
import wizard as WZ

BALE = "https://tapi.bale.ai"
MENU_TTL = 600          # ثانیه
LOCKOUT_S = 600         # قفل پس از ۵ تلاش
MAX_TRIES = 5


# ─── رمز (scrypt + salt)
def hash_password(pw, salt=None):
    salt = salt or os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return {"salt": salt.hex(), "hash": h.hex()}


def verify_password(pw, rec):
    try:
        h = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(rec["salt"]),
                           n=2 ** 14, r=8, p=1, dklen=32)
        return h.hex() == rec["hash"]
    except (KeyError, ValueError, TypeError):
        return False


class BaleBot:
    """پولینگ بله + منوی رمزدار.

    mock: برای تست — transport بسته‌شده (هیچ درخواست واقعی).
    """

    def __init__(self, client, engine, hub, settings_path, journal_path=None,
                 on_setting_change=None, mock=False):
        self.client = client
        self.engine = engine
        self.hub = hub
        self.settings_path = settings_path
        self.journal_path = journal_path or (settings_path + ".botjournal")
        self.on_setting_change = on_setting_change
        self.mock = mock
        self.token = ""
        self.allowed_chat = ""
        self._offset = 0
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.RLock()
        # state per chat: {"authed": bool, "ts": float, "tries": int,
        #                  "lock_until": float, "stage": None|dict}
        self._chats = {}
        self.last_error = ""
        self.updates_seen = 0

    # ───────── تنظیمات
    def load_settings(self):
        try:
            s = json.load(open(self.settings_path, encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        self.token = (s.get("bale_token") or "").strip()
        self.allowed_chat = str(s.get("bale_chat_id") or "").strip()
        return s

    def save_settings_patch(self, **patch):
        try:
            s = json.load(open(self.settings_path, encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        s.update(patch)
        tmp = self.settings_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.settings_path)
        try:
            os.chmod(self.settings_path, 0o600)
        except OSError:
            pass
        if self.on_setting_change:
            try:
                self.on_setting_change(**patch)
            except Exception:
                pass

    def set_menu_password(self, pw):
        """ست/تغییر رمز منو (هش scrypt) — از GUI صدا زده می‌شود."""
        rec = hash_password(pw) if pw else None
        self.save_settings_patch(bale_menu_hash=rec)
        return True

    def has_password(self):
        s = self.load_settings()
        return bool(s.get("bale_menu_hash"))

    # ───────── ژورنال
    def log(self, kind, **kw):
        rec = {"t": time.time(), "kind": kind, **kw}
        line = json.dumps(rec, ensure_ascii=False)
        try:
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    # ───────── transport (قابل mock)
    def _api(self, method, path, payload=None, params=None):
        if self.mock:
            return {"ok": True, "result": True, "_mock": True}
        url = f"{BALE}/bot{self.token}{path}"
        if params:
            url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "TraderBot/APEXv8")
        try:
            with urllib.request.urlopen(req, timeout=35) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode())
            except Exception:
                return {"ok": False, "description": f"HTTP {e.code}"}
        except (urllib.error.URLError, OSError) as e:
            return {"ok": False, "description": str(e)[:160]}

    def send(self, chat_id, text, keyboard=None):
        payload = {"chat_id": chat_id, "text": text[:3800]}
        if keyboard:
            payload["reply_markup"] = {"keyboard": keyboard,
                                       "resize_keyboard": True}
        r = self._api("POST", "/sendMessage", payload=payload)
        if not r.get("ok"):
            self.last_error = str(r.get("description", ""))[:150]
            self.log("send_error", chat=str(chat_id), err=self.last_error)
        return bool(r.get("ok"))

    def send_with_advice(self, chat_id, text):
        return self.send(chat_id, with_advice(self.engine, text))

    # ───────── منو
    MAIN_KB = [["📊 وضعیت", "💼 پورتفوی"],
               ["💡 پیشنهادها", "🧙 ویزارد"],
               ["🛒 دستی اسپات", "⚖️ دستی تعهدی"],
               ["🤖 خودکار", "🔒 خروج"]]

    def _chat_state(self, cid):
        with self._lock:
            if cid not in self._chats:
                self._chats[cid] = {"authed": False, "ts": 0.0, "tries": 0,
                                    "lock_until": 0.0, "stage": None}
            return self._chats[cid]

    def is_locked(self, cid):
        return self._chat_state(cid)["lock_until"] > time.time()

    def _menu_kills(self):
        """دکمه‌های مرحله‌ای."""
        return [[{"text": "تأیید انجام ✅", "callback_data": "CONFIRM"},
                 {"text": "انصراف ❌", "callback_data": "CANCEL"}]]

    # ───────── ورود/خروج
    def handle_message(self, chat_id, text):
        """هستهٔ منطق — برای تست مستقیم هم قابل صدازدن."""
        text = (text or "").strip()
        cid = str(chat_id)
        st = self._chat_state(cid)

        # allow-list قبل از هر چیز
        if self.allowed_chat and cid != self.allowed_chat:
            self.log("denied_chat", chat=cid)
            return self.send(cid, "⛔ دسترسی ندارید.")
        if self.is_locked(cid):
            wait = int(st["lock_until"] - time.time()) // 60 + 1
            return self.send(cid, f"🔒 قفل شدی — {wait} دقیقه صبر کن.")

        # غیرفعال اگر رمز ست نشده
        s = self.load_settings()
        rec = s.get("bale_menu_hash")
        if not rec:
            return self.send(cid, "رمز منو هنوز در برنامه ست نشده — از تنظیمات "
                                 "برنامه «رمز ربات بله» را بساز.")

        if not st["authed"]:
            if verify_password(text, rec):
                st["authed"] = True
                st["tries"] = 0
                st["ts"] = time.time()
                self.log("auth_ok", chat=cid)
                return self.send_with_advice(cid, "✅ وارد شدی.\n/main یا دکمه‌ها:")
            st["tries"] += 1
            st["ts"] = time.time()
            self.log("auth_bad", chat=cid, tries=st["tries"])
            if st["tries"] >= MAX_TRIES:
                st["lock_until"] = time.time() + LOCKOUT_S
                st["tries"] = 0
                return self.send(cid, "🔒 ۵ بار اشتباه — ۱۰ دقیقه قفل شدی.")
            return self.send(cid, f"رمز درست نیست ({MAX_TRIES - st['tries']} تلاش مانده).")

        # idle timeout
        if time.time() - st["ts"] > MENU_TTL:
            st["authed"] = False
            return self.send(cid, "⌛ خیلی وقت بی‌حرکتی بود — دوباره رمز بزن.")

        # مرحلهٔ دو-مرحله‌ای (منتظر تأیید/انصراف/مقدار)
        if st.get("stage"):
            return self._handle_stage(cid, st, text)

        st["ts"] = time.time()
        t = text.lower()
        if t in ("/start", "شروع"):
            return self.send_with_advice(cid, "ربات APEX آماده است. گزینه بزن:")
        # v9.6 P1-4 (ممیزی) — /probe واقعاً موجود: پیام وضعیت-نامعلوم
        # به این فرمان اشاره می‌کرد ولی وجود نداشت. با /resolve،
        # فرایند رسمی حل قفل recovery هم از بله قابل اجراست.
        if t in ("/probe", "probe", "بررسی"):
            return self._cmd_probe(cid)
        if t in ("/resolve", "resolve", "رفع قفل"):
            return self._cmd_resolve(cid)
        if t in ("/main", "منو", "main"):
            return self.send_with_advice(cid, "منوی اصلی:", self.MAIN_KB)
        if "وضعیت" in text:
            return self.send_with_advice(cid, self.hub.brief(engine=self.engine))
        if "پورتفوی" in text or t == "portfolio":
            return self._send_portfolio(cid)
        if "ویزارد" in text or t == "wizard":
            return self._wizard_start(cid, st)
        if "پیشنهاد" in text:
            return self._send_suggestions(cid)
        if "دستی اسپات" in text or t == "spot_manual":
            return self._start_manual(cid, st, "spot")
        if "دستی تعهدی" in text or t == "margin_manual":
            return self._start_manual(cid, st, "margin")
        if "خودکار" in text:
            return self._auto_menu(cid, st)
        if "خروج" in text:
            st["authed"] = False
            return self.send(cid, "🔒 خارج شدی. برای ورود دوباره رمز بفرست.")
        if t in ("on", "روشن", "خاموش", "off", "dry", "زنده"):
            return self._auto_action(cid, st, t)
        return self.send_with_advice(cid, "گزینه را از منو بزن (وضعیت/پورتفوی/ویزارد/"
                                          "پیشنهادها/دستی/خودکار).")

    # ───────── v9.6 P1-4 (ممیزی) — /probe و /resolve واقعی
    def _cmd_probe(self, cid):
        """تطبیق فقط-خواندنی دفتر با صرافی (reconcile_probe)."""
        if not self.engine:
            return self.send(cid, "موتور در دسترس نیست.")
        try:
            out = self.engine.reconcile_probe()
        except Exception as e:
            self.log("probe_cmd_error", err=str(e)[:140])
            return self.send(cid, "خطا در probe — ژورنال را ببین.")
        L = ["🔍 تطبیق دفتر با صرافی:",
             f"• سفارش‌ها: {len(out.get('orders') or {})}",
             f"• پوزیشن‌ها: {len(out.get('positions') or {})}",
             f"• اختلاف: {len(out.get('mismatch') or [])}",
             f"• نامعتبر/نامعلوم: {len(out.get('unverified') or [])}",
             f"• خطا: {out.get('errors', 0)}",
             "نتیجه: " + ("✅ سازگار" if out.get("ok") else
                           "⚠ ناسازگار/ابهام — با /resolve تعیین تکلیف کن")]
        for oid, v in (out.get("mismatch") or [])[:5]:
            L.append(f"  ⚠ {oid}: {out['orders'].get(oid, '?')}")
        return self.send_with_advice(cid, "\n".join(L))

    def _cmd_resolve(self, cid):
        """فرایند رسمی حل قفل recovery از بله (§5 ممیزی)."""
        if not self.engine:
            return self.send(cid, "موتور در دسترس نیست.")
        try:
            out = self.engine.resolve_recovery(
                resolved_by=f"bale:{cid}")
        except Exception as e:
            self.log("resolve_cmd_error", err=str(e)[:140])
            return self.send(cid, "خطا در resolve — ژورنال را ببین.")
        L = ["🛠 تعیین‌تکلیف قفل بازیابی:",
             f"• بررسی‌شده: {out.get('checked_orders', 0)}",
             f"• رفع‌شده: {len(out.get('cleared') or [])}",
             f"• باقی‌مانده: {len(out.get('remaining') or [])}",
             "نتیجه: " + ("✅ قفل برداشته شد — ورود جدید باز است"
                           if out.get("resolved") else
                           "⚠ هنوز ابهام/اختلاف هست؛ ورود جدید قفل است")]
        for oid in (out.get("remaining") or [])[:5]:
            L.append(f"  • {oid}")
        return self.send_with_advice(cid, "\n".join(L))

    # ───────── پیشنهادها
    def _send_suggestions(self, cid):
        sugg = self.hub.suggestions(self.engine)
        if not sugg:
            return self.send_with_advice(
                cid, "الان پیشنهاد تازه‌ای نیست — سیگنال‌ها در حال صبر هستند.")
        L = ["💡 پیشنهادهای اخیر برنامه:"]
        for i, s in enumerate(sugg, 1):
            p = f" @ {float(s['price']):,.0f}" if s.get("price") else ""
            L.append(f"{i}. {s['label']}{p}")
        L.append("")
        L.append("برای اجرای یکی: بفرست «دستی اسپات» یا «دستی تعهدی» و شماره را انتخاب کن.")
        return self.send_with_advice(cid, "\n".join(L))

    # ───────── پورتفوی (v9) — توصیهٔ منطبق بر کیف واقعی
    def _send_portfolio(self, cid):
        try:
            if not self.mock:
                self.hub.sync(assets=None)
            adv = PortfolioAdvisor(self.hub, self.engine)
            return self.send_with_advice(cid, adv.text_fa())
        except Exception as e:
            self.log("portfolio_error", err=str(e)[:140])
            return self.send(cid, "خطا در گرفتن پورتفوی — دوباره بزن.")

    # ───────── ویزارد ۵-گامی (v9) — گفت‌وگویمی، عین GUI
    def _wizard_start(self, cid, st):
        st["stage"] = {"kind": "wz_assets"}
        return self.send_with_advice(
            cid, "🧙 ویزارد معامله خودکار — گام ۱ از ۵:\n"
                 "دارایی‌هایی که ربات حق خرید/فروش رویشان دارد را بفرست،\n"
                 "با کاما: مثلاً «BTC, ETH, SOL»\n"
                 "برای دیدن ویزارد فعلی بفرست «فعلی».")

    def _wizard_current_text(self):
        s = self.load_settings()
        w = s.get("wizard") or {}
        if not w:
            return "ویزاردی ذخیره نشده — از اول برو."
        auto = bool(s.get("auto_trade"))
        dry = bool(s.get("dry_run", True))
        return (WZ.summarize_fa(w) +
                f"\nوضعیت خودکار: {'روشن ✓' if auto else 'خاموش'} | " +
                ("آزمایشی" if dry else "زنده ⚠"))

    def _wizard_step(self, cid, st, text):
        stage = st.get("stage") or {}
        kind = stage.get("kind", "")
        t = (text or "").strip()
        tl = t.lower()

        if kind == "wz_assets":
            if tl in ("فعلی", "current"):
                st["stage"] = None
                return self.send(cid, self._wizard_current_text())
            assets = WZ.normalize_assets(t)
            if not assets:
                return self.send(cid, "حداقل یک نماد بفرست: «BTC, ETH»")
            stage.update({"kind": "wz_budget", "w": {"assets": assets}})
            return self.send_with_advice(
                cid, "گام ۲ از ۵ — بودجه:\n"
                     "بفرست: «500 USDT» یا «200000000 IRT» یا «کل موجودی»\n"
                     "(IRT = ریال). بعدش سقف هر سفارش را هم می‌پرسیم.")

        if kind == "wz_budget":
            if "کل موجودی" in t or tl in ("all", "کل"):
                stage["w"]["budget_mode"] = "all"
            else:
                m = t.replace("،", " ").replace(",", " ").split()
                try:
                    amt = float(m[0].replace("٫", "."))
                    cur = (m[1] if len(m) > 1 else "USDT").upper()
                except (ValueError, IndexError):
                    return self.send(cid, "نگافتاد — مثل «500 USDT» یا "
                                         "«200000000 IRT» یا «کل موجودی»")
                if cur in ("RLS", "ریال", "تومان", "IRT"):
                    cur = "IRT"
                stage["w"]["budget_mode"] = "fixed"
                stage["w"]["budget_amount"] = amt
                stage["w"]["budget_currency"] = cur
            stage.update({"kind": "wz_orderpct"})
            cur = stage["w"].get("budget_currency", "USDT")
            b = "کل موجودی" if stage["w"].get("budget_mode") == "all" \
                else f"{stage['w'].get('budget_amount', 0):,.0f} {cur}"
            return self.send_with_advice(
                cid, f"بودجه: {b}\nگام ۲/۵ ادامه — سقف ارزش هر سفارش چند درصد "
                     f"از بودجه باشد؟ (۵ تا ۱۰۰ — پیش‌فرض ۲۵)")

        if kind == "wz_orderpct":
            if tl in ("پیش‌فرض", "default", ""):
                pct = 25.0
            else:
                try:
                    pct = float(t.replace("٪", "").replace("%", ""))
                except ValueError:
                    return self.send(cid, "عدد درصد بفرست (مثلاً ۲۵) یا «پیش‌فرض».")
            stage["w"]["max_order_pct"] = pct
            stage.update({"kind": "wz_perms"})
            return self.send_with_advice(
                cid, "گام ۳ از ۵ — نوع معاملات مجاز:\n"
                     "هرکدام را که می‌خواهی بفرست، با کاما:\n"
                     "«خرید اسپات، فروش اسپات، خرید تعهدی، فروش تعهدی»\n"
                     "یا «همه» یا «پیش‌فرض» (خرید و فروش اسپات).")

        if kind == "wz_perms":
            perms_map = {"خرید اسپات": "spot_buy", "فروش اسپات": "spot_sell",
                         "خرید تعهدی": "margin_buy", "فروش تعهدی": "margin_sell"}
            if tl in ("همه", "all"):
                perms = list(WZ.TRADE_PERMISSIONS)
            elif tl in ("پیش‌فرض", "default", ""):
                perms = ["spot_buy", "spot_sell"]
            else:
                perms = []
                for part in t.replace("،", ",").split(","):
                    p = part.strip()
                    if p in perms_map:
                        perms.append(perms_map[p])
                    elif p in WZ.TRADE_PERMISSIONS:
                        perms.append(p)
                # نگاشت مستقیم انگلیسی هم پذیرفته
            if not perms:
                return self.send(cid, "حداقل یکی: «خرید اسپات» / «فروش اسپات» / "
                                     "«خرید تعهدی» / «فروش تعهدی» — یا «همه».")
            stage["w"]["permissions"] = perms
            stage.update({"kind": "wz_horizon"})
            hs = " | ".join(f"{i+1}) {WZ.HORIZONS[k]['fa']}"
                            for i, k in enumerate(WZ.HORIZON_KEYS))
            return self.send_with_advice(
                cid, "گام ۴ از ۵ — افق معامله‌گری:\n" + hs +
                     "\nشماره یا اسم بفرست (پیش‌فرض: ۲)")

        if kind == "wz_horizon":
            if tl in ("پیش‌فرض", "default", ""):
                h = "daily"
            else:
                h = None
                if tl.isdigit() and 1 <= int(tl) <= len(WZ.HORIZON_KEYS):
                    h = WZ.HORIZON_KEYS[int(tl) - 1]
                else:
                    for k, v in WZ.HORIZONS.items():
                        if k in tl or v["fa"].split(" ")[0] in t:
                            h = k
                            break
            if not h:
                return self.send(cid, "۱ تا ۵ بفرست یا اسم افق (مثل «چندروزه»).")
            stage["w"]["horizon"] = h
            stage.update({"kind": "wz_loss"})
            return self.send_with_advice(
                cid, f"افق: {WZ.HORIZONS[h]['fa']}\n"
                     "گام ۵ از ۵ — حداکثر ضرر:\n"
                     "بفرست: «ضرر کل ۱۰، روزانه ۵» (درصد روی کل دارایی)\n"
                     "یا فقط «۱۰» (روزانه = نصفش) یا «پیش‌فرض» (۱۰/۵).")

        if kind == "wz_loss":
            w = stage["w"]
            tt = t.replace("،", " ").replace(",", " ")
            import re as _re
            nums = [float(x) for x in _re.findall(r"\d+(?:\.\d+)?", tt)]
            if tl in ("پیش‌فرض", "default", "") or not nums:
                total, daily = 10.0, 5.0
            elif len(nums) >= 2:
                total, daily = nums[0], nums[1]
            else:
                total = nums[0]
                daily = round(total / 2, 1)
            w["max_total_loss_pct"] = total
            w["daily_loss_limit_pct"] = daily
            # اهرم تعهدی اگر مجوز تعهدی خواسته
            if any(p.startswith("margin") for p in w.get("permissions", [])):
                stage.update({"kind": "wz_leverage"})
                return self.send_with_advice(
                    cid, "آخرین سؤال — اهرم تعهدی چند؟ (۱ تا ۵ — پیش‌فرض ۱)")
            return self._wizard_finish(cid, st)

        if kind == "wz_leverage":
            try:
                lev = int(float(t))
            except ValueError:
                lev = 1
            stage["w"]["leverage"] = max(1, min(lev, 5))
            return self._wizard_finish(cid, st)

        return self.send(cid, "وضعیتی درست نیست — «انصراف» بفرست.")

    def _wizard_finish(self, cid, st):
        stage = st.get("stage") or {}
        w = stage.get("w") or {}
        st["stage"] = None
        w2, errs = WZ.validate(w)
        if errs:
            return self.send(cid, "❌ ویزارد کامل نشد:\n• " + "\n• ".join(errs) +
                                 "\nدوباره «ویزارد» بفرست.")
        # ذخیره در settings + اعمال روی موتور
        self.save_settings_patch(wizard=w2)
        if self.engine:
            try:
                errs2 = self.engine.apply_wizard(w2)
                if errs2:
                    return self.send(cid, "خطا در اعمال: " + "; ".join(errs2))
            except Exception as e:
                self.log("wizard_apply_error", err=str(e)[:140])
        self.log("wizard_saved", chat=cid, assets=len(w2["assets"]))
        auto = bool(self.engine.cfg.get("auto_trade")) if self.engine else False
        return self.send_with_advice(
            cid, WZ.summarize_fa(w2) +
                 "\n✅ ذخیره و روی موتور اعمال شد.\n" +
                 ("خودکار روشن است ✓" if auto else
                  "خودکار خاموش است — «خودکار» بفرست و روشن کن."))

    # ───────── معامله دستی (دو-مرحله‌ای)
    def _start_manual(self, cid, st, mode):
        sugg = self.hub.suggestions(self.engine)
        if not sugg:
            return self.send_with_advice(cid, "پیشنهاد فعالی نیست — بعداً بزن.")
        L = ["🛒 معاملهٔ دستی — " + ("اسپات" if mode == "spot" else "تعهدی")]
        L.append("کدام پیشنهاد؟ شماره بفرست:")
        for i, s in enumerate(sugg, 1):
            p = f" @ {float(s['price']):,.0f}" if s.get("price") else ""
            L.append(f"{i}. {s['label']}{p}")
        st["stage"] = {"kind": "pick", "mode": mode, "sugg": sugg}
        return self.send_with_advice(cid, "\n".join(L))

    def _handle_stage(self, cid, st, text):
        stage = st["stage"]
        kind = stage.get("kind")

        # ویزارد ۵-گامی (مراحل wz_*)
        if kind and kind.startswith("wz_"):
            t = (text or "").strip()
            if t in ("انصراف", "cancel", "لغو"):
                st["stage"] = None
                return self.send(cid, "❌ ویزارد لغو شد.")
            return self._wizard_step(cid, st, text)

        if kind == "pick":
            try:
                n = int(text)
                sugg = stage["sugg"]
                if not (1 <= n <= len(sugg)):
                    raise ValueError
            except ValueError:
                return self.send(cid, "شمارهٔ درست بفرست یا «انصراف».")
            s = sugg[n - 1]
            # مقدار پیش‌فرض: ۲٪ equity واقعی
            eq = (self.engine.cfg.get("equity_override")
                  if self.engine else None) or 0
            dflt = max(1.0, eq * 0.02 / 1000.0) if eq else 1.0
            stage.update({"kind": "amount", "pick": s})
            lever = ""
            if stage["mode"] == "margin":
                lever = "\nاهرم (۱–۵) هم بفرست بعد از مقدار، با کاما: «2, 3»"
            return self.send_with_advice(
                cid, f"انتخاب: {s['label']}\nمقدار بفرست (پیش‌فرض: {dflt:g} — "
                     f"یا بفرست «پیش‌فرض»).{lever}")

        if kind == "amount":
            t = text.strip()
            lev = stage.get("leverage", 1)
            if t in ("پیش‌فرض", "default"):
                amt = stage.get("default_amount", 1.0)
            else:
                parts = [p.strip() for p in t.replace("،", ",").split(",")]
                try:
                    amt = float(parts[0])
                    if stage["mode"] == "margin" and len(parts) > 1:
                        lev = int(float(parts[1]))
                except ValueError:
                    return self.send(cid, "مقدار عددی بفرست یا «پیش‌فرض».")
            if amt <= 0:
                return self.send(cid, "مقدار مثبت بفرست.")
            if not (1 <= lev <= 5):
                return self.send(cid, "اهرم باید ۱ تا ۵ باشد.")
            s = stage["pick"]
            stage.update({"kind": "confirm", "amount": amt, "leverage": lev})
            mkt = s.get("symbol", "")
            price = s.get("price")
            price_s = f" @ {float(price):,.0f}" if price else ""
            L = ["🧾 خلاصهٔ معامله — تأیید نهایی:",
                 f"• بازار: {mkt} {'(اسپات)' if stage['mode'] == 'spot' else '(تعهدی)'}",
                 f"• جهت: {'خرید' if s.get('action') == 'buy' else 'فروش'}",
                 f"• مقدار: {amt:g}"]
            if stage["mode"] == "margin":
                L.append(f"• اهرم: {lev}")
            if price:
                L.append(f"• قیمت حدودی: {float(price):,.0f}")
            L.append("«تأیید» بفرست تا اجرا شود، یا «انصراف».")
            stage["confirmed"] = True
            # v9.5 Phase24 — intent یکتا این گفتگو: «تأیید» مجدد همان
            # پیام (re-send/خطای شبکه) همان نتیجه را بازپخش می‌کند،
            # نه سفارش دوم. با کنش (stage) صریح دوبل تأیید هم بسته می‌شود.
            import secrets as _sec
            stage["intent_id"] = "bale-" + _sec.token_hex(8)
            return self.send_with_advice(cid, "\n".join(L))

        if kind == "confirm":
            t = text.strip().lower()
            if t not in ("تأیید", "confirm", "بله", "yes"):
                st["stage"] = None
                return self.send(cid, "❌ لغو شد.")
            s = stage["pick"]
            amt = stage.get("amount", 1.0)
            lev = stage.get("leverage", 1)
            mode = stage["mode"]
            # v9.5.1 P1-4 (ممیزی) — intent مصرف نمی‌شود: تا نتیجهٔ
            # قطعی در stage می‌ماند تا re-send همان پیام نتیجه را
            # بازپخش کند یا «وضعیت نامعلوم» بگیرد؛ نه سفارش دومی.
            intent_id = stage.get("intent_id")
            st["stage"] = None
            # اجرا از مسیر امن TradeEngine (dry-run لحظه‌ای رعایت می‌شود)
            # v9.5 Phase24 — intent_id گفتگو پاس می‌شود: «تأیید» مجددِ
            # همان پیام نتیجه را بازپخش می‌کند (نه سفارش دوم)؛ TTL 120s.
            try:
                res = self.engine.place_manual(
                    symbol=s.get("symbol", ""), action=s.get("action"),
                    amount=amt, mode=mode, leverage=lev,
                    intent_id=intent_id)
            except Exception as e:
                # v9.5.1 — کرش در اجرا: intent در stage می‌مانَد
                # (بازپخش دفعهٔ بعد یا وضعیت نامعلوم)؛ stage بازیابی
                st["stage"] = stage
                self.log("manual_error", err=str(e)[:140])
                return self.send(cid, f"خطا در اجرا: {e} — دوباره"
                                    " «تأیید» بفرست تا همان intent"
                                    " بازپخش/بررسی شود")
            if res.get("replayed"):
                oid = res.get("oid", "")
                return self.send(cid, f"♻️ نتیجهٔ قبلاً ثبت‌شدهٔ همین"
                                    f" تأیید — شناسه {oid}")
            if res.get("code") == "intent-state-unknown":
                # v9.6 P1-4 (ممیزی) — stage نگه‌داشته می‌شود تا تعیین
                # تکلیف قطعی؛ پیام /probe حالا واقعاً وجود دارد.
                st["stage"] = stage
                return self.send(
                    cid, "❓ وضعیت سفارش قبلی این تأیید نامعلوم است"
                         " (ممکن است روی صرافی باشد) — سفارش دومی"
                         " نمی‌سازم. با /probe وضعیتش را بگیر؛ دوباره"
                         " «تأیید» بفرست تا بازپخش/بررسی شود.")
            if res.get("order_unknown"):
                # v9.6 P1-3 — خطای مبهم: intent = UNKNOWN؛ stage تا
                # probe/resolve قطعی می‌ماند (نه FAILED گمراه‌کننده)
                st["stage"] = stage
                return self.send(
                    cid, "⚠ سفارش ممکن است روی صرافی ثبت شده باشد"
                         " (پاسخ گم شد). شناسهٔ داخلی: "
                         + str(res.get("client_order_id") or "—") +
                         ". با /probe وضعیتش را بگیر؛ سفارش دومی"
                         " نمی‌سازم.")
            if res.get("ok"):
                # v9.5.1 — نتیجهٔ قطعی: intent تمام شد و مصرف می‌شود
                stage.pop("intent_id", None)
                tag = " (آزمایشی)" if res.get("dry_run") else ""
                oid = res.get("oid", "")
                return self.send_with_advice(
                    cid, f"✅ سفارش {'ثبت (dry-run)' if res.get('dry_run') else 'ثبت'} "
                         f"{s.get('label')} — شناسه {oid}{tag}")
            # v9.6 P1-3 — رد قطعی (ریسک/نماد): intent=FAILED ثبت
            # شد؛ stage مصرف می‌شود — retry با تأیید جدید مجاز است
            st["stage"] = None
            return self.send(cid, "❌ سفارش نرفت: " + str(res.get("err", ""))[:150])

        return self.send(cid, "وضعیتی درست نیست — «انصراف» بفرست.")

    # ───────── خودکار: کنترل از بله
    def _auto_menu(self, cid, st):
        auto = bool(self.engine.cfg.get("auto_trade")) if self.engine else False
        dry = bool(self.engine.cfg.get("dry_run")) if self.engine else True
        halt = (getattr(self.engine, "state", {}) or {}).get("halt") \
            if self.engine else None
        s = self.load_settings()
        w = s.get("wizard") or {}
        L = ["🤖 معامله خودکار:",
             f"• وضعیت: {'روشن ✓' if auto else 'خاموش'}",
             f"• حالت: {'آزمایشی (dry-run)' if dry else 'زنده ⚠'}"]
        if halt:
            L.append("• ⛔ توقف ضرر فعال است: " +
                     ("ضرر کل به سقف رسید (بعد از «ریست توقف» در GUI)"
                      if halt == "total_loss" else "سقف ضرر امروز — فردا خودکار برمی‌گردد"))
        if w:
            L.append(f"• دارایی‌ها: {len(w.get('assets', []))} | افق: "
                     f"{WZ.HORIZONS.get(w.get('horizon'), {}).get('fa', '—')} | "
                     f"ضرر کل: {w.get('max_total_loss_pct', '—')}٪")
        L.append("دستورها: «روشن» / «خاموش» / «زنده» / «dry» / «ویزارد»")
        return self.send_with_advice(cid, "\n".join(L))

    def _auto_action(self, cid, st, t):
        s = self.load_settings()
        auto, dry = s.get("auto_trade", False), s.get("dry_run", True)
        if t in ("on", "روشن"):
            auto = True
        elif t in ("off", "خاموش"):
            auto = False
        elif t == "dry":
            dry = True
        elif t == "زنده":
            if s.get("dry_run", True):
                return self.send(
                    cid, "برای حالت زنده اول در برنامهٔ GUI تأیید بزن — "
                         "از ربات اجازه نمی‌دهیم (ایمنی).")
            dry = False
        self.save_settings_patch(auto_trade=auto, dry_run=dry)
        if self.engine:
            try:
                self.engine.set_auto_trade(auto)
                self.engine.set_dry_run(dry)
            except Exception:
                pass
        self.log("auto_ctl", chat=cid, auto=auto, dry=dry)
        return self.send(cid, "🤖 خودکار: " + ("روشن ✓" if auto else "خاموش")
                         + " | " + ("آزمایشی" if dry else "زنده ⚠"))

    # ───────── پولینگ
    def start(self):
        if self.mock:
            return
        if self._thread and self._thread.is_alive():
            return
        s = self.load_settings()
        if not (self.token and self.allowed_chat):
            self.log("skipped", why="token/chat تنظیم نیست")
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self.log("bot_start")

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self):
        while not self._stop.wait(2):
            try:
                q = {"offset": self._offset, "timeout": 25}
                r = self._api("GET", "/getUpdates", params=q)
                if not r.get("ok"):
                    time.sleep(5)
                    continue
                for u in r.get("result", []) or []:
                    self._offset = u.get("update_id", 0) + 1
                    self.updates_seen += 1
                    msg = u.get("message") or {}
                    cbq = u.get("callback_query") or {}
                    if msg:
                        cid = str((msg.get("chat") or {}).get("id", ""))
                        txt = msg.get("text", "")
                        if cid and txt:
                            self.handle_message(cid, txt)
                    elif cbq:
                        cid = str((cbq.get("message") or {}).get("chat", {}).get("id", ""))
                        self._api("POST", "/answerCallbackQuery",
                                  payload={"callback_query_id": cbq.get("id", "")})
                        if cid:
                            self.handle_message(cid, cbq.get("data", ""))
            except Exception as e:
                self.log("loop_error", err=f"{type(e).__name__}: {e}"[:140])
                time.sleep(10)
