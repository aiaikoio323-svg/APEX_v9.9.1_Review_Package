#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ساخت آیکون APEX v9 برای exe ویندوزی + قالب تنظیمات ویندوز (با کلید کاربر)."""
import json
import os
import shutil
import stat

BASE = os.path.dirname(os.path.abspath(__file__))
WIN = os.path.join(BASE, "windows")
os.makedirs(WIN, exist_ok=True)

# ─── آیکون (PIL): مربع گرد آبی تیره + «A8» سفید
try:
    from PIL import Image, ImageDraw, ImageFont

    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([8, 8, S - 8, S - 8], radius=44,
                        fill=(20, 42, 84, 255), outline=(80, 140, 255, 255),
                        width=6)
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    f1 = ImageFont.truetype(font_path, 118)
    f2 = ImageFont.truetype(font_path, 60)
    d.text((S / 2, 96), "A8", font=f1, anchor="mm", fill=(255, 255, 255, 255))
    d.text((S / 2, 190), "APEX", font=f2, anchor="mm", fill=(150, 190, 255, 255))
    ico = os.path.join(WIN, "apex_v8.ico")
    img.save(ico, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32),
                         (16, 16)])
    print("icon OK:", ico, os.path.getsize(ico), "bytes")
except Exception as e:
    print("icon SKIPPED:", e)

# ─── قالب تنظیمات ویندوز: همان settings.json پیش‌پر (کلید تأییدشدهٔ کاربر)
src = os.path.join(BASE, "gov-data", "settings.json")
dst = os.path.join(WIN, "settings-template.json")
shutil.copy(src, dst)
try:
    os.chmod(dst, stat.S_IRUSR | stat.S_IWUSR)
except OSError:
    pass
s = json.load(open(dst, encoding="utf-8"))
print("settings-template OK — public_key set:", bool(s.get("public_key")),
      "| private_key set:", bool(s.get("private_key")),
      "| bale_token:", bool(s.get("bale_token")))
