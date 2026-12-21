"""Puente para pytest: corre cada prueba de pruebas.py como un test aparte (`pytest -q`, `pytest -k piloto`, `pytest --lf`)."""
import pytest

import pruebas


@pytest.mark.parametrize("prueba", pruebas.PRUEBAS, ids=lambda f: f.__name__)
def test_prueba(prueba):
    prueba()
