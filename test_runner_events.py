#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_runner_events.py — رویدادهای runner + بازتولید B1/B2 (v9.3).

§E Events: ضد تکرار، شروع halt فقط گذار false→true، رخداد ریسک-رد
§B1 سازندهٔ DailyReporter درست فراخوانی می‌شود (همان run_once)
§B2 اعلان halt فقط یک‌بار در گذار — نه هر چرخه
"""
import inspect
import os
import sys


# v9.6 §8 (ممیزی) — collect-guard: pytest/جمع‌آوری بدون اجرای
# چک‌ها (عوارض جانبی صفر). runner صریح APEX_SUITE_COLLECT=0 می‌گذارد.
if os.environ.get("APEX_SUITE_COLLECT") == "1":
    import sys as _s
    _s.exit(0)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    print(("  ✔" if cond else "  ✖") + f" {name}" + (f" — {detail}" if detail else ""))
    ok += int(bool(cond))
    fail += int(not bool(cond))


print("═" * 66)
print("§E) Events — اعلان‌های ساختاری")
from apex_runner import Events, _collect_events


class E:
    """engine ساختگی برای _collect_events."""
    state = {"halt": None}


ev = Events()
check("add → True", ev.add("k", "a", "t"))
check("تکرار همان کلید → رد", not ev.add("k", "a", "t2"))
check("کلید متفاوت → ok", ev.add("k2", "b", "t3"))
check("دو رخداد جمع شد", len(ev.items) == 2)

# شروع halt: فقط گذار
eng = E()
eng.state["halt"] = "daily_loss"
eng.state["halt_info"] = {"reason": "r1"}
evs = _collect_events(eng, [], [], None)          # قبل: None → گذار واقعی
check("گذار halt None→daily_loss → اعلان",
      any(e["kind"] == "risk_halt" for e in evs))
evs2 = _collect_events(eng, [], [], "daily_loss")  # قبل: همان → بدون گذار
check("بدون گذار → بی‌اعلان",
      not any(e["kind"] == "risk_halt" for e in evs2))
# ورود رد ریسک
rows = [{"symbol": "BTCUSDT", "reason": "risk:max_exposure",
         "executed": False}]
eng.state["halt"] = None
evs3 = _collect_events(eng, rows, [], None)
check("رد ریسک → رخداد risk_denied",
      any(e["kind"] == "risk_denied" for e in evs3))
# خروج
acts = [{"oid": "T1", "action": "exit-submitted", "reason": "stop/trail"}]
evs4 = _collect_events(eng, [], acts, None)
check("خروج ارسال‌شده → رخداد exit",
      any(e["kind"] == "exit" for e in evs4))
acts_err = [{"oid": "T2", "action": "error", "code": "no_pid"}]
evs5 = _collect_events(eng, [], acts_err, None)
check("خطای خروج → رخداد exit_error",
      any(e["kind"] == "exit_error" for e in evs5))
# سفارش اجرا
rows2 = [{"symbol": "BTCUSDT", "executed": True, "dry_run": True,
           "price": 100, "bucket": "b", "signal": "LONG", "market": "M",
           "reason": None}]
evs6 = _collect_events(eng, rows2, [], None)
check("سفارش اجرا → رخداد orders_executed",
      any(e["kind"] == "orders_executed" for e in evs6))

print("─" * 66)
print("§B1) سازندهٔ DailyReporter — همان فراخوانی run_once")
src = open("apex_runner.py", encoding="utf-8").read()
check("فراخوانی درست (client, state_dir, engine=)",
      "DailyReporter(client, engine.state_dir, engine=engine)" in src,
      "فراخوانی اصلاح شد")
import daily_reporter
sig = inspect.signature(daily_reporter.DailyReporter.__init__)
p2 = list(sig.parameters)[1:3]
check("امضای واقعی سازنده",
      p2 == ["client", "state_dir"], str(p2))
# شبیه‌سازی فراخوانی — بدون کرش
rep = daily_reporter.DailyReporter(None, "/tmp/rep_evt_state",
                                  engine=None)
check("فراخوانی جدید بدون TypeError", rep is not None)

print("─" * 66)
print(f"نتیجه: {ok} تست موفق / {fail} ناموفق")
if __name__ == "__main__":
    sys.exit(1 if fail else 0)
