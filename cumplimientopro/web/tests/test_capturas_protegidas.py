"""SEC-01: las capturas de certificados no se sirven sin sesión."""
import os

import pytest

os.environ.setdefault("CUMPI_SECRET", "secreto-solo-para-pruebas-123456")


@pytest.fixture(scope="module")
def cliente():
    import app as app_mod
    return app_mod.app.test_client()


def test_captura_sin_sesion_es_401(cliente):
    r = cliente.get("/static/screenshots/policia_20261212220915_abc.png")
    assert r.status_code == 401


def test_api_sin_sesion_es_401(cliente):
    assert cliente.post("/api/job/x/reintentar").status_code == 401
