"""Offline tests for the skin UV mask pipeline: rasterisation, union, alpha, probe stats.

Run from the repository root:
    python -m unittest discover -s tests -v

Everything here is synthetic: no assets/, no outputs/, no bridge, no VRoid Studio.
The three tools are imported by path, which also proves they stay silent at import
(no argparse, no main()).
"""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")


def load_tool(name):
    """Importe tools/<name>.py hors paquet, sans packaging."""
    path = os.path.join(TOOLS, f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"vroid_tools_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def blank(size):
    return np.zeros((size, size), dtype=bool)


def set_pixels(mask, points):
    for row, col in points:
        mask[row, col] = True
    return mask


class RasterizeTests(unittest.TestCase):
    """UV -> masque : pixels centres, bords, UV hors [0,1]."""

    SIZE = 8

    def setUp(self):
        self.mod = load_tool("uv_from_vrm")

    def test_right_triangle_covers_hand_counted_pixels(self):
        # Sommets en coordonnees pixel (1,1) (5.5,1) (1,5.5) : aucune arete ne passe par un
        # centre de pixel, donc l'ensemble est sans ambiguite. Un centre (x, y) est dedans si
        # x >= 1, y >= 1 et x + y <= 6.5  <=>  colonne + ligne + 1 <= 6.
        uv = np.array([(1.0, 1.0), (5.5, 1.0), (1.0, 5.5)], dtype=np.float64) / self.SIZE
        mask = self.mod.rasterize(uv, np.array([(0, 1, 2)]), self.SIZE)
        expected = set_pixels(blank(self.SIZE),
                              [(row, col) for row in range(self.SIZE) for col in range(self.SIZE)
                               if row >= 1 and col >= 1 and row + col + 1 <= 6])
        self.assertEqual(mask.dtype, bool)
        self.assertEqual(mask.shape, (self.SIZE, self.SIZE))
        self.assertTrue(np.array_equal(mask, expected),
                        f"mask {np.argwhere(mask).tolist()} != {sorted(zip(*np.nonzero(expected)))}")
        # bords : premier pixel interieur, premier hors de l'arete gauche, pixel colle a l'hypotenuse
        self.assertTrue(mask[1, 1])
        self.assertFalse(mask[0, 0])
        self.assertTrue(mask[4, 1])     # centre (1.5, 4.5) : 4 + 1 + 1 = 6
        self.assertFalse(mask[5, 1])    # centre (1.5, 5.5) : 5 + 1 + 1 = 7, hors de l'hypotenuse

    def test_two_disjoint_triangles_are_unioned(self):
        uv = np.array([(1.0, 1.0), (5.5, 1.0), (1.0, 5.5),
                       (4.5, 1.0), (6.5, 1.0), (6.5, 3.0)], dtype=np.float64) / self.SIZE
        triangles = np.array([(0, 1, 2), (3, 4, 5)])
        mask = self.mod.rasterize(uv, triangles, self.SIZE)
        first = {(row, col) for row in range(self.SIZE) for col in range(self.SIZE)
                 if row >= 1 and col >= 1 and row + col + 1 <= 6}
        # second triangle : obtus en (6.5,1), interieur <=> x - y >= 3.5 (jamais sur un centre),
        # x <= 6.5, y <= 3  <=>  colonne - ligne >= 4, colonne <= 6, ligne <= 2
        second = {(row, col) for row in (1, 2) for col in (4, 5, 6) if col - row >= 4}
        self.assertEqual(second, {(1, 5), (1, 6), (2, 6)})
        expected = set_pixels(blank(self.SIZE), first | second)
        self.assertTrue(np.array_equal(mask, expected))
        # les deux triangles ne se recouvrent pas : le compte est la somme des deux
        self.assertEqual(int(mask.sum()), len(first) + len(second))

    def test_uv_outside_unit_square_is_clipped_not_crashing(self):
        # un sommet a u=-0.25 (a gauche de l'atlas) et v>1 (sous l'atlas) : on rogne, on ne plante pas
        uv = np.array([(-0.25, 0.25), (0.5, 0.25), (0.5, 0.75)], dtype=np.float64)
        mask = self.mod.rasterize(uv, np.array([(0, 1, 2)]), self.SIZE)
        self.assertEqual(mask.shape, (self.SIZE, self.SIZE))
        self.assertGreater(int(mask.sum()), 0)
        self.assertEqual(int(mask[:, 4:].sum()), 0)      # x >= 4 : loin du triangle
        self.assertEqual(int(mask[6:].sum()), 0)         # y >= 6 : sous le triangle

    def test_triangle_fully_outside_is_empty(self):
        uv = np.array([(1.2, 0.2), (1.4, 0.2), (1.2, 0.4)], dtype=np.float64)
        mask = self.mod.rasterize(uv, np.array([(0, 1, 2)]), self.SIZE)
        self.assertEqual(int(mask.sum()), 0)

    def test_degenerate_triangle_contributes_nothing(self):
        uv = np.array([(0.1, 0.1), (0.3, 0.3), (0.5, 0.5)], dtype=np.float64)
        mask = self.mod.rasterize(uv, np.array([(0, 1, 2)]), self.SIZE)
        self.assertEqual(int(mask.sum()), 0)

    def test_v_goes_down_like_the_png_row_order(self):
        # pas de retournement vertical : v grand = bas de l'image
        uv = np.array([(0.25, 0.65), (0.75, 0.65), (0.25, 0.95)], dtype=np.float64)
        mask = self.mod.rasterize(uv, np.array([(0, 1, 2)]), self.SIZE)
        self.assertEqual(int(mask[:5].sum()), 0)
        self.assertGreater(int(mask[5:].sum()), 0)


class FinalMaskTests(unittest.TestCase):
    """make_final_mask : ilots UNION (ni ilot, ni trait du guide)."""

    SIZE = 6
    ISLANDS = [(1, 1), (1, 2), (2, 1), (2, 2)]

    def setUp(self):
        self.mod = load_tool("make_final_mask")
        self.mask = set_pixels(blank(self.SIZE), self.ISLANDS)
        self.lines = set_pixels(blank(self.SIZE), [(row, 4) for row in range(self.SIZE)])
        self.lines[1, 4] = False    # un pixel de trait manquant : il doit etre repris comme trou
        self.lines[0, 0] = True     # ce pixel est trait ET trou : il doit sortir exclu

    def test_gap_is_everything_but_islands_and_guide_lines(self):
        final, gap = self.mod.final_mask(self.mask, self.lines)
        self.assertTrue(np.array_equal(gap, ~self.mask & ~self.lines))
        self.assertTrue(np.array_equal(final, self.mask | gap))
        self.assertFalse(bool((final & self.lines).any()))
        self.assertEqual(int(final.sum()), int(self.mask.sum()) + int(gap.sum()))

    def test_pixel_classes(self):
        final, gap = self.mod.final_mask(self.mask, self.lines)
        self.assertTrue(final[1, 1]);  self.assertFalse(gap[1, 1])   # ilot
        self.assertTrue(final[5, 3]);  self.assertTrue(gap[5, 3])    # trou : ni ilot ni trait
        self.assertTrue(final[1, 4]);  self.assertTrue(gap[1, 4])    # trait manquant -> trou
        self.assertFalse(final[0, 0]); self.assertFalse(gap[0, 0])   # trait du guide -> exclu
        self.assertFalse(final[2, 4]); self.assertFalse(gap[2, 4])   # trait du guide -> exclu

    def test_mask_png_alpha_is_binary(self):
        final, gap = self.mod.final_mask(self.mask, self.lines)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "mask_body_final.png")
            self.mod.write_mask(final, path)
            self.assertAlphaBinary(path, final)

    def assertAlphaBinary(self, path, expected):
        data = np.array(Image.open(path).convert("RGBA"))
        self.assertEqual(data.shape, (self.SIZE, self.SIZE, 4))
        self.assertTrue(set(np.unique(data[..., 3]).tolist()) <= {0, 255})
        self.assertTrue((data[..., :3] == 255).all())
        self.assertTrue(np.array_equal(data[..., 3] == 255, expected))


