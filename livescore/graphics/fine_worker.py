"""Scontorno fine (BiRefNet) in un processo a parte.

Una foto puo' arrivare a ~8 GB di memoria: se finisce la memoria muore solo questo
processo, il live continua con lo scontorno veloce.

Uso: python -m livescore.graphics.fine_worker <foto.png> <uscita.png>
     python -m livescore.graphics.fine_worker --warm   (scarica/carica il modello e basta)
"""
import sys


def main(argv) -> int:
    from livescore.graphics import phase_layers
    if argv[:1] == ['--warm']:
        phase_layers._fine_model()
        return 0
    source, target = argv[0], argv[1]
    from PIL import Image
    from rembg import remove
    with Image.open(source) as image:
        image = image.convert('RGB')
        out = phase_layers.refine_cutout(remove(image, session=phase_layers._fine_model()).convert('RGBA'))
    out.save(target, 'PNG')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
