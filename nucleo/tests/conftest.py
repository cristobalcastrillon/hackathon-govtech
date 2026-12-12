import sys
from pathlib import Path

import pytest

NUCLEO = Path(__file__).resolve().parent.parent
if str(NUCLEO) not in sys.path:
    sys.path.insert(0, str(NUCLEO))

CLAVES = ("OPENAI_API_KEY", "TWOCAPTCHA_API_KEY", "BDME_USUARIO", "BDME_PASSWORD", "COLOMBIA_PROXY",
          "FSF_EMAIL", "FSF_PASSWORD", "BM_API_KEY")


@pytest.fixture
def sin_claves(monkeypatch):
    """Quita todas las claves externas del entorno."""
    for c in CLAVES:
        monkeypatch.delenv(c, raising=False)
    from cumplimiento import llm
    llm.reiniciar_cliente()
    yield


@pytest.fixture
def datos_tmp(monkeypatch, tmp_path):
    """Carpeta de datos vacía y aislada (listas, caché, evidencias)."""
    monkeypatch.setenv("CUMPLI_DATOS", str(tmp_path))
    from cumplimiento.fuentes import listas
    listas._INDICES.clear()
    yield tmp_path
    listas._INDICES.clear()
