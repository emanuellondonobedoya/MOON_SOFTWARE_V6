# -*- coding: utf-8 -*-
"""
Pruebas con archivos REALES de la empresa. Solo corren si indica la carpeta donde están:

    MOON_GOLDEN_DIR=/ruta/privada python -m pytest tests/test_privados.py

Busca «*octubre*.xlsx» (pago de pilotos) y «*CODIS*.xlsx» (control de anticipos). Esos archivos NUNCA van en el repositorio.
"""
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pytest

import rules_v6 as R6

CARPETA = Path(os.environ["MOON_GOLDEN_DIR"]) if os.environ.get("MOON_GOLDEN_DIR") else None


def _archivo(patron: str) -> Path:
    """Primer archivo que coincide, o se salta la prueba."""
    hallados = sorted(CARPETA.glob(patron)) if CARPETA and CARPETA.is_dir() else []
    if not hallados:
        pytest.skip(f"Falta {patron} en MOON_GOLDEN_DIR")
    return hallados[0]


def test_pago_de_pilotos_de_octubre():
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("privado_octubre.py")), str(_archivo("*octubre*.xlsx"))], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "OK:" in r.stdout, r.stdout[-500:] + r.stderr[-1500:]


def test_control_de_anticipos_codis():
    """El saldo de cada renglón debe ser el mismo que en el Excel de Contabilidad."""
    ws = openpyxl.load_workbook(_archivo("*CODIS*.xlsx"), data_only=True).active
    pagos, recibos, saldos = [], [], []
    for i, r in enumerate(ws.iter_rows(min_row=3, values_only=True)):
        if not any(x is not None for x in r):
            continue
        dia = date(2025, 1, 1) + timedelta(days=i)             # se respeta el orden del archivo: varias fechas vienen mal escritas
        if r[1]:
            pagos.append({"id": i, "fecha": dia, "tipo": "RECARGA", "valor": r[1]})
        recibos.append({"id": i, "fecha": dia, "recibo": r[3], "matricula": r[5], "producto": r[6], "estacion": r[7], "galones": r[8], "valor_unit": r[9], "valor_total": r[10]})
        saldos.append(r[11])
    t = R6.filas_anticipo(pagos, recibos, date(2000, 1, 1), date(2100, 1, 1))
    assert len(t["filas"]) == len(saldos) and all(abs(f["SALDO"] - s) <= 1 for f, s in zip(t["filas"], saldos))