class RasterizedMaskAlphaTests(unittest.TestCase):
    """uv_from_vrm.write_alpha : meme contrat d'alpha 0/255."""

    def test_alpha_is_binary(self):
        mod = load_tool("uv_from_vrm")
        mask = set_pixels(blank(4), [(0, 0), (3, 3)])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "mask_body_2048.png")
            mod.write_alpha(mask, path)
            data = np.array(Image.open(path).convert("RGBA"))
        self.assertEqual(data.shape, (4, 4, 4))
        self.assertTrue(set(np.unique(data[..., 3]).tolist()) <= {0, 255})
        self.assertTrue((data[..., :3] == 255).all())
        self.assertTrue(np.array_equal(data[..., 3] == 255, mask))


class ProbeCoverageTests(unittest.TestCase):
    """probe_uv_mask.coverage : M/S et debordement, sans pont."""

    def setUp(self):
        self.mod = load_tool("probe_uv_mask")
        self.skin = set_pixels(blank(4), [(0, 0), (0, 1), (1, 0), (1, 1)])   # S = 4 px

    def test_full_cover_without_bleed(self):
        ratio, outside, skin_px, mask_px = self.mod.coverage(self.skin, self.skin.copy())
        self.assertEqual((ratio, outside, skin_px, mask_px), (1.0, 0, 4, 4))

    def test_missing_pixels_lower_the_ratio(self):
        masked = self.skin.copy()
        masked[1, 1] = False                       # 3 des 4 px de peau
        ratio, outside, skin_px, mask_px = self.mod.coverage(self.skin, masked)
        self.assertAlmostEqual(ratio, 0.75, places=6)
        self.assertEqual((outside, skin_px, mask_px), (0, 4, 3))

    def test_bleed_outside_skin_is_counted(self):
        masked = self.skin.copy()
        masked[3, 3] = True
        masked[2, 2] = True
        ratio, outside, _, mask_px = self.mod.coverage(self.skin, masked)
        self.assertEqual(ratio, 1.0)
        self.assertEqual((outside, mask_px), (2, 6))

    def test_empty_skin_does_not_divide_by_zero(self):
        ratio, outside, skin_px, mask_px = self.mod.coverage(blank(4), self.skin.copy())
        self.assertEqual((ratio, outside, skin_px, mask_px), (0.0, 4, 0, 4))


