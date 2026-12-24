# -*- coding: utf-8 -*-
"""
Prueba con el Excel REAL de octubre de Contabilidad (no va en el repositorio: tiene nombres y cédulas).
Carga sus vuelos en una base temporal, genera el Excel del sistema y lo compara celda por celda. La ejecuta test_privados.py:

    python tests/privado_octubre.py "/ruta/Horas de vuelo octubre 2026.xlsx"
"""
import io
import os
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, time, timedelta
from itertools import takewhile
from pathlib import Path

os.environ["MOON_DATA_DIR"] = tempfile.mkdtemp(prefix="moon_octubre_")
os.environ["GERENCIA_PASSWORD"] = "Gerencia#Pruebas2026"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import openpyxl  # noqa: E402

import database as db  # noqa: E402
import datos_contabilidad as DC  # noqa: E402
import exports as X  # noqa: E402
import rules_engine as R  # noqa: E402

HOJA, DESDE, HASTA = "OCTUBRE 2026", date(2026, 10, 1), date(2026, 10, 31)


def minutos(x):
    """Duración de Excel → minutos."""
    if isinstance(x, timedelta):
        return round(x.total_seconds() / 60)
    return x.hour * 60 + x.minute if isinstance(x, time) else None


def igual(v):
    """Deja comparables dos celdas: sin espacios, sin segundos y con un peso de tolerancia por redondeo."""
    if isinstance(v, str):
        return v.strip().upper()
    if isinstance(v, (timedelta, time)):
        return minutos(v)
    if isinstance(v, datetime):
        return v.date()
    return round(v) if isinstance(v, float) else v


def cerca(a, b) -> bool:
    """Iguales, o números que difieren en 1 o menos."""
    a, b = igual(a) or 0, igual(b) or 0
    return a == b or (isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= 1) or str(a) == str(b)


def main(archivo: str) -> None:
    """Compara resumen por persona, vuelos, acumulado diario y suma de semanas."""
    real = openpyxl.load_workbook(archivo, data_only=True)
    ws = real[HOJA]
    personas = list(takewhile(lambda r: r[0] and r[1], ws.iter_rows(min_row=5, min_col=12, max_col=23, values_only=True)))      # hasta el primer renglón vacío
    cedula = {R.nombre_clave(r[0]): str(r[1]) for r in personas}
    vuelos = [r for r in ws.iter_rows(min_row=5, max_col=11, values_only=True) if isinstance(r[0], datetime)]
    db.init_db()
    with db.conexion(True) as con:
        for i, r in enumerate(vuelos):
            o, d = (r[2] or "-").strip().split("-")
            lid = con.execute("INSERT INTO libros_vuelo (numero_libro, fecha, matricula, piloto_nombre, piloto_cedula, copiloto_nombre, copiloto_cedula) VALUES (?,?,?,?,?,?,?)",
                              (str(r[9]), r[0].date().isoformat(), f"HK-{r[1]}", r[7], cedula.get(R.nombre_clave(r[7])), r[8], cedula.get(R.nombre_clave(r[8])))).lastrowid
            con.execute("INSERT INTO tramos_vuelo (libro_id, orden, origen, destino, pax_total, tiempo_vuelo_min, tiempo_total_min, tiempo_pilotos_min, hora_salida_min) VALUES (?,1,?,?,?,?,?,?,?)",
                        (lid, o, d, r[3], minutos(r[4]), minutos(r[5]), r[10], i))
    inf = DC.informe_pago_pilotos(DESDE, HASTA)
    u = db.obtener_usuario("1000000000")
    nuevo = openpyxl.load_workbook(io.BytesIO(X.excel_pago_pilotos(inf, X.Portada("Pago de pilotos", "Contabilidad", u, DESDE, HASTA))), data_only=True)
    assert nuevo.sheetnames[1:] == [HOJA, "RUTAS", "ACUMULADO POR VUELO", "ACUMULADO DIARIO"], nuevo.sheetnames
    mio = {r[0]: r for r in nuevo[HOJA].iter_rows(min_row=5, max_row=60, min_col=12, max_col=23, values_only=True) if r[0]}
    for r in personas:
        assert all(cerca(a, b) for a, b in zip(r, mio[r[0]])), f"Resumen distinto: {r} / {mio[r[0]]}"
    fila = lambda r: tuple(igual(x) for x in r[:9])
    faltan = Counter(map(fila, vuelos)) - Counter(fila(r) for r in nuevo[HOJA].iter_rows(min_row=5, values_only=True) if r[0])
    assert not faltan, list(faltan)[:3]
    diario = {r[0]: r for r in nuevo["ACUMULADO DIARIO"].iter_rows(min_row=5, values_only=True)}
    for r in real["ACUMULADO DIARIO"].iter_rows(min_row=5, max_row=4 + len(personas), values_only=True):
        assert all(cerca(a, b) for a, b in zip(r[1:37], diario[r[0]][1:37])), f"Acumulado diario distinto: {r[0]}"
    total, semanas, d = sum(p["total"] for p in inf["resumen"]), 0, DESDE
    while d <= HASTA:
        h = min(d + timedelta(days=6), HASTA)
        semanas += sum(p["total"] for p in DC.informe_pago_pilotos(d, h)["resumen"])
        d = h + timedelta(days=1)
    assert abs(total - semanas) <= 5, (total, semanas)
    print(f"OK: {len(vuelos)} vuelos, {len(personas)} personas, total {total:,.0f}")


if __name__ == "__main__":
    main(sys.argv[1])
