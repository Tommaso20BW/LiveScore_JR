"""Giocatori scontornati senza alone chiaro sul contorno.

Alcune foto degli asset hanno, attorno a capelli e orecchie, una fascia chiara rimasta dallo sfondo
bianco del ritaglio: sopra un fondo scuro o colorato si vede come un contorno bianco. Qui il colore
vicino al bordo non può essere più chiaro di quello dell'interno vicino (stimato sfumando la parte
piena della sagoma): l'alone sparisce, i bordi davvero chiari (maglia bianca) restano com'erano.

clean_path(path) -> percorso di una copia pulita (cache su disco), da usare al posto dell'originale.
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import Image

# Fascia del contorno trattata, in frazione dell'altezza dell'immagine (~6 px su 1000).
BAND = .006
# Quanto un pixel del bordo può essere più chiaro dell'interno prima di essere corretto (0-255).
LIGHTER, RAMP = 12, 40
CACHE_DIR = Path(tempfile.gettempdir()) / 'jr_cutout_clean'
VERSION = '1'


def defringe(im: Image.Image) -> Image.Image:
    """Copia RGBA dell'immagine con l'alone chiaro del contorno tolto."""
    import cv2
    import numpy as np

    a = np.asarray(im.convert('RGBA')).astype(np.float32)
    rgb, al = a[..., :3], a[..., 3] / 255
    n = max(2, round(al.shape[0] * BAND))
    solid = (al > .98).astype(np.uint8)
    if not solid.any() or solid.all():
        return im.convert('RGBA')
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * n + 1, 2 * n + 1))
    inner = cv2.erode(solid, kernel).astype(np.float32)
    sigma = n * 1.5
    num = cv2.GaussianBlur(rgb * inner[..., None], (0, 0), sigma)
    den = cv2.GaussianBlur(inner, (0, 0), sigma)
    est = num / np.maximum(den, 1e-4)[..., None]               # colore dell'interno vicino
    known = den > .02
    band = (al > 0) & (inner < 1) & known
    weights = np.array([.299, .587, .114], np.float32)
    over = np.clip((rgb @ weights - est @ weights - LIGHTER) / RAMP, 0, 1) * band
    out = rgb * (1 - over[..., None]) + est * over[..., None]
    semi = (al < .98) & known                                  # bordo semi-trasparente: via lo sfondo
    out[semi] = est[semi] * .7 + out[semi] * .3
    a[..., :3] = out
    return Image.fromarray(np.clip(a + .5, 0, 255).astype(np.uint8), 'RGBA')


def _transparent(im: Image.Image) -> bool:
    return im.mode in ('RGBA', 'LA', 'PA') and im.getchannel('A').getextrema()[0] < 250


@lru_cache(maxsize=256)
def _clean(path: str, stamp: float) -> str:
    key = hashlib.sha1(f'{VERSION}|{path}|{stamp}'.encode()).hexdigest()[:20]
    out = CACHE_DIR / f'{Path(path).stem}_{key}.png'
    if out.is_file():
        return str(out)
    with Image.open(path) as im:
        if not _transparent(im):
            return path
        clean = defringe(im)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(f'.{os.getpid()}.tmp')
    clean.save(tmp, 'PNG')
    os.replace(tmp, out)
    return str(out)


def clean_path(path):
    """Percorso della versione senza alone (stesso nome di partenza nello stem); se qualcosa va storto
    resta l'originale. Il nome del file pulito inizia come l'originale, così chi legge la posa dal nome
    (es. base_height) continua a funzionare."""
    if path is None:
        return None
    p = Path(path)
    try:
        return Path(_clean(str(p), p.stat().st_mtime))
    except (OSError, ValueError, ImportError):
        return p
