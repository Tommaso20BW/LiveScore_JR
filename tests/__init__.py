"""Nei test nessun modello di scontorno vero (rembg): niente download da centinaia di MB.

Prima alcuni test (server delle foto, attese HALF) facevano partire in background il precaricamento
dello scontorno: su GitHub, senza modelli in cache, scaricavano isnet e BiRefNet più volte insieme e
quei thread restavano vivi fino alla chiusura dei test, che a volte usciva con errore anche con tutti
i test passati. Qui rembg è un modulo finto che rifiuta di caricare modelli: chi lo usa ripiega come
farebbe senza modello (scontorno non disponibile, maschera persone None).
"""
import os
import sys
import types

os.environ.setdefault('PHASE_FINE_MODEL', '')        # niente scontorno fine (BiRefNet) in background


def _no_models(*_args, **_kwargs):
    raise RuntimeError('Nei test non si caricano modelli di scontorno.')


_rembg = types.ModuleType('rembg')
_rembg.new_session = _no_models
_rembg.remove = _no_models
sys.modules.setdefault('rembg', _rembg)
