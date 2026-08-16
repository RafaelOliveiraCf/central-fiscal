"""Imprime a porta livre para o servidor (uso em scripts .bat)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.encerrar_servidor import escolher_porta

if __name__ == "__main__":
    print(escolher_porta())
