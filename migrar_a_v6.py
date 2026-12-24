# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Pasar una base de la versión 4 o 5 a la versión 6 (migrar_a_v6.py). Se puede correr más de una vez.

La aplicación ya hace este cambio sola la primera vez que se abre (con copia previa). Este programa sirve para hacerlo ANTES, a mano,
y ver los conteos tabla por tabla:
  1. Hace una copia completa de la base.
  2. Cuenta los registros de cada tabla.
  3. Agrega las tablas, columnas y parámetros nuevos (nunca borra ni renombra).
  4. Vuelve a contar. Si alguna tabla perdió registros, RESTAURA la copia y avisa.

Uso, desde la carpeta del proyecto:
    python3 migrar_a_v6.py                   # usa la base de MOON_DATA_DIR (o ./data)
    python3 migrar_a_v6.py --data /ruta      # otra carpeta de datos
    python3 migrar_a_v6.py --solo-contar     # no cambia nada
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path


def conteos(ruta: Path) -> dict[str, int]:
    """{tabla: número de registros}."""
    con = sqlite3.connect(ruta)
    try:
        tablas = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tablas}
    finally:
        con.close()


def copiar(origen: Path, destino: Path) -> None:
    """Copia completa de una base, incluidos los cambios que SQLite aún tiene en el archivo -wal."""
    a, b = sqlite3.connect(origen), sqlite3.connect(destino)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()


def imprimir(titulo: str, antes: dict[str, int], despues: dict[str, int] | None = None) -> None:
    """Muestra los conteos en columnas y señala las tablas que perdieron registros."""
    print(f"\n{titulo}\n  {'Tabla':34s} {'Antes':>9s} {'Después':>9s}")
    for t in sorted(set(antes) | set(despues or {})):
        a, d = antes.get(t, "—"), (despues or {}).get(t, "—")
        print(f"  {t:34s} {a!s:>9s} {d!s:>9s}" + ("   PERDIÓ REGISTROS" if isinstance(a, int) and isinstance(d, int) and d < a else ""))


def main() -> int:
    """Punto de entrada. Devuelve 0 si todo salió bien."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", help="Carpeta de datos (por defecto MOON_DATA_DIR o ./data)")
    ap.add_argument("--solo-contar", action="store_true", help="Solo muestra los conteos")
    args = ap.parse_args()
    if args.data:
        os.environ["MOON_DATA_DIR"] = str(Path(args.data).expanduser().resolve())
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import database as db                                      # se importa después de fijar la carpeta de datos

    ruta = db.DB_PATH
    if not ruta.exists():
        print(f"No hay una base en {ruta}. En una instalación nueva no hace falta: abra la aplicación.")
        return 0
    antes = conteos(ruta)
    imprimir(f"Base actual: {ruta}", antes)
    if args.solo_contar:
        return 0
    db.RESPALDOS_DIR.mkdir(parents=True, exist_ok=True)
    copia = db.RESPALDOS_DIR / f"antes_de_migrar_{datetime.now():%Y%m%d_%H%M%S}.db"
    copiar(ruta, copia)
    print(f"\nCopia de seguridad: {copia.name}")
    try:
        db.init_db()
    except Exception as exc:
        print(f"\nLa actualización falló y no cambió nada: {exc}\nLa copia está en {copia}.")
        return 1
    despues = conteos(ruta)
    imprimir("Después de actualizar", antes, despues)
    perdidas = [t for t, n in antes.items() if despues.get(t, -1) < n]
    if perdidas:
        copiar(copia, ruta)
        print("\nDETENIDO: perdieron registros " + ", ".join(perdidas) + ". Se restauró la copia. Guarde esta salida para revisarla.")
        return 2
    print("\nListo: la base quedó en la versión 6 y ninguna tabla perdió registros.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
