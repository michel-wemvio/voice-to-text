"""Kapsel-Geometrie der Live-Welle — Apple-Voice-Memos-Sprache.

Seam: reine Layout-Helfer in overlay.py, kein tkinter-Fenster.
"""
from __future__ import annotations

import unittest

import overlay as OVL


class CapsuleLayoutTests(unittest.TestCase):
    def test_zwoelf_kapseln_mit_luft(self):
        xs, bw, midy, max_half = OVL.capsule_layout(140, 32, 12, 20, 12)
        self.assertEqual(len(xs), 12)
        self.assertGreaterEqual(bw, 3.5)
        self.assertLessEqual(bw, 8.0)
        self.assertEqual(midy, 16.0)
        self.assertGreaterEqual(max_half, 6.0)
        self.assertLess(xs[0], xs[-1])
        self.assertGreater(xs[0], 20)
        self.assertLess(xs[-1], 140 - 12)

    def test_halbe_hoehe_clippt(self):
        self.assertEqual(OVL.bar_half_height(0.0, 14.0, 2.0), 2.0)
        self.assertEqual(OVL.bar_half_height(1.0, 14.0, 2.0), 16.0)
        self.assertEqual(OVL.bar_half_height(-1.0, 14.0, 2.0), 2.0)
        self.assertEqual(OVL.bar_half_height(2.0, 14.0, 2.0), 16.0)

    def test_busy_bleibt_im_sichtbaren_band(self):
        for i in range(12):
            lv = OVL.busy_level(0, i)
            self.assertGreaterEqual(lv, 0.15)
            self.assertLessEqual(lv, 0.60)

    def test_pille_ist_kompakt(self):
        self.assertEqual(OVL._W, 140)
        self.assertEqual(OVL._H, 32)
        self.assertEqual(OVL._N, 12)
        self.assertEqual(OVL._PAD_L, 20)
        self.assertEqual(OVL._PAD_R, 12)

    def test_akzent_ist_weiss(self):
        self.assertEqual(OVL._COL_REC, "#FFFFFF")
        self.assertEqual(OVL._COL_BUSY, "#FFFFFF")
        self.assertEqual(OVL._COL_LED, "#FFFFFF")
        self.assertEqual(OVL._COL_WARN, "#FFFFFF")

    def test_paint_wave_rgba_pille(self):
        im = OVL.paint_wave(140, 32, [0.0] * 6 + [1.0] * 6, state="rec")
        self.assertEqual(im.size, (140, 32))
        self.assertEqual(im.mode, "RGBA")
        self.assertLess(im.getpixel((0, 0))[3], 16)
        self.assertGreater(im.getpixel((70, 16))[3], 200)

    def test_paint_wave_balken_weiss_nicht_rot(self):
        im = OVL.paint_wave(140, 32, [1.0] * 12, state="rec")
        px = list(im.getdata())
        self.assertFalse(any(r > 200 and g < 80 and b < 80 and a > 80
                             for r, g, b, a in px))
        self.assertTrue(any(r > 220 and g > 220 and b > 220 and a > 80
                            for r, g, b, a in px))

    def test_paint_wave_ist_ein_band(self):
        """Eine zusammenhaengende Flaeche, keine 12 getrennten Striche."""
        im = OVL.paint_wave(
            140, 32,
            [0.35, 0.80, 0.45, 0.90, 0.25, 0.70, 0.50, 0.65, 0.30, 0.85, 0.40, 0.55],
            state="rec",
        )
        mid = 16
        white = []
        for x in range(22, 126):
            r, g, b, a = im.getpixel((x, mid))
            white.append(r > 200 and g > 200 and b > 200 and a > 80)
        runs = 0
        prev = False
        for w in white:
            if w and not prev:
                runs += 1
            prev = w
        self.assertEqual(runs, 1, f"erwartete 1 Band-Insel, war {runs}")


if __name__ == "__main__":
    unittest.main()
