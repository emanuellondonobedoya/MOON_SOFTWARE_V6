# -*- coding: utf-8 -*-
"""Configuración de pruebas: base de datos temporal aislada (nunca toca los datos reales)."""
import os
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
_TMP = tempfile.mkdtemp(prefix="moon_pruebas_")
os.environ["MOON_DATA_DIR"] = str(Path(_TMP) / "data")
os.environ["GERENCIA_PASSWORD"] = "Gerencia#Pruebas2026"
os.environ["MASTER_CEDULA"] = "999000111"
os.environ["MASTER_PASSWORD"] = "Propietarios#Moon2026!"
os.environ.pop("ANTHROPIC_API_KEY", None)
for k in ("BACKUP_S3_BUCKET", "BACKUP_S3_ACCESS_KEY", "BACKUP_S3_SECRET_KEY", "BACKUP_CLAVE_CIFRADO"):
    os.environ.pop(k, None)
sys.path[:0] = [str(RAIZ), str(RAIZ / "tests")]

import pytest  # noqa: E402

import database as db  # noqa: E402


@pytest.fixture(scope="session")
def base():
    db.init_db()
    return db


@pytest.fixture(scope="session")
def gerencia(base):
    return base.enriquecer_usuario(base.obtener_usuario("1000000000"))


@pytest.fixture(scope="session")
def equipo(base, gerencia):
    """Directora de Contabilidad, auxiliar contable, piloto y colaboradora comercial."""
    db_ = base
    db_.crear_usuario("43000111", "Claudia Contable", "CONTABILIDAD", gerencia, area="CONTABILIDAD", cargo="Directora", es_director=1)
    directora = db_.enriquecer_usuario(db_.obtener_usuario("43000111"))
    db_.crear_usuario("52999888", "Luis Auxiliar", "CONTABILIDAD", directora, area="CONTABILIDAD", cargo="Auxiliar")
    db_.crear_usuario("1000123456", "Darío Ejemplo", "PILOTO", gerencia, "PTL", "PTL 1000123456")
    db_.crear_usuario("80123456", "Carla Comercial", "COLABORADOR", gerencia, area="COMERCIAL")
    return {"directora": directora, "auxiliar": db_.enriquecer_usuario(db_.obtener_usuario("52999888")),
            "piloto": db_.enriquecer_usuario(db_.obtener_usuario("1000123456")),
            "comercial": db_.enriquecer_usuario(db_.obtener_usuario("80123456"))}


@pytest.fixture(scope="session")
def demo(base, gerencia):
    """Base llena con datos ficticios (tests/datos_demo.py)."""
    from datos_demo import poblar
    with base.conexion(True) as con:
        con.execute("UPDATE usuarios SET forzar_cambio_clave=0")
    return poblar(base, base.enriquecer_usuario(base.obtener_usuario("1000000000")))
