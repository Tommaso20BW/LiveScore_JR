import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from livescore.graphics import cutout


def _figure(inner, ring):
    """Cerchio pieno di colore `inner` con un anello esterno di 4 px di colore `ring`."""
    im = Image.new('RGBA', (1500, 1500), (0, 0, 0, 0))      # misura delle pose vere
    d = ImageDraw.Draw(im)
    d.ellipse((300, 300, 1200, 1200), fill=ring + (255,))
    d.ellipse((304, 304, 1196, 1196), fill=inner + (255,))
    return im


class CutoutTest(unittest.TestCase):
    def test_alone_chiaro_tolto(self):
        out = np.asarray(cutout.defringe(_figure((60, 40, 30), (235, 235, 235)))).astype(int)
        self.assertLess(out[750, 301, :3].mean(), 120)        # anello bianco ora scuro come i capelli
        self.assertEqual(out[750, 301, 3], 255)               # sagoma invariata
        self.assertEqual(tuple(out[750, 750, :3]), (60, 40, 30))

    def test_bordo_bianco_vero_resta(self):
        out = np.asarray(cutout.defringe(_figure((240, 240, 240), (245, 245, 245)))).astype(int)
        self.assertGreater(out[750, 301, :3].mean(), 225)

    def test_clean_path_copia_in_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'mario_rossi_pose_01_arms_crossed.png'
            _figure((60, 40, 30), (235, 235, 235)).save(src)
            clean = cutout.clean_path(src)
            self.assertNotEqual(clean, src)
            self.assertTrue(clean.name.startswith(src.stem))
            jpg = Path(tmp) / 'foto.jpg'
            Image.new('RGB', (50, 50), 'white').save(jpg)
            self.assertEqual(cutout.clean_path(jpg), jpg)


if __name__ == '__main__':
    unittest.main()
