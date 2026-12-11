#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تست GUI بدون نمایش (Xvfb) — mainloop واقعی؛ ۸ برگه، کلیدها، اسکن، گزارش، بله، کارت مشاوره."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apex_terminal_v7 as term


def main():
    app = term.App()

    state = {"phase": 0, "rows": 0}

    def check_tabs():
        tabs = [w for w in app.pack_slaves()
                if isinstance(w, term.ttk.Notebook)]
        n = len(tabs[0].tabs())
        print("tabs:", n)
        assert n == 8, "باید ۸ برگه باشد"
        assert "خاموش" in app._var_auto.get()
        assert "آزمایشی" in app._var_dry.get()
        print("switches:", app._var_auto.get(), "|", app._var_dry.get())
        assert "زمان‌بند" in app._var_rep_info.get()
        print("report info:", app._var_rep_info.get())
        assert app.reporter is not None, "گزارشگر باید ساخته شود"
        assert app.bale is not None, "ربات بله باید ساخته شود (خاموش — توکن نیست)"
        assert app.hub is not None, "دیتاهاب باید ساخته شود"
        assert "خاموش" in app._var_bale_status.get()
        print("bale status:", app._var_bale_status.get())
        # کارت مشاورهٔ آفلاین (تب ۸) — باید از CSV جاسازی‌شده رندر شود
        adv = app.txt_advisor.get("1.0", "end")
        print("advisor card head:", adv.splitlines()[0] if adv else "—")
        assert "کارت مشاورهٔ چنددارایی" in adv and "تریگر خرید" in adv, \
            "کارت مشاوره باید کامل رندر شود"
        # دلار آزاد هم کارت دارد؟
        app._var_adv_sym.set("USD_TMN")
        app._advisor_render()
        adv2 = app.txt_advisor.get("1.0", "end")
        assert "دلار آزاد تهران" in adv2 and "بازار تهران" in adv2
        print("advisor USD_TMN ok — gate line rendered")
        app._var_adv_sym.set("BTCUSDT")
        app._advisor_render()
        app._scan_now()

    def poll():
        st = app._var_status.get()
        if state["phase"] == 0:
            state["rows"] = len(app.tree_signals.get_children())
            if "اسکن کامل شد" in st:
                state["phase"] = 1
                print("scan rows:", state["rows"])
                assert state["rows"] >= 1
                app._report_demo()
        elif state["phase"] == 1:
            txt = app.txt_report.get("1.0", "end")
            if "گزارش پایان روز" in txt and len(txt) > 300:
                state["phase"] = 2
                has = [k for k in ("کل دارایی", "دلار (تتر)", "تفکیک",
                                  "سفارش‌های باز", "موقعیت‌های تعهدی باز",
                                  "معاملات باز موتور") if k in txt]
                print("report labels:", len(has), "of 6")
                assert len(has) == 6
                print("rep status:", app._var_rep_status.get())
                print("GUI_TEST_OK")
                app.destroy()
                return
        app.after(1000, poll)

    app.after(800, check_tabs)
    app.after(2500, poll)
    app.mainloop()


if __name__ == "__main__":
    main()
