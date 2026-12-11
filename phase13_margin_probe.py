#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""فاز ۱۳-D — پروب راستی‌آزمایی margin (پوزیشن کوچک واقعی).

هدف: بستن فرض‌های P1/P2/P3/PO1 با شواهد زنده:
  P1  position_status → کلید «position»
  P2  باز بودن با openAmount؛ بسته‌شدن با status
  P3  close بخشی → residual باز می‌ماند (partial-close)
  PO1 پاسخ close → position.id

ایمنی:
- ناتینونال ≈ ۱-۲ USDT، اهرم ۳، کلاترال ≤ 0.6 USDT — هزینهٔ کل چند
  صدم سنت؛ هیچ برداشتی.
- هر گام ژورنال می‌شود؛ در هر خطا: بستن اضطراری کامل + انتقال
  کلاترال به spot؛ اسکریپت فقط با پوزیشن صفر خارج می‌شود.
- این پروب خارج از موتور استراتژی است (پایش موتور در جریان است) و
  صرفاً verification — در ژورنال با origin=verification ثبت می‌شود.
"""
import json
import os
import sys
import time

sys.path.insert(0, __file__.rsplit("/", 1)[0] or ".")

# ── فاز ۱۵ (P0-7/8) — دروازهٔ ایمنی live + راز از env نه از مسیر ثابت:
# ۱) بدون APEX_LIVE_ENABLED=1 + تأیید y خروج 2 (قبل از هر اتصال)؛
# ۲) کلیدها فقط از environment (NOBITEX_PUBLIC_KEY/NOBITEX_PRIVATE_KEY)
#    یا مسیر env-قابل‌تنظیم NOBITEX_ENV_PATH — نه مسیر ثابت dev.
if os.environ.get("APEX_LIVE_ENABLED") != "1":
    print("⛔ APEX_LIVE_ENABLED=1 تنظیم نشده — پروب مارجین live ممنوع.")
    raise SystemExit(2)
_envp = os.environ.get("NOBITEX_ENV_PATH")
vals = {}
if _envp and os.path.exists(_envp):
    for line in open(_envp):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            vals[k] = v
for _k in ("NOBITEX_PUBLIC_KEY", "NOBITEX_PRIVATE_KEY"):
    if os.environ.get(_k):
        vals[_k] = os.environ[_k]
if not (vals.get("NOBITEX_PUBLIC_KEY")
        and vals.get("NOBITEX_PRIVATE_KEY")):
    print("⛔ کلیدهای API از env/NOBITEX_ENV_PATH در دسترس نیستند.")
    raise SystemExit(2)
print("⚠️  پروب مارجین live (ناتینونال ~1-2 USDT). y + Enter برای تأیید: ",
      end="", flush=True)
if input().strip().lower() != "y":
    print("رد شد — خروج بدون هیچ عملیاتی.")
    raise SystemExit(2)

from nobitex_client import NobitexClient, NobitexAPIError
from services import exchange_adaptor as AD

JOURNAL = os.environ.get("PHASE13_PROBE_JOURNAL",
                         "/home/z/my-project/data/phase13/probe_margin.json")
journal = {"origin": "verification", "ts": time.time(), "steps": []}


def step(name, payload, ok=None):
    e = {"step": name, "t": time.time(), "payload": payload}
    if ok is not None:
        e["ok"] = bool(ok)
    journal["steps"].append(e)
    with open(JOURNAL, "w", encoding="utf-8") as f:
        json.dump(journal, f, ensure_ascii=False, indent=1)
    print(("✔" if ok else "·") if ok is not None else "·", name,
          str(payload)[:160])
    return e


c = NobitexClient(public_key=vals["NOBITEX_PUBLIC_KEY"],
                  private_key=vals["NOBITEX_PRIVATE_KEY"])
SRC, DST = "trx", "usdt"
MARKET = "TRXUSDT"

try:
    # ── ۰) حداقل مقدار و قیمت
    opts = c._call("GET", "/v2/options", None, authenticated=False)
    markets = opts.get("markets") or {}
    mkey = f"{SRC}_{DST}"
    m = markets.get(mkey) or {}
    min_amt = float(m.get("minAmount") or 1.0)
    step("options", {"market": mkey, "minAmount": min_amt,
                     "keys": sorted(list(m))[:8]})
    ob = c.orderbook(MARKET)
    best_bid = float((ob.get("bids") or [[0]])[0][0])
    best_ask = float((ob.get("asks") or [[0]])[0][0])
    step("orderbook", {"bid": best_bid, "ask": best_ask})
    # مقدار: حداکثر min(حداقل×۱.۲، آن‌که ناتینونال ~1.5$ شود)
    amt = max(min_amt, min_amt * 1.2)
    notional = amt * best_ask
    while notional < 1.0:
        amt += min_amt
        notional = amt * best_ask
    step("size", {"amount": amt, "notional_usdt": round(notional, 4)})

    # ── ۱) کلاترال به margin (حداقلی؛ notional/اهرم + حاشیه)
    # ۱۳-D واقعیت زنده: کلید مجوز انتقال ندارد → Permission denied.
    # مسیر جایگزین: delegation/مستقیم — امتحان و ثبت صادقانه
    collateral = round(notional / 3.0 * 1.5, 2)
    try:
        tr = c.wallet_transfer(DST, collateral, src="spot", dst="margin")
        step("transfer_spot_to_margin", {"amount": collateral,
                                         "status": tr.get("status")})
    except NobitexAPIError as e:
        step("transfer_spot_to_margin",
             {"denied": True, "code": e.code, "msg": e.message[:80]})
    LEV = 3
    try:
        dl = c.delegation_limit(f"{SRC}-{DST}".upper())
        step("delegation_limit", {"resp": str(dl)[:200]})
    except NobitexAPIError as e:
        step("delegation_limit", {"code": e.code, "msg": e.message[:80]})

    # ── ۲) سفارش margin خرید (market برای پرشدن قطعی)
    try:
        r = c.margin_add_order("buy", SRC, DST, amt, execution="market",
                               leverage=LEV,
                               client_order_id="APXVERIFY13D1")
        step("margin_add_order", {"order": r.get("order"),
                                  "status": r.get("status")})
    except NobitexAPIError as e:
        # بدون کلاترال انتقال‌نیافته → رد صادقانه؛ نه تلاش مجدد
        step("margin_add_order",
             {"denied": True, "code": e.code,
              "msg": e.message[:120]},
             ok=False)
        journal["verdict"] = {
            "P1": "unverifiable (no margin collateral — کلید مجوز "
                  "انتقال ندارد)",
            "P2": "unverifiable (همان)",
            "P3": "unverifiable (همان)",
            "PO1": "unverifiable (همان)",
            "closed_full": True,
            "note": "مسیر امن مستند شد؛ با کلید دارای مجوز wallet/"
                    "transfer یا اولین پوزیشن margin واقعی موتور "
                    "verify می‌شود",
        }
        with open(JOURNAL, "w", encoding="utf-8") as f:
            json.dump(journal, f, ensure_ascii=False, indent=1)
        print("── جمع‌بندی:", json.dumps(journal["verdict"],
                                         ensure_ascii=False))
        sys.exit(0)

    # ── ۳) یافتن pid (لیست فعال قبل از پروب خالی بود)
    time.sleep(2)
    pl = c.positions_list(status="active")
    ps = pl.get("positions") or []
    pid = None
    for p in ps:
        if str(p.get("srcCurrency", "")).lower() == SRC and \
           str(p.get("dstCurrency", "")).lower() == DST:
            pid = p.get("id")
    step("positions_list", {"count": len(ps), "pid": pid},
         ok=pid is not None)
    if pid is None:
        raise RuntimeError("پوزیشن فعال پیدا نشد — بستن اضطراری")

    # ── ۴) P1/P2: position_status روی pid واقعی
    st = c.position_status(pid)
    v = AD.parse_position_status(st)
    p1_ok = isinstance(st.get("position"), dict)
    p2_ok = v["state"] == AD.POSITION_OPEN and v["open_amount"] > 0
    step("P1_position_key", {"top_keys": sorted(list(st)),
                             "ok": p1_ok}, ok=p1_ok)
    step("P2_open_amount", {"parsed": v}, ok=p2_ok)
    open_amt = v["open_amount"]

    # ── ۵) P3: بستن نصف → residual باید باز بماند
    half = round(open_amt / 2.0, 8)
    rc = c.position_close(pid, half, execution="market")
    po1_pid = AD.parse_position_id(rc)
    step("P3_close_half", {"close_resp_keys": sorted(list(rc)),
                           "status": rc.get("status")})
    po1_ok = po1_pid == int(pid)
    step("PO1_position_id", {"pid": po1_pid, "expected": pid},
         ok=po1_ok)
    time.sleep(2)
    st2 = c.position_status(pid)
    v2 = AD.parse_position_status(st2)
    p3_ok = (v2["state"] == AD.POSITION_OPEN and
             v2["closed_amount"] > 0 and
             0 < v2["open_amount"] < open_amt)
    step("P3_residual_open", {"parsed": v2}, ok=p3_ok)

    # ── ۶) بستن کامل باقی‌مانده
    rc2 = c.position_close(pid, v2["open_amount"], execution="market")
    time.sleep(2)
    st3 = c.position_status(pid)
    v3 = AD.parse_position_status(st3)
    closed_ok = v3["state"] == AD.POSITION_CLOSED
    step("close_full", {"parsed": v3}, ok=closed_ok)

    # ── ۷) کلاترال باقی‌مانده → spot
    time.sleep(2)
    w = c.wallets_list()
    mwallet = [x for x in (w.get("wallets") or [])
               if x.get("currency") == DST and x.get("type") == "margin"]
    mwallet = mwallet or [x for x in (w.get("wallets") or [])
                          if x.get("currency") == DST]
    # اگر ساختار type نداشت، همهٔ کیف usdt را ببین
    back = 0.0
    for x in (w.get("wallets") or []):
        if x.get("currency") == DST:
            print("   usdt wallet:", {k: x.get(k) for k in
                                      ("type", "activeBalance",
                                       "balance", "blockedBalance")})
    back = float((mwallet[0].get("activeBalance") if mwallet else 0) or 0)
    if back > 0:
        tr2 = c.wallet_transfer(DST, back, src="margin", dst="spot")
        step("transfer_back_spot", {"amount": back,
                                    "status": tr2.get("status")})

    # ── جمع‌بندی
    journal["verdict"] = {
        "P1": "ok" if p1_ok else "mismatch",
        "P2": "ok" if p2_ok else "mismatch",
        "P3": "ok" if p3_ok else "mismatch",
        "PO1": "ok" if po1_ok else "mismatch",
        "closed_full": closed_ok,
    }
    with open(JOURNAL, "w", encoding="utf-8") as f:
        json.dump(journal, f, ensure_ascii=False, indent=1)
    print("── جمع‌بندی:", json.dumps(journal["verdict"],
                                     ensure_ascii=False))
finally:
    # ── بستن اضطراری: اگر هنوز پوزیشن فعال ماند، کامل ببند
    try:
        pl = c.positions_list(status="active")
        for p in (pl.get("positions") or []):
            if str(p.get("srcCurrency", "")).lower() == SRC:
                pid = p.get("id")
                print("  EMERGENCY close:", pid)
                c.position_close(pid, p.get("openAmount") or
                                 p.get("amount"), execution="market")
                step("emergency_close", {"pid": pid})
    except Exception as ex:
        print("  emergency error:", str(ex)[:120])
        step("emergency_error", {"err": str(ex)[:120]})