class MissingInputPathTests(unittest.TestCase):
    """Chemin absent : code 3 et une ligne lisible, sans traceback ni dossier cree."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def run_main(self, tool, argv):
        """(code de sortie, stderr) ; `main` rend le code ou leve SystemExit(code)."""
        mod = load_tool(tool)
        err = io.StringIO()
        code = 0
        with contextlib.redirect_stderr(err):
            try:
                code = mod.main(argv)
            except SystemExit as exc:
                code = exc.code
        return code, err.getvalue()

    def test_uv_from_vrm_missing_guide_exits_3(self):
        out = os.path.join(self.tmp, "out")
        code, err = self.run_main("uv_from_vrm", ["--guide", os.path.join(self.tmp, "*.png"),
                                                 "--out", out])
        self.assertEqual(code, 3)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertNotIn("Traceback", err)
        self.assertFalse(os.path.exists(out))

    def test_uv_from_vrm_missing_vrm_exits_3(self):
        code, err = self.run_main("uv_from_vrm", ["--vrm", os.path.join(self.tmp, "nope.vrm"),
                                                 "--out", os.path.join(self.tmp, "out")])
        self.assertEqual(code, 3)
        self.assertNotIn("Traceback", err)

    def test_probe_missing_mask_returns_3_without_creating_out(self):
        out = os.path.join(self.tmp, "probe")
        code, err = self.run_main("probe_uv_mask", ["--mask", os.path.join(self.tmp, "nope.png"),
                                                   "--out", out])
        self.assertEqual(code, 3)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()