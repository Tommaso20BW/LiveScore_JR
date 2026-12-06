"""Scontorno fine (BiRefNet) in un processo a parte, sempre acceso col modello caricato.

Una foto puo' arrivare a ~8 GB di memoria: se finisce la memoria muore solo questo
processo (il live lo riavvia alla foto dopo) e intanto si usa lo scontorno veloce.

Protocollo (una riga per richiesta, su stdin/stdout):
  avvio            -> "ready"   (modello caricato)
  "<in>\\t<out>"   -> "ok" oppure "err <motivo>"

Uso: python -m livescore.graphics.fine_worker
"""
import sys


def _cut(source, target, session):
    from PIL import Image
    from rembg import remove

    from livescore.graphics import phase_layers
    with Image.open(source) as image:
        image = image.convert('RGB')
        out = phase_layers.refine_cutout(remove(image, session=session).convert('RGBA'))
    out.save(target, 'PNG')


def _first_to_die():
    """Linux: se la memoria finisce il sistema uccide per primo questo processo, mai il live."""
    try:
        with open('/proc/self/oom_score_adj', 'w') as f:
            f.write('1000')
    except OSError:
        pass


def main() -> int:
    _first_to_die()
    from livescore.graphics import phase_layers
    session = phase_layers._fine_model()
    out = sys.stdout
    print('ready', file=out, flush=True)
    for line in sys.stdin:
        line = line.rstrip('\n')
        if not line:
            continue
        try:
            source, target = line.split('\t', 1)
            _cut(source, target, session)
            print('ok', file=out, flush=True)
        except Exception as exc:  # noqa: BLE001 - la risposta dice cosa e' andato storto
            print(f'err {type(exc).__name__}: {exc}'.replace('\n', ' ')[:300], file=out, flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
