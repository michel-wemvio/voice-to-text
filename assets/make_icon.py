"""Erzeugt ein modernes Mikrofon-Icon (assets/voicerecord.ico).
Weisses Mikro auf violett-blauem Verlauf, abgerundete Kachel.
Aufruf:  python assets/make_icon.py
"""
import os
from PIL import Image, ImageDraw

S = 256  # Master-Aufloesung
SS = 4   # Supersampling fuer glatte Kanten
W = S * SS

img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
draw = ImageDraw.Draw(img)

# --- Hintergrund: abgerundete Kachel mit Vertikal-Verlauf --------------------
top = (132, 84, 255)    # Indigo/Violett
bot = (74, 130, 255)    # Blau
grad = Image.new("RGB", (W, W))
gdraw = ImageDraw.Draw(grad)
for y in range(W):
    t = y / (W - 1)
    r = int(top[0] + (bot[0] - top[0]) * t)
    g = int(top[1] + (bot[1] - top[1]) * t)
    b = int(top[2] + (bot[2] - top[2]) * t)
    gdraw.line([(0, y), (W, y)], fill=(r, g, b))

mask = Image.new("L", (W, W), 0)
mdraw = ImageDraw.Draw(mask)
radius = int(56 * SS)
mdraw.rounded_rectangle([0, 0, W - 1, W - 1], radius=radius, fill=255)
img.paste(grad, (0, 0), mask)

draw = ImageDraw.Draw(img)
white = (255, 255, 255, 255)


def sc(v):
    return int(v * SS)


# --- Mikrofon-Kapsel (Pille) -------------------------------------------------
cx = W // 2
draw.rounded_rectangle(
    [sc(93), sc(54), sc(163), sc(150)], radius=sc(35), fill=white
)

# dezente Grille-Linien in der Kapsel (leicht transparent)
grille = (132, 84, 255, 120)
for gy in (78, 96, 114, 132):
    draw.line([sc(101), sc(gy), sc(155), sc(gy)], fill=grille, width=sc(3))

# --- Halterung (U-Buegel) als Bogen ------------------------------------------
arc_box = [sc(78), sc(72), sc(178), sc(172)]
draw.arc(arc_box, start=22, end=158, fill=white, width=sc(11))
# runde Enden des Bogens
import math
acx, acy = (arc_box[0] + arc_box[2]) / 2, (arc_box[1] + arc_box[3]) / 2
arad = (arc_box[2] - arc_box[0]) / 2
for ang in (22, 158):
    ex = acx + arad * math.cos(math.radians(ang))
    ey = acy + arad * math.sin(math.radians(ang))
    rr = sc(5.5)
    draw.ellipse([ex - rr, ey - rr, ex + rr, ey + rr], fill=white)

# --- Staender + Fuss ---------------------------------------------------------
draw.rounded_rectangle([cx - sc(6), sc(168), cx + sc(6), sc(200)], radius=sc(6), fill=white)
draw.rounded_rectangle([sc(104), sc(196), sc(152), sc(208)], radius=sc(6), fill=white)

# --- Herunterskalieren + als .ico speichern ----------------------------------
master = img.resize((S, S), Image.LANCZOS)
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voicerecord.ico")
master.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
# zusaetzlich PNG zur Vorschau
master.save(os.path.join(os.path.dirname(out), "voicerecord.png"))
print("OK ->", out)
