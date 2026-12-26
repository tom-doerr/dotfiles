"""Calibration image for bezel.lua: 45-degree lines and circles over a 16:9 frame.

Shown across the three monitors, a line crossing a bezel only runs on straight when the
gap value matches the real distance between the panels. Usage: bezel_pattern.py OUT.png
"""
import sys
from PIL import Image, ImageDraw, ImageFont

W, H, STEP = 3840, 2160, 160  # STEP: line spacing, a visual choice
im = Image.new("RGB", (W, H))
d = ImageDraw.Draw(im)
for x in range(-H, W + H, STEP):
    d.line([(x, 0), (x + H, H)], fill=(255, 255, 255), width=4)
    d.line([(x, H), (x + H, 0)], fill=(255, 200, 60), width=4)
for r in (500, 900):
    d.ellipse([W / 2 - r, H / 2 - r, W / 2 + r, H / 2 + r], outline=(80, 200, 255), width=10)
text = ("Lines and circles must run straight across both bezels.\n"
        "Ctrl+[ / Ctrl+]  both gaps -/+   Ctrl+{ / Ctrl+}  right gap only\n"
        "Ctrl+b  on/off   q  quit (the values are saved)")
font = ImageFont.load_default(size=44)
box = d.multiline_textbbox((W / 2, H / 2), text, font=font, anchor="mm", align="center")
d.rectangle([box[0] - 30, box[1] - 30, box[2] + 30, box[3] + 30], fill=(0, 0, 0))
d.multiline_text((W / 2, H / 2), text, fill=(255, 255, 255), anchor="mm", align="center", font=font)
im.save(sys.argv[1])
