# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Capa de datos (database.py)

SQLite en modo WAL con:
  * Migraciones idempotentes (CREATE TABLE IF NOT EXISTS + PRAGMA table_info para columnas nuevas).
  * Usuarios por cédula y rol con PBKDF2-HMAC-SHA256 (600.000 iteraciones, salt aleatorio) y bloqueo por intentos.
  * Bitácora audit_logs inmutable (triggers que abortan UPDATE/DELETE) + cadena de hashes SHA-256.
  * hash_integridad por registro, borrado lógico (nunca se pierde un dato) y respaldos automáticos.
  * Consolidados en cascada: diario → mensual → anual con instantáneas congeladas y su hash.
  * Importadores: hoja BD (catálogo de rutas) y MES (archivo plano MO-A3-013) de NOVIEMBRE.xlsx, y base v2.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import io
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import string
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

import esquema_v5 as V5
import esquema_v6 as V6
import rules_engine as R
import rules_v5 as RV

log = logging.getLogger("moon.db")

# ============================================================
# Configuración, rutas y hora oficial de Colombia (UTC-5, sin horario de verano)
# ============================================================
BASE_DIR = Path(__file__).resolve().parent
TZ_CO = timezone(timedelta(hours=-5), name="America/Bogota")


def secret(nombre: str, default=None):
    """Lee st.secrets y, si no existe, una variable de entorno. Nunca lanza excepción."""
    valor = None
    try:
        import streamlit as st
        valor = st.secrets.get(nombre)
    except Exception:
        valor = None
    return valor if valor not in (None, "") else os.environ.get(nombre, default)


DATA_DIR = Path(secret("MOON_DATA_DIR", str(BASE_DIR / "data"))).expanduser().resolve()
DB_PATH = DATA_DIR / "moon_aerolinea.db"
EVIDENCIAS_DIR = DATA_DIR / "evidencias"
RESPALDOS_DIR = DATA_DIR / "respaldos"
ROLES = R.ROLES   # PILOTO, CONTABILIDAD, OPERACIONES, OMA, COLABORADOR, GERENCIA
AREAS_CIERRE = ("CONTABILIDAD", "OPERACIONES")
SISTEMA = {"cedula": "SISTEMA", "nombre": "Proceso automático", "rol": "SISTEMA"}
PBKDF2_ITER = 600_000


def ahora() -> datetime:
    """Fecha y hora de Colombia."""
    return datetime.now(TZ_CO).replace(tzinfo=None)


def ahora_txt() -> str:
    """Fecha y hora de Colombia como texto, para guardar."""
    return ahora().strftime("%Y-%m-%d %H:%M:%S")


def hoy() -> date:
    """Fecha de hoy en Colombia."""
    return ahora().date()


# ============================================================
# Conexión
# ============================================================
_VERSION_DATOS = 0        # sube con cada escritura: invalida las cachés de los tableros aunque la bitácora esté apagada


@contextmanager
def conexion(escritura: bool = False):
    """Conexión con claves foráneas, espera ante bloqueo y escritura sincrónica.
    escritura=True abre una transacción BEGIN IMMEDIATE (serializa escritores: sin condiciones de carrera)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA synchronous=FULL")
    try:
        if escritura:
            con.execute("BEGIN IMMEDIATE")
        yield con
        if escritura:
            con.execute("COMMIT")
            global _VERSION_DATOS
            _VERSION_DATOS += 1
    except Exception:
        if escritura and con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()


def _filas(con, sql, params=()) -> list[dict]:
    """Consulta dentro de una conexión abierta: lista de diccionarios."""
    cur = con.execute(sql, params)
    cols = [c[0] for c in cur.description] if cur.description else []
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _fila(con, sql, params=()) -> dict | None:
    """Primera fila de una consulta dentro de una conexión abierta, o None."""
    r = _filas(con, sql, params)
    return r[0] if r else None


def consulta(sql, params=()) -> list[dict]:
    """Consulta de solo lectura: lista de diccionarios."""
    with conexion() as con:
        return _filas(con, sql, params)


def df_sql(sql, params=()) -> pd.DataFrame:
    """Consulta de solo lectura como tabla de pandas."""
    with conexion() as con:
        cur = con.execute(sql, params)
        cols = [c[0] for c in cur.description] if cur.description else []
        return pd.DataFrame(cur.fetchall(), columns=cols)


def _json(v) -> str | None:
    """Valor como texto JSON para el historial."""
    if R.es_vacio(v):
        return None
    if isinstance(v, (dict, list, tuple)):
        return json.dumps(v, ensure_ascii=False, default=str)[:20000]
    return str(v)[:4000]


# ============================================================
# Esquema
# ============================================================
# Tabla de usuarios: el rol se valida en el código (permite agregar perfiles sin reconstruir la tabla)
_SQL_USUARIOS = """CREATE TABLE IF NOT EXISTS usuarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT, cedula TEXT NOT NULL UNIQUE, nombre TEXT NOT NULL, rol TEXT NOT NULL,
        cargo_vuelo TEXT, licencia TEXT, email TEXT, password_hash TEXT NOT NULL,
        forzar_cambio_clave INTEGER NOT NULL DEFAULT 1, activo INTEGER NOT NULL DEFAULT 1,
        intentos_fallidos INTEGER NOT NULL DEFAULT 0, bloqueado_hasta TEXT, ultimo_acceso TEXT,
        fecha_cambio_clave TEXT, creado_por_cedula TEXT, fecha_creacion TEXT NOT NULL,
        area TEXT, cargo TEXT, es_director INTEGER NOT NULL DEFAULT 0, jefe_cedula TEXT)"""

# Columnas comunes de las tablas de gestión editables (tarifas, OKR, vencimientos, itinerario…)
_GESTION_COLS = """
    activo INTEGER NOT NULL DEFAULT 1, creado_por_cedula TEXT, creado_por_nombre TEXT, fecha_creacion TEXT,
    actualizado_por_cedula TEXT, fecha_actualizacion TEXT, hash_integridad TEXT"""

_AUDIT_COLS = """
    origen_carga TEXT, creado_por_cedula TEXT, creado_por_nombre TEXT, creado_por_rol TEXT, fecha_creacion TEXT,
    validado_por_cedula TEXT, fecha_validacion TEXT, actualizado_por_cedula TEXT, fecha_actualizacion TEXT,
    hash_integridad TEXT, eliminado INTEGER NOT NULL DEFAULT 0, motivo_eliminacion TEXT"""

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS meta (clave TEXT PRIMARY KEY, valor TEXT)",
    _SQL_USUARIOS,
    """CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha_hora TEXT NOT NULL, usuario_cedula TEXT, usuario_nombre TEXT,
        rol TEXT, modulo TEXT, tabla_afectada TEXT, registro_id TEXT, accion TEXT NOT NULL, campo_modificado TEXT,
        valor_anterior TEXT, valor_nuevo TEXT, motivo_cambio TEXT, hash_anterior TEXT, hash_registro TEXT)""",
    """CREATE TRIGGER IF NOT EXISTS audit_logs_inmutable_upd BEFORE UPDATE ON audit_logs
        BEGIN SELECT RAISE(ABORT, 'audit_logs es inmutable: no se permite modificar'); END""",
    """CREATE TRIGGER IF NOT EXISTS audit_logs_inmutable_del BEFORE DELETE ON audit_logs
        BEGIN SELECT RAISE(ABORT, 'audit_logs es inmutable: no se permite eliminar'); END""",
    """CREATE TABLE IF NOT EXISTS parametros (
        clave TEXT PRIMARY KEY, valor TEXT, tipo TEXT, grupo TEXT, descripcion TEXT,
        actualizado_por TEXT, fecha_actualizacion TEXT)""",
    """CREATE TABLE IF NOT EXISTS modelos_aeronave (
        codigo TEXT PRIMARY KEY, nombre TEXT, sillas_ofrecidas INTEGER, carga_ofrecida_kg REAL,
        tipo_trafico_default TEXT, uso_aeronave_default TEXT, tipo_combustible_default TEXT,
        metodo_medicion_default TEXT, reserva_combustible_lbs REAL, factor_conversion_lbs_gal REAL,
        ciclo_inspeccion_horas REAL, activo INTEGER NOT NULL DEFAULT 1, actualizado_por TEXT, fecha_actualizacion TEXT)""",
    """CREATE TABLE IF NOT EXISTS aeronaves (
        matricula TEXT PRIMARY KEY, modelo_codigo TEXT REFERENCES modelos_aeronave(codigo) ON UPDATE CASCADE,
        horas_totales REAL, ciclos_totales INTEGER, proxima_inspeccion_horas REAL, proxima_inspeccion_ciclos INTEGER,
        base TEXT, activo INTEGER NOT NULL DEFAULT 1, notas TEXT, actualizado_por TEXT, fecha_actualizacion TEXT)""",
    """CREATE TABLE IF NOT EXISTS catalogo_rutas (
        id INTEGER PRIMARY KEY AUTOINCREMENT, numero_vuelo TEXT NOT NULL, ruta TEXT, origen TEXT, destino TEXT,
        hora TEXT, tipo_vuelo TEXT, combustible_estandar REAL, activo INTEGER NOT NULL DEFAULT 1, fuente TEXT,
        actualizado_por TEXT, fecha_actualizacion TEXT)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_ruta_vuelo_activo ON catalogo_rutas(numero_vuelo) WHERE activo=1",
    """CREATE TABLE IF NOT EXISTS rutas_charter (
        id INTEGER PRIMARY KEY AUTOINCREMENT, origen TEXT NOT NULL, destino TEXT NOT NULL, modelo_codigo TEXT,
        combustible_galones REAL, activo INTEGER NOT NULL DEFAULT 1, actualizado_por TEXT, fecha_actualizacion TEXT)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_ruta_charter ON rutas_charter(origen, destino, COALESCE(modelo_codigo,'')) WHERE activo=1",
    """CREATE TABLE IF NOT EXISTS documentos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT NOT NULL CHECK (tipo IN ('COMB','LV','FV')),
        fecha_doc TEXT, hora_min INTEGER, matricula TEXT, seq_dia INTEGER, es_charter INTEGER DEFAULT 0,
        ruta_archivo TEXT NOT NULL, sha256 TEXT NOT NULL, ancho INTEGER, alto INTEGER, nitidez REAL,
        origen_carga TEXT, creado_por_cedula TEXT, creado_por_nombre TEXT, creado_por_rol TEXT, fecha_creacion TEXT,
        extraccion_ia TEXT, campos_dudosos TEXT, ultima_auditoria_ia TEXT, eliminado INTEGER NOT NULL DEFAULT 0)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_doc_sha ON documentos(sha256) WHERE eliminado=0",
    "CREATE INDEX IF NOT EXISTS ix_doc_fecha ON documentos(fecha_doc, matricula, tipo)",
    f"""CREATE TABLE IF NOT EXISTS combustible_tiquetes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, documento_id INTEGER REFERENCES documentos(id),
        recibo TEXT, numero_boleto TEXT, fecha_consumo TEXT, hora_min INTEGER, estacion TEXT, matricula TEXT,
        producto TEXT, destino TEXT, numero_vuelo TEXT, galones REAL, valor_unit REAL, valor_total REAL,
        piloto_nombre TEXT, piloto_cedula TEXT, observacion TEXT, {_AUDIT_COLS})""",
    "CREATE INDEX IF NOT EXISTS ix_tiq_fecha ON combustible_tiquetes(fecha_consumo, matricula)",
    f"""CREATE TABLE IF NOT EXISTS libros_vuelo (
        id INTEGER PRIMARY KEY AUTOINCREMENT, documento_id INTEGER REFERENCES documentos(id),
        numero_libro TEXT, fecha TEXT, matricula TEXT, piloto_nombre TEXT, piloto_licencia TEXT, piloto_cedula TEXT,
        copiloto_nombre TEXT, copiloto_licencia TEXT, copiloto_cedula TEXT, horas_totales REAL, ciclos_totales INTEGER,
        proxima_inspeccion TEXT, tot_tiempo_vuelo_min INTEGER, tot_tiempo_nocturno_min INTEGER,
        tot_tiempo_instrumentos_min INTEGER, tot_tiempo_total_min INTEGER, tot_lbs_usado REAL,
        descuadre_totales INTEGER NOT NULL DEFAULT 0, parametros_motor TEXT, observaciones TEXT, {_AUDIT_COLS})""",
    "CREATE INDEX IF NOT EXISTS ix_libro_fecha ON libros_vuelo(fecha, matricula)",
    """CREATE TABLE IF NOT EXISTS tramos_vuelo (
        id INTEGER PRIMARY KEY AUTOINCREMENT, libro_id INTEGER NOT NULL REFERENCES libros_vuelo(id), orden INTEGER,
        numero_vuelo TEXT, nro_vuelo_plano TEXT, es_charter INTEGER DEFAULT 0, origen TEXT, destino TEXT,
        galones_tanqueados REAL, recibo_combustible TEXT, lbs_comb_salida REAL, pax_total INTEGER, pax_transito INTEGER,
        hora_salida_min INTEGER, hora_despegue_min INTEGER, hora_aterrizaje_min INTEGER, hora_llegada_min INTEGER,
        tiempo_vuelo_min INTEGER, tiempo_nocturno_min INTEGER, tiempo_instrumentos_min INTEGER, tiempo_total_min INTEGER,
        lbs_comb_llegada REAL, lbs_comb_usado REAL, tiempo_pilotos_min INTEGER, tiempo_pilotos_origen TEXT,
        observacion TEXT, hash_integridad TEXT, actualizado_por_cedula TEXT, fecha_actualizacion TEXT,
        eliminado INTEGER NOT NULL DEFAULT 0, motivo_eliminacion TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_tramo_libro ON tramos_vuelo(libro_id)",
    f"""CREATE TABLE IF NOT EXISTS fichas_vuelo (
        id INTEGER PRIMARY KEY AUTOINCREMENT, documento_id INTEGER REFERENCES documentos(id),
        fecha TEXT, matricula TEXT, numero_vuelo TEXT, origen TEXT, destino TEXT, hora_min INTEGER,
        pax_total INTEGER, tripadis INTEGER, bebes INTEGER, pax_transito INTEGER, carga_a_bordo_kg REAL,
        carga_transito_kg REAL, combustible_basico_lbs REAL, piloto_nombre TEXT, observaciones TEXT, {_AUDIT_COLS})""",
    "CREATE INDEX IF NOT EXISTS ix_ficha_fecha ON fichas_vuelo(fecha, matricula)",
    f"""CREATE TABLE IF NOT EXISTS mantenimiento_oma (
        id INTEGER PRIMARY KEY AUTOINCREMENT, libro_id INTEGER REFERENCES libros_vuelo(id),
        documento_id INTEGER REFERENCES documentos(id), fecha TEXT, matricula TEXT, item TEXT, reporte TEXT,
        accion_correctiva TEXT, pn_on TEXT, sn_on TEXT, pn_off TEXT, sn_off TEXT, posicion TEXT, rii TEXT,
        tecnico_nombre TEXT, tecnico_licencia TEXT, base TEXT, estado TEXT NOT NULL DEFAULT 'ABIERTO', {_AUDIT_COLS})""",
    f"""CREATE TABLE IF NOT EXISTS operaciones_plano (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tramo_id INTEGER REFERENCES tramos_vuelo(id), ficha_id INTEGER,
        fuente TEXT NOT NULL DEFAULT 'SOPORTES', fecha_local TEXT, hora_local_min INTEGER, es_charter INTEGER DEFAULT 0,
        tip TEXT, sigla TEXT, fecha_mmaaaa TEXT, fecha_utc TEXT, hora_utc TEXT, origen TEXT, destino TEXT, matricula TEXT,
        tipo_equipo TEXT, nro_vuelo TEXT, sillas_ofrecidas INTEGER, carga_ofrecida REAL, pax_bordo INTEGER,
        carga_bordo REAL, correo_bordo REAL, pax_transito INTEGER, carga_transito REAL, horas_bloque TEXT,
        tipo_vuelo TEXT, tipo_trafico TEXT, uso_aeronave TEXT, tipo_combustible TEXT, metodo_medicion TEXT,
        combustible_consumido REAL, horas_vuelo TEXT, carga_real REAL, campos_manuales TEXT, pendientes TEXT,
        notas TEXT, {_AUDIT_COLS})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_plano_tramo ON operaciones_plano(tramo_id) WHERE tramo_id IS NOT NULL AND eliminado=0",
    "CREATE INDEX IF NOT EXISTS ix_plano_fecha ON operaciones_plano(fecha_local, matricula)",
    """CREATE TABLE IF NOT EXISTS liquidacion_ajustes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, periodo TEXT NOT NULL, clave_persona TEXT NOT NULL, campo TEXT NOT NULL,
        valor TEXT, motivo TEXT, usuario_cedula TEXT, fecha TEXT)""",
    """CREATE TABLE IF NOT EXISTS consolidados_diarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT, area TEXT NOT NULL, fecha TEXT NOT NULL, estado TEXT NOT NULL,
        n_registros INTEGER, resumen TEXT, snapshot BLOB, sha256 TEXT, cerrado_por_cedula TEXT, cerrado_por_nombre TEXT,
        fecha_cierre TEXT, reabierto_por_cedula TEXT, fecha_reapertura TEXT, motivo_reapertura TEXT, UNIQUE(area, fecha))""",
    """CREATE TABLE IF NOT EXISTS consolidados_mensuales (
        id INTEGER PRIMARY KEY AUTOINCREMENT, area TEXT NOT NULL, periodo TEXT NOT NULL, estado TEXT NOT NULL,
        n_registros INTEGER, resumen TEXT, snapshot BLOB, sha256 TEXT, cerrado_por_cedula TEXT, cerrado_por_nombre TEXT,
        fecha_cierre TEXT, reabierto_por_cedula TEXT, fecha_reapertura TEXT, motivo_reapertura TEXT, UNIQUE(area, periodo))""",
    """CREATE TABLE IF NOT EXISTS consolidados_anuales (
        id INTEGER PRIMARY KEY AUTOINCREMENT, area TEXT NOT NULL, anio TEXT NOT NULL, estado TEXT NOT NULL,
        meses_incluidos TEXT, n_registros INTEGER, resumen TEXT, snapshot BLOB, sha256 TEXT,
        actualizado_por_cedula TEXT, fecha_actualizacion TEXT, cerrado_por_cedula TEXT, fecha_cierre TEXT, UNIQUE(area, anio))""",
    """CREATE TABLE IF NOT EXISTS auditorias_ia (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, ambito TEXT NOT NULL, desde TEXT, hasta TEXT,
        ejecutada_por_cedula TEXT, ejecutada_por_nombre TEXT, n_hallazgos INTEGER, resumen TEXT, uso_ia INTEGER DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS hallazgos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, auditoria_id INTEGER NOT NULL REFERENCES auditorias_ia(id),
        severidad TEXT, area TEXT, categoria TEXT, tabla TEXT, registro_id TEXT, fecha_ref TEXT, matricula TEXT,
        detalle TEXT, accion_sugerida TEXT, responsable_cedula TEXT, responsable_nombre TEXT,
        ultimo_editor_cedula TEXT, ultimo_editor_nombre TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_hallazgo_aud ON hallazgos(auditoria_id)",
    "CREATE INDEX IF NOT EXISTS ix_audit_registro ON audit_logs(tabla_afectada, registro_id)",
    "CREATE INDEX IF NOT EXISTS ix_audit_usuario ON audit_logs(usuario_cedula, fecha_hora)",
    # ---------------- Versión 4 ----------------
    """CREATE TABLE IF NOT EXISTS permisos_usuario (
        id INTEGER PRIMARY KEY AUTOINCREMENT, usuario_cedula TEXT NOT NULL, modulo TEXT NOT NULL, nivel INTEGER NOT NULL,
        otorgado_por_cedula TEXT, otorgado_por_nombre TEXT, fecha TEXT, motivo TEXT, activo INTEGER NOT NULL DEFAULT 1)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_permiso_activo ON permisos_usuario(usuario_cedula, modulo) WHERE activo=1",
    f"""CREATE TABLE IF NOT EXISTS tarifas_combustible (
        id INTEGER PRIMARY KEY AUTOINCREMENT, producto TEXT NOT NULL, estacion TEXT, vigente_desde TEXT NOT NULL,
        vigente_hasta TEXT, precio_galon REAL, fuente TEXT, notas TEXT, {_GESTION_COLS})""",
    f"""CREATE TABLE IF NOT EXISTS tarifas_tripulacion (
        id INTEGER PRIMARY KEY AUTOINCREMENT, categoria TEXT, cedula TEXT, nombre TEXT, valor_hora REAL,
        vigente_desde TEXT NOT NULL, vigente_hasta TEXT, notas TEXT, {_GESTION_COLS})""",
    f"""CREATE TABLE IF NOT EXISTS okr_objetivos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, periodo TEXT NOT NULL, area TEXT, empleado_cedula TEXT NOT NULL,
        titulo TEXT NOT NULL, descripcion TEXT, peso REAL, estado TEXT NOT NULL DEFAULT 'ACTIVO', {_GESTION_COLS})""",
    "CREATE INDEX IF NOT EXISTS ix_okr_emp ON okr_objetivos(empleado_cedula, periodo)",
    f"""CREATE TABLE IF NOT EXISTS okr_resultados (
        id INTEGER PRIMARY KEY AUTOINCREMENT, objetivo_id INTEGER NOT NULL REFERENCES okr_objetivos(id),
        descripcion TEXT NOT NULL, unidad TEXT, valor_inicial REAL, meta REAL, valor_actual REAL, sentido TEXT,
        peso REAL, nota_avance TEXT, {_GESTION_COLS})""",
    f"""CREATE TABLE IF NOT EXISTS kpi_definiciones (
        id INTEGER PRIMARY KEY AUTOINCREMENT, area TEXT, empleado_cedula TEXT, nombre TEXT NOT NULL, descripcion TEXT,
        unidad TEXT, meta REAL, sentido TEXT, frecuencia TEXT, peso REAL, {_GESTION_COLS})""",
    f"""CREATE TABLE IF NOT EXISTS kpi_mediciones (
        id INTEGER PRIMARY KEY AUTOINCREMENT, kpi_id INTEGER NOT NULL REFERENCES kpi_definiciones(id), periodo TEXT NOT NULL,
        valor REAL, nota TEXT, {_GESTION_COLS})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_kpi_med ON kpi_mediciones(kpi_id, periodo) WHERE activo=1",
    f"""CREATE TABLE IF NOT EXISTS okr_tareas (
        id INTEGER PRIMARY KEY AUTOINCREMENT, empleado_cedula TEXT NOT NULL, area TEXT, objetivo_id INTEGER, kpi_id INTEGER,
        titulo TEXT NOT NULL, descripcion TEXT, fecha_limite TEXT, estado TEXT NOT NULL DEFAULT 'PENDIENTE',
        comentario_empleado TEXT, marcado_por_cedula TEXT, fecha_marcado TEXT,
        validacion_director TEXT NOT NULL DEFAULT 'PENDIENTE', comentario_director TEXT, validado_por_cedula TEXT,
        fecha_validacion TEXT, {_GESTION_COLS})""",
    "CREATE INDEX IF NOT EXISTS ix_tarea_emp ON okr_tareas(empleado_cedula, fecha_limite)",
    f"""CREATE TABLE IF NOT EXISTS evaluaciones_desempeno (
        id INTEGER PRIMARY KEY AUTOINCREMENT, empleado_cedula TEXT NOT NULL, area TEXT, periodo TEXT NOT NULL,
        puntaje_okr REAL, puntaje_kpi REAL, puntaje_tareas REAL, puntaje_director REAL, puntaje_final REAL,
        fortalezas TEXT, oportunidades TEXT, compromisos TEXT, estado TEXT NOT NULL DEFAULT 'BORRADOR',
        evaluador_cedula TEXT, evaluador_nombre TEXT, fecha_publicacion TEXT, {_GESTION_COLS})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_eval ON evaluaciones_desempeno(empleado_cedula, periodo) WHERE activo=1",
    f"""CREATE TABLE IF NOT EXISTS vencimientos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tipo_entidad TEXT NOT NULL, entidad TEXT NOT NULL, nombre_entidad TEXT,
        documento TEXT NOT NULL, numero TEXT, fecha_expedicion TEXT, fecha_vencimiento TEXT, critico INTEGER NOT NULL DEFAULT 1,
        notas TEXT, {_GESTION_COLS})""",
    f"""CREATE TABLE IF NOT EXISTS aeropuertos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, iata TEXT NOT NULL, nombre TEXT, ciudad TEXT, longitud_pista_m REAL,
        peso_max_despegue_kg REAL, notas TEXT, {_GESTION_COLS})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_aeropuerto ON aeropuertos(iata) WHERE activo=1",
    f"""CREATE TABLE IF NOT EXISTS itinerario (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, matricula TEXT, numero_vuelo TEXT, origen TEXT,
        destino TEXT, hora_salida_min INTEGER, hora_llegada_min INTEGER, tipo_vuelo TEXT, estado TEXT DEFAULT 'PROGRAMADO',
        notas TEXT, {_GESTION_COLS})""",
    "CREATE INDEX IF NOT EXISTS ix_itinerario ON itinerario(fecha)",
    f"""CREATE TABLE IF NOT EXISTS facturas_combustible (
        id INTEGER PRIMARY KEY AUTOINCREMENT, archivo TEXT, sha_archivo TEXT, numero_factura TEXT, recibo TEXT, fecha TEXT,
        estacion TEXT, producto TEXT, matricula TEXT, galones REAL, precio_galon REAL, valor_total REAL, tiquete_id INTEGER,
        estado_3v TEXT, dif_gal REAL, {_GESTION_COLS})""",
    "CREATE INDEX IF NOT EXISTS ix_factura_fecha ON facturas_combustible(fecha)",
    f"""CREATE TABLE IF NOT EXISTS centros_costo (
        id INTEGER PRIMARY KEY AUTOINCREMENT, matricula TEXT NOT NULL, codigo TEXT, nombre TEXT, {_GESTION_COLS})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_cc ON centros_costo(matricula) WHERE activo=1",
    """CREATE TABLE IF NOT EXISTS respaldos_externos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, tipo TEXT, destino TEXT, archivos INTEGER, bytes INTEGER,
        estado TEXT, detalle TEXT, ejecutado_por TEXT)""",
]

# Columnas esperadas por tabla (para migrar bases antiguas sin perder datos)
_COLUMNAS_ESPERADAS = {
    "usuarios": {"cargo_vuelo": "TEXT", "licencia": "TEXT", "email": "TEXT", "fecha_cambio_clave": "TEXT", "area": "TEXT",
                 "cargo": "TEXT", "es_director": "INTEGER NOT NULL DEFAULT 0", "jefe_cedula": "TEXT"},
    "documentos": {"ultima_auditoria_ia": "TEXT", "campos_dudosos": "TEXT", "creado_por_nombre": "TEXT"},
    "combustible_tiquetes": {"numero_boleto": "TEXT", "destino": "TEXT", "numero_vuelo": "TEXT", "hora_min": "INTEGER"},
    "tramos_vuelo": {"tiempo_pilotos_origen": "TEXT", "nro_vuelo_plano": "TEXT", "observacion": "TEXT"},
    "libros_vuelo": {"descuadre_totales": "INTEGER NOT NULL DEFAULT 0", "parametros_motor": "TEXT"},
    "operaciones_plano": {"notas": "TEXT", "es_charter": "INTEGER DEFAULT 0", "ficha_id": "INTEGER"},
    "aeronaves": {"proxima_inspeccion_ciclos": "INTEGER", "base": "TEXT", "peso_vacio_kg": "REAL"},
    "modelos_aeronave": {"ciclo_inspeccion_horas": "REAL", "mtow_kg": "REAL", "peso_vacio_operativo_kg": "REAL",
                         "tripulantes_cabina": "INTEGER"},
    "catalogo_rutas": {"creado_por_cedula": "TEXT", "creado_por_nombre": "TEXT", "fecha_creacion": "TEXT",
                       "actualizado_por_cedula": "TEXT", "hash_integridad": "TEXT"},
    "rutas_charter": {"creado_por_cedula": "TEXT", "creado_por_nombre": "TEXT", "fecha_creacion": "TEXT",
                      "actualizado_por_cedula": "TEXT", "hash_integridad": "TEXT"},
}

# ---- Versión 5: tablas y columnas nuevas (ver esquema_v5.py) ----
SCHEMA += V5.TABLAS + V6.TABLAS
for _t, _c in [*V5.COLUMNAS.items(), *V6.COLUMNAS.items()]:
    _COLUMNAS_ESPERADAS.setdefault(_t, {}).update(_c)

# Campos editables por tabla y su tipo de normalización (lista blanca: nada fuera de aquí se puede tocar)
CAMPOS = {
    "combustible_tiquetes": {
        "recibo": "texto", "numero_boleto": "texto", "fecha_consumo": "fecha", "hora_min": "hora", "estacion": "iata",
        "matricula": "matricula", "producto": "producto", "destino": "iata", "numero_vuelo": "digitos",
        "galones": "real", "valor_unit": "real", "valor_total": "real", "piloto_nombre": "texto",
        "piloto_cedula": "digitos", "observacion": "texto", "proveedor": "mayus", "origen": "iata", "hora_fin_min": "hora",
        "operador_nombre": "texto", "iva_valor": "real", "valor_sin_iva": "real", "numero_factura": "texto"},
    "libros_vuelo": {
        "codigo_formato": "texto", "revision_formato": "texto", "fecha_formato": "texto",
        "numero_libro": "digitos", "fecha": "fecha", "matricula": "matricula", "piloto_nombre": "texto",
        "piloto_licencia": "texto", "piloto_cedula": "digitos", "copiloto_nombre": "texto", "copiloto_licencia": "texto",
        "copiloto_cedula": "digitos", "horas_totales": "real", "ciclos_totales": "entero", "proxima_inspeccion": "texto",
        "tot_tiempo_vuelo_min": "duracion", "tot_tiempo_nocturno_min": "duracion", "tot_tiempo_instrumentos_min": "duracion",
        "tot_tiempo_total_min": "duracion", "tot_lbs_usado": "real", "observaciones": "texto"},
    "tramos_vuelo": {
        "numero_vuelo": "digitos", "origen": "iata", "destino": "iata", "galones_tanqueados": "real",
        "recibo_combustible": "texto", "lbs_comb_salida": "real", "pax_total": "entero", "pax_transito": "entero",
        "hora_salida_min": "hora", "hora_despegue_min": "hora", "hora_aterrizaje_min": "hora", "hora_llegada_min": "hora",
        "tiempo_vuelo_min": "duracion", "tiempo_nocturno_min": "duracion", "tiempo_instrumentos_min": "duracion",
        "tiempo_total_min": "duracion", "lbs_comb_llegada": "real", "lbs_comb_usado": "real",
        "tiempo_pilotos_min": "duracion", "observacion": "texto",
        "tipo_novedad": "enum:CHÁRTER|ADICIONAL|SOBREVUELO|REPORTE ADICIONAL DEL PILOTO|NO RECONOCIDO|OTRO",
        "minutos_adicionales": "entero"},
    "fichas_vuelo": {
        "fecha": "fecha", "matricula": "matricula", "numero_vuelo": "digitos", "origen": "iata", "destino": "iata",
        "hora_min": "hora", "pax_total": "entero", "tripadis": "entero", "bebes": "entero", "pax_transito": "entero",
        "carga_a_bordo_kg": "real", "carga_transito_kg": "real", "combustible_basico_lbs": "real",
        "piloto_nombre": "texto", "observaciones": "texto", "copiloto_nombre": "texto", "pagan": "entero",
        "zona_adulto": "entero", "zona_nimed": "entero", "bodega_carga_lb": "real", "pod_carga_lb": "real",
        "bodega_equipaje_lb": "real", "pod_equipaje_lb": "real", "peso_carga_lb": "real", "peso_equipaje_lb": "real"},
    "mantenimiento_oma": {
        "fecha": "fecha", "matricula": "matricula", "item": "texto", "reporte": "texto", "accion_correctiva": "texto",
        "pn_on": "mayus", "sn_on": "mayus", "pn_off": "mayus", "sn_off": "mayus", "posicion": "mayus",
        "rii": "enum:SI|NO", "tecnico_nombre": "texto", "tecnico_licencia": "texto", "base": "iata",
        "estado": "enum:ABIERTO|CERRADO"},
    "operaciones_plano": {
        "tip": "mayus", "sigla": "mayus", "fecha_mmaaaa": "mmaaaa", "fecha_utc": "plano_fecha", "hora_utc": "plano_hora",
        "origen": "iata", "destino": "iata", "matricula": "matricula_compacta", "tipo_equipo": "mayus",
        "nro_vuelo": "digitos", "sillas_ofrecidas": "entero", "carga_ofrecida": "real", "pax_bordo": "entero",
        "carga_bordo": "real", "correo_bordo": "real", "pax_transito": "entero", "carga_transito": "real",
        "horas_bloque": "plano_hhmm", "tipo_vuelo": "enum:R|A|C", "tipo_trafico": "mayus", "uso_aeronave": "mayus",
        "tipo_combustible": "mayus", "metodo_medicion": "mayus", "combustible_consumido": "real",
        "horas_vuelo": "plano_hhmm", "carga_real": "real"},
}
DESCRIPCION_TIPO = {"hora": "hora del día HH:MM", "duracion": "duración H:MM", "fecha": "fecha DD/MM/AAAA", "real": "número",
                    "entero": "número entero", "matricula": "matrícula HK-1234", "matricula_compacta": "matrícula HK1234",
                    "iata": "código de 3 letras", "digitos": "solo números", "enum": "una de las opciones de la lista",
                    "plano_hhmm": "duración HHMM", "plano_hora": "hora HHMM", "plano_fecha": "fecha DDMMAAAA",
                    "mmaaaa": "MMAAAA", "producto": "producto de la lista", "bool": "Sí/No"}
AREA_TABLA = {"combustible_tiquetes": "CONTABILIDAD", "libros_vuelo": "CONTABILIDAD", "tramos_vuelo": "CONTABILIDAD",
              "fichas_vuelo": "OPERACIONES", "operaciones_plano": "OPERACIONES", "mantenimiento_oma": None}
FECHA_TABLA = {"combustible_tiquetes": "fecha_consumo", "libros_vuelo": "fecha", "fichas_vuelo": "fecha",
               "operaciones_plano": "fecha_local", "mantenimiento_oma": "fecha"}
ETIQUETA_TABLA = {"combustible_tiquetes": "Recibo de combustible", "libros_vuelo": "Libro de vuelo",
                  "tramos_vuelo": "Tramo de vuelo", "fichas_vuelo": "Manifiesto de vuelo", "mantenimiento_oma": "Ítem OMA",
                  "operaciones_plano": "Fila archivo plano", "usuarios": "Usuario", "parametros": "Parámetro"}

# ============================================================
# Parámetros por defecto (solo los definidos por Moon; lo no definido queda en blanco)
# ============================================================
PARAMETROS_DEFECTO = [
    # clave, valor, tipo, grupo, descripción
    ("precio_JET A1", None, "real", "TARIFAS", "Precio vigente por galón JET A1 (COP). En blanco = se digita manualmente."),
    ("precio_AVGAS 100LL", None, "real", "TARIFAS", "Precio vigente por galón AVGAS 100LL (COP)."),
    ("tarifa_hora_ptl", "250000", "real", "LIQUIDACION", "Valor hora piloto al mando (PTL) en COP."),
    ("tarifa_hora_pca", "110000", "real", "LIQUIDACION", "Valor hora copiloto (PCA) en COP."),
    ("min_smlv", "1800", "real", "LIQUIDACION", "Minutos mínimos garantizados cubiertos por el SMLV."),
    ("liq_formula_total", R.FORMULA_LIQUIDACION_DEFECTO, "formula", "LIQUIDACION",
     "Fórmula TOTAL A PAGAR. En blanco = digitación manual."),
    ("tp_modo", "MANUAL", "texto", "TIEMPO_PILOTOS", "Modo de TIEMPO PILOTOS: MANUAL, FORMULA o RANGOS."),
    ("tp_formula", "tiempo_vuelo", "formula", "TIEMPO_PILOTOS", "Fórmula TIEMPO PILOTOS (minutos) para modo FORMULA."),
    ("tp_rangos", "[]", "json", "TIEMPO_PILOTOS", "Tabla de rangos [{desde, hasta, resultado}] para modo RANGOS."),
    ("tp_rangos_base", "tiempo_vuelo", "texto", "TIEMPO_PILOTOS", "Variable que se compara con los rangos."),
    ("tp_ajuste_min", "0", "real", "TIEMPO_PILOTOS", "Ajuste en minutos disponible como variable ajuste_min."),
    ("plano_tip", "TE", "texto", "PLANO", "Columna A · TIP."),
    ("plano_sigla", "3CA", "texto", "PLANO", "Columna C · SIGLA de la empresa."),
    ("offset_utc_horas", "5", "real", "PLANO", "Horas a sumar a la hora Colombia para obtener UTC."),
    ("correo_default", "0", "real", "PLANO", "Columna P · CORREO A BORDO (siempre 0)."),
    ("carga_transito_default", "0", "real", "PLANO", "Columna R por defecto cuando la ficha no reporta carga en tránsito."),
    ("combustible_decimales", "0", "entero", "PLANO", "Decimales del combustible consumido calculado."),
    ("tolerancia_galones_pct", "2", "real", "CONTROL", "Tolerancia % entre recibo y libro de vuelo."),
    ("tolerancia_galones_abs", "2", "real", "CONTROL", "Tolerancia absoluta en galones entre recibo y libro."),
    ("dias_oportunidad", "1", "entero", "CONTROL", "Días máximos entre el vuelo y su registro para considerarlo a tiempo."),
    ("ia_min_lado_px", "800", "entero", "VISION", "Resolución mínima (lado mayor) de las fotos."),
    ("ia_umbral_nitidez", "45", "real", "VISION", "Varianza Laplaciana mínima (nitidez) de las fotos."),
    ("ia_max_imagenes_auditoria", "12", "entero", "VISION", "Imágenes máximas a re-leer por auditoría integral."),
    ("sesion_minutos", "30", "entero", "SEGURIDAD", "Minutos de inactividad antes de cerrar la sesión."),
    ("max_intentos_login", "5", "entero", "SEGURIDAD", "Intentos fallidos antes del bloqueo temporal."),
    ("bloqueo_minutos", "15", "entero", "SEGURIDAD", "Minutos de bloqueo tras superar los intentos."),
    ("respaldo_retencion", "60", "entero", "SEGURIDAD", "Número de respaldos automáticos a conservar."),
    ("oma_umbral_amarillo_h", "50", "real", "OMA", "Horas restantes para semáforo amarillo."),
    ("oma_umbral_rojo_h", "10", "real", "OMA", "Horas restantes para semáforo rojo."),
    # ---- Versión 4 ----
    ("formula_valor_combustible", R.FORMULA_VALOR_COMBUSTIBLE_DEFECTO, "formula", "TARIFAS",
     "Fórmula del valor de cada recibo. Variables: " + ", ".join(R.VARS_VALOR_COMBUSTIBLE) + "."),
    ("sobretasa_galon", None, "real", "TARIFAS", "Sobretasa por galón (COP) disponible en la fórmula. En blanco = pendiente."),
    ("iva_pct", None, "real", "TARIFAS", "Porcentaje de IVA disponible en la fórmula (si aplica)."),
    ("descuento_pct", None, "real", "TARIFAS", "Porcentaje de descuento comercial disponible en la fórmula."),
    ("ia_modelo", None, "texto", "VISION", "Modelo de IA preferido. En blanco = modelo recomendado del sistema."),
    ("okr_peso_okr", "35", "real", "OKR", "Peso de los OKR en el puntaje de desempeño."),
    ("okr_peso_kpi", "35", "real", "OKR", "Peso de los KPI en el puntaje de desempeño."),
    ("okr_peso_tareas", "15", "real", "OKR", "Peso del cumplimiento de tareas en el puntaje."),
    ("okr_peso_director", "15", "real", "OKR", "Peso de la valoración cualitativa del director."),
    ("kpi_umbral_amarillo_pct", "90", "real", "OKR", "% de cumplimiento desde el cual un KPI queda en amarillo (bajo él, rojo)."),
    ("areas_empresa", json.dumps(R.AREAS_BASE), "json", "SEGURIDAD", "Áreas de la empresa (lista JSON)."),
    ("vencimientos_alerta_dias", "30", "entero", "VENCIMIENTOS", "Días de anticipación para alertar un vencimiento."),
    ("vencimientos_modo", "ALERTA", "texto", "VENCIMIENTOS",
     "ALERTA = registra el vuelo y lo reporta · BLOQUEO = exige actualizar el documento antes de guardar."),
    ("itinerario_horas_alerta", "6", "real", "OPERACIONES", "Horas después de la llegada programada para alertar soportes faltantes."),
    ("wb_peso_pax_kg", None, "real", "PESO_BALANCE", "Peso estándar por pasajero (kg) según el manual de la empresa."),
    ("wb_peso_tripulante_kg", None, "real", "PESO_BALANCE", "Peso estándar por tripulante (kg)."),
    ("wb_peso_bebe_kg", None, "real", "PESO_BALANCE", "Peso estándar por bebé en brazos (kg). En blanco = 0."),
    ("siigo_tipo_comprobante", None, "texto", "SIIGO", "Código del tipo de comprobante contable creado en Siigo."),
    ("siigo_sucursal", None, "texto", "SIIGO", "Sucursal (si su plantilla la usa)."),
    ("siigo_nit_proveedor", None, "texto", "SIIGO", "NIT del proveedor de combustible (tercero)."),
    ("siigo_cuenta_gasto_combustible", None, "texto", "SIIGO", "Cuenta PUC del gasto/costo de combustible."),
    ("siigo_cuenta_proveedor", None, "texto", "SIIGO", "Cuenta PUC por pagar al proveedor de combustible."),
    ("siigo_cuenta_gasto_honorarios", None, "texto", "SIIGO", "Cuenta PUC del gasto de honorarios de tripulación."),
    ("siigo_cuenta_honorarios_por_pagar", None, "texto", "SIIGO", "Cuenta PUC de honorarios por pagar."),
    ("siigo_cuenta_retencion_honorarios", None, "texto", "SIIGO", "Cuenta PUC de retención en la fuente por honorarios."),
    ("siigo_retencion_honorarios_pct", None, "real", "SIIGO", "% de retención por honorarios. En blanco = sin retención."),
    ("siigo_centro_costo_tripulacion", None, "texto", "SIIGO", "Centro de costos de los honorarios de tripulación."),
    ("siigo_centro_costo_defecto", None, "texto", "SIIGO", "Centro de costos cuando la aeronave no tiene uno asignado."),
    ("siigo_consecutivo_inicial", "1", "entero", "SIIGO", "Primer consecutivo de los comprobantes exportados."),
    ("siigo_layout", json.dumps(R.SIIGO_LAYOUT_DEFECTO, ensure_ascii=False), "json", "SIIGO",
     "Columnas de la plantilla de Siigo [encabezado, campo]. Verifíquelas contra la plantilla que descarga su Siigo."),
    ("factura_mapa_columnas", None, "json", "TARIFAS", "Última correspondencia de columnas del archivo de facturación del proveedor."),
    ("respaldo_externo_hora", "2", "entero", "SEGURIDAD", "Hora (Colombia, 0-23) desde la cual se hace el respaldo externo diario."),
    ("respaldo_externo_retencion_dias", "90", "entero", "SEGURIDAD", "Días que se conservan las copias de la base en la nube."),
]

PARAMETROS_DEFECTO += V5.PARAMETROS + V6.PARAMETROS

MODELOS_DEFECTO = [
    # JS32 según operación actual (video de despacho): 19 sillas, 480 kg, D, M, JETA1, M3, reserva 50 lbs.
    {"codigo": "JS32", "nombre": "Jetstream 32", "sillas_ofrecidas": 19, "carga_ofrecida_kg": 480,
     "tipo_trafico_default": "D", "uso_aeronave_default": "M", "tipo_combustible_default": "JETA1",
     "metodo_medicion_default": "M3", "reserva_combustible_lbs": 50, "factor_conversion_lbs_gal": 6.7,
     "ciclo_inspeccion_horas": None},
    # JS41 anunciado sin configuración conocida: todo en blanco y editable.
    {"codigo": "JS41", "nombre": "Jetstream 41", "sillas_ofrecidas": None, "carga_ofrecida_kg": None,
     "tipo_trafico_default": None, "uso_aeronave_default": None, "tipo_combustible_default": None,
     "metodo_medicion_default": None, "reserva_combustible_lbs": None, "factor_conversion_lbs_gal": None,
     "ciclo_inspeccion_horas": None},
]


# ============================================================
# Inicialización y migraciones
# ============================================================
def init_db() -> dict:
    """Idempotente: crea carpetas, tablas, índices y triggers; migra columnas; siembra parámetros, modelos,
    usuario de Gerencia; importa NOVIEMBRE.xlsx (BD) y la base v2 si existen; hace el respaldo diario."""
    for d in (DATA_DIR, EVIDENCIAS_DIR, RESPALDOS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    info = {"catalogo_importado": 0, "aeronaves_importadas": 0, "legacy_importados": 0, "gerencia_creada": False}
    _respaldo_antes_de_migrar(info)
    con = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        for stmt in SCHEMA:
            con.execute(stmt)
        for tabla, cols in _COLUMNAS_ESPERADAS.items():
            existentes = {r[1] for r in con.execute(f"PRAGMA table_info({tabla})").fetchall()}
            for col, tipo in cols.items():
                if col not in existentes:
                    con.execute(f"ALTER TABLE {tabla} ADD COLUMN {col} {tipo}")
        _migrar_usuarios_sin_check(con)
        con.execute("UPDATE usuarios SET area=CASE rol WHEN 'PILOTO' THEN 'TRIPULACION' WHEN 'CONTABILIDAD' THEN 'CONTABILIDAD' "
                    "WHEN 'OPERACIONES' THEN 'OPERACIONES' WHEN 'OMA' THEN 'OMA' WHEN 'GERENCIA' THEN 'GERENCIA' END "
                    "WHERE area IS NULL AND rol IN ('PILOTO','CONTABILIDAD','OPERACIONES','OMA','GERENCIA')")
        for clave, valor, tipo, grupo, desc in PARAMETROS_DEFECTO:
            con.execute("INSERT OR IGNORE INTO parametros (clave, valor, tipo, grupo, descripcion, actualizado_por, "
                        "fecha_actualizacion) VALUES (?,?,?,?,?,?,?)", (clave, valor, tipo, grupo, desc, "SISTEMA", ahora_txt()))
        for m in MODELOS_DEFECTO:
            cols = list(m)
            con.execute(f"INSERT OR IGNORE INTO modelos_aeronave ({','.join(cols)}, actualizado_por, fecha_actualizacion) "
                        f"VALUES ({','.join('?' * len(cols))},?,?)", [m[c] for c in cols] + ["SISTEMA", ahora_txt()])
        _migrar_tarifas_v4(con)
        _sembrar_v5(con)
        _sembrar_v6(con)
        con.execute(f"PRAGMA user_version={V6.VERSION}")
        con.execute("COMMIT")
    except Exception:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise
    finally:
        con.close()

    info["gerencia_creada"] = sembrar_gerencia()
    if not consulta("SELECT 1 FROM catalogo_rutas LIMIT 1"):
        ruta = buscar_plantilla_xlsx()
        if ruta:
            try:
                info["catalogo_importado"] = importar_catalogo_bd(ruta, SISTEMA)
                info["aeronaves_importadas"] = importar_flota_desde_mes(ruta, SISTEMA)
            except Exception:
                log.exception("No se pudo importar la hoja BD de %s", ruta)
    try:
        info["legacy_importados"] = importar_legacy_v2()
    except Exception:
        log.exception("No se pudo importar la base v2")
    try:
        purgar_papelera_vencida()
    except Exception:
        log.exception("No se pudo revisar la papelera del historial")
    try:
        respaldo_diario_si_corresponde()
    except Exception:
        log.exception("No se pudo realizar el respaldo diario")
    return info


def _respaldo_antes_de_migrar(info: dict) -> None:
    """Antes de pasar a una versión nueva: copia completa de la base y de la carpeta de documentos.
    La copia de documentos usa enlaces (no gasta disco) y, si el disco no los permite, copia los archivos."""
    if not DB_PATH.is_file():
        return
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        hay = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='usuarios'").fetchone()
        if version >= V6.VERSION or not hay:
            return
        marca = f"moon_{ahora():%Y%m%d_%H%M}_antes_v{V6.VERSION}"
        destino = RESPALDOS_DIR / f"{marca}.db"
        dst = sqlite3.connect(destino)
        try:
            con.backup(dst)
        finally:
            dst.close()
    finally:
        con.close()

    def enlazar(a, b):
        try:
            os.link(a, b)
        except OSError:
            shutil.copy2(a, b)
    if EVIDENCIAS_DIR.is_dir() and any(EVIDENCIAS_DIR.iterdir()):
        shutil.copytree(EVIDENCIAS_DIR, RESPALDOS_DIR / f"{marca}_documentos", copy_function=enlazar, dirs_exist_ok=True)
    info["respaldo_previo"] = str(destino)


def _sembrar_v5(con):
    """Una sola vez: valores iniciales de la versión 5. Solo completa lo que esté vacío; nunca pisa datos de la empresa."""
    if con.execute("SELECT 1 FROM meta WHERE clave='v5_sembrada'").fetchone():
        return
    t = ahora_txt()

    def alta(tabla, datos):
        cols = {**datos, "activo": 1, "creado_por_cedula": "SISTEMA", "creado_por_nombre": "Valores iniciales v5", "fecha_creacion": t}
        return con.execute(f"INSERT INTO {tabla} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid
    for m in V5.FLOTA:
        con.execute("INSERT OR IGNORE INTO aeronaves (matricula, activo, actualizado_por, fecha_actualizacion) VALUES (?,1,'SISTEMA',?)", (m, t))
        con.execute("UPDATE aeronaves SET modelo_codigo='JS32' WHERE matricula=? AND COALESCE(modelo_codigo,'')=''", (m,))
    for ruta, minutos in V5.RUTAS_PILOTOS.items():
        o, d = ruta.split("-")
        alta("tiempos_ruta_pilotos", {"origen": o, "destino": d, "minutos": minutos, "vigente_desde": "2000-01-01",
                                      "notas": "Excel de Contabilidad, octubre 2026"})
    for p in V5.PROVEEDORES:
        alta("proveedores_combustible", {"nombre": p})
    alta("tratamiento_iva_destino", {"destino": "BSC", "tratamiento": "IVA MAYOR VALOR DEL GASTO", "notas": "Bahía Solano"})
    for n, tp, ap, ent, meses, crit in V5.LICENCIAS:
        alta("catalogo_licencias", {"nombre": n, "tipo": tp, "aplica_a": ap, "entidad_emisora": ent, "vigencia_meses": meses,
                                    "critico_para_volar": crit})
    for n, fam, dias in V5.TIPOS_SOLICITUD:
        alta("tipos_solicitud", {"nombre": n, "familia": fam, "dias_respuesta": dias})
    for n in V5.CATEGORIAS_BUZON:
        alta("buzon_categorias", {"nombre": n})
    # Contabilidad trabaja con la tabla de tiempos por ruta: pasa a ser el modo normal (lo manual sigue mandando)
    con.execute("UPDATE parametros SET valor='RUTA' WHERE clave='tp_modo' AND valor='MANUAL'")
    # Los recibos de la versión 4 eran todos de Terpel; el origen es la estación donde tanquearon
    con.execute("UPDATE combustible_tiquetes SET proveedor='TERPEL' WHERE proveedor IS NULL")
    con.execute("UPDATE combustible_tiquetes SET origen=estacion WHERE origen IS NULL")
    # Vencimientos de tripulación de la versión 4 → Licencias y cursos (los originales se conservan)
    for v in _filas(con, "SELECT * FROM vencimientos WHERE tipo_entidad='TRIPULANTE' AND activo=1"):
        nombre = R.texto(v["documento"])
        lic = con.execute("SELECT id FROM catalogo_licencias WHERE nombre=? AND activo=1", (nombre,)).fetchone()
        lid = lic[0] if lic else alta("catalogo_licencias", {"nombre": nombre, "tipo": "Licencia", "critico_para_volar": R.a_int(v["critico"], 1)})
        alta("licencias_personal", {"cedula": R.solo_digitos(v["entidad"]) or v["entidad"], "licencia_id": lid, "vigente": 1,
                                    "numero_documento": v["numero"], "fecha_realizacion": v["fecha_expedicion"],
                                    "fecha_vencimiento": v["fecha_vencimiento"], "notas": v["notas"]})
    con.execute("INSERT OR REPLACE INTO meta VALUES ('v5_sembrada', ?)", (t,))


def _sembrar_v6(con):
    """Una sola vez: lo que ya estaba borrado en versiones anteriores entra a la papelera con su plazo completo, y las cuentas
    por pagar que ya existían toman su saldo como valor total."""
    if con.execute("SELECT 1 FROM meta WHERE clave='v6_sembrada'").fetchone():
        return
    for tabla in ("libros_vuelo", "combustible_tiquetes", "fichas_vuelo", "operaciones_plano", "mantenimiento_oma"):
        for (rid,) in con.execute(f"SELECT id FROM {tabla} WHERE eliminado=1 AND COALESCE(motivo_eliminacion,'') NOT LIKE 'En cascada:%'").fetchall():
            _a_papelera(con, tabla, rid, SISTEMA, "Borrado en una versión anterior")
    con.execute("UPDATE cxp_documentos SET valor_total=saldo WHERE valor_total IS NULL")
    con.execute("UPDATE cxp_documentos SET fecha_carga=COALESCE(fecha_actualizacion, fecha_creacion) WHERE fecha_carga IS NULL")
    con.execute("DELETE FROM parametros WHERE clave='mia_preguntas_dia'")          # MIA ya no tiene límite diario
    con.execute("INSERT OR REPLACE INTO meta VALUES ('v6_sembrada', ?)", (ahora_txt(),))


def _migrar_usuarios_sin_check(con):
    """Bases creadas antes de la versión 4 tienen un CHECK en el rol que impide perfiles nuevos (COLABORADOR).
    SQLite no permite quitar un CHECK: se reconstruye la tabla conservando todas las filas e identificadores."""
    fila = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='usuarios'").fetchone()
    if not fila or "CHECK" not in (fila[0] or "").upper():
        return
    cols = [r[1] for r in con.execute("PRAGMA table_info(usuarios)").fetchall()]
    con.execute(_SQL_USUARIOS.replace("CREATE TABLE IF NOT EXISTS usuarios", "CREATE TABLE usuarios_v4"))
    destino = {r[1] for r in con.execute("PRAGMA table_info(usuarios_v4)").fetchall()}
    for col, tipo in {**V5.COLUMNAS["usuarios"], **V6.COLUMNAS["usuarios"]}.items():
        con.execute(f"ALTER TABLE usuarios_v4 ADD COLUMN {col} {tipo}")
        destino.add(col)
    comunes = [c for c in cols if c in destino]
    con.execute(f"INSERT INTO usuarios_v4 ({','.join(comunes)}) SELECT {','.join(comunes)} FROM usuarios")
    con.execute("DROP TABLE usuarios")
    con.execute("ALTER TABLE usuarios_v4 RENAME TO usuarios")
    registrar_auditoria(con, SISTEMA, "SISTEMA", "usuarios", None, "PARAMETRO", "esquema", "rol con CHECK", "rol validado en código",
                        "Migración v4: perfiles de usuario ampliables (COLABORADOR)")


def _migrar_tarifas_v4(con):
    """Una sola vez: los precios globales y valores hora de la versión 3 pasan a las tablas de tarifas con vigencia."""
    if con.execute("SELECT 1 FROM meta WHERE clave='tarifas_v4_migradas'").fetchone():
        return
    t = ahora_txt()
    for prod in R.PRODUCTOS:
        v = con.execute("SELECT valor FROM parametros WHERE clave=?", (f"precio_{prod}",)).fetchone()
        if v and R.a_float(v[0]) is not None:
            datos = {"producto": prod, "estacion": None, "vigente_desde": "2000-01-01", "precio_galon": R.a_float(v[0])}
            con.execute("INSERT INTO tarifas_combustible (producto, estacion, vigente_desde, precio_galon, fuente, notas, activo, "
                        "creado_por_cedula, creado_por_nombre, fecha_creacion, hash_integridad) VALUES (?,?,?,?,?,?,1,?,?,?,?)",
                        (prod, None, "2000-01-01", datos["precio_galon"], "MIGRACION", "Precio global de la versión anterior",
                         "SISTEMA", "Migración v4", t, R.huella(datos)))
    for cat, clave in (("PTL", "tarifa_hora_ptl"), ("PCA", "tarifa_hora_pca")):
        v = con.execute("SELECT valor FROM parametros WHERE clave=?", (clave,)).fetchone()
        if v and R.a_float(v[0]) is not None:
            datos = {"categoria": cat, "valor_hora": R.a_float(v[0]), "vigente_desde": "2000-01-01"}
            con.execute("INSERT INTO tarifas_tripulacion (categoria, valor_hora, vigente_desde, notas, activo, creado_por_cedula, "
                        "creado_por_nombre, fecha_creacion, hash_integridad) VALUES (?,?,?,?,1,?,?,?,?)",
                        (cat, datos["valor_hora"], "2000-01-01", "Valor hora de la versión anterior", "SISTEMA", "Migración v4",
                         t, R.huella(datos)))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('tarifas_v4_migradas', ?)", (t,))


def buscar_plantilla_xlsx() -> Path | None:
    """Plantilla con la hoja BD para importar el catálogo la primera vez, si existe."""
    candidatos = [secret("MOON_PLANTILLA_XLSX"), DATA_DIR / "NOVIEMBRE.xlsx", BASE_DIR / "NOVIEMBRE.xlsx"]
    for c in candidatos:
        if c and Path(c).is_file():
            return Path(c)
    return None


def get_meta(clave, default=None):
    """Lee un dato interno del sistema (tabla meta)."""
    r = consulta("SELECT valor FROM meta WHERE clave=?", (clave,))
    return r[0]["valor"] if r else default


def set_meta(clave, valor):
    """Guarda un dato interno del sistema (tabla meta)."""
    with conexion(True) as con:
        con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (clave, str(valor)))


# ============================================================
# Bitácora inmutable con cadena de hashes
# ============================================================
def bitacora_activa(con=None) -> bool:
    """¿El historial de cambios está encendido? (parámetro 'bitacora_activa'; en esta etapa arranca apagado)."""
    q = "SELECT valor FROM parametros WHERE clave='bitacora_activa'"
    r = con.execute(q).fetchone() if con is not None else (consulta(q) or [None])[0]
    v = (r[0] if con is not None else r["valor"]) if r else None
    return bool(R.a_int(v, 0))


def registrar_auditoria(con, usuario: dict, modulo: str, tabla: str | None, registro_id, accion: str,
                        campo: str | None = None, anterior=None, nuevo=None, motivo: str | None = None, forzar=False) -> None:
    """Inserta una fila en audit_logs (dentro de una transacción de escritura). No hace nada si la bitácora está apagada.
    forzar=True: deja huella aunque esté apagada (encender, apagar, borrar o restaurar el propio historial)."""
    if not forzar and not bitacora_activa(con):
        return
    usuario = usuario or SISTEMA
    prev = con.execute("SELECT valor FROM meta WHERE clave='audit_ultimo_hash'").fetchone() or \
        con.execute("SELECT hash_registro FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
    hash_prev = prev[0] if prev and prev[0] else "GENESIS"
    fila = {"fecha_hora": ahora_txt(), "usuario_cedula": str(usuario.get("cedula", "")),
            "usuario_nombre": str(usuario.get("nombre", "")), "rol": str(usuario.get("rol", "")),
            "modulo": modulo, "tabla_afectada": tabla, "registro_id": None if registro_id is None else str(registro_id),
            "accion": accion, "campo_modificado": campo, "valor_anterior": _json(anterior),
            "valor_nuevo": _json(nuevo), "motivo_cambio": (motivo or None)}
    h = hashlib.sha256((hash_prev + json.dumps(fila, ensure_ascii=False, sort_keys=True)).encode("utf-8")).hexdigest()
    cols = list(fila) + ["hash_anterior", "hash_registro"]
    con.execute(f"INSERT INTO audit_logs ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                list(fila.values()) + [hash_prev, h])
    con.execute("INSERT OR REPLACE INTO meta VALUES ('audit_ultimo_hash', ?)", (h,))


def auditar(usuario, modulo, tabla, registro_id, accion, campo=None, anterior=None, nuevo=None, motivo=None):
    """Escribe un renglón en el historial de cambios, con su propia conexión."""
    with conexion(True) as con:
        registrar_auditoria(con, usuario, modulo, tabla, registro_id, accion, campo, anterior, nuevo, motivo)


def verificar_cadena_auditoria() -> dict:
    """Recalcula la cadena SHA-256. Los tramos que Gerencia envió a la papelera quedan declarados en 'audit_saltos', así
    que la cadena sigue siendo verificable; cualquier otra fila alterada o borrada se detecta."""
    filas = consulta("SELECT * FROM audit_logs ORDER BY id")
    saltos = {r["hash_previo"]: r["hash_ultimo"] for r in consulta("SELECT hash_previo, hash_ultimo FROM audit_saltos")}
    prev, ids_prev = "GENESIS", None
    for f in filas:
        datos = {k: f[k] for k in ("fecha_hora", "usuario_cedula", "usuario_nombre", "rol", "modulo", "tabla_afectada",
                                   "registro_id", "accion", "campo_modificado", "valor_anterior", "valor_nuevo",
                                   "motivo_cambio")}
        while f["hash_anterior"] != prev and prev in saltos:
            prev = saltos.pop(prev)
        esperado = hashlib.sha256((prev + json.dumps(datos, ensure_ascii=False, sort_keys=True)).encode("utf-8")).hexdigest()
        if f["hash_anterior"] != prev or f["hash_registro"] != esperado:
            return {"ok": False, "total": len(filas), "primer_error_id": f["id"],
                    "mensaje": f"El historial tiene un registro alterado: #{f['id']} (después del #{ids_prev})."}
        prev, ids_prev = f["hash_registro"], f["id"]
    return {"ok": True, "total": len(filas), "primer_error_id": None,
            "mensaje": f"Historial íntegro: {len(filas):,} eventos verificados."}


# ------------------------------------------------------------
# Papelera del historial: Gerencia borra por rango de fechas, se puede recuperar y se elimina sola al vencer
# ------------------------------------------------------------
_COLS_AUDIT = ("id, fecha_hora, usuario_cedula, usuario_nombre, rol, modulo, tabla_afectada, registro_id, accion, campo_modificado, "
               "valor_anterior, valor_nuevo, motivo_cambio, hash_anterior, hash_registro")
_TRIGGER_DEL = next(q for q in SCHEMA if "audit_logs_inmutable_del" in q)


def contar_bitacora(desde, hasta) -> int:
    """Cuántos cambios hay entre dos fechas."""
    return consulta("SELECT COUNT(*) n FROM audit_logs WHERE fecha_hora BETWEEN ? AND ?",
                    (f"{desde} 00:00:00", f"{hasta} 23:59:59"))[0]["n"]


def enviar_bitacora_papelera(desde, hasta, usuario: dict, motivo: str) -> tuple[bool, str]:
    """Mueve a la papelera el historial entre dos fechas (inclusive). Solo Gerencia o el usuario maestro."""
    if nivel(usuario, "gerencia") < R.MAESTRO:
        return False, "Solo Gerencia puede borrar el historial."
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo (mínimo 5 letras)."
    dias = R.a_int(get_param("bitacora_dias_papelera"), 30)
    dias = 30 if dias is None else max(0, dias)
    rango = (f"{desde} 00:00:00", f"{hasta} 23:59:59")
    with conexion(True) as con:
        ids = [(r[0], r[1], r[2]) for r in con.execute(
            "SELECT id, hash_anterior, hash_registro FROM audit_logs WHERE fecha_hora BETWEEN ? AND ? ORDER BY id", rango)]
        if not ids:
            return False, "No hay historial en ese rango de fechas."
        con.execute("INSERT OR IGNORE INTO meta SELECT 'audit_ultimo_hash', hash_registro FROM audit_logs ORDER BY id DESC LIMIT 1")
        lote = con.execute("INSERT INTO audit_lotes (desde, hasta, registros, enviado_por_cedula, enviado_por_nombre, motivo, "
                           "fecha_envio, vence) VALUES (?,?,?,?,?,?,?,?)",
                           (str(desde), str(hasta), len(ids), usuario.get("cedula"), usuario.get("nombre"), motivo, ahora_txt(),
                            (ahora() + timedelta(days=dias)).strftime("%Y-%m-%d %H:%M:%S"))).lastrowid
        con.execute(f"INSERT INTO audit_papelera ({_COLS_AUDIT}, lote_id) SELECT {_COLS_AUDIT}, ? FROM audit_logs "
                    "WHERE fecha_hora BETWEEN ? AND ?", (lote, *rango))
        bloque = [ids[0]]
        bloques = [bloque]
        for x in ids[1:]:
            if x[1] == bloque[-1][2]:              # sigue la cadena: mismo tramo
                bloque.append(x)
            else:
                bloque = [x]
                bloques.append(bloque)
        for b in bloques:
            con.execute("INSERT INTO audit_saltos (lote_id, id_desde, id_hasta, hash_previo, hash_ultimo) VALUES (?,?,?,?,?)",
                        (lote, b[0][0], b[-1][0], b[0][1], b[-1][2]))
        con.execute("DROP TRIGGER IF EXISTS audit_logs_inmutable_del")
        con.execute("DELETE FROM audit_logs WHERE fecha_hora BETWEEN ? AND ?", rango)
        con.execute(_TRIGGER_DEL)
        registrar_auditoria(con, usuario, "GERENCIA", "audit_logs", lote, "PAPELERA", None, None,
                            {"desde": str(desde), "hasta": str(hasta), "registros": len(ids)}, motivo, forzar=True)
    return True, f"{len(ids):,} registros enviados a la papelera. Se eliminan en {dias} día(s) si no los recupera."


def df_papelera_bitacora() -> pd.DataFrame:
    """Lotes del historial que están en su papelera."""
    return df_sql("SELECT * FROM audit_lotes ORDER BY id DESC")


def restaurar_bitacora(lote_id: int, usuario: dict) -> tuple[bool, str]:
    """Devuelve al historial un lote que sigue en la papelera."""
    if nivel(usuario, "gerencia") < R.MAESTRO:
        return False, "Solo Gerencia puede recuperar el historial."
    with conexion(True) as con:
        r = con.execute("SELECT estado FROM audit_lotes WHERE id=?", (int(lote_id),)).fetchone()
        if not r or r[0] != "EN PAPELERA":
            return False, "Ese historial ya no está en la papelera."
        n = con.execute(f"INSERT INTO audit_logs ({_COLS_AUDIT}) SELECT {_COLS_AUDIT} FROM audit_papelera WHERE lote_id=?",
                        (int(lote_id),)).rowcount
        con.execute("DELETE FROM audit_papelera WHERE lote_id=?", (int(lote_id),))
        con.execute("DELETE FROM audit_saltos WHERE lote_id=?", (int(lote_id),))
        con.execute("UPDATE audit_lotes SET estado='RECUPERADO', fecha_estado=? WHERE id=?", (ahora_txt(), int(lote_id)))
        registrar_auditoria(con, usuario, "GERENCIA", "audit_logs", lote_id, "RESTAURAR", None, None, {"registros": n},
                            "Historial recuperado de la papelera", forzar=True)
    return True, f"{n:,} registros recuperados."


def _purgar_lotes(ids: list[int], usuario: dict, motivo: str) -> int:
    """Elimina del todo lotes del historial y deja constancia."""
    if not ids:
        return 0
    with conexion(True) as con:
        n = 0
        for i in ids:
            n += con.execute("DELETE FROM audit_papelera WHERE lote_id=?", (i,)).rowcount
            con.execute("UPDATE audit_lotes SET estado='ELIMINADO', fecha_estado=? WHERE id=? AND estado='EN PAPELERA'", (ahora_txt(), i))
        registrar_auditoria(con, usuario, "GERENCIA", "audit_logs", None, "ELIMINAR", None, None, {"lotes": ids, "registros": n},
                            motivo, forzar=True)
    liberar_espacio()
    return n


def vaciar_papelera_bitacora(usuario: dict) -> tuple[bool, str]:
    """Elimina para siempre todo lo que está en la papelera (sin esperar el plazo)."""
    if nivel(usuario, "gerencia") < R.MAESTRO:
        return False, "Solo Gerencia puede vaciar la papelera."
    ids = [r["id"] for r in consulta("SELECT id FROM audit_lotes WHERE estado='EN PAPELERA'")]
    n = _purgar_lotes(ids, usuario, "Papelera vaciada por Gerencia")
    return True, f"Papelera vacía: {n:,} registros eliminados definitivamente."


def purgar_papelera_vencida() -> int:
    """Elimina los lotes que ya cumplieron los días de papelera (se ejecuta al arrancar y una vez al día)."""
    ids = [r["id"] for r in consulta("SELECT id FROM audit_lotes WHERE estado='EN PAPELERA' AND vence<=?", (ahora_txt(),))]
    return _purgar_lotes(ids, SISTEMA, "Plazo de papelera cumplido")


def liberar_espacio() -> None:
    """Devuelve al disco el espacio de lo eliminado (VACUUM). Si la base está ocupada, se intenta otro día."""
    con = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    try:
        con.execute("VACUUM")
    except sqlite3.OperationalError:
        log.info("VACUUM aplazado: base ocupada")
    finally:
        con.close()


def cambiar_estado_bitacora(encender: bool, usuario: dict) -> tuple[bool, str]:
    """Enciende o apaga el historial. El cambio mismo siempre queda registrado."""
    if nivel(usuario, "gerencia") < R.MAESTRO:
        return False, "Solo Gerencia puede cambiar el historial."
    with conexion(True) as con:
        registrar_auditoria(con, usuario, "GERENCIA", "parametros", "bitacora_activa", "PARAMETRO", "bitacora_activa",
                            None, "encendida" if encender else "apagada", "Cambio de estado del historial", forzar=True)
        con.execute("UPDATE parametros SET valor=?, actualizado_por=?, fecha_actualizacion=? WHERE clave='bitacora_activa'",
                    ("1" if encender else "0", usuario.get("cedula"), ahora_txt()))
    return True, "Historial de cambios " + ("encendido." if encender else "apagado. Lo ya registrado se conserva.")


def uso_disco() -> dict:
    """Tamaño en bytes de cada parte del almacenamiento (para saber qué lo está llenando)."""
    def tam(c):
        return sum(p.stat().st_size for p in c.rglob("*") if p.is_file()) if c.is_dir() else 0
    filas = consulta("SELECT COUNT(*) n, COALESCE(SUM(LENGTH(COALESCE(valor_anterior,''))+LENGTH(COALESCE(valor_nuevo,''))+300),0) b "
                     "FROM audit_logs")[0]
    return {"base": DB_PATH.stat().st_size if DB_PATH.is_file() else 0, "documentos": tam(EVIDENCIAS_DIR), "copias": tam(RESPALDOS_DIR),
            "historial": filas["b"], "historial_n": filas["n"], "libre": shutil.disk_usage(DATA_DIR).free}


def df_auditoria(desde=None, hasta=None, cedula=None, tabla=None, accion=None, registro_id=None, limite=20000) -> pd.DataFrame:
    """Historial de cambios con filtros."""
    q, p = "SELECT * FROM audit_logs WHERE 1=1", []
    if desde:
        q, p = q + " AND fecha_hora >= ?", p + [f"{desde} 00:00:00"]
    if hasta:
        q, p = q + " AND fecha_hora <= ?", p + [f"{hasta} 23:59:59"]
    if cedula:
        q, p = q + " AND usuario_cedula = ?", p + [str(cedula)]
    if tabla:
        q, p = q + " AND tabla_afectada = ?", p + [tabla]
    if accion:
        q, p = q + " AND accion = ?", p + [accion]
    if registro_id is not None:
        q, p = q + " AND registro_id = ?", p + [str(registro_id)]
    return df_sql(q + f" ORDER BY id DESC LIMIT {int(limite)}", tuple(p))


# ============================================================
# Papelera general (escritura básica). La lógica completa —recuperar, vaciar, borrar por rango— está en papelera.py
# ============================================================
def puede_borrar(usuario: dict | None, modulos) -> bool:
    """¿Esta persona puede borrar en alguno de estos módulos? Gerencia siempre; el director en los módulos que dirige; los demás,
    solo si Gerencia o su director les dio el permiso de borrar."""
    if not usuario:
        return False
    if R.texto(usuario.get("rol")).upper() in ("GERENCIA", "SISTEMA") or usuario.get("maestro"):
        return True
    modulos = (modulos,) if isinstance(modulos, str) else tuple(modulos)
    dados = {r["modulo"]: r["permitido"] for r in consulta("SELECT modulo, permitido FROM permisos_borrado WHERE cedula=?", (usuario.get("cedula"),))}
    for m in modulos:
        if m in dados:
            if dados[m] and (m not in R.MODULOS_PERMISO or nivel(usuario, m) >= R.VER):
                return True
        elif m in ("okr", "equipo"):
            if R.a_int(usuario.get("es_director"), 0) or usuario.get("director"):
                return True
        elif nivel(usuario, m) >= R.DIRECTOR:
            return True
    return False


def _a_papelera(con, tabla: str, rid: int, usuario: dict, motivo: str) -> None:
    """Anota en la papelera un registro que se acaba de ocultar. Va dentro de la misma transacción del borrado."""
    d = V6.PAPELERA.get(tabla)
    if not d:
        return
    r = con.execute(f"SELECT {d['detalle']}, {d.get('fecha') or 'NULL'} FROM {tabla} WHERE id=?", (int(rid),)).fetchone() or (None, None)
    fila = con.execute("SELECT valor FROM parametros WHERE clave='papelera_dias'").fetchone()
    dias = R.a_int(fila[0], 30) if fila else 30
    vence = ahora() + timedelta(days=max(0, 30 if dias is None else dias))
    if tabla == "buzon_casos":
        meses = con.execute("SELECT valor FROM parametros WHERE clave='buzon_meses_minimo'").fetchone()
        cierre = con.execute("SELECT COALESCE(fecha_cierre, fecha) FROM buzon_casos WHERE id=?", (int(rid),)).fetchone()
        minimo = RV.sumar_meses(R.parse_fecha(cierre[0]) or hoy(), (R.a_int(meses[0], 12) if meses else 12) or 0)
        vence = max(vence, datetime(minimo.year, minimo.month, minimo.day))
    con.execute("INSERT OR IGNORE INTO papelera (tabla, registro_id, etiqueta, detalle, fecha_dato, borrado_por_cedula, borrado_por_nombre, "
                "motivo, fecha_borrado, vence) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (tabla, int(rid), d["etiqueta"], R.texto(r[0])[:200], r[1], usuario.get("cedula"), usuario.get("nombre"), R.texto(motivo)[:300],
                 ahora_txt(), vence.strftime("%Y-%m-%d %H:%M:%S")))


def _documento_sin_uso(con, documento_id) -> bool:
    """True si ningún registro vivo usa ya ese documento (un mismo libro escaneado puede tener varios registros)."""
    return not any(con.execute(f"SELECT 1 FROM {t} WHERE documento_id=? AND eliminado=0 LIMIT 1", (documento_id,)).fetchone()
                   for t in ("combustible_tiquetes", "libros_vuelo", "fichas_vuelo", "mantenimiento_oma"))


# ============================================================
# Parámetros
# ============================================================
def _tipar(valor, tipo):
    """Convierte el texto de un parámetro a su tipo."""
    if R.es_vacio(valor):
        return None
    if tipo == "real":
        return R.a_float(valor)
    if tipo == "entero":
        return R.a_int(valor)
    if tipo == "json":
        try:
            return json.loads(valor)
        except (TypeError, ValueError):
            return None
    return str(valor)


def get_param(clave, default=None):
    """Valor de un parámetro del sistema."""
    r = consulta("SELECT valor, tipo FROM parametros WHERE clave=?", (clave,))
    if not r:
        return default
    v = _tipar(r[0]["valor"], r[0]["tipo"])
    return default if v is None and default is not None else v


def params_dict() -> dict:
    """Todos los parámetros con su tipo."""
    return {r["clave"]: _tipar(r["valor"], r["tipo"]) for r in consulta("SELECT clave, valor, tipo FROM parametros")}


def df_parametros() -> pd.DataFrame:
    """Parámetros en una tabla, para editarlos."""
    return df_sql("SELECT clave, valor, tipo, grupo, descripcion, actualizado_por, fecha_actualizacion FROM parametros ORDER BY grupo, clave")


def set_param(clave, valor, usuario, motivo, modulo="GERENCIA", tipo=None, grupo=None, descripcion=None) -> tuple[bool, str]:
    """Cambia un parámetro, lo valida y lo deja en el historial."""
    actual = consulta("SELECT valor, tipo FROM parametros WHERE clave=?", (clave,))
    tipo = tipo or (actual[0]["tipo"] if actual else "texto")
    if tipo == "json" and not R.es_vacio(valor) and not isinstance(valor, str):
        valor = json.dumps(valor, ensure_ascii=False)
    nuevo = None if R.es_vacio(valor) else str(valor).strip()
    if tipo in ("real", "entero") and nuevo is not None and R.a_float(nuevo) is None:
        return False, f"El valor de {clave} debe ser numérico."
    anterior = actual[0]["valor"] if actual else None
    if anterior == nuevo:
        return True, "Sin cambios."
    with conexion(True) as con:
        if actual:
            con.execute("UPDATE parametros SET valor=?, actualizado_por=?, fecha_actualizacion=? WHERE clave=?",
                        (nuevo, usuario.get("cedula"), ahora_txt(), clave))
        else:
            con.execute("INSERT INTO parametros (clave, valor, tipo, grupo, descripcion, actualizado_por, fecha_actualizacion) "
                        "VALUES (?,?,?,?,?,?,?)", (clave, nuevo, tipo, grupo or "OTROS", descripcion, usuario.get("cedula"), ahora_txt()))
        registrar_auditoria(con, usuario, modulo, "parametros", clave, "PARAMETRO", clave, anterior, nuevo, motivo)
    return True, "Parámetro actualizado."


def cfg_tiempo_pilotos(p: dict | None = None) -> dict:
    """Configuración del pago de pilotos: modo, rutas y minutos."""
    p = p or params_dict()
    return {"modo": p.get("tp_modo") or "RUTA", "formula": p.get("tp_formula"), "rangos": p.get("tp_rangos") or [],
            "base": p.get("tp_rangos_base") or "tiempo_vuelo", "ajuste_min": p.get("tp_ajuste_min") or 0,
            "respaldo": "MANUAL", "rutas": consulta("SELECT * FROM tiempos_ruta_pilotos WHERE activo=1")}


# ============================================================
# Seguridad: contraseñas y usuarios
# ============================================================
def hash_password(clave: str) -> str:
    """Cifra una contraseña (no se puede devolver al texto original)."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", clave.encode("utf-8"), salt, PBKDF2_ITER)
    return f"pbkdf2_sha256${PBKDF2_ITER}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verificar_password(clave: str, almacenado: str) -> bool:
    """¿La contraseña corresponde a la guardada?"""
    try:
        algoritmo, it, salt_b64, hash_b64 = almacenado.split("$")
        if algoritmo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", (clave or "").encode("utf-8"), base64.b64decode(salt_b64), int(it))
        return hmac.compare_digest(dk, base64.b64decode(hash_b64))
    except (ValueError, TypeError, AttributeError):
        return False


_HASH_SEÑUELO = None


def _hash_señuelo():
    """Clave falsa para que un usuario inexistente tarde lo mismo en responder."""
    global _HASH_SEÑUELO
    if _HASH_SEÑUELO is None:
        _HASH_SEÑUELO = hash_password(secrets.token_urlsafe(16))
    return _HASH_SEÑUELO


_CLAVES_COMUNES = {"moon2026*", "password123", "contraseña1", "123456789a", "qwerty12345", "moonflights1", "aerolinea2026"}


def politica_clave(clave: str, cedula: str = "", nombre: str = "") -> list[str]:
    """Lista de reglas que no cumple la contraseña (vacía = sirve)."""
    errores = []
    if len(clave or "") < 10:
        errores.append("Mínimo 10 caracteres.")
    if not re.search(r"[A-Z]", clave or ""):
        errores.append("Al menos una letra mayúscula.")
    if not re.search(r"[a-z]", clave or ""):
        errores.append("Al menos una letra minúscula.")
    if not re.search(r"\d", clave or ""):
        errores.append("Al menos un número.")
    if not re.search(r"[^A-Za-z0-9]", clave or ""):
        errores.append("Al menos un símbolo (por ejemplo * # $ ! ?).")
    if cedula and str(cedula) in (clave or ""):
        errores.append("No puede contener su número de cédula.")
    if (clave or "").lower() in _CLAVES_COMUNES:
        errores.append("Es una contraseña demasiado común.")
    primer_nombre = R.nombre_clave(nombre).split(" ")[0].lower() if nombre else ""
    if len(primer_nombre) >= 4 and primer_nombre in R.sin_tildes(clave or "").lower():
        errores.append("No puede contener su nombre.")
    return errores


def generar_clave_temporal(n=12) -> str:
    """Contraseña temporal al azar que cumple las reglas."""
    alfabeto = string.ascii_letters + string.digits + "*#$!?"
    while True:
        c = "".join(secrets.choice(alfabeto) for _ in range(n))
        if not politica_clave(c):
            return c


CLAVES_DE_EJEMPLO = ("Moon2026*", "ESCRIBA-AQUI-SU-CLAVE")     # nunca se aceptan: están publicadas en el código


def clave_gerencia_configurada() -> bool:
    """La clave inicial de Gerencia sale SOLO de los secretos del servidor (GERENCIA_PASSWORD)."""
    clave = str(secret("GERENCIA_PASSWORD", "") or "").strip()
    return len(clave) >= 8 and clave not in CLAVES_DE_EJEMPLO


def hay_usuarios() -> bool:
    """¿Ya existe al menos una persona con acceso?"""
    return bool(consulta("SELECT 1 FROM usuarios WHERE con_acceso=1 LIMIT 1"))


def sembrar_gerencia() -> bool:
    """Crea el usuario de Gerencia la primera vez. Si falta la clave en los secretos no crea nada: la pantalla de ingreso explica
    cómo ponerla y vuelve a intentarlo."""
    if hay_usuarios() or not clave_gerencia_configurada():
        return False
    cedula = R.solo_digitos(secret("GERENCIA_CEDULA", "1000000000")) or "1000000000"
    clave = str(secret("GERENCIA_PASSWORD")).strip()
    with conexion(True) as con:
        con.execute("INSERT INTO usuarios (cedula, nombre, rol, password_hash, forzar_cambio_clave, activo, "
                    "creado_por_cedula, fecha_creacion) VALUES (?,?,?,?,1,1,?,?)",
                    (cedula, "Gerencia General", "GERENCIA", hash_password(clave), "SISTEMA", ahora_txt()))
        registrar_auditoria(con, SISTEMA, "SEGURIDAD", "usuarios", cedula, "CREAR", None, None,
                            {"cedula": cedula, "rol": "GERENCIA"}, "Usuario semilla de Gerencia (debe cambiar la clave)")
    return True


def _usuario_publico(f: dict | None) -> dict | None:
    """Datos de la persona sin su contraseña."""
    if not f:
        return None
    return {k: f.get(k) for k in ("id", "cedula", "nombre", "rol", "cargo_vuelo", "licencia", "email", "activo",
                                  "forzar_cambio_clave", "ultimo_acceso", "bloqueado_hasta", "intentos_fallidos",
                                  "fecha_creacion", "fecha_cambio_clave", "area", "cargo", "es_director", "jefe_cedula",
                                  "telefono", "whatsapp", "extension", "foto_ruta", "mostrar_contacto", "tema", "guias_vistas",
                                  "con_acceso", "eliminado")}


def _fila_unica(sql, params=()):
    """Primera fila de una consulta, o None."""
    r = consulta(sql, params)
    return r[0] if r else None


# ------------------------------------------------------------
# Usuario maestro (propietarios): se define solo en los secretos del servidor, nunca en la base.
# Sirve para recuperar el acceso si Gerencia olvida su clave. Nadie puede desactivarlo desde la aplicación.
# ------------------------------------------------------------
def maestro_cedula() -> str:
    """Cédula del usuario maestro (solo está en los secretos)."""
    return R.solo_digitos(secret("MASTER_CEDULA", "")) or ""


def maestro_configurado() -> bool:
    """¿Están en los secretos la cédula y la clave del usuario maestro?"""
    return bool(maestro_cedula() and str(secret("MASTER_PASSWORD", "") or ""))


def usuario_maestro() -> dict:
    """Ficha del usuario maestro. Nunca se guarda en la base."""
    return {"id": 0, "cedula": maestro_cedula(), "nombre": "Usuario maestro (propietarios)", "rol": "GERENCIA",
            "maestro": True, "activo": 1, "forzar_cambio_clave": 0, "area": "GERENCIA", "cargo": "Propietarios",
            "es_director": 1, "cargo_vuelo": None, "licencia": None, "email": None, "ultimo_acceso": None,
            "fecha_cambio_clave": None, "jefe_cedula": None}


def avisos_maestro() -> list[str]:
    """Advertencias de seguridad sobre la clave maestra configurada (se muestran a Gerencia)."""
    if not maestro_configurado():
        return ["No hay usuario maestro configurado (MASTER_CEDULA y MASTER_PASSWORD). Sin él, si Gerencia pierde su "
                "clave no habrá forma de recuperar el acceso desde la aplicación."]
    errores = politica_clave(str(secret("MASTER_PASSWORD", "")), maestro_cedula())
    if len(str(secret("MASTER_PASSWORD", ""))) < 14:
        errores.append("Use al menos 14 caracteres para la clave maestra.")
    return [f"Clave maestra débil: {e}" for e in errores]


def _intento_maestro(clave: str) -> tuple[dict | None, str | None]:
    """Revisa la clave maestra, con bloqueo por intentos fallidos."""
    p = params_dict()
    max_int, bloqueo = int(p.get("max_intentos_login") or 5), int(p.get("bloqueo_minutos") or 15)
    bloq = get_meta("maestro_bloqueado_hasta")
    if bloq and bloq > ahora_txt():
        return None, "Cuenta maestra bloqueada temporalmente por intentos fallidos."
    esperado = str(secret("MASTER_PASSWORD", ""))
    ok = hmac.compare_digest(hashlib.sha256(str(clave).encode()).digest(), hashlib.sha256(esperado.encode()).digest())
    if ok:
        set_meta("maestro_intentos", 0)
        auditar(usuario_maestro(), "SEGURIDAD", "usuarios", maestro_cedula(), "LOGIN",
                motivo="Ingreso con el usuario maestro de los propietarios")
        return enriquecer_usuario(usuario_maestro()), None
    n = int(get_meta("maestro_intentos", 0) or 0) + 1
    if n >= max_int:
        set_meta("maestro_bloqueado_hasta", (ahora() + timedelta(minutes=bloqueo)).strftime("%Y-%m-%d %H:%M:%S"))
        n = 0
    set_meta("maestro_intentos", n)
    auditar({"cedula": maestro_cedula(), "nombre": "Usuario maestro", "rol": "GERENCIA"}, "SEGURIDAD", "usuarios",
            maestro_cedula(), "LOGIN_FALLIDO", motivo="Intento fallido con la cédula maestra")
    return None, None


# ------------------------------------------------------------
# Permisos por usuario y módulo
# ------------------------------------------------------------
def permisos_explicitos(cedula) -> dict:
    """Permisos que alguien le dio a mano a la persona: {módulo: nivel}."""
    return {r["modulo"]: int(r["nivel"]) for r in consulta(
        "SELECT modulo, nivel FROM permisos_usuario WHERE usuario_cedula=? AND activo=1", (R.solo_digitos(cedula),))}


def enriquecer_usuario(u: dict | None) -> dict | None:
    """Agrega al usuario sus permisos efectivos por módulo (se recalculan en cada interacción)."""
    if not u:
        return None
    u = dict(u)
    exp = {} if u.get("maestro") else permisos_explicitos(u.get("cedula"))
    u["permisos_explicitos"] = exp
    u["permisos"] = R.permisos_completos(u.get("rol"), R.a_int(u.get("es_director"), 0), u.get("area"), exp, u.get("maestro"))
    u["es_maestro"] = R.texto(u.get("rol")).upper() == "GERENCIA" or bool(u.get("maestro"))
    u["director"] = R.es_director_de(u)
    return u


def nivel(usuario: dict | None, modulo: str) -> int:
    """Nivel de la persona en un módulo: 0 nada, 1 ver, 2 editar, 3 director, 4 maestro."""
    if not usuario:
        return R.NINGUNO
    if R.texto(usuario.get("rol")).upper() in ("GERENCIA", "SISTEMA") or usuario.get("maestro"):
        return R.MAESTRO
    perms = usuario.get("permisos")
    if perms is None:
        perms = enriquecer_usuario(usuario)["permisos"]
    return int(perms.get(modulo, R.NINGUNO))


def puede(usuario: dict | None, modulo: str, minimo: int = R.VER) -> bool:
    """¿La persona tiene al menos ese nivel en el módulo?"""
    return nivel(usuario, modulo) >= minimo


def asignar_permiso(otorgante: dict, cedula_destino, modulo: str, nivel_nuevo: int | None, motivo: str) -> tuple[bool, str]:
    """nivel_nuevo None = quitar la asignación explícita (vuelve al perfil del rol). Siempre queda en la bitácora."""
    ced = R.solo_digitos(cedula_destino)
    dest = _fila_unica("SELECT * FROM usuarios WHERE cedula=?", (ced,))
    if not dest:
        return False, "Usuario no encontrado."
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo de la asignación (mínimo 5 caracteres)."
    otorgante = otorgante if otorgante.get("permisos") is not None else enriquecer_usuario(otorgante)
    err = R.validar_delegacion(otorgante, _usuario_publico(dest), modulo, nivel_nuevo)
    if err:
        return False, err
    actual = consulta("SELECT id, nivel FROM permisos_usuario WHERE usuario_cedula=? AND modulo=? AND activo=1", (ced, modulo))
    anterior = int(actual[0]["nivel"]) if actual else None
    if anterior == nivel_nuevo:
        return True, "Sin cambios."
    with conexion(True) as con:
        if actual:
            con.execute("UPDATE permisos_usuario SET activo=0 WHERE id=?", (actual[0]["id"],))
        if nivel_nuevo is not None:
            con.execute("INSERT INTO permisos_usuario (usuario_cedula, modulo, nivel, otorgado_por_cedula, otorgado_por_nombre, "
                        "fecha, motivo, activo) VALUES (?,?,?,?,?,?,?,1)",
                        (ced, modulo, int(nivel_nuevo), otorgante.get("cedula"), otorgante.get("nombre"), ahora_txt(), motivo))
        registrar_auditoria(con, otorgante, "PERMISOS", "permisos_usuario", ced, "PERMISO", modulo,
                            R.NIVEL_NOMBRE.get(anterior, "Por rol") if anterior is not None else "Por rol",
                            R.NIVEL_NOMBRE.get(nivel_nuevo, "Por rol") if nivel_nuevo is not None else "Por rol", motivo)
    return True, f"Permiso '{R.MODULOS_PERMISO[modulo]}' actualizado para {dest['nombre']}."


def equipo_de(usuario: dict, incluir_propio=False) -> pd.DataFrame:
    """Personas que un usuario puede gestionar: Gerencia/maestro = todos; director = su área (sin Gerencia ni
    otros directores)."""
    u = usuario if usuario.get("permisos") is not None else enriquecer_usuario(usuario)
    df = df_usuarios()
    if df.empty:
        return df
    if u.get("es_maestro"):
        out = df
    elif u.get("director"):
        out = df[(df["area"].fillna("") == R.texto(u.get("area"))) & (df["rol"] != "GERENCIA") &
                 ((df["es_director"].fillna(0).astype(int) == 0) | (df["cedula"] == u.get("cedula")))]
    else:
        out = df[df["cedula"] == u.get("cedula")]
    if not incluir_propio:
        out = out[out["cedula"] != u.get("cedula")]
    return out.reset_index(drop=True)


def matriz_permisos(cedulas: list[str]) -> pd.DataFrame:
    """Filas = usuarios, columnas = módulos con el nivel explícito asignado (None = por rol) y el efectivo."""
    filas = []
    for ced in cedulas:
        u = _fila_unica("SELECT * FROM usuarios WHERE cedula=?", (ced,))
        if not u:
            continue
        exp = permisos_explicitos(ced)
        efec = R.permisos_completos(u["rol"], R.a_int(u.get("es_director"), 0), u.get("area"), exp)
        filas.append({"cedula": ced, "nombre": u["nombre"], "rol": u["rol"], "area": u.get("area"),
                      **{f"exp_{m}": exp.get(m) for m in R.MODULOS_PERMISO}, **{f"efe_{m}": efec[m] for m in R.MODULOS_PERMISO}})
    return pd.DataFrame(filas)


def obtener_usuario(cedula) -> dict | None:
    """Datos de una persona por su cédula."""
    return _usuario_publico(_fila_unica("SELECT * FROM usuarios WHERE cedula=?", (R.solo_digitos(cedula),)))


def refrescar_usuario(u: dict) -> dict | None:
    """Datos y permisos actuales de la sesión (el maestro sigue vigente solo mientras esté en los secretos)."""
    if u.get("maestro"):
        return enriquecer_usuario(usuario_maestro()) if maestro_configurado() and u.get("cedula") == maestro_cedula() else None
    return enriquecer_usuario(obtener_usuario(u.get("cedula")))


def autenticar(cedula, clave) -> tuple[dict | None, str]:
    """Revisa cédula y contraseña. Devuelve (persona, mensaje de error)."""
    ced = R.solo_digitos(cedula)
    generico = "Cédula o contraseña incorrectas."
    if not ced or not clave or len(str(clave)) > 256:
        return None, generico
    if maestro_configurado() and ced == maestro_cedula():
        um, msg = _intento_maestro(str(clave))
        if um:
            return um, "OK"
        if msg:
            return None, msg
        if not _fila_unica("SELECT 1 FROM usuarios WHERE cedula=?", (ced,)):
            return None, generico
    p = params_dict()
    max_int, bloqueo = int(p.get("max_intentos_login") or 5), int(p.get("bloqueo_minutos") or 15)
    u = _fila_unica("SELECT * FROM usuarios WHERE cedula=? AND con_acceso=1 AND eliminado=0", (ced,))
    if not u:
        verificar_password(str(clave), _hash_señuelo())  # tiempo constante: no revela si la cédula existe
        auditar({"cedula": ced, "nombre": "", "rol": ""}, "SEGURIDAD", "usuarios", ced, "LOGIN_FALLIDO", motivo="Cédula no registrada")
        return None, generico
    if u["bloqueado_hasta"] and u["bloqueado_hasta"] > ahora_txt():
        minutos = max(1, int((datetime.strptime(u["bloqueado_hasta"], "%Y-%m-%d %H:%M:%S") - ahora()).total_seconds() // 60) + 1)
        return None, f"Cuenta bloqueada temporalmente por intentos fallidos. Intente de nuevo en {minutos} minuto(s)."
    if not verificar_password(str(clave), u["password_hash"]):
        intentos = int(u["intentos_fallidos"] or 0) + 1
        hasta = (ahora() + timedelta(minutes=bloqueo)).strftime("%Y-%m-%d %H:%M:%S") if intentos >= max_int else None
        with conexion(True) as con:
            con.execute("UPDATE usuarios SET intentos_fallidos=?, bloqueado_hasta=? WHERE cedula=?",
                        (0 if hasta else intentos, hasta, ced))
            registrar_auditoria(con, _usuario_publico(u), "SEGURIDAD", "usuarios", ced, "LOGIN_FALLIDO",
                                motivo=f"Intento {intentos}" + (" · cuenta bloqueada" if hasta else ""))
        if hasta:
            return None, f"Demasiados intentos. La cuenta quedó bloqueada {bloqueo} minutos."
        return None, generico
    if not u["activo"]:
        auditar(_usuario_publico(u), "SEGURIDAD", "usuarios", ced, "LOGIN_FALLIDO", motivo="Cuenta inactiva")
        return None, "La cuenta está inactiva. Comuníquese con Gerencia."
    with conexion(True) as con:
        con.execute("UPDATE usuarios SET intentos_fallidos=0, bloqueado_hasta=NULL, ultimo_acceso=? WHERE cedula=?",
                    (ahora_txt(), ced))
        registrar_auditoria(con, _usuario_publico(u), "SEGURIDAD", "usuarios", ced, "LOGIN")
    # Re-hash transparente si las iteraciones cambiaron
    if not u["password_hash"].startswith(f"pbkdf2_sha256${PBKDF2_ITER}$"):
        with conexion(True) as con:
            con.execute("UPDATE usuarios SET password_hash=? WHERE cedula=?", (hash_password(str(clave)), ced))
    return enriquecer_usuario(obtener_usuario(ced)), "OK"


def areas_empresa() -> list[str]:
    """Áreas de la empresa, configurables por Gerencia."""
    v = get_param("areas_empresa")
    lista = [R.sin_tildes(R.texto(a)).upper() for a in (v if isinstance(v, list) else R.AREAS_BASE) if R.texto(a)]
    return list(dict.fromkeys(lista or R.AREAS_BASE))


def _limitar_alta_por_director(usuario: dict, rol: str, area: str | None, es_director) -> str | None:
    """Motivo por el que un director no puede crear o cambiar así a esa persona, o None."""
    u = usuario if usuario.get("permisos") is not None else enriquecer_usuario(usuario)
    if u.get("es_maestro"):
        return None
    if not u.get("director"):
        return "Solo Gerencia o un director de área puede crear o editar usuarios."
    if R.a_int(es_director, 0):
        return "Solo Gerencia puede nombrar directores."
    if rol == "GERENCIA":
        return "Solo Gerencia puede crear usuarios de Gerencia."
    if R.texto(area).upper() != R.texto(u.get("area")).upper():
        return "Un director solo puede gestionar personas de su propia área."
    permitido = {R.ROL_BASE_AREA.get(R.texto(u.get("area")).upper()), "COLABORADOR"} - {None}
    if rol not in permitido:
        return f"Para su área puede crear perfiles: {', '.join(sorted(permitido))}."
    return None


def limpiar_contacto(datos: dict) -> tuple[dict, str | None]:
    """Normaliza celular, WhatsApp y correo. Devuelve (datos limpios, error)."""
    out = {}
    for k in ("telefono", "whatsapp", "extension"):
        if k in datos:
            out[k] = R.solo_digitos(datos[k]) or None
    if "email" in datos:
        out["email"] = R.texto(datos["email"]) or None
        if out["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", out["email"]):
            return {}, "El correo no es válido."
    if out.get("whatsapp") and not RV.enlace_whatsapp(out["whatsapp"]):
        return {}, "El WhatsApp debe tener 10 números (ej. 300 123 4567)."
    return out, None


def crear_usuario(cedula, nombre, rol, usuario, cargo_vuelo=None, licencia=None, email=None, area=None, cargo=None,
                  es_director=0, jefe_cedula=None, telefono=None, whatsapp=None) -> tuple[bool, str, str | None]:
    """Crea una persona con acceso al sistema. Devuelve (ok, mensaje, clave temporal)."""
    ced = R.solo_digitos(cedula)
    contacto, err_c = limpiar_contacto({"telefono": telefono, "whatsapp": whatsapp, "email": email})
    if err_c:
        return False, err_c, None
    if not (5 <= len(ced) <= 12):
        return False, "La cédula debe tener entre 5 y 12 dígitos.", None
    if rol not in ROLES:
        return False, "Rol no válido.", None
    if not R.texto(nombre):
        return False, "Escriba el nombre completo.", None
    if maestro_configurado() and ced == maestro_cedula():
        return False, "Esa cédula está reservada para el usuario maestro.", None
    area = R.sin_tildes(R.texto(area)).upper() or R.AREA_POR_ROL.get(rol)
    err = _limitar_alta_por_director(usuario, rol, area, es_director)
    if err:
        return False, err, None
    previo = consulta("SELECT eliminado FROM usuarios WHERE cedula=?", (ced,))
    if previo:
        return False, ("Esa cédula está en la papelera: recupérela desde «Papelera»." if previo[0]["eliminado"]
                       else "Ya existe una persona con esa cédula."), None
    if not R.texto(jefe_cedula) and not (usuario.get("maestro") or usuario.get("rol") == "GERENCIA"):
        jefe_cedula = usuario.get("cedula")
    temporal = generar_clave_temporal()
    with conexion(True) as con:
        con.execute("INSERT INTO usuarios (cedula, nombre, rol, cargo_vuelo, licencia, email, password_hash, forzar_cambio_clave, "
                    "activo, creado_por_cedula, fecha_creacion, area, cargo, es_director, jefe_cedula, telefono, whatsapp) "
                    "VALUES (?,?,?,?,?,?,?,1,1,?,?,?,?,?,?,?,?)",
                    (ced, R.texto(nombre)[:120], rol, (cargo_vuelo or None), R.texto(licencia) or None, contacto["email"],
                     hash_password(temporal), usuario.get("cedula"), ahora_txt(), area, R.texto(cargo)[:120] or None,
                     1 if R.a_int(es_director, 0) else 0, R.solo_digitos(jefe_cedula) or None, contacto["telefono"], contacto["whatsapp"]))
        registrar_auditoria(con, usuario, "PERMISOS", "usuarios", ced, "CREAR", None, None,
                            {"cedula": ced, "nombre": nombre, "rol": rol, "area": area, "cargo": cargo,
                             "es_director": bool(R.a_int(es_director, 0)), "cargo_vuelo": cargo_vuelo}, "Alta de usuario")
    return True, "Usuario creado. Entregue la clave temporal por un canal seguro.", temporal


def crear_contacto(cedula, nombre, usuario, area=None, cargo=None, jefe_cedula=None, telefono=None, whatsapp=None, email=None) -> tuple[bool, str]:
    """Persona de la empresa que NO usa el sistema (sin clave ni ingreso): sirve para licencias, directorio y contacto.
    La crea un director, Gerencia o quien edita Licencias y cursos."""
    ced = R.solo_digitos(cedula)
    if not (nivel(usuario, "licencias") >= R.EDITAR or usuario.get("director") or usuario.get("es_maestro")):
        return False, "No tiene permiso para agregar personas."
    if not (5 <= len(ced) <= 12):
        return False, "La cédula debe tener entre 5 y 12 dígitos."
    if not R.texto(nombre):
        return False, "Escriba el nombre completo."
    if maestro_configurado() and ced == maestro_cedula():
        return False, "Esa cédula está reservada para el usuario maestro."
    contacto, err = limpiar_contacto({"telefono": telefono, "whatsapp": whatsapp, "email": email})
    if err:
        return False, err
    previo = consulta("SELECT eliminado FROM usuarios WHERE cedula=?", (ced,))
    if previo:
        return False, ("Esa cédula está en la papelera: recupérela desde «Papelera»." if previo[0]["eliminado"] else "Ya existe una persona con esa cédula.")
    d = {"cedula": ced, "nombre": R.texto(nombre)[:120], "rol": "COLABORADOR", "password_hash": "SIN-ACCESO", "forzar_cambio_clave": 1,
         "activo": 1, "con_acceso": 0, "creado_por_cedula": usuario.get("cedula"), "fecha_creacion": ahora_txt(),
         "area": R.sin_tildes(R.texto(area)).upper() or None, "cargo": R.texto(cargo)[:120] or None,
         "jefe_cedula": R.solo_digitos(jefe_cedula) or None, **contacto}
    with conexion(True) as con:
        con.execute(f"INSERT INTO usuarios ({','.join(d)}) VALUES ({','.join('?' * len(d))})", list(d.values()))
        registrar_auditoria(con, usuario, "PERMISOS", "usuarios", ced, "CREAR", None, None, {"cedula": ced, "nombre": d["nombre"]},
                            "Alta de persona sin acceso al sistema")
    return True, f"{d['nombre']} quedó en la base de personas (sin acceso al sistema)."


def dar_acceso(cedula, usuario, motivo) -> tuple[bool, str, str | None]:
    """Convierte un contacto en usuario del sistema: le genera su clave temporal."""
    p = _fila_unica("SELECT * FROM usuarios WHERE cedula=? AND eliminado=0", (R.solo_digitos(cedula),))
    if not p or p["con_acceso"]:
        return False, "Esa persona ya tiene acceso o no existe.", None
    err = _limitar_alta_por_director(usuario, p["rol"], p["area"], p["es_director"])
    if err:
        return False, err, None
    temporal = generar_clave_temporal()
    with conexion(True) as con:
        con.execute("UPDATE usuarios SET con_acceso=1, password_hash=?, forzar_cambio_clave=1, activo=1 WHERE cedula=?",
                    (hash_password(temporal), p["cedula"]))
        registrar_auditoria(con, usuario, "PERMISOS", "usuarios", p["cedula"], "EDITAR", "con_acceso", 0, 1, motivo)
    return True, f"{p['nombre']} ya puede ingresar.", temporal


CAMPOS_USUARIO = {"nombre", "rol", "cargo_vuelo", "licencia", "email", "activo", "area", "cargo", "es_director", "jefe_cedula",
                  "telefono", "whatsapp", "extension"}
# Lo que puede corregir quien maneja Licencias y cursos (nunca el rol, el acceso ni la dirección)
CAMPOS_CONTACTO = {"nombre", "cargo", "area", "email", "telefono", "whatsapp"}


def actualizar_usuario(cedula, cambios: dict, usuario, motivo) -> tuple[bool, str]:
    """Cambia datos de una persona respetando quién puede cambiar qué."""
    ced = R.solo_digitos(cedula)
    actual = _fila_unica("SELECT * FROM usuarios WHERE cedula=?", (ced,))
    if not actual:
        return False, "Usuario no encontrado."
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo del cambio."
    contacto, err = limpiar_contacto(cambios)
    if err:
        return False, err
    limpio = {}
    for k, v in {**cambios, **contacto}.items():
        if k not in CAMPOS_USUARIO:
            continue
        if k in ("activo", "es_director"):
            v = 1 if R.a_int(v, 0) or v is True else 0
        elif k == "area":
            v = R.sin_tildes(R.texto(v)).upper() or None
        elif k == "jefe_cedula":
            v = R.solo_digitos(v) or None
        elif k == "nombre":
            v = R.texto(v)[:120]
        elif k == "cargo_vuelo":
            v = R.texto(v).upper() or None
            if v not in (None, "PTL", "PCA"):
                return False, "El cargo de vuelo debe ser PTL o PCA."
        else:
            v = R.texto(v) or None
        if str(v if v is not None else "") != str(actual.get(k) if actual.get(k) is not None else ""):
            limpio[k] = v
    if not limpio:
        return True, "Sin cambios."
    if "nombre" in limpio and not limpio["nombre"]:
        return False, "El nombre no puede quedar vacío."
    if "rol" in limpio and limpio["rol"] not in ROLES:
        return False, "Rol no válido."
    final = {**actual, **limpio}
    u = usuario if usuario.get("permisos") is not None else enriquecer_usuario(usuario)
    por_licencias = set(limpio) <= CAMPOS_CONTACTO and nivel(u, "licencias") >= R.EDITAR and actual["rol"] != "GERENCIA"
    if not u.get("es_maestro") and not por_licencias:
        err = None
        if actual["rol"] == "GERENCIA" or R.a_int(actual.get("es_director"), 0):
            err = "Solo Gerencia puede editar a Gerencia o a otros directores."
        err = err or _limitar_alta_por_director(u, final["rol"], final.get("area"), final.get("es_director"))
        if R.texto(actual.get("area")).upper() != R.texto(u.get("area")).upper():
            err = err or "Un director solo puede gestionar personas de su propia área."
        if err:
            return False, err
    quita_gerencia = actual["rol"] == "GERENCIA" and (final["rol"] != "GERENCIA" or not R.a_int(final["activo"], 1))
    if quita_gerencia:
        n = consulta("SELECT COUNT(*) n FROM usuarios WHERE rol='GERENCIA' AND activo=1 AND cedula<>?", (ced,))[0]["n"]
        if n == 0:
            return False, "Debe existir al menos otro usuario de Gerencia activo."
    if ced == R.solo_digitos(usuario.get("cedula")) and ({"activo", "rol", "es_director", "area"} & set(limpio)):
        return False, "No puede cambiarse a sí mismo el rol, el área, la dirección ni desactivarse."
    with conexion(True) as con:
        for k, v in limpio.items():
            con.execute(f"UPDATE usuarios SET {k}=? WHERE cedula=?", (v, ced))
            registrar_auditoria(con, usuario, "PERMISOS", "usuarios", ced, "EDITAR", k, actual.get(k), v, motivo)
    return True, f"Usuario {final['nombre']} actualizado ({len(limpio)} campo(s))."


def resetear_clave(cedula, usuario, motivo) -> tuple[bool, str, str | None]:
    """Genera una clave temporal nueva. Solo Gerencia o el usuario maestro."""
    ced = R.solo_digitos(cedula)
    destino = _fila_unica("SELECT * FROM usuarios WHERE cedula=?", (ced,))
    if not destino:
        return False, "Usuario no encontrado.", None
    if not (usuario.get("maestro") or usuario.get("rol") == "GERENCIA"):
        return False, "Solo Gerencia o el usuario maestro puede resetear claves.", None
    if not destino["con_acceso"] or destino["eliminado"]:
        return False, "Esa persona no tiene acceso al sistema. Use «Dar acceso».", None
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo.", None
    temporal = generar_clave_temporal()
    with conexion(True) as con:
        con.execute("UPDATE usuarios SET password_hash=?, forzar_cambio_clave=1, intentos_fallidos=0, bloqueado_hasta=NULL "
                    "WHERE cedula=?", (hash_password(temporal), ced))
        registrar_auditoria(con, usuario, "SEGURIDAD", "usuarios", ced, "EDITAR", "password", "***", "*** (temporal)", motivo)
    return True, "Clave temporal generada.", temporal


def cambiar_clave(cedula, actual, nueva) -> tuple[bool, list[str]]:
    """La persona cambia su propia contraseña."""
    ced = R.solo_digitos(cedula)
    u = _fila_unica("SELECT * FROM usuarios WHERE cedula=?", (ced,))
    if not u or not verificar_password(str(actual or ""), u["password_hash"]):
        return False, ["La contraseña actual no es correcta."]
    if actual == nueva:
        return False, ["La nueva contraseña debe ser diferente de la actual."]
    errores = politica_clave(nueva, ced, u["nombre"])
    if errores:
        return False, errores
    with conexion(True) as con:
        con.execute("UPDATE usuarios SET password_hash=?, forzar_cambio_clave=0, fecha_cambio_clave=? WHERE cedula=?",
                    (hash_password(nueva), ahora_txt(), ced))
        registrar_auditoria(con, _usuario_publico(u), "SEGURIDAD", "usuarios", ced, "EDITAR", "password", "***", "***",
                            "Cambio de contraseña por el titular")
    return True, []


def df_usuarios() -> pd.DataFrame:
    """Todas las personas de la base (con y sin acceso), menos las que están en la papelera."""
    return df_sql("SELECT id, cedula, nombre, rol, area, cargo, es_director, jefe_cedula, cargo_vuelo, licencia, email, telefono, whatsapp, "
                  "activo, con_acceso, forzar_cambio_clave, ultimo_acceso, bloqueado_hasta, fecha_creacion FROM usuarios WHERE eliminado=0 "
                  "ORDER BY area, rol, nombre")


def mapa_categorias_pilotos() -> dict:
    """{cédula: PTL o PCA} para saber qué valor hora usar."""
    return {r["cedula"]: r["cargo_vuelo"] for r in consulta("SELECT cedula, cargo_vuelo FROM usuarios WHERE cargo_vuelo IS NOT NULL")}


def buscar_cedula_por_nombre_o_licencia(nombre=None, licencia=None) -> str | None:
    """Intenta asociar el tripulante del libro con un usuario (por licencia = cédula o por nombre)."""
    dig = R.solo_digitos(licencia)
    if len(dig) >= 6:
        r = consulta("SELECT cedula FROM usuarios WHERE cedula=? OR REPLACE(REPLACE(licencia,' ',''),'-','') LIKE ?",
                     (dig, f"%{dig}%"))
        if r:
            return r[0]["cedula"]
    if R.texto(nombre):
        clave = R.nombre_clave(nombre)
        for u in consulta("SELECT cedula, nombre FROM usuarios WHERE rol='PILOTO'"):
            if R.nombre_clave(u["nombre"]) == clave:
                return u["cedula"]
    return dig if len(dig) >= 6 else None


# ============================================================
# Flota, modelos y catálogos
# ============================================================
CAMPOS_MODELO = ["nombre", "sillas_ofrecidas", "carga_ofrecida_kg", "tipo_trafico_default", "uso_aeronave_default",
                 "tipo_combustible_default", "metodo_medicion_default", "reserva_combustible_lbs",
                 "factor_conversion_lbs_gal", "ciclo_inspeccion_horas", "mtow_kg", "peso_vacio_operativo_kg",
                 "tripulantes_cabina", "activo"]
CAMPOS_AERONAVE = ["modelo_codigo", "horas_totales", "ciclos_totales", "proxima_inspeccion_horas",
                   "proxima_inspeccion_ciclos", "base", "peso_vacio_kg", "activo", "notas", "uso_aeronave", "tipo_combustible",
                   "metodo_medicion"]


def df_modelos() -> pd.DataFrame:
    """Modelos de avión."""
    return df_sql("SELECT * FROM modelos_aeronave ORDER BY codigo")


def df_aeronaves() -> pd.DataFrame:
    """Aviones con su modelo."""
    return df_sql("SELECT a.*, m.nombre AS modelo_nombre FROM aeronaves a LEFT JOIN modelos_aeronave m "
                  "ON m.codigo=a.modelo_codigo ORDER BY a.matricula")


def modelos_dict() -> dict:
    """{código: modelo}."""
    return {r["codigo"]: r for r in consulta("SELECT * FROM modelos_aeronave")}


def aeronaves_dict() -> dict:
    """{matrícula: avión}."""
    return {r["matricula"]: r for r in consulta("SELECT * FROM aeronaves")}


def modelo_de_matricula(matricula) -> dict | None:
    """Modelo de un avión por su matrícula."""
    m = R.norm_matricula(matricula)
    r = consulta("SELECT m.* FROM aeronaves a JOIN modelos_aeronave m ON m.codigo=a.modelo_codigo WHERE a.matricula=?", (m,))
    return r[0] if r else None


def _limpiar_valor_flota(k, v):
    """Convierte un dato de avión o modelo a su tipo."""
    if R.es_vacio(v):
        return None
    if k in ("sillas_ofrecidas", "ciclos_totales", "proxima_inspeccion_ciclos", "activo", "tripulantes_cabina"):
        return R.a_int(v)
    if k in ("carga_ofrecida_kg", "reserva_combustible_lbs", "factor_conversion_lbs_gal", "ciclo_inspeccion_horas",
             "horas_totales", "proxima_inspeccion_horas", "mtow_kg", "peso_vacio_operativo_kg", "peso_vacio_kg"):
        return R.a_float(v)
    if k in ("tipo_trafico_default", "uso_aeronave_default", "tipo_combustible_default", "metodo_medicion_default",
             "modelo_codigo", "uso_aeronave", "tipo_combustible", "metodo_medicion"):
        return R.texto(v).upper().replace(" ", "")[:12] or None
    if k == "base":
        return R.norm_iata(v) or None
    return R.texto(v)[:200]


def guardar_modelo(datos: dict, usuario, motivo, modulo="GERENCIA") -> tuple[bool, str]:
    """Crea o cambia un modelo de avión."""
    codigo = re.sub(r"[^A-Z0-9]", "", R.texto(datos.get("codigo")).upper())[:10]
    if not codigo:
        return False, "Escriba el código del modelo (ej. JS41)."
    actual = _fila_unica("SELECT * FROM modelos_aeronave WHERE codigo=?", (codigo,))
    nuevos = {k: _limpiar_valor_flota(k, datos.get(k)) for k in CAMPOS_MODELO if k in datos}
    if "activo" in nuevos and nuevos["activo"] is None:
        nuevos["activo"] = 1
    with conexion(True) as con:
        if not actual:
            cols = ["codigo"] + list(nuevos)
            con.execute(f"INSERT INTO modelos_aeronave ({','.join(cols)}, actualizado_por, fecha_actualizacion) "
                        f"VALUES ({','.join('?' * len(cols))},?,?)", [codigo] + list(nuevos.values()) + [usuario.get("cedula"), ahora_txt()])
            registrar_auditoria(con, usuario, modulo, "modelos_aeronave", codigo, "PARAMETRO", None, None, nuevos, motivo or "Nuevo modelo")
            return True, f"Modelo {codigo} creado."
        cambios = {k: v for k, v in nuevos.items() if str(v) != str(actual.get(k))}
        for k, v in cambios.items():
            con.execute(f"UPDATE modelos_aeronave SET {k}=?, actualizado_por=?, fecha_actualizacion=? WHERE codigo=?",
                        (v, usuario.get("cedula"), ahora_txt(), codigo))
            registrar_auditoria(con, usuario, modulo, "modelos_aeronave", codigo, "PARAMETRO", k, actual.get(k), v, motivo)
    return True, f"Modelo {codigo} actualizado." if cambios else "Sin cambios."


def guardar_aeronave(datos: dict, usuario, motivo, modulo="GERENCIA") -> tuple[bool, str]:
    """Crea o cambia un avión."""
    mat = R.norm_matricula(datos.get("matricula"))
    if not re.fullmatch(r"HK-[A-Z0-9]{3,5}", mat or ""):
        return False, "Matrícula no válida (formato HK-1234)."
    nuevos = {k: _limpiar_valor_flota(k, datos.get(k)) for k in CAMPOS_AERONAVE if k in datos}
    if nuevos.get("modelo_codigo") and not consulta("SELECT 1 FROM modelos_aeronave WHERE codigo=?", (nuevos["modelo_codigo"],)):
        return False, f"El modelo {nuevos['modelo_codigo']} no existe. Créelo primero."
    actual = _fila_unica("SELECT * FROM aeronaves WHERE matricula=?", (mat,))
    with conexion(True) as con:
        if not actual:
            nuevos.setdefault("activo", 1)
            cols = ["matricula"] + list(nuevos)
            con.execute(f"INSERT INTO aeronaves ({','.join(cols)}, actualizado_por, fecha_actualizacion) "
                        f"VALUES ({','.join('?' * len(cols))},?,?)", [mat] + list(nuevos.values()) + [usuario.get("cedula"), ahora_txt()])
            registrar_auditoria(con, usuario, modulo, "aeronaves", mat, "PARAMETRO", None, None, nuevos, motivo or "Nueva aeronave")
            return True, f"Aeronave {mat} registrada."
        cambios = {k: v for k, v in nuevos.items() if str(v) != str(actual.get(k))}
        for k, v in cambios.items():
            con.execute(f"UPDATE aeronaves SET {k}=?, actualizado_por=?, fecha_actualizacion=? WHERE matricula=?",
                        (v, usuario.get("cedula"), ahora_txt(), mat))
            registrar_auditoria(con, usuario, modulo, "aeronaves", mat, "PARAMETRO", k, actual.get(k), v, motivo)
    return True, f"Aeronave {mat} actualizada." if cambios else "Sin cambios."


def _asegurar_aeronave(con, matricula, usuario, modelo=None):
    """Registra la matrícula si no existe (modelo en blanco si no se conoce): nunca bloquea la captura."""
    mat = R.norm_matricula(matricula)
    if not mat or con.execute("SELECT 1 FROM aeronaves WHERE matricula=?", (mat,)).fetchone():
        return
    if modelo and not con.execute("SELECT 1 FROM modelos_aeronave WHERE codigo=?", (modelo,)).fetchone():
        modelo = None
    con.execute("INSERT INTO aeronaves (matricula, modelo_codigo, activo, actualizado_por, fecha_actualizacion) "
                "VALUES (?,?,1,?,?)", (mat, modelo, usuario.get("cedula"), ahora_txt()))
    registrar_auditoria(con, usuario, "FLOTA", "aeronaves", mat, "CREAR", None, None, {"modelo_codigo": modelo},
                        "Matrícula detectada en un soporte")


def df_rutas(incluir_inactivas=False) -> pd.DataFrame:
    """Catálogo de vuelos."""
    q = "SELECT * FROM catalogo_rutas" + ("" if incluir_inactivas else " WHERE activo=1")
    df = df_sql(q)
    if not df.empty:
        df["_n"] = pd.to_numeric(df["numero_vuelo"], errors="coerce")
        df = df.sort_values(["_n", "numero_vuelo"]).drop(columns="_n")
    return df


def rutas_dict() -> dict:
    """{número de vuelo: datos del catálogo} vigentes."""
    return {r["numero_vuelo"]: r for r in consulta("SELECT * FROM catalogo_rutas WHERE activo=1")}


class CatalogoVuelos:
    """Catálogo de vuelos con vigencia: en(fecha) devuelve los vuelos tal como estaban ese día. Así, si el combustible
    estándar cambia en enero, los planos de diciembre conservan el valor de diciembre."""

    def __init__(self):
        self._filas: dict = {}
        for r in consulta("SELECT * FROM catalogo_rutas WHERE activo=1 OR vigente_hasta IS NOT NULL ORDER BY COALESCE(vigente_desde,''), id"):
            self._filas.setdefault(r["numero_vuelo"], []).append(r)

    def buscar(self, nro, fecha) -> dict | None:
        f = R.normalizar_valor("fecha", fecha) or "9999-12-31"
        filas = self._filas.get(R.solo_digitos(nro)) or []
        val = [r for r in filas if (r.get("vigente_desde") or "") <= f and (not r.get("vigente_hasta") or r["vigente_hasta"] >= f)]
        return val[-1] if val else None

    def en(self, fecha) -> dict:
        out = {n: self.buscar(n, fecha) for n in self._filas}
        return {n: r for n, r in out.items() if r}


CAMPOS_CATALOGO = ("numero_vuelo", "origen", "destino", "hora", "tipo_vuelo", "combustible_estandar")


def leer_catalogo_excel(contenido: bytes) -> list[dict]:
    """Lee un Excel con las columnas de la hoja BD (NUMERO DE VUELO, RUTA, ORIGEN, DESTINO, HORA, TIPO VLOS, FUEL).
    Devuelve las filas tal como vienen (sin corregir nada) para revisarlas antes de guardar."""
    wb = _abrir_libro(contenido)
    try:
        ws = wb["BD"] if "BD" in wb.sheetnames else wb.worksheets[0]
        crudo = [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()

    def clave(x):
        return re.sub(r"[^A-Z]", "", R.sin_tildes(R.texto(x)).upper())
    alias = {"numero_vuelo": ("NUMERODEVUELO", "NROVUELO", "VUELO", "NUMERO"), "ruta": ("RUTA",), "origen": ("ORIGEN",),
             "destino": ("DESTINO",), "hora": ("HORA",), "tipo_vuelo": ("TIPOVLOS", "TIPOVUELO", "TIPO"),
             "combustible_estandar": ("FUEL", "COMBUSTIBLE", "GALONES")}
    for i, fila in enumerate(crudo[:20]):
        enc = [clave(x) for x in fila]
        if any(e in alias["numero_vuelo"] for e in enc) and "RUTA" in enc:
            cols = {c: next((enc.index(a) for a in al if a in enc), None) for c, al in alias.items()}
            out = []
            for n, r in enumerate(crudo[i + 1:], i + 2):
                d = {c: (r[j] if j is not None and j < len(r) else None) for c, j in cols.items()}
                if not any(not R.es_vacio(v) for v in d.values()) or R.es_vacio(d["numero_vuelo"]):
                    continue
                out.append({**d, "_fila": n})
            return out
    raise ValueError("El Excel debe tener las columnas NUMERO DE VUELO, RUTA, ORIGEN, DESTINO, HORA, TIPO VLOS y FUEL.")


def revisar_catalogo(filas: list[dict]) -> pd.DataFrame:
    """Vista previa: cada fila queda NUEVA, CAMBIA, IGUAL o ERROR (con el motivo). No guarda nada."""
    actual = rutas_dict()
    vistos, out = set(), []
    for f in filas:
        err = []
        n = R.a_float(f.get("numero_vuelo"))
        nro = str(int(n)) if n is not None and float(n).is_integer() and n > 0 else None
        if not nro:
            err.append("el número de vuelo debe ser entero")
        elif nro in vistos:
            err.append("número de vuelo repetido en el archivo")
        vistos.add(nro)
        ro, rd = R.separar_ruta(f.get("ruta"))
        o, d = R.norm_iata(f.get("origen")) or ro, R.norm_iata(f.get("destino")) or rd
        if len(o) != 3 or len(d) != 3:
            err.append("origen y destino deben tener 3 letras")
        if R.texto(f.get("ruta")) and (ro, rd) != (o, d):
            err.append(f"la ruta {R.texto(f.get('ruta'))} no coincide con {o}-{d}")
        tipo = R.texto(f.get("tipo_vuelo")).upper()
        if tipo not in R.TIPOS_VUELO:
            err.append(f"tipo de vuelo '{tipo or 'vacío'}' (use R, A o C)")
        gal = R.a_float(f.get("combustible_estandar"))
        if (gal is None and not R.es_vacio(f.get("combustible_estandar"))) or (gal is not None and gal < 0):
            err.append("el combustible debe ser un número")
        nueva = {"numero_vuelo": nro, "origen": o, "destino": d, "hora": R.fmt_hora(R.parse_hora(f.get("hora"))) or None,
                 "tipo_vuelo": tipo, "combustible_estandar": gal}
        a = actual.get(nro)
        cambios = [c for c in CAMPOS_CATALOGO if a and str(a.get(c) if a.get(c) is not None else "") != str(nueva[c] if nueva[c] is not None else "")
                   and not (c == "combustible_estandar" and R.a_float(a.get(c)) == gal)]
        estado = "ERROR" if err else "NUEVA" if not a else "CAMBIA" if cambios else "IGUAL"
        out.append({"ESTADO": estado, "FILA": f.get("_fila"), **nueva, "DETALLE": "; ".join(err) or ", ".join(
            f"{c.replace('_', ' ')}: {a.get(c)} → {nueva[c]}" for c in cambios) or None})
    return pd.DataFrame(out)


def aplicar_catalogo(filas: list[dict], vigente_desde, usuario, motivo, modulo="OPERACIONES") -> tuple[int, int]:
    """Guarda filas ya revisadas. Los vuelos que cambian se reemplazan desde 'vigente_desde' y el valor anterior queda
    guardado para los planos de fechas anteriores. Devuelve (nuevos, cambiados)."""
    desde = R.normalizar_valor("fecha", vigente_desde) or hoy().replace(day=1).isoformat()
    nuevos = cambiados = 0
    with conexion(True) as con:
        for f in filas:
            datos = {c: f.get(c) for c in CAMPOS_CATALOGO}
            datos["combustible_estandar"] = R.a_float(datos["combustible_estandar"])
            a = _fila(con, "SELECT * FROM catalogo_rutas WHERE numero_vuelo=? AND activo=1", (datos["numero_vuelo"],))
            if a:
                _cerrar_vigencia(con, a, desde, usuario)
                cambiados += 1
            else:
                nuevos += 1
            _insertar_vuelo_catalogo(con, datos, desde if a else "2000-01-01", usuario, "EXCEL")
        registrar_auditoria(con, usuario, modulo, "catalogo_rutas", None, "PARAMETRO", None, None,
                            {"nuevos": nuevos, "cambiados": cambiados, "desde": desde}, motivo)
    return nuevos, cambiados


def _cerrar_vigencia(con, actual: dict, desde: str, usuario):
    """Cierra la versión vigente de un vuelo el día anterior a 'desde' (si nunca llegó a regir, simplemente la retira)."""
    hasta = (R.parse_fecha(desde) - timedelta(days=1)).isoformat()
    vale = hasta >= (actual.get("vigente_desde") or "")
    con.execute("UPDATE catalogo_rutas SET activo=0, vigente_hasta=?, actualizado_por_cedula=?, fecha_actualizacion=? WHERE id=?",
                (hasta if vale else None, usuario.get("cedula"), ahora_txt(), actual["id"]))


def _insertar_vuelo_catalogo(con, d: dict, desde: str, usuario, fuente) -> int:
    """Agrega una versión de un vuelo al catálogo, con su fecha de inicio."""
    ruta = f"{d['origen']}-{d['destino']}" if d.get("origen") and d.get("destino") else None
    return con.execute("INSERT INTO catalogo_rutas (numero_vuelo, ruta, origen, destino, hora, tipo_vuelo, combustible_estandar, activo, "
                       "fuente, vigente_desde, creado_por_cedula, creado_por_nombre, fecha_creacion, hash_integridad) "
                       "VALUES (?,?,?,?,?,?,?,1,?,?,?,?,?,?)",
                       (d["numero_vuelo"], ruta, d.get("origen"), d.get("destino"), d.get("hora"), d.get("tipo_vuelo"),
                        d.get("combustible_estandar"), fuente, desde, usuario.get("cedula"), usuario.get("nombre"), ahora_txt(),
                        R.huella({k: d.get(k) for k in CAMPOS_CATALOGO}))).lastrowid


def guardar_ruta(datos: dict, usuario, motivo, modulo="GERENCIA") -> tuple[bool, str]:
    """Crea o cambia un vuelo del catálogo sin alterar los meses anteriores."""
    nro = R.solo_digitos(datos.get("numero_vuelo"))
    if not nro:
        return False, "Escriba el número de vuelo."
    o, d = R.norm_iata(datos.get("origen")), R.norm_iata(datos.get("destino"))
    if (not o or not d) and R.texto(datos.get("ruta")):
        o, d = R.separar_ruta(datos.get("ruta"))
    tipo = R.texto(datos.get("tipo_vuelo")).upper()[:1] or None
    if tipo and tipo not in R.TIPOS_VUELO:
        return False, "Tipo de vuelo debe ser R, A o C."
    hora = R.parse_hora(datos.get("hora"))
    nuevos = {"ruta": f"{o}-{d}" if o and d else R.texto(datos.get("ruta")) or None, "origen": o or None,
              "destino": d or None, "hora": R.fmt_hora(hora) or None, "tipo_vuelo": tipo,
              "combustible_estandar": R.a_float(datos.get("combustible_estandar"))}
    actual = _fila_unica("SELECT * FROM catalogo_rutas WHERE numero_vuelo=? AND activo=1", (nro,))
    with conexion(True) as con:
        if not actual:
            con.execute("INSERT INTO catalogo_rutas (numero_vuelo, ruta, origen, destino, hora, tipo_vuelo, combustible_estandar, "
                        "activo, fuente, actualizado_por, fecha_actualizacion) VALUES (?,?,?,?,?,?,?,1,?,?,?)",
                        (nro, nuevos["ruta"], nuevos["origen"], nuevos["destino"], nuevos["hora"], nuevos["tipo_vuelo"],
                         nuevos["combustible_estandar"], "MANUAL", usuario.get("cedula"), ahora_txt()))
            registrar_auditoria(con, usuario, modulo, "catalogo_rutas", nro, "PARAMETRO", None, None, nuevos, motivo or "Nueva ruta")
            return True, f"Vuelo {nro} agregado al catálogo."
        for k, v in nuevos.items():
            if str(v) != str(actual.get(k)):
                con.execute(f"UPDATE catalogo_rutas SET {k}=?, actualizado_por=?, fecha_actualizacion=? WHERE id=?",
                            (v, usuario.get("cedula"), ahora_txt(), actual["id"]))
                registrar_auditoria(con, usuario, modulo, "catalogo_rutas", nro, "PARAMETRO", k, actual.get(k), v, motivo)
    return True, f"Vuelo {nro} actualizado."


def desactivar_ruta(numero_vuelo, usuario, motivo) -> tuple[bool, str]:
    """Quita un vuelo del catálogo."""
    nro = R.solo_digitos(numero_vuelo)
    with conexion(True) as con:
        n = con.execute("UPDATE catalogo_rutas SET activo=0, actualizado_por=?, fecha_actualizacion=? WHERE numero_vuelo=? AND activo=1",
                        (usuario.get("cedula"), ahora_txt(), nro)).rowcount
        if n:
            registrar_auditoria(con, usuario, "GERENCIA", "catalogo_rutas", nro, "ELIMINAR", "activo", 1, 0, motivo)
    return (True, f"Vuelo {nro} desactivado.") if n else (False, "No se encontró el vuelo activo.")


def df_rutas_charter() -> pd.DataFrame:
    """Rutas chárter frecuentes."""
    return df_sql("SELECT * FROM rutas_charter WHERE activo=1 ORDER BY origen, destino")


def rutas_charter_dict() -> dict:
    """{(origen, destino, modelo): galones}."""
    out = {}
    for r in consulta("SELECT * FROM rutas_charter WHERE activo=1"):
        out[(r["origen"], r["destino"], r["modelo_codigo"] or "")] = r
    return out


def guardar_ruta_charter(origen, destino, galones, modelo, usuario, motivo, modulo="OPERACIONES") -> tuple[bool, str]:
    """Guarda los galones de una ruta chárter."""
    o, d = R.norm_iata(origen), R.norm_iata(destino)
    g = R.a_float(galones)
    if not o or not d:
        return False, "Indique origen y destino."
    if g is None or g <= 0:
        return False, "Indique los galones estándar de la ruta."
    modelo = R.texto(modelo).upper() or None
    with conexion(True) as con:
        prev = con.execute("SELECT id, combustible_galones FROM rutas_charter WHERE origen=? AND destino=? "
                           "AND COALESCE(modelo_codigo,'')=? AND activo=1", (o, d, modelo or "")).fetchone()
        if prev:
            con.execute("UPDATE rutas_charter SET combustible_galones=?, actualizado_por=?, fecha_actualizacion=? WHERE id=?",
                        (g, usuario.get("cedula"), ahora_txt(), prev[0]))
            registrar_auditoria(con, usuario, modulo, "rutas_charter", prev[0], "PARAMETRO", "combustible_galones", prev[1], g, motivo)
        else:
            cur = con.execute("INSERT INTO rutas_charter (origen, destino, modelo_codigo, combustible_galones, activo, "
                              "actualizado_por, fecha_actualizacion) VALUES (?,?,?,?,1,?,?)",
                              (o, d, modelo, g, usuario.get("cedula"), ahora_txt()))
            registrar_auditoria(con, usuario, modulo, "rutas_charter", cur.lastrowid, "PARAMETRO", None, None,
                                {"origen": o, "destino": d, "galones": g, "modelo": modelo}, motivo)
    return True, f"Ruta chárter {o}-{d} guardada."


# ============================================================
# Importadores (NOVIEMBRE.xlsx y base v2)
# ============================================================
def _abrir_libro(fuente, data_only=True):
    """Abre un Excel desde una ruta o desde sus bytes."""
    import openpyxl
    if isinstance(fuente, (bytes, bytearray)):
        return openpyxl.load_workbook(io.BytesIO(fuente), data_only=data_only, read_only=True)
    return openpyxl.load_workbook(fuente, data_only=data_only, read_only=True)


def _leer_bd(wb) -> list[dict]:
    """Lee la hoja BD de la plantilla."""
    if "BD" not in wb.sheetnames:
        return []
    ws, filas = wb["BD"], []
    for r in ws.iter_rows(min_row=3, values_only=True):
        if len(r) < 8:
            continue
        nro, ruta, o, d, hora, tipo, fuel = r[1], r[2], r[3], r[4], r[5], r[6], r[7]
        nro = R.solo_digitos(nro)
        if not nro:
            continue
        o2, d2 = R.separar_ruta(ruta)
        o = R.norm_iata(o) if isinstance(o, str) and not str(o).startswith("=") else o2
        d = R.norm_iata(d) if isinstance(d, str) and not str(d).startswith("=") else d2
        tipo = R.texto(tipo).upper()[:1] or None
        filas.append({"numero_vuelo": nro, "ruta": R.texto(ruta) or (f"{o}-{d}" if o and d else None),
                      "origen": o or o2 or None, "destino": d or d2 or None, "hora": R.fmt_hora(R.parse_hora(hora)) or None,
                      "tipo_vuelo": tipo if tipo in R.TIPOS_VUELO else None,
                      "combustible_estandar": R.a_float(fuel) if not str(fuel or "").startswith("=") else None})
    return filas


def importar_catalogo_bd(fuente, usuario, reemplazar=False) -> int:
    """Importa la hoja BD (NUMERO DE VUELO, RUTA, ORIGEN, DESTINO, HORA, TIPO VLOS, FUEL)."""
    wb = _abrir_libro(fuente)
    try:
        filas = _leer_bd(wb)
    finally:
        wb.close()
    n = 0
    with conexion(True) as con:
        for f in filas:
            existe = con.execute("SELECT id FROM catalogo_rutas WHERE numero_vuelo=? AND activo=1", (f["numero_vuelo"],)).fetchone()
            if existe and not reemplazar:
                continue
            if existe:
                con.execute("UPDATE catalogo_rutas SET activo=0 WHERE id=?", (existe[0],))
            con.execute("INSERT INTO catalogo_rutas (numero_vuelo, ruta, origen, destino, hora, tipo_vuelo, combustible_estandar, "
                        "activo, fuente, actualizado_por, fecha_actualizacion) VALUES (?,?,?,?,?,?,?,1,?,?,?)",
                        (f["numero_vuelo"], f["ruta"], f["origen"], f["destino"], f["hora"], f["tipo_vuelo"],
                         f["combustible_estandar"], "NOVIEMBRE.xlsx · BD", usuario.get("cedula"), ahora_txt()))
            n += 1
        registrar_auditoria(con, usuario, "PARAMETROS", "catalogo_rutas", None, "PARAMETRO", None, None,
                            {"filas_importadas": n}, "Importación hoja BD (catálogo de vuelos y rutas)")
    return n


def importar_flota_desde_mes(fuente, usuario) -> int:
    """Registra las matrículas que aparecen en la hoja MES con su tipo de equipo (sin sobrescribir)."""
    wb = _abrir_libro(fuente)
    pares = {}
    try:
        if "MES" not in wb.sheetnames:
            return 0
        for r in wb["MES"].iter_rows(min_row=6, values_only=True):
            if len(r) < 10 or R.es_vacio(r[4]):
                continue
            mat, eq = R.norm_matricula(r[8]), R.texto(r[9]).upper()
            if mat and not str(r[8]).startswith("="):
                pares.setdefault(mat, eq or None)
    finally:
        wb.close()
    n = 0
    with conexion(True) as con:
        for mat, eq in pares.items():
            if con.execute("SELECT 1 FROM aeronaves WHERE matricula=?", (mat,)).fetchone():
                continue
            if eq and not con.execute("SELECT 1 FROM modelos_aeronave WHERE codigo=?", (eq,)).fetchone():
                con.execute("INSERT INTO modelos_aeronave (codigo, nombre, activo, actualizado_por, fecha_actualizacion) "
                            "VALUES (?,?,1,?,?)", (eq, eq, usuario.get("cedula"), ahora_txt()))
            con.execute("INSERT INTO aeronaves (matricula, modelo_codigo, activo, actualizado_por, fecha_actualizacion) "
                        "VALUES (?,?,1,?,?)", (mat, eq, usuario.get("cedula"), ahora_txt()))
            n += 1
        if n:
            registrar_auditoria(con, usuario, "PARAMETROS", "aeronaves", None, "PARAMETRO", None, None,
                                {"matriculas": sorted(pares)}, "Flota detectada en la hoja MES")
    return n


def importar_mes_plano(fuente, usuario) -> dict:
    """Importa filas reales de la hoja MES (MO-A3-013) al archivo plano como histórico (fuente IMPORTADO).
    Resuelve las fórmulas XLOOKUP con la hoja BD cuando el valor calculado no está en caché. Sin duplicados."""
    wb = _abrir_libro(fuente, data_only=True)
    try:
        bd = {f["numero_vuelo"]: f for f in _leer_bd(wb)}
        if "MES" not in wb.sheetnames:
            return {"insertadas": 0, "duplicadas": 0, "omitidas": 0, "mensaje": "El archivo no tiene hoja MES."}
        filas = [r for r in wb["MES"].iter_rows(min_row=6, values_only=True) if len(r) >= 27 and not R.es_vacio(r[4])]
    finally:
        wb.close()
    p = params_dict()
    ins = dup = omit = 0
    with conexion(True) as con:
        existentes = {(r[0], r[1], r[2], r[3], r[4]) for r in con.execute(
            "SELECT fecha_utc, hora_utc, matricula, origen, destino FROM operaciones_plano WHERE eliminado=0").fetchall()}
        for r in filas:
            v = list(r[:27])
            v = [None if isinstance(x, str) and x.startswith("=") else x for x in v]
            nro = R.solo_digitos(v[10])
            ref = bd.get(nro, {})
            fila = {
                "tip": R.texto(v[0]) or R.texto(p.get("plano_tip"), "TE"), "sigla": R.texto(v[2]) or R.texto(p.get("plano_sigla"), "3CA"),
                "fecha_utc": R.fecha_ddmmaaaa(str(v[4]).strip().zfill(8)) if v[4] is not None else None,
                "hora_utc": R.normalizar_valor("plano_hora", str(v[5]).zfill(4) if v[5] is not None else None),
                "origen": R.norm_iata(v[6]) or ref.get("origen"), "destino": R.norm_iata(v[7]) or ref.get("destino"),
                "matricula": R.matricula_compacta(v[8]) or None, "tipo_equipo": R.texto(v[9]).upper() or None,
                "nro_vuelo": nro or None, "sillas_ofrecidas": R.a_int(v[11]), "carga_ofrecida": R.a_float(v[12]),
                "pax_bordo": R.a_int(v[13]), "carga_bordo": R.a_float(v[14]), "correo_bordo": R.a_float(v[15]),
                "pax_transito": R.a_int(v[16]), "carga_transito": R.a_float(v[17]),
                "horas_bloque": R.normalizar_valor("plano_hhmm", str(v[18]).zfill(4) if v[18] is not None else None),
                "tipo_vuelo": (R.texto(v[19]).upper() or ref.get("tipo_vuelo") or None),
                "tipo_trafico": R.texto(v[20]).upper() or None, "uso_aeronave": R.texto(v[21]).upper() or None,
                "tipo_combustible": R.texto(v[22]).upper() or None, "metodo_medicion": R.texto(v[23]).upper() or None,
                "combustible_consumido": R.a_float(v[24], ref.get("combustible_estandar")),
                "horas_vuelo": R.normalizar_valor("plano_hhmm", str(v[25]).zfill(4) if v[25] is not None else None),
                "carga_real": R.a_float(v[26]),
            }
            if not fila["fecha_utc"] or not fila["matricula"]:
                omit += 1
                continue
            fila["fecha_mmaaaa"] = R.normalizar_valor("mmaaaa", v[3]) if v[3] else None
            clave = (fila["fecha_utc"], fila["hora_utc"], fila["matricula"], fila["origen"], fila["destino"])
            if clave in existentes:
                dup += 1
                continue
            existentes.add(clave)
            f_local, h_local = R.desde_utc(fila["fecha_utc"], fila["hora_utc"], p.get("offset_utc_horas") or 5)
            if not fila["fecha_mmaaaa"] and f_local:
                fila["fecha_mmaaaa"] = f_local.strftime("%m%Y")
            nro_plano, charter = R.normalizar_nro_vuelo(fila["nro_vuelo"], fila["matricula"])
            meta = {"fuente": "IMPORTADO", "fecha_local": f_local.isoformat() if f_local else None, "hora_local_min": h_local,
                    "es_charter": 1 if (charter or fila["tipo_vuelo"] == "C") else 0,
                    "campos_manuales": json.dumps([c for c in R.PLANO_CLAVES if c != "nro"]),
                    "pendientes": json.dumps(R.pendientes_fila(fila)), "notas": "Importado de plantilla MO-A3-013",
                    "origen_carga": "IMPORTACION", "creado_por_cedula": usuario.get("cedula"),
                    "creado_por_nombre": usuario.get("nombre"), "creado_por_rol": usuario.get("rol"),
                    "fecha_creacion": ahora_txt(), "validado_por_cedula": usuario.get("cedula"), "fecha_validacion": ahora_txt()}
            datos = {k: fila.get(k) for k in CAMPOS["operaciones_plano"]}
            meta["hash_integridad"] = R.huella(datos)
            cols = list(datos) + list(meta)
            con.execute(f"INSERT INTO operaciones_plano ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        list(datos.values()) + list(meta.values()))
            _asegurar_aeronave(con, fila["matricula"], usuario, fila["tipo_equipo"])
            ins += 1
        registrar_auditoria(con, usuario, "OPERACIONES", "operaciones_plano", None, "CREAR", None, None,
                            {"insertadas": ins, "duplicadas": dup, "omitidas": omit}, "Importación histórica hoja MES (MO-A3-013)")
    return {"insertadas": ins, "duplicadas": dup, "omitidas": omit,
            "mensaje": f"{ins} vuelos importados · {dup} ya existían · {omit} filas sin fecha/matrícula."}


def importar_legacy_v2() -> int:
    """Migra una sola vez los recibos de la versión 2 (moon_fuel.db, tabla registros) sin perder imágenes."""
    if get_meta("legacy_v2_importado"):
        return 0
    origen = next((p for p in (DATA_DIR / "moon_fuel.db", BASE_DIR / "moon_fuel.db") if p.is_file()), None)
    if not origen:
        return 0
    src = sqlite3.connect(f"file:{origen}?mode=ro", uri=True)
    try:
        if not src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='registros'").fetchone():
            return 0
        filas = _filas(src, "SELECT * FROM registros ORDER BY id")
    finally:
        src.close()
    n = 0
    with conexion(True) as con:
        for f in filas:
            doc_id = None
            nombre_img = R.texto(f.get("imagen"))
            for base in (origen.parent / "imagenes_tiquetes", DATA_DIR / "imagenes_tiquetes"):
                p = base / nombre_img if nombre_img else None
                if p and p.is_file():
                    sha = hashlib.sha256(p.read_bytes()).hexdigest()
                    if not con.execute("SELECT 1 FROM documentos WHERE sha256=? AND eliminado=0", (sha,)).fetchone():
                        try:
                            rel = p.resolve().relative_to(DATA_DIR)
                        except ValueError:
                            destino = EVIDENCIAS_DIR / "migracion_v2" / p.name
                            destino.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(p, destino)
                            rel = destino.relative_to(DATA_DIR)
                        cur = con.execute("INSERT INTO documentos (tipo, fecha_doc, matricula, ruta_archivo, sha256, origen_carga, "
                                          "creado_por_cedula, creado_por_rol, fecha_creacion) VALUES ('COMB',?,?,?,?,?,?,?,?)",
                                          (R.normalizar_valor("fecha", f.get("fecha_consumo")), R.norm_matricula(f.get("matricula")),
                                           str(rel).replace("\\", "/"), sha, "MIGRACION_V2", "SISTEMA", "SISTEMA", ahora_txt()))
                        doc_id = cur.lastrowid
                    break
            datos = {"recibo": R.texto(f.get("recibo")) or None, "numero_boleto": None,
                     "fecha_consumo": R.normalizar_valor("fecha", f.get("fecha_consumo")), "hora_min": None,
                     "estacion": None, "matricula": R.norm_matricula(f.get("matricula")) or None,
                     "producto": R.norm_producto(f.get("producto")), "destino": None, "numero_vuelo": None,
                     "galones": R.a_float(f.get("consumo_gal")), "valor_unit": R.a_float(f.get("valor_unit")) or None,
                     "valor_total": R.a_float(f.get("valor_total")) or None, "piloto_nombre": R.texto(f.get("piloto")) or None,
                     "piloto_cedula": None, "observacion": R.texto(f.get("observacion")) or "Migrado de la versión 2"}
            meta = {"documento_id": doc_id, "origen_carga": "MIGRACION_V2", "creado_por_cedula": "SISTEMA",
                    "creado_por_nombre": "Migración v2", "creado_por_rol": "SISTEMA",
                    "fecha_creacion": R.texto(f.get("fecha_registro")) or ahora_txt(), "hash_integridad": R.huella(datos)}
            cols = list(datos) + list(meta)
            cur = con.execute(f"INSERT INTO combustible_tiquetes ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                              list(datos.values()) + list(meta.values()))
            _asegurar_aeronave(con, datos["matricula"], SISTEMA)
            n += 1
        registrar_auditoria(con, SISTEMA, "MIGRACION", "combustible_tiquetes", None, "CREAR", None, None,
                            {"tiquetes_migrados": n, "origen": origen.name}, "Migración automática desde la versión 2")
        con.execute("INSERT OR REPLACE INTO meta VALUES ('legacy_v2_importado', ?)", (ahora_txt(),))
    return n


# ============================================================
# Documentos (evidencias) y capturas
# ============================================================
def siguiente_seq(tipo, fecha, matricula) -> int:
    """Número consecutivo del documento en el día, para nombrar el archivo."""
    r = consulta("SELECT COALESCE(MAX(seq_dia), 0) n FROM documentos WHERE tipo=? AND fecha_doc=? AND matricula=?",
                 (tipo, R.normalizar_valor("fecha", fecha), R.norm_matricula(matricula)))
    return int(r[0]["n"]) + 1


def documento_por_hash(sha) -> dict | None:
    """Documento ya guardado con la misma huella (para no repetirlo)."""
    return _fila_unica("SELECT * FROM documentos WHERE sha256=? AND eliminado=0", (sha,))


def obtener_documento(doc_id) -> dict | None:
    """Datos de un documento por su id."""
    if R.es_vacio(doc_id):
        return None
    return _fila_unica("SELECT * FROM documentos WHERE id=?", (int(doc_id),))


def documento_por_origen(sha_origen) -> dict | None:
    """Documento ya registrado que salió del mismo archivo y la misma página (aunque el archivo tenga otro nombre)."""
    return _fila_unica("SELECT * FROM documentos WHERE sha_origen=? AND eliminado=0", (sha_origen,))


def _insertar_documento(con, doc: dict, usuario, origen_carga) -> int:
    """Guarda la referencia de una foto o PDF y devuelve su id."""
    datos = {"tipo": doc["tipo"], "fecha_doc": R.normalizar_valor("fecha", doc.get("fecha_doc")), "hora_min": doc.get("hora_min"),
             "matricula": R.norm_matricula(doc.get("matricula")), "seq_dia": doc.get("seq_dia"),
             "es_charter": 1 if doc.get("es_charter") else 0, "ruta_archivo": doc["ruta_archivo"], "sha256": doc["sha256"],
             "ancho": doc.get("ancho"), "alto": doc.get("alto"), "nitidez": doc.get("nitidez"), "origen_carga": origen_carga,
             "creado_por_cedula": usuario.get("cedula"), "creado_por_nombre": usuario.get("nombre"),
             "creado_por_rol": usuario.get("rol"), "fecha_creacion": ahora_txt(), "extraccion_ia": _json(doc.get("extraccion_ia")),
             "campos_dudosos": _json(doc.get("campos_dudosos")), "paginas": doc.get("paginas"), "pagina": doc.get("pagina"),
             "sha_origen": doc.get("sha_origen"), "nombre_original": R.texto(doc.get("nombre_original"))[:200] or None}
    cur = con.execute(f"INSERT INTO documentos ({','.join(datos)}) VALUES ({','.join('?' * len(datos))})", list(datos.values()))
    registrar_auditoria(con, usuario, origen_carga, "documentos", cur.lastrowid, "CREAR", None, None,
                        {"tipo": doc["tipo"], "archivo": doc["ruta_archivo"], "sha256": doc["sha256"]}, "Documento guardado")
    return cur.lastrowid


def adjuntar_documento(tabla: str, registro_id: int, doc: dict, usuario, origen_carga) -> tuple[bool, str]:
    """Agrega el soporte (foto o PDF) a un registro que se llenó a mano sin documento."""
    if tabla not in ("combustible_tiquetes", "libros_vuelo", "fichas_vuelo"):
        return False, "Tabla no válida."
    with conexion(True) as con:
        r = con.execute(f"SELECT documento_id FROM {tabla} WHERE id=? AND eliminado=0", (int(registro_id),)).fetchone()
        if not r:
            return False, "Registro no encontrado."
        if r[0]:
            return False, "Ese registro ya tiene documento."
        did = _insertar_documento(con, doc, usuario, origen_carga)
        con.execute(f"UPDATE {tabla} SET documento_id=? WHERE id=?", (did, int(registro_id)))
    return True, "Documento adjuntado."


def registros_sin_documento(cedula=None) -> pd.DataFrame:
    """Registros llenados a mano que todavía no tienen foto o PDF de respaldo."""
    f = " AND creado_por_cedula=?" if cedula else ""
    p = (str(cedula),) if cedula else ()
    return df_sql("SELECT 'combustible_tiquetes' tabla, 'COMB' tipo, id, fecha_consumo fecha, matricula, recibo numero FROM combustible_tiquetes "
                  f"WHERE eliminado=0 AND documento_id IS NULL AND origen_carga NOT LIKE 'MIGRA%'{f} UNION ALL "
                  f"SELECT 'libros_vuelo','LV', id, fecha, matricula, numero_libro FROM libros_vuelo WHERE eliminado=0 AND documento_id IS NULL{f} UNION ALL "
                  f"SELECT 'fichas_vuelo','FV', id, fecha, matricula, numero_vuelo FROM fichas_vuelo WHERE eliminado=0 AND documento_id IS NULL{f} "
                  "ORDER BY fecha DESC", p * 3)


def origen_campos(ia: dict | None, final: dict) -> str:
    """De dónde salió cada dato: IA (tal cual lo leyó), IA corregida o manual. Se guarda como JSON {campo: origen}."""
    def igual(a, b):
        fa, fb = R.a_float(a), R.a_float(b)
        return R.texto(a) == R.texto(b) or (fa is not None and fb is not None and abs(fa - fb) < 1e-6)
    out = {}
    for k, v in final.items():
        if k.startswith("_") or R.es_vacio(v):
            continue
        leido = (ia or {}).get(k)
        out[k] = "manual" if R.es_vacio(leido) else ("IA" if igual(leido, v.isoformat() if hasattr(v, "isoformat") else v) else "IA corregida")
    return json.dumps(out, ensure_ascii=False)


def registrar_lectura(tipo, metodo, exito, modelo=None):
    """Cuenta las lecturas por tipo de documento y método (TEXTO = sin IA y sin costo · IA)."""
    with conexion(True) as con:
        con.execute("INSERT INTO lecturas_documento (fecha, tipo, metodo, exito, modelo) VALUES (?,?,?,?,?)",
                    (ahora_txt(), tipo, metodo, 1 if exito else 0, modelo))


def registrar_uso_ia(usuario: dict | None, tipo: str, exito=True) -> None:
    """Suma un uso de la IA (DOCUMENTO, PREGUNTA o REVISION) para el panel de Gerencia. No guarda preguntas ni documentos."""
    u = usuario or {}
    with conexion(True) as con:
        con.execute("INSERT INTO ia_uso (fecha, cedula, nombre, area, tipo, exito) VALUES (?,?,?,?,?,?)",
                    (ahora_txt(), u.get("cedula"), u.get("nombre"), R.texto(u.get("area")) or None, tipo, 1 if exito else 0))


def acierto_ia(desde=None, hasta=None) -> pd.DataFrame:
    """Qué tanto acierta la lectura automática por campo: % de datos que quedaron tal como se leyeron."""
    d, h = _rango(desde, hasta)
    cont: dict = {}
    for etq, q in (("Recibo de combustible", "SELECT origen_campos o FROM combustible_tiquetes WHERE eliminado=0 AND origen_campos IS NOT NULL AND fecha_consumo BETWEEN ? AND ?"),
                   ("Manifiesto de vuelo", "SELECT origen_campos o FROM fichas_vuelo WHERE eliminado=0 AND origen_campos IS NOT NULL AND fecha BETWEEN ? AND ?"),
                   ("Libro de vuelo", "SELECT origen_campos o FROM libros_vuelo WHERE eliminado=0 AND origen_campos IS NOT NULL AND fecha BETWEEN ? AND ?")):
        for r in consulta(q, (d, h)):
            for campo, o in json.loads(r["o"]).items():
                x = cont.setdefault((etq, campo), {"IA": 0, "IA corregida": 0, "manual": 0})
                x[o] = x.get(o, 0) + 1
    return pd.DataFrame([{"DOCUMENTO": a, "CAMPO": c.replace("_min", "").replace("_", " "), "BIEN LEÍDOS": x["IA"],
                          "CORREGIDOS": x["IA corregida"], "ESCRITOS A MANO": x["manual"],
                          "ACIERTO %": round(100 * x["IA"] / (x["IA"] + x["IA corregida"]), 1) if x["IA"] + x["IA corregida"] else None}
                         for (a, c), x in sorted(cont.items())])


def _meta_creacion(usuario, origen_carga) -> dict:
    """Quién, cuándo y desde dónde se creó un registro."""
    t = ahora_txt()
    return {"origen_carga": origen_carga, "creado_por_cedula": usuario.get("cedula"), "creado_por_nombre": usuario.get("nombre"),
            "creado_por_rol": usuario.get("rol"), "fecha_creacion": t, "validado_por_cedula": usuario.get("cedula"),
            "fecha_validacion": t}


def _log_correcciones(con, usuario, modulo, tabla, rid, correcciones):
    """Guarda en el historial lo que la persona corrigió frente a lo leído."""
    for c in correcciones or []:
        registrar_auditoria(con, usuario, modulo, tabla, rid, "CORRECCION_IA", c.get("campo"), c.get("ia"), c.get("humano"),
                            "Corrección humana sobre la lectura automática")


def _nota_cierre(con, area, fecha) -> str:
    """Aviso si el registro cae en un día ya cerrado."""
    if area and fecha and not _periodo_editable_con(con, area, fecha):
        return " · Registro posterior al cierre del periodo"
    return ""


def registrar_tiquete(datos: dict, doc: dict | None, usuario: dict, origen_carga: str, correcciones=None) -> int:
    """Guarda un recibo de combustible y calcula su valor. Devuelve su id."""
    limpio = {k: R.normalizar_valor(t, datos.get(k)) for k, t in CAMPOS["combustible_tiquetes"].items()}
    nota_precio = ""
    limpio["origen"] = limpio["origen"] or limpio["estacion"]
    limpio["proveedor"] = limpio["proveedor"] or "TERPEL"
    if limpio["valor_unit"] is None and limpio["galones"]:
        precio, tarifa = precio_vigente(limpio.get("producto"), limpio.get("estacion"), limpio.get("fecha_consumo"), limpio["proveedor"])
        if precio is not None:
            limpio["valor_unit"] = precio
            nota_precio = f" · precio automático por tarifa vigente #{tarifa.get('id')}"
    if limpio["galones"] is not None and limpio["valor_unit"] is not None:
        limpio["valor_total"], _ = calcular_valor_combustible(limpio["galones"], limpio["valor_unit"])
    with conexion(True) as con:
        doc_id = _insertar_documento(con, doc, usuario, origen_carga) if doc else None
        meta = _meta_creacion(usuario, origen_carga)
        meta.update({"documento_id": doc_id, "hash_integridad": R.huella(limpio), "origen_campos": datos.get("_origen")})
        cols = list(limpio) + list(meta)
        cur = con.execute(f"INSERT INTO combustible_tiquetes ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          list(limpio.values()) + list(meta.values()))
        rid = cur.lastrowid
        _asegurar_aeronave(con, limpio["matricula"], usuario)
        nota = _nota_cierre(con, "CONTABILIDAD", limpio["fecha_consumo"])
        registrar_auditoria(con, usuario, origen_carga, "combustible_tiquetes", rid, "CREAR", None, None, limpio,
                            "Registro confirmado con cláusula de responsabilidad" + nota + nota_precio)
        _log_correcciones(con, usuario, origen_carga, "combustible_tiquetes", rid, correcciones)
    return rid


def registrar_libro(cabecera: dict, tramos: list[dict], mantenimiento: list[dict], doc: dict | None, usuario: dict,
                    origen_carga: str, correcciones=None) -> int:
    """Guarda un libro de vuelo con sus tramos y reportes de mantenimiento. Devuelve su id."""
    cab = {k: R.normalizar_valor(t, cabecera.get(k)) for k, t in CAMPOS["libros_vuelo"].items()}
    mat = cab["matricula"]
    if not cab.get("piloto_cedula"):
        cab["piloto_cedula"] = buscar_cedula_por_nombre_o_licencia(cab.get("piloto_nombre"), cab.get("piloto_licencia"))
    if not cab.get("copiloto_cedula"):
        cab["copiloto_cedula"] = buscar_cedula_por_nombre_o_licencia(cab.get("copiloto_nombre"), cab.get("copiloto_licencia"))
    with conexion(True) as con:
        doc_id = _insertar_documento(con, doc, usuario, origen_carga) if doc else None
        meta = _meta_creacion(usuario, origen_carga)
        meta.update({"documento_id": doc_id, "hash_integridad": R.huella(cab),
                     "descuadre_totales": 1 if cabecera.get("descuadre_totales") else 0,
                     "parametros_motor": _json(cabecera.get("parametros_motor")), "origen_campos": cabecera.get("_origen")})
        cols = list(cab) + list(meta)
        cur = con.execute(f"INSERT INTO libros_vuelo ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          list(cab.values()) + list(meta.values()))
        libro_id = cur.lastrowid
        _asegurar_aeronave(con, mat, usuario)
        nota = _nota_cierre(con, "OPERACIONES", cab["fecha"]) or _nota_cierre(con, "CONTABILIDAD", cab["fecha"])
        registrar_auditoria(con, usuario, origen_carga, "libros_vuelo", libro_id, "CREAR", None, None, cab,
                            "Libro de vuelo confirmado con cláusula de responsabilidad" + nota)
        for i, t in enumerate(tramos):
            tr = {k: R.normalizar_valor(tp, t.get(k)) for k, tp in CAMPOS["tramos_vuelo"].items()}
            nro_plano, charter = R.normalizar_nro_vuelo(tr["numero_vuelo"], mat)
            extra = {"libro_id": libro_id, "orden": i + 1, "nro_vuelo_plano": nro_plano, "es_charter": 1 if charter else 0,
                     "tiempo_pilotos_origen": "MANUAL" if tr.get("tiempo_pilotos_min") is not None else None,
                     "hash_integridad": R.huella(tr)}
            cols = list(tr) + list(extra)
            c2 = con.execute(f"INSERT INTO tramos_vuelo ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             list(tr.values()) + list(extra.values()))
            registrar_auditoria(con, usuario, origen_carga, "tramos_vuelo", c2.lastrowid, "CREAR", None, None, tr,
                                f"Tramo {i + 1} del libro {cab.get('numero_libro') or libro_id}")
        for m in mantenimiento or []:
            item = {k: R.normalizar_valor(tp, m.get(k)) for k, tp in CAMPOS["mantenimiento_oma"].items()}
            if not any(item.get(k) for k in ("reporte", "accion_correctiva", "pn_on", "pn_off")):
                continue
            item["fecha"] = item.get("fecha") or cab["fecha"]
            item["matricula"] = item.get("matricula") or mat
            item["estado"] = item.get("estado") or ("CERRADO" if item.get("accion_correctiva") else "ABIERTO")
            meta_m = _meta_creacion(usuario, origen_carga)
            meta_m.update({"libro_id": libro_id, "documento_id": doc_id, "hash_integridad": R.huella(item)})
            cols = list(item) + list(meta_m)
            c3 = con.execute(f"INSERT INTO mantenimiento_oma ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             list(item.values()) + list(meta_m.values()))
            registrar_auditoria(con, usuario, origen_carga, "mantenimiento_oma", c3.lastrowid, "CREAR", None, None, item,
                                "Ítem de mantenimiento tomado del libro de vuelo")
        # Horas/ciclos de la aeronave (solo si avanzan: nunca retroceden por error de lectura)
        a = con.execute("SELECT horas_totales, ciclos_totales FROM aeronaves WHERE matricula=?", (mat,)).fetchone()
        if a:
            if cab.get("horas_totales") is not None and (a[0] is None or cab["horas_totales"] > a[0]):
                con.execute("UPDATE aeronaves SET horas_totales=? WHERE matricula=?", (cab["horas_totales"], mat))
                registrar_auditoria(con, usuario, "OMA", "aeronaves", mat, "EDITAR", "horas_totales", a[0], cab["horas_totales"],
                                    "Actualizado desde libro de vuelo")
            if cab.get("ciclos_totales") is not None and (a[1] is None or cab["ciclos_totales"] > a[1]):
                con.execute("UPDATE aeronaves SET ciclos_totales=? WHERE matricula=?", (cab["ciclos_totales"], mat))
                registrar_auditoria(con, usuario, "OMA", "aeronaves", mat, "EDITAR", "ciclos_totales", a[1], cab["ciclos_totales"],
                                    "Actualizado desde libro de vuelo")
        _log_correcciones(con, usuario, origen_carga, "libros_vuelo", libro_id, correcciones)
    return libro_id


def completar_manifiesto(datos: dict, catalogo: dict | None = None, extra: dict | None = None) -> dict:
    """Calcula la carga en kilos y el resultado de las validaciones V1–V7. Devuelve las columnas que se guardan aparte."""
    if RV.carga_a_bordo_lb(datos) is not None:
        datos["carga_a_bordo_kg"] = RV.carga_a_bordo_kg(datos)
    if catalogo is None:
        catalogo = CatalogoVuelos().en(datos.get("fecha"))
    val = RV.validar_manifiesto({**datos, **(extra or {})}, catalogo, set(aeronaves_dict()))
    ok, motivo = RV.manifiesto_valido(val)
    return {"valido": ok, "motivo_validacion": motivo or None}


def manifiesto_registrado(numero_vuelo, fecha, matricula) -> dict | None:
    """Manifiesto ya guardado con la misma llave (vuelo + fecha + matrícula). El nombre del archivo no cuenta."""
    return _fila_unica("SELECT * FROM fichas_vuelo WHERE eliminado=0 AND numero_vuelo=? AND fecha=? AND matricula=?",
                       (R.solo_digitos(numero_vuelo), R.normalizar_valor("fecha", fecha), R.norm_matricula(matricula)))


def registrar_fichas(fichas: list[dict], doc: dict | None, usuario: dict, origen_carga: str, correcciones=None) -> list[int]:
    """Guarda manifiestos de vuelo. Devuelve sus ids."""
    ids = []
    with conexion(True) as con:
        doc_id = _insertar_documento(con, doc, usuario, origen_carga) if doc else None
        for f in fichas:
            datos = {k: R.normalizar_valor(t, f.get(k)) for k, t in CAMPOS["fichas_vuelo"].items()}
            if not datos.get("fecha") or not datos.get("matricula"):
                continue
            meta = _meta_creacion(usuario, origen_carga)
            meta.update(completar_manifiesto(datos, None, {k: v for k, v in f.items() if k.startswith("_")}))
            meta.update({"documento_id": doc_id, "hash_integridad": R.huella(datos), "origen_campos": f.get("_origen")})
            cols = list(datos) + list(meta)
            cur = con.execute(f"INSERT INTO fichas_vuelo ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                              list(datos.values()) + list(meta.values()))
            ids.append(cur.lastrowid)
            _asegurar_aeronave(con, datos["matricula"], usuario)
            nota = _nota_cierre(con, "OPERACIONES", datos["fecha"])
            registrar_auditoria(con, usuario, origen_carga, "fichas_vuelo", cur.lastrowid, "CREAR", None, None, datos,
                                "Manifiesto confirmado con cláusula de responsabilidad" + nota)
            _log_correcciones(con, usuario, origen_carga, "fichas_vuelo", cur.lastrowid, correcciones)
    return ids


def registrar_item_oma(datos: dict, usuario: dict) -> int:
    """Guarda un reporte de mantenimiento hecho a mano."""
    item = {k: R.normalizar_valor(t, datos.get(k)) for k, t in CAMPOS["mantenimiento_oma"].items()}
    item["estado"] = item.get("estado") or "ABIERTO"
    with conexion(True) as con:
        meta = _meta_creacion(usuario, "OMA")
        meta["hash_integridad"] = R.huella(item)
        cols = list(item) + list(meta)
        cur = con.execute(f"INSERT INTO mantenimiento_oma ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          list(item.values()) + list(meta.values()))
        _asegurar_aeronave(con, item.get("matricula"), usuario)
        registrar_auditoria(con, usuario, "OMA", "mantenimiento_oma", cur.lastrowid, "CREAR", None, None, item,
                            "Ítem registrado directamente por OMA")
    return cur.lastrowid


# ============================================================
# Edición auditada genérica y borrado lógico
# ============================================================
def _fecha_registro(con, tabla, rid) -> str | None:
    """Fecha de operación de un registro, para saber si su periodo está cerrado."""
    if tabla == "tramos_vuelo":
        r = con.execute("SELECT l.fecha FROM tramos_vuelo t JOIN libros_vuelo l ON l.id=t.libro_id WHERE t.id=?", (rid,)).fetchone()
        return r[0] if r else None
    col = FECHA_TABLA.get(tabla)
    if not col:
        return None
    r = con.execute(f"SELECT {col} FROM {tabla} WHERE id=?", (rid,)).fetchone()
    return r[0] if r else None


def actualizar_registro(tabla: str, registro_id: int, cambios: dict, usuario: dict, motivo: str,
                        modulo: str) -> tuple[bool, str, int]:
    """Actualiza campos de la lista blanca, con motivo obligatorio, bloqueo por periodo cerrado,
    bitácora campo a campo y recálculo de hash_integridad. Devuelve (ok, mensaje, campos_cambiados)."""
    if tabla not in CAMPOS:
        return False, "Tabla no editable.", 0
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo del cambio (mínimo 5 caracteres).", 0
    tipos = CAMPOS[tabla]
    desconocidos = set(cambios) - set(tipos)
    if desconocidos:
        return False, "Campos no editables: " + ", ".join(sorted(desconocidos)), 0
    with conexion(True) as con:
        actual = _fila(con, f"SELECT * FROM {tabla} WHERE id=?", (int(registro_id),))
        if not actual:
            return False, f"Registro {registro_id} no encontrado.", 0
        if actual.get("eliminado"):
            return False, "El registro está eliminado.", 0
        area = AREA_TABLA.get(tabla)
        fecha = _fecha_registro(con, tabla, int(registro_id))
        if area and fecha and not _periodo_editable_con(con, area, fecha):
            return False, (f"El {fecha} está cerrado para {area}. Gerencia debe reabrir el periodo para editar "
                           f"({ETIQUETA_TABLA.get(tabla, tabla)} #{registro_id})."), 0
        nuevos, invalidos = {}, []
        for k, v in cambios.items():
            nv = R.normalizar_valor(tipos[k], v)
            if nv is None and not R.es_vacio(v):
                invalidos.append(f"'{v}' no es válido para {k.replace('_min', '').replace('_', ' ')} ({DESCRIPCION_TIPO.get(tipos[k].split(':')[0], 'formato')})")
                continue
            av = actual.get(k)
            if str(nv if nv is not None else "") != str(av if av is not None else ""):
                if isinstance(nv, (int, float)) and R.a_float(av) is not None and abs(float(nv) - float(R.a_float(av))) < 1e-9:
                    continue
                nuevos[k] = nv
        if invalidos:
            return False, f"{ETIQUETA_TABLA.get(tabla, tabla)} #{registro_id}: " + "; ".join(invalidos) + ". No se guardó nada.", 0
        if not nuevos:
            return True, "Sin cambios.", 0
        extra = {}
        if tabla == "combustible_tiquetes" and ({"galones", "valor_unit"} & set(nuevos)) and "valor_total" not in nuevos:
            g = nuevos.get("galones", actual.get("galones"))
            u = nuevos.get("valor_unit", actual.get("valor_unit"))
            vt, _ = calcular_valor_combustible(g, u)
            if str(vt) != str(actual.get("valor_total")):
                nuevos["valor_total"] = vt
        if tabla == "tramos_vuelo" and "tiempo_pilotos_min" in nuevos:
            extra["tiempo_pilotos_origen"] = "MANUAL" if nuevos["tiempo_pilotos_min"] is not None else None
        if tabla == "tramos_vuelo" and "numero_vuelo" in nuevos:
            mat = con.execute("SELECT l.matricula FROM libros_vuelo l JOIN tramos_vuelo t ON t.libro_id=l.id WHERE t.id=?",
                              (int(registro_id),)).fetchone()
            nro, ch = R.normalizar_nro_vuelo(nuevos["numero_vuelo"], mat[0] if mat else "")
            extra.update({"nro_vuelo_plano": nro, "es_charter": 1 if ch else 0})
        if tabla == "fichas_vuelo":
            completo = {**{k: actual.get(k) for k in tipos}, **nuevos}
            extra.update(completar_manifiesto(completo))
            if completo.get("carga_a_bordo_kg") != actual.get("carga_a_bordo_kg") and "carga_a_bordo_kg" not in nuevos:
                nuevos["carga_a_bordo_kg"] = completo["carga_a_bordo_kg"]
        if tabla == "operaciones_plano":
            detalle = json.loads(actual.get("manual_detalle") or "{}")
            for k, v in nuevos.items():
                if v is None:
                    detalle.pop(k, None)
                else:
                    detalle[k] = [usuario.get("nombre"), ahora_txt()]
            extra["manual_detalle"] = json.dumps(detalle, ensure_ascii=False)
            manuales = set(json.loads(actual.get("campos_manuales") or "[]"))
            for k, v in nuevos.items():
                (manuales.add if v is not None else manuales.discard)(k)
            fila_nueva = {**{k: actual.get(k) for k in R.PLANO_CLAVES if k != "nro"}, **nuevos}
            extra["campos_manuales"] = json.dumps(sorted(manuales))
            extra["pendientes"] = json.dumps(R.pendientes_fila(fila_nueva))
            if {"fecha_utc", "hora_utc"} & set(nuevos):
                fl, hl = R.desde_utc(fila_nueva.get("fecha_utc"), fila_nueva.get("hora_utc"), get_param("offset_utc_horas", 5))
                extra.update({"fecha_local": fl.isoformat() if fl else actual.get("fecha_local"), "hora_local_min": hl})
            if "tipo_vuelo" in nuevos:
                extra["es_charter"] = 1 if nuevos["tipo_vuelo"] == "C" else 0
        nuevo_registro = {**{k: actual.get(k) for k in tipos}, **nuevos}
        extra.update({"hash_integridad": R.huella({k: nuevo_registro.get(k) for k in tipos}),
                      "actualizado_por_cedula": usuario.get("cedula"), "fecha_actualizacion": ahora_txt()})
        todo = {**nuevos, **extra}
        con.execute(f"UPDATE {tabla} SET {','.join(k + '=?' for k in todo)} WHERE id=?", list(todo.values()) + [int(registro_id)])
        for k, v in nuevos.items():
            registrar_auditoria(con, usuario, modulo, tabla, registro_id, "EDITAR", k, actual.get(k), v, motivo)
    if tabla in ("fichas_vuelo", "libros_vuelo", "tramos_vuelo"):
        fechas = [f for f in {fecha, nuevos.get("fecha")} if f]     # lo que depende de este documento se recalcula solo
        for f in fechas:
            sincronizar_plano(f, f, usuario)
    return True, f"{ETIQUETA_TABLA.get(tabla, tabla)} #{registro_id}: {len(nuevos)} campo(s) actualizado(s).", len(nuevos)


def eliminar_registro(tabla: str, registro_id: int, usuario: dict, motivo: str, modulo: str) -> tuple[bool, str]:
    """Borrado lógico (el dato se conserva para auditoría). En libros elimina también sus tramos, ítems OMA y filas del plano."""
    if tabla not in CAMPOS:
        return False, "Tabla no válida."
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo de la eliminación."
    if not puede_borrar(usuario, V6.PAPELERA[tabla]["permiso"]):
        return False, "No tiene permiso para borrar aquí. Pídalo a su director o a Gerencia."
    with conexion(True) as con:
        actual = _fila(con, f"SELECT * FROM {tabla} WHERE id=?", (int(registro_id),))
        if not actual or actual.get("eliminado"):
            return False, "Registro no encontrado o ya eliminado."
        area, fecha = AREA_TABLA.get(tabla), _fecha_registro(con, tabla, int(registro_id))
        if area and fecha and nivel(usuario, "gerencia") < R.MAESTRO and not _periodo_editable_con(con, area, fecha):
            return False, f"El {fecha} está cerrado para {area}: solo Gerencia puede borrar información de un periodo cerrado."
        con.execute(f"UPDATE {tabla} SET eliminado=1, motivo_eliminacion=? WHERE id=?", (motivo, int(registro_id)))
        registrar_auditoria(con, usuario, modulo, tabla, registro_id, "ELIMINAR", None, None, None, motivo)
        _a_papelera(con, tabla, int(registro_id), usuario, motivo)
        if tabla == "libros_vuelo":
            tramos = [r[0] for r in con.execute("SELECT id FROM tramos_vuelo WHERE libro_id=? AND eliminado=0", (int(registro_id),))]
            for tid in tramos:
                con.execute("UPDATE tramos_vuelo SET eliminado=1, motivo_eliminacion=? WHERE id=?", ("En cascada: " + motivo, tid))
                registrar_auditoria(con, usuario, modulo, "tramos_vuelo", tid, "ELIMINAR", None, None, None, "En cascada: " + motivo)
                for pid in [r[0] for r in con.execute("SELECT id FROM operaciones_plano WHERE tramo_id=? AND eliminado=0", (tid,))]:
                    con.execute("UPDATE operaciones_plano SET eliminado=1, motivo_eliminacion=? WHERE id=?", ("En cascada: " + motivo, pid))
                    registrar_auditoria(con, usuario, modulo, "operaciones_plano", pid, "ELIMINAR", None, None, None, "En cascada: " + motivo)
            for mid in [r[0] for r in con.execute("SELECT id FROM mantenimiento_oma WHERE libro_id=? AND eliminado=0", (int(registro_id),))]:
                con.execute("UPDATE mantenimiento_oma SET eliminado=1, motivo_eliminacion=? WHERE id=?", ("En cascada: " + motivo, mid))
                registrar_auditoria(con, usuario, modulo, "mantenimiento_oma", mid, "ELIMINAR", None, None, None, "En cascada: " + motivo)
        if tabla == "tramos_vuelo":
            for pid in [r[0] for r in con.execute("SELECT id FROM operaciones_plano WHERE tramo_id=? AND eliminado=0", (int(registro_id),))]:
                con.execute("UPDATE operaciones_plano SET eliminado=1, motivo_eliminacion=? WHERE id=?", ("En cascada: " + motivo, pid))
                registrar_auditoria(con, usuario, modulo, "operaciones_plano", pid, "ELIMINAR", None, None, None, "En cascada: " + motivo)
        if actual.get("documento_id") and _documento_sin_uso(con, actual["documento_id"]):
            con.execute("UPDATE documentos SET eliminado=1 WHERE id=?", (actual["documento_id"],))     # así se puede volver a subir la foto
    return True, f"{ETIQUETA_TABLA.get(tabla, tabla)} #{registro_id} enviado a la papelera."


def guardar_ajuste_liquidacion(periodo, clave_persona, campo, valor, usuario, motivo) -> tuple[bool, str]:
    """Guarda un ajuste a mano en el pago de un piloto."""
    if campo not in R.LIQ_EDITABLES.values():
        return False, "Campo de liquidación no editable."
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo del ajuste."
    if periodo_mensual_cerrado("CONTABILIDAD", periodo):
        return False, f"El periodo {periodo} está cerrado. Gerencia debe reabrirlo."
    v = None if R.es_vacio(valor) else (R.texto(valor).upper() if campo == "categoria" else R.a_float(valor))
    if campo == "categoria" and v not in (None, "PTL", "PCA"):
        return False, "La categoría debe ser PTL o PCA."
    anterior = ajustes_liquidacion(periodo).get(clave_persona, {}).get(campo)
    with conexion(True) as con:
        con.execute("INSERT INTO liquidacion_ajustes (periodo, clave_persona, campo, valor, motivo, usuario_cedula, fecha) "
                    "VALUES (?,?,?,?,?,?,?)", (periodo, clave_persona, campo, None if v is None else str(v), motivo,
                                               usuario.get("cedula"), ahora_txt()))
        registrar_auditoria(con, usuario, "CONTABILIDAD", "liquidacion_ajustes", f"{periodo}|{clave_persona}", "EDITAR",
                            campo, anterior, v, motivo)
    return True, "Ajuste registrado."


def ajustes_liquidacion(periodo) -> dict:
    """Ajustes a mano del pago de pilotos en un mes."""
    out: dict = {}
    for r in consulta("SELECT clave_persona, campo, valor FROM liquidacion_ajustes WHERE periodo=? ORDER BY id", (periodo,)):
        out.setdefault(r["clave_persona"], {})[r["campo"]] = r["valor"]
    return {k: {c: v for c, v in d.items() if v is not None} for k, d in out.items()}


# ============================================================
# Consultas de negocio (DataFrames)
# ============================================================
def _rango(desde, hasta):
    """Dos fechas como texto; vacías = sin límite."""
    d = R.normalizar_valor("fecha", desde) or "1900-01-01"
    h = R.normalizar_valor("fecha", hasta) or "2999-12-31"
    return d, h


def df_tiquetes(desde=None, hasta=None, incluir_eliminados=False) -> pd.DataFrame:
    """Recibos de combustible entre dos fechas."""
    d, h = _rango(desde, hasta)
    q = ("SELECT t.*, doc.ruta_archivo, doc.sha256 AS doc_sha256 FROM combustible_tiquetes t "
         "LEFT JOIN documentos doc ON doc.id=t.documento_id WHERE COALESCE(t.fecha_consumo,'') BETWEEN ? AND ?")
    if not incluir_eliminados:
        q += " AND t.eliminado=0"
    return df_sql(q + " ORDER BY t.fecha_consumo, t.matricula, t.id", (d, h))


def df_libros(desde=None, hasta=None) -> pd.DataFrame:
    """Libros de vuelo entre dos fechas."""
    d, h = _rango(desde, hasta)
    return df_sql("SELECT l.*, doc.ruta_archivo, doc.sha256 AS doc_sha256 FROM libros_vuelo l "
                  "LEFT JOIN documentos doc ON doc.id=l.documento_id WHERE l.eliminado=0 AND l.fecha BETWEEN ? AND ? "
                  "ORDER BY l.fecha, l.matricula, l.id", (d, h))


def df_tramos(desde=None, hasta=None) -> pd.DataFrame:
    """Tramos volados entre dos fechas, con su libro."""
    d, h = _rango(desde, hasta)
    return df_sql(
        "SELECT t.*, l.fecha, l.matricula, l.numero_libro, l.piloto_nombre, l.piloto_cedula, l.piloto_licencia, "
        "l.copiloto_nombre, l.copiloto_cedula, l.copiloto_licencia, l.documento_id, l.creado_por_cedula, "
        "l.creado_por_nombre, l.creado_por_rol, l.fecha_creacion, l.origen_carga, doc.ruta_archivo "
        "FROM tramos_vuelo t JOIN libros_vuelo l ON l.id=t.libro_id LEFT JOIN documentos doc ON doc.id=l.documento_id "
        "WHERE t.eliminado=0 AND l.eliminado=0 AND l.fecha BETWEEN ? AND ? ORDER BY l.fecha, l.matricula, "
        "COALESCE(t.hora_salida_min, t.hora_despegue_min, 0), t.orden", (d, h))


def df_fichas(desde=None, hasta=None) -> pd.DataFrame:
    """Manifiestos entre dos fechas."""
    d, h = _rango(desde, hasta)
    return df_sql("SELECT f.*, doc.ruta_archivo FROM fichas_vuelo f LEFT JOIN documentos doc ON doc.id=f.documento_id "
                  "WHERE f.eliminado=0 AND f.fecha BETWEEN ? AND ? ORDER BY f.fecha, f.matricula, f.hora_min", (d, h))


def df_mantenimiento(matricula=None, estado=None, desde=None, hasta=None) -> pd.DataFrame:
    """Reportes de mantenimiento con filtros."""
    d, h = _rango(desde, hasta)
    q, p = ("SELECT m.*, l.numero_libro, doc.ruta_archivo FROM mantenimiento_oma m LEFT JOIN libros_vuelo l ON l.id=m.libro_id "
            "LEFT JOIN documentos doc ON doc.id=m.documento_id WHERE m.eliminado=0 AND COALESCE(m.fecha,'') BETWEEN ? AND ?"), [d, h]
    if matricula:
        q, p = q + " AND m.matricula=?", p + [R.norm_matricula(matricula)]
    if estado:
        q, p = q + " AND m.estado=?", p + [estado]
    return df_sql(q + " ORDER BY m.fecha DESC, m.id DESC", tuple(p))


def df_plano(desde=None, hasta=None) -> pd.DataFrame:
    """Filas del archivo de la Aerocivil entre dos fechas."""
    d, h = _rango(desde, hasta)
    return df_sql("SELECT * FROM operaciones_plano WHERE eliminado=0 AND COALESCE(fecha_local,'') BETWEEN ? AND ? "
                  "ORDER BY fecha_local, matricula, hora_local_min", (d, h))


def df_documentos(desde=None, hasta=None, cedula=None, tipo=None) -> pd.DataFrame:
    """Fotos y PDF guardados, con filtros."""
    d, h = _rango(desde, hasta)
    q, p = "SELECT * FROM documentos WHERE eliminado=0 AND COALESCE(fecha_doc,'') BETWEEN ? AND ?", [d, h]
    if cedula:
        q, p = q + " AND creado_por_cedula=?", p + [str(cedula)]
    if tipo:
        q, p = q + " AND tipo=?", p + [tipo]
    return df_sql(q + " ORDER BY fecha_creacion DESC", tuple(p))


def _lista(df: pd.DataFrame) -> list[dict]:
    """Tabla de pandas → lista de diccionarios, con None en lo vacío."""
    if df.empty:
        return []
    return [{k: (None if R.es_vacio(v) else (v.item() if hasattr(v, "item") else v)) for k, v in r.items()}
            for r in df.to_dict("records")]


# ============================================================
# Archivo plano: sincronización desde soportes
# ============================================================
def sincronizar_plano(desde, hasta, usuario=None) -> dict:
    """Crea/actualiza filas MO-A3-013 desde los tramos de los libros (+ fichas, flota y catálogo).
    Nunca pisa celdas editadas a mano ni días cerrados de OPERACIONES."""
    usuario = usuario or SISTEMA
    tramos = _lista(df_tramos(desde, hasta))
    fichas = _lista(df_fichas(desde, hasta))
    p, modelos, aeronaves, catalogo, charter = params_dict(), modelos_dict(), aeronaves_dict(), CatalogoVuelos(), rutas_charter_dict()
    pares = R.emparejar_fichas(tramos, fichas)
    fichas_id = {f["id"]: f for f in fichas}
    res = {"creadas": 0, "actualizadas": 0, "cerradas": 0, "eliminadas": 0}
    with conexion(True) as con:
        existentes = {r["tramo_id"]: r for r in _filas(con, "SELECT * FROM operaciones_plano WHERE tramo_id IS NOT NULL AND eliminado=0")}
        borradas = {r[0] for r in con.execute("SELECT tramo_id FROM operaciones_plano WHERE eliminado=1 AND tramo_id IS NOT NULL")} - set(existentes)
        for t in tramos:
            if t["id"] in borradas:            # alguien borró este vuelo del archivo: no se vuelve a crear solo (se recupera en la papelera)
                res["eliminadas"] += 1
                continue
            if not _periodo_editable_con(con, "OPERACIONES", t["fecha"]):
                res["cerradas"] += 1
                continue
            aero = aeronaves.get(R.norm_matricula(t["matricula"])) or {}
            modelo = modelos.get(aero.get("modelo_codigo")) if aero.get("modelo_codigo") else None
            ficha = fichas_id.get(pares.get(t["id"])) or {}
            nro, es_ch = R.normalizar_nro_vuelo(ficha.get("numero_vuelo") or t.get("numero_vuelo"), t["matricula"])
            ruta = catalogo.buscar(nro, t["fecha"]) if nro and not es_ch else None
            o, d = R.norm_iata(ficha.get("origen") or t.get("origen")), R.norm_iata(ficha.get("destino") or t.get("destino"))
            sug = None if ruta or es_ch or not nro else RV.vuelo_sugerido(nro, o, d, t.get("hora_salida_min"), catalogo.en(t["fecha"]))
            rc = charter.get((o, d, (modelo or {}).get("codigo", ""))) or charter.get((o, d, ""))
            fila, pend, notas = R.construir_fila_plano(t, modelo, ruta, ficha, rc, p, aero, sug)
            datos = {k: fila.get(k) for k in CAMPOS["operaciones_plano"]}
            meta = {"fecha_local": fila["fecha_local"], "hora_local_min": fila["hora_local_min"], "es_charter": fila["es_charter"],
                    "ficha_id": ficha["id"] if ficha else None, "notas": " · ".join(notas)[:1000], "sugerencia": fila["sugerencia"]}
            previo = existentes.get(t["id"])
            if not previo:
                # La fila la genera el sistema a partir del libro: la responsabilidad del dato es de quien confirmó el libro.
                meta.update(_meta_creacion(SISTEMA, "SOPORTES"))
                meta.update({"tramo_id": t["id"], "fuente": "SOPORTES", "campos_manuales": "[]",
                             "pendientes": json.dumps(pend), "hash_integridad": R.huella(datos)})
                cols = list(datos) + list(meta)
                cur = con.execute(f"INSERT INTO operaciones_plano ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                  list(datos.values()) + list(meta.values()))
                registrar_auditoria(con, SISTEMA, "OPERACIONES", "operaciones_plano", cur.lastrowid, "CREAR", None, None,
                                    {"tramo_id": t["id"], "pendientes": pend},
                                    f"Fila generada automáticamente desde soportes (ejecutado por {usuario.get('nombre')} · {usuario.get('cedula')})")
                res["creadas"] += 1
                continue
            manuales = set(json.loads(previo.get("campos_manuales") or "[]"))
            cambios = {}
            for k, v in datos.items():
                if k in manuales:
                    continue
                av = previo.get(k)
                if str(v if v is not None else "") != str(av if av is not None else ""):
                    if isinstance(v, (int, float)) and R.a_float(av) is not None and abs(float(v) - R.a_float(av)) < 1e-9:
                        continue
                    cambios[k] = v
            for k in ("fecha_local", "hora_local_min", "es_charter", "ficha_id", "notas", "sugerencia"):
                if str(meta[k]) != str(previo.get(k)):
                    cambios[k] = meta[k]
            if cambios:
                final = {**{k: previo.get(k) for k in CAMPOS["operaciones_plano"]}, **{k: v for k, v in cambios.items() if k in datos}}
                cambios["pendientes"] = json.dumps(R.pendientes_fila(final))
                cambios["hash_integridad"] = R.huella(final)
                cambios["fecha_actualizacion"] = ahora_txt()
                con.execute(f"UPDATE operaciones_plano SET {','.join(k + '=?' for k in cambios)} WHERE id=?",
                            list(cambios.values()) + [previo["id"]])
                visibles = {k: v for k, v in cambios.items() if k in datos}
                if visibles:
                    registrar_auditoria(con, SISTEMA, "OPERACIONES", "operaciones_plano", previo["id"], "SINCRONIZAR", "varios",
                                        {k: previo.get(k) for k in visibles}, visibles,
                                        f"Actualización automática desde soportes (ejecutado por {usuario.get('nombre')} · {usuario.get('cedula')})")
                    res["actualizadas"] += 1
    return res


def crear_fila_plano_manual(datos: dict, usuario: dict) -> tuple[bool, str]:
    """Agrega a mano un vuelo al archivo de la Aerocivil."""
    fila = {k: R.normalizar_valor(t, datos.get(k)) for k, t in CAMPOS["operaciones_plano"].items()}
    fecha_local, hora_local = R.parse_fecha(datos.get("fecha_local")), R.parse_hora(datos.get("hora_local"))
    if not fecha_local or not fila.get("matricula"):
        return False, "Indique al menos fecha y matrícula."
    if hora_local is not None and not fila.get("fecha_utc"):
        fila["fecha_utc"], fila["hora_utc"] = R.a_utc(fecha_local, hora_local, get_param("offset_utc_horas", 5))
    fila["fecha_mmaaaa"] = fila.get("fecha_mmaaaa") or fecha_local.strftime("%m%Y")
    with conexion(True) as con:
        if not _periodo_editable_con(con, "OPERACIONES", fecha_local.isoformat()):
            return False, f"El {fecha_local} está cerrado para OPERACIONES."
        meta = _meta_creacion(usuario, "OPERACIONES")
        meta.update({"fuente": "MANUAL", "fecha_local": fecha_local.isoformat(), "hora_local_min": hora_local,
                     "es_charter": 1 if fila.get("tipo_vuelo") == "C" else 0,
                     "campos_manuales": json.dumps(sorted(k for k, v in fila.items() if v is not None)),
                     "manual_detalle": "{}",
                     "pendientes": json.dumps(R.pendientes_fila(fila)), "notas": "Vuelo registrado manualmente (contingencia)",
                     "hash_integridad": R.huella(fila)})
        cols = list(fila) + list(meta)
        cur = con.execute(f"INSERT INTO operaciones_plano ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          list(fila.values()) + list(meta.values()))
        _asegurar_aeronave(con, fila["matricula"], usuario, fila.get("tipo_equipo"))
        registrar_auditoria(con, usuario, "OPERACIONES", "operaciones_plano", cur.lastrowid, "CREAR", None, None, fila,
                            "Vuelo manual (contingencia) con cláusula de responsabilidad")
    return True, "Vuelo agregado al archivo plano."


def combustible_distinto_catalogo(desde, hasta) -> list[dict]:
    """Vuelos regulares y adicionales (nunca chárter) cuyo combustible no es el FUEL del catálogo para esa fecha."""
    catalogo, out = CatalogoVuelos(), []
    for f in _lista(df_plano(desde, hasta)):
        if f.get("tipo_vuelo") == "C" or f.get("es_charter"):
            continue
        fuel = R.a_float((catalogo.buscar(f.get("nro_vuelo"), f.get("fecha_local")) or {}).get("combustible_estandar"))
        actual = R.a_float(f.get("combustible_consumido"))
        if fuel is not None and (actual is None or abs(actual - fuel) > 1e-6):
            out.append({**f, "fuel_catalogo": fuel})
    return out


def restaurar_combustible(ids: list[int], desde, hasta, usuario: dict, motivo: str) -> tuple[int, list[str]]:
    """Quita la marca «editado a mano» del combustible y vuelve a poner el FUEL del catálogo. Devuelve (restaurados, errores)."""
    n, errores = 0, []
    for f in combustible_distinto_catalogo(desde, hasta):
        if f["id"] not in ids:
            continue
        ok, msg, _ = actualizar_registro("operaciones_plano", f["id"], {"combustible_consumido": f["fuel_catalogo"]}, usuario, motivo, "OPERACIONES")
        if not ok:
            errores.append(msg)
            continue
        with conexion(True) as con:
            r = _fila(con, "SELECT campos_manuales, manual_detalle FROM operaciones_plano WHERE id=?", (f["id"],))
            manuales = [c for c in json.loads(r["campos_manuales"] or "[]") if c != "combustible_consumido"]
            detalle = {k: v for k, v in json.loads(r["manual_detalle"] or "{}").items() if k != "combustible_consumido"}
            con.execute("UPDATE operaciones_plano SET campos_manuales=?, manual_detalle=? WHERE id=?",
                        (json.dumps(manuales), json.dumps(detalle, ensure_ascii=False), f["id"]))
        n += 1
    return n, errores


def plano_ordenado(desde, hasta) -> pd.DataFrame:
    """Filas del plano con NRO consecutivo (orden fecha → matrícula → hora)."""
    filas = R.ordenar_plano(_lista(df_plano(desde, hasta)))
    return pd.DataFrame(filas) if filas else pd.DataFrame(columns=["id", "nro"] + R.PLANO_CLAVES)


# ============================================================
# Liquidación (datos)
# ============================================================
def datos_liquidacion(desde, hasta, periodo_ajustes: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Devuelve (liquidación por tercero, detalle de tramos con TIEMPO PILOTOS efectivo)."""
    p = params_dict()
    cfg = cfg_tiempo_pilotos(p)
    tramos = _lista(df_tramos(desde, hasta))
    asign, det = [], []
    catalogo = CatalogoVuelos()
    for t in tramos:
        tp, origen = R.tiempo_pilotos_efectivo(t, cfg)
        fijo = R.minutos_ruta(cfg["rutas"], t.get("origen"), t.get("destino"), t.get("fecha"))
        _, es_ch = R.normalizar_nro_vuelo(t.get("numero_vuelo"), t.get("matricula"))
        tipo = "C" if es_ch else ((catalogo.buscar(t.get("numero_vuelo"), t["fecha"]) or {}).get("tipo_vuelo"))
        det.append({"TRAMO_ID": t["id"], "LIBRO_ID": t["libro_id"], "FECHA": t["fecha"], "MATRICULA": t["matricula"],
                    "LIBRO Nº": t.get("numero_libro"), "VUELO": t.get("numero_vuelo"),
                    "RUTA": f"{t.get('origen') or ''}-{t.get('destino') or ''}", "PILOTO": t.get("piloto_nombre"),
                    "CEDULA PILOTO": t.get("piloto_cedula"), "COPILOTO": t.get("copiloto_nombre"),
                    "CEDULA COPILOTO": t.get("copiloto_cedula"), "TIEMPO VUELO": R.fmt_duracion(t.get("tiempo_vuelo_min")),
                    "TIEMPO TOTAL": R.fmt_duracion(t.get("tiempo_total_min")),
                    "TIPO": R.TIPOS_VUELO.get(tipo), "FIJO RUTA (min)": fijo, "NOVEDAD": t.get("tipo_novedad"),
                    "MIN ADICIONALES": t.get("minutos_adicionales"), "TIEMPO MANUAL (min)": t.get("tiempo_pilotos_min"),
                    "TIEMPO PAGADO (min)": tp, "DIFERENCIA CON EL LIBRO": None if tp is None or R.es_vacio(t.get("tiempo_total_min")) else tp - int(t["tiempo_total_min"]),
                    "ORIGEN T. PILOTOS": "Ruta sin tiempo fijo: digite el tiempo manual o agregue la ruta" if origen == "PENDIENTE" else origen,
                    "TIEMPO PILOTOS": R.fmt_duracion(tp) if tp is not None else None, "_tp": tp, "_tv": t.get("tiempo_vuelo_min"), "_tt": t.get("tiempo_total_min"),
                    "_pax": t.get("pax_total"), "_salida": t.get("hora_salida_min"),
                    "_piloto": R._clave_persona(t.get("piloto_cedula"), t.get("piloto_nombre")),
                    "_copiloto": R._clave_persona(t.get("copiloto_cedula"), t.get("copiloto_nombre"))})
        if R.texto(t.get("piloto_nombre")) or R.texto(t.get("piloto_cedula")):
            asign.append({"cedula": t.get("piloto_cedula"), "nombre": t.get("piloto_nombre"), "rol_vuelo": "PTL", "minutos": tp})
        if R.texto(t.get("copiloto_nombre")) or R.texto(t.get("copiloto_cedula")):
            asign.append({"cedula": t.get("copiloto_cedula"), "nombre": t.get("copiloto_nombre"), "rol_vuelo": "PCA", "minutos": tp})
    por_cat, por_persona = R.tarifas_tripulacion_periodo(_lista(df_gestion("tarifas_tripulacion")), desde, hasta)
    params = {"min_smlv": p.get("min_smlv"),
              "tarifa_ptl": por_cat.get("PTL", p.get("tarifa_hora_ptl")), "tarifa_pca": por_cat.get("PCA", p.get("tarifa_hora_pca")),
              "tarifas_personas": por_persona, "pagar_por_silla": bool(R.a_int(p.get("pagar_pca_a_tarifa_pca"), 0)),
              "formula_total": p.get("liq_formula_total") if p.get("liq_formula_total") is not None else ""}
    periodo = periodo_ajustes or (R.normalizar_valor("fecha", desde) or "")[:7]
    filas = R.liquidar_tripulacion(asign, params, ajustes_liquidacion(periodo), mapa_categorias_pilotos())
    liq = pd.DataFrame(filas, columns=["CLAVE"] + R.LIQ_COLUMNAS)
    return liq, pd.DataFrame(det)


# ============================================================
# Cierres y consolidados en cascada
# ============================================================
def _periodo_editable_con(con, area, fecha) -> bool:
    """¿El día está abierto? (dentro de una conexión)."""
    f = R.normalizar_valor("fecha", fecha)
    if not f or area not in AREAS_CIERRE:
        return True
    if con.execute("SELECT 1 FROM consolidados_mensuales WHERE area=? AND periodo=? AND estado='CERRADO_MENSUAL'",
                   (area, f[:7])).fetchone():
        return False
    return not con.execute("SELECT 1 FROM consolidados_diarios WHERE area=? AND fecha=? AND estado='CERRADO_DIARIO'",
                           (area, f)).fetchone()


def periodo_editable(area, fecha) -> bool:
    """¿El día está abierto para cambios en esa área?"""
    with conexion() as con:
        return _periodo_editable_con(con, area, fecha)


def periodo_mensual_cerrado(area, periodo) -> bool:
    """¿El mes está cerrado en esa área?"""
    return bool(consulta("SELECT 1 FROM consolidados_mensuales WHERE area=? AND periodo=? AND estado='CERRADO_MENSUAL'",
                         (area, periodo)))


def estado_dia(area, fecha) -> str:
    """ABIERTO o CERRADO."""
    f = R.normalizar_valor("fecha", fecha)
    if not f:
        return "ABIERTO"
    if periodo_mensual_cerrado(area, f[:7]):
        return "CERRADO_MENSUAL"
    r = consulta("SELECT estado FROM consolidados_diarios WHERE area=? AND fecha=?", (area, f))
    return "CERRADO_DIARIO" if r and r[0]["estado"] == "CERRADO_DIARIO" else "ABIERTO"


def dias_con_datos(area, periodo) -> list[str]:
    """Días del mes con información en esa área."""
    ini = f"{periodo}-01"
    fin = f"{periodo}-31"
    if area == "CONTABILIDAD":
        q = ("SELECT DISTINCT fecha_consumo d FROM combustible_tiquetes WHERE eliminado=0 AND fecha_consumo BETWEEN ? AND ? "
             "UNION SELECT DISTINCT fecha FROM libros_vuelo WHERE eliminado=0 AND fecha BETWEEN ? AND ?")
        r = consulta(q, (ini, fin, ini, fin))
    else:
        q = ("SELECT DISTINCT fecha_local d FROM operaciones_plano WHERE eliminado=0 AND fecha_local BETWEEN ? AND ? "
             "UNION SELECT DISTINCT fecha FROM fichas_vuelo WHERE eliminado=0 AND fecha BETWEEN ? AND ?")
        r = consulta(q, (ini, fin, ini, fin))
    return sorted({x["d"] for x in r if x["d"]})


def vista_tiquetes(df: pd.DataFrame) -> pd.DataFrame:
    """Recibos con los títulos que ve la persona."""
    if df.empty:
        return pd.DataFrame(columns=["ID", "FECHA", "HORA", "ESTACION", "MATRICULA", "RECIBO", "BOLETO", "PRODUCTO", "GALONES",
                                     "VALOR UNIT", "VALOR TOTAL", "PILOTO", "OBSERVACION", "CARGADO POR", "ORIGEN CARGA", "SOPORTE",
                                     "PROVEEDOR", "DESTINO", "RUTA", "IVA", "VALOR SIN IVA", "FACTURA"])
    return pd.DataFrame({
        "ID": df["id"], "FECHA": df["fecha_consumo"], "HORA": df["hora_min"].map(R.fmt_hora), "ESTACION": df["estacion"],
        "MATRICULA": df["matricula"], "RECIBO": df["recibo"], "BOLETO": df["numero_boleto"], "PRODUCTO": df["producto"],
        "GALONES": pd.to_numeric(df["galones"], errors="coerce"), "VALOR UNIT": pd.to_numeric(df["valor_unit"], errors="coerce"),
        "VALOR TOTAL": pd.to_numeric(df["valor_total"], errors="coerce"), "PILOTO": df["piloto_nombre"],
        "OBSERVACION": df["observacion"], "CARGADO POR": df["creado_por_nombre"], "ORIGEN CARGA": df["origen_carga"],
        "SOPORTE": df["ruta_archivo"].fillna("").map(lambda s: Path(s).name if s else ""), "PROVEEDOR": df["proveedor"],
        "DESTINO": df["destino"], "RUTA": [f"{o or '?'}-{d or '?'}" for o, d in zip(df["origen"].fillna(""), df["destino"].fillna(""))],
        "IVA": pd.to_numeric(df["iva_valor"], errors="coerce"), "VALOR SIN IVA": pd.to_numeric(df["valor_sin_iva"], errors="coerce"),
        "FACTURA": df["numero_factura"]})


def vista_tramos(df: pd.DataFrame) -> pd.DataFrame:
    """Tramos con los títulos que ve la persona."""
    cols = ["ID", "FECHA", "MATRICULA", "LIBRO Nº", "VUELO", "ORIGEN", "DESTINO", "GAL TANQ.", "RECIBO COMB.", "LBS SALIDA",
            "PAX TOTAL", "PAX TRÁNSITO", "H. SALIDA", "H. DESPEGUE", "H. ATERRIZAJE", "H. LLEGADA", "T. VUELO", "T. NOCTURNO",
            "T. INSTRUM.", "T. TOTAL", "LBS LLEGADA", "LBS USADO", "TIEMPO PILOTOS", "PILOTO", "COPILOTO", "SOPORTE"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame({
        "ID": df["id"], "FECHA": df["fecha"], "MATRICULA": df["matricula"], "LIBRO Nº": df["numero_libro"],
        "VUELO": df["numero_vuelo"], "ORIGEN": df["origen"], "DESTINO": df["destino"],
        "GAL TANQ.": pd.to_numeric(df["galones_tanqueados"], errors="coerce"), "RECIBO COMB.": df["recibo_combustible"],
        "LBS SALIDA": pd.to_numeric(df["lbs_comb_salida"], errors="coerce"), "PAX TOTAL": pd.to_numeric(df["pax_total"], errors="coerce"),
        "PAX TRÁNSITO": pd.to_numeric(df["pax_transito"], errors="coerce"),
        "H. SALIDA": df["hora_salida_min"].map(R.fmt_hora), "H. DESPEGUE": df["hora_despegue_min"].map(R.fmt_hora),
        "H. ATERRIZAJE": df["hora_aterrizaje_min"].map(R.fmt_hora), "H. LLEGADA": df["hora_llegada_min"].map(R.fmt_hora),
        "T. VUELO": df["tiempo_vuelo_min"].map(R.fmt_duracion), "T. NOCTURNO": df["tiempo_nocturno_min"].map(R.fmt_duracion),
        "T. INSTRUM.": df["tiempo_instrumentos_min"].map(R.fmt_duracion), "T. TOTAL": df["tiempo_total_min"].map(R.fmt_duracion),
        "LBS LLEGADA": pd.to_numeric(df["lbs_comb_llegada"], errors="coerce"),
        "LBS USADO": pd.to_numeric(df["lbs_comb_usado"], errors="coerce"),
        "TIEMPO PILOTOS": df["tiempo_pilotos_min"].map(R.fmt_duracion), "PILOTO": df["piloto_nombre"],
        "COPILOTO": df["copiloto_nombre"], "SOPORTE": df["ruta_archivo"].fillna("").map(lambda s: Path(s).name if s else "")})


def vista_fichas(df: pd.DataFrame) -> pd.DataFrame:
    """Manifiestos con los títulos que ve la persona."""
    cols = ["ID", "FECHA", "MATRICULA", "VUELO", "ORIGEN", "DESTINO", "HORA", "PAX TOTAL", "TRIPADIS", "BEBÉS", "PAX TRÁNSITO",
            "CARGA BODEGA (LB)", "CARGA POD (LB)", "CARGA A BORDO (KG)", "EQUIPAJE BODEGA (LB)", "EQUIPAJE POD (LB)", "PAGAN",
            "ADULTOS", "NIÑOS", "COMB. BÁSICO (LBS)", "PILOTO", "COPILOTO", "OBSERVACIONES", "CUADRA", "POR REVISAR", "SOPORTE"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    return pd.DataFrame({
        "ID": df["id"], "FECHA": df["fecha"], "MATRICULA": df["matricula"], "VUELO": df["numero_vuelo"], "ORIGEN": df["origen"],
        "DESTINO": df["destino"], "HORA": df["hora_min"].map(R.fmt_hora), "PAX TOTAL": pd.to_numeric(df["pax_total"], errors="coerce"),
        "TRIPADIS": pd.to_numeric(df["tripadis"], errors="coerce"), "BEBÉS": pd.to_numeric(df["bebes"], errors="coerce"),
        "PAX TRÁNSITO": pd.to_numeric(df["pax_transito"], errors="coerce"),
        "CARGA BODEGA (LB)": pd.to_numeric(df["bodega_carga_lb"], errors="coerce"),
        "CARGA POD (LB)": pd.to_numeric(df["pod_carga_lb"], errors="coerce"),
        "CARGA A BORDO (KG)": pd.to_numeric(df["carga_a_bordo_kg"], errors="coerce"),
        "EQUIPAJE BODEGA (LB)": pd.to_numeric(df["bodega_equipaje_lb"], errors="coerce"),
        "EQUIPAJE POD (LB)": pd.to_numeric(df["pod_equipaje_lb"], errors="coerce"), "PAGAN": pd.to_numeric(df["pagan"], errors="coerce"),
        "ADULTOS": pd.to_numeric(df["zona_adulto"], errors="coerce"), "NIÑOS": pd.to_numeric(df["zona_nimed"], errors="coerce"),
        "COMB. BÁSICO (LBS)": pd.to_numeric(df["combustible_basico_lbs"], errors="coerce"), "PILOTO": df["piloto_nombre"],
        "COPILOTO": df["copiloto_nombre"], "OBSERVACIONES": df["observaciones"],
        "CUADRA": df["valido"].map(lambda v: "—" if R.es_vacio(v) else ("✔" if R.a_int(v) else "✖")), "POR REVISAR": df["motivo_validacion"], "SOPORTE": df["ruta_archivo"].fillna("").map(lambda s: Path(s).name if s else "")})


def vista_plano(df: pd.DataFrame, con_id=True) -> pd.DataFrame:
    """Plano con encabezados oficiales (A..AA). df debe venir de plano_ordenado()."""
    columnas = (["ID"] if con_id else []) + [R.PLANO_HEADERS[c] for c in R.PLANO_CLAVES]
    if df.empty:
        return pd.DataFrame(columns=columnas)
    out = pd.DataFrame({R.PLANO_HEADERS[c]: df[c] if c in df else None for c in R.PLANO_CLAVES})
    if con_id:
        out.insert(0, "ID", df["id"].values)
    return out


def snapshot_area(area: str, desde: str, hasta: str, incluir_liquidacion=False) -> dict:
    """Foto de la información de un área entre dos fechas, para un consolidado."""
    if area == "CONTABILIDAD":
        hojas = {"Combustible": vista_tiquetes(df_tiquetes(desde, hasta)), "Detalle Vuelos": vista_tramos(df_tramos(desde, hasta))}
        if incluir_liquidacion:
            liq, _ = datos_liquidacion(desde, hasta, desde[:7])
            hojas["Liquidación Pilotos"] = liq.drop(columns=["CLAVE"], errors="ignore")
        return hojas
    return {"Plano MO-A3-013": vista_plano(plano_ordenado(desde, hasta), con_id=False),
            "Manifiestos de vuelo": vista_fichas(df_fichas(desde, hasta))}


def _serializar(hojas: dict) -> tuple[bytes, str]:
    """Comprime las tablas de un consolidado para guardarlas."""
    paquete = {n: {"columns": [str(c) for c in df.columns],
                   "data": [[None if R.es_vacio(v) else (v.item() if hasattr(v, "item") else v) for v in fila]
                            for fila in df.itertuples(index=False, name=None)]}
               for n, df in hojas.items()}
    crudo = json.dumps(paquete, ensure_ascii=False, default=str).encode("utf-8")
    return gzip.compress(crudo, compresslevel=6), hashlib.sha256(crudo).hexdigest()


def deserializar_snapshot(blob: bytes) -> dict:
    """Abre las tablas de un consolidado guardado."""
    paquete = json.loads(gzip.decompress(blob).decode("utf-8"))
    return {n: pd.DataFrame(v["data"], columns=v["columns"]) for n, v in paquete.items()}


def _resumen_hojas(hojas: dict) -> dict:
    """Cuántos registros tiene cada tabla del consolidado."""
    return {n: len(df) for n, df in hojas.items()}


def cerrar_dia(area, fecha, usuario) -> tuple[bool, str]:
    """Cierra el día: guarda la foto y no deja editarlo."""
    f = R.normalizar_valor("fecha", fecha)
    if area not in AREAS_CIERRE or not f:
        return False, "Área o fecha no válida."
    if estado_dia(area, f) != "ABIERTO":
        return False, f"El {f} ya está cerrado para {area}."
    if area == "OPERACIONES":
        sincronizar_plano(f, f, SISTEMA)
    respaldo_db(f"antes_cierre_diario_{area}_{f}")
    hojas = snapshot_area(area, f, f)
    blob, sha = _serializar(hojas)
    n = sum(len(df) for df in hojas.values())
    with conexion(True) as con:
        con.execute("INSERT INTO consolidados_diarios (area, fecha, estado, n_registros, resumen, snapshot, sha256, cerrado_por_cedula, "
                    "cerrado_por_nombre, fecha_cierre) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(area, fecha) DO UPDATE SET "
                    "eliminado=0, estado=excluded.estado, n_registros=excluded.n_registros, resumen=excluded.resumen, snapshot=excluded.snapshot, "
                    "sha256=excluded.sha256, cerrado_por_cedula=excluded.cerrado_por_cedula, cerrado_por_nombre=excluded.cerrado_por_nombre, "
                    "fecha_cierre=excluded.fecha_cierre",
                    (area, f, "CERRADO_DIARIO", n, json.dumps(_resumen_hojas(hojas)), blob, sha, usuario.get("cedula"),
                     usuario.get("nombre"), ahora_txt()))
        registrar_auditoria(con, usuario, area, "consolidados_diarios", f"{area}|{f}", "CIERRE_DIARIO", None, "ABIERTO",
                            "CERRADO_DIARIO", f"Cierre diario con cláusula de responsabilidad · {n} registros · sha256 {sha[:16]}")
    return True, f"Día {f} cerrado para {area} ({n} registros)."


def reabrir_dia(area, fecha, usuario, motivo) -> tuple[bool, str]:
    """Vuelve a abrir un día cerrado. Solo Gerencia."""
    f = R.normalizar_valor("fecha", fecha)
    if usuario.get("rol") != "GERENCIA":
        return False, "Solo Gerencia puede reabrir un día."
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo de la reapertura."
    if periodo_mensual_cerrado(area, f[:7]):
        return False, "El mes está cerrado: reabra primero el mes."
    with conexion(True) as con:
        n = con.execute("UPDATE consolidados_diarios SET estado='REABIERTO', reabierto_por_cedula=?, fecha_reapertura=?, "
                        "motivo_reapertura=? WHERE area=? AND fecha=? AND estado='CERRADO_DIARIO'",
                        (usuario.get("cedula"), ahora_txt(), motivo, area, f)).rowcount
        if n:
            registrar_auditoria(con, usuario, "GERENCIA", "consolidados_diarios", f"{area}|{f}", "EDITAR", "estado",
                                "CERRADO_DIARIO", "REABIERTO", motivo)
    return (True, f"Día {f} reabierto para {area}.") if n else (False, "El día no estaba cerrado.")


def cerrar_mes(area, periodo, usuario) -> tuple[bool, str]:
    """Cierra el mes y guarda su consolidado."""
    if not re.fullmatch(r"\d{4}-\d{2}", periodo or ""):
        return False, "Periodo no válido (AAAA-MM)."
    if periodo_mensual_cerrado(area, periodo):
        return False, f"El mes {periodo} ya está cerrado para {area}."
    abiertos = [d for d in dias_con_datos(area, periodo) if estado_dia(area, d) == "ABIERTO"]
    for d in abiertos:
        ok, msg = cerrar_dia(area, d, usuario)
        if not ok:
            return False, f"No se pudo cerrar el día {d}: {msg}"
    anio, mes = int(periodo[:4]), int(periodo[5:])
    ultimo = (date(anio + (mes == 12), mes % 12 + 1, 1) - timedelta(days=1)).isoformat()
    desde = f"{periodo}-01"
    respaldo_db(f"antes_cierre_mensual_{area}_{periodo}")
    hojas = snapshot_area(area, desde, ultimo, incluir_liquidacion=(area == "CONTABILIDAD"))
    blob, sha = _serializar(hojas)
    n = sum(len(df) for df in hojas.values())
    with conexion(True) as con:
        con.execute("INSERT INTO consolidados_mensuales (area, periodo, estado, n_registros, resumen, snapshot, sha256, "
                    "cerrado_por_cedula, cerrado_por_nombre, fecha_cierre) VALUES (?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(area, periodo) DO UPDATE SET eliminado=0, estado=excluded.estado, n_registros=excluded.n_registros, "
                    "resumen=excluded.resumen, snapshot=excluded.snapshot, sha256=excluded.sha256, "
                    "cerrado_por_cedula=excluded.cerrado_por_cedula, cerrado_por_nombre=excluded.cerrado_por_nombre, "
                    "fecha_cierre=excluded.fecha_cierre",
                    (area, periodo, "CERRADO_MENSUAL", n, json.dumps(_resumen_hojas(hojas)), blob, sha, usuario.get("cedula"),
                     usuario.get("nombre"), ahora_txt()))
        registrar_auditoria(con, usuario, area, "consolidados_mensuales", f"{area}|{periodo}", "CIERRE_MENSUAL", None, "ABIERTO",
                            "CERRADO_MENSUAL", f"Cierre mensual · {len(abiertos)} día(s) cerrados en el proceso · sha256 {sha[:16]}")
    _acumular_anual(area, periodo[:4], usuario)
    extra = f" (se cerraron también {len(abiertos)} día(s) pendientes)" if abiertos else ""
    return True, f"Mes {periodo} cerrado para {area}{extra}."


def reabrir_mes(area, periodo, usuario, motivo) -> tuple[bool, str]:
    """Vuelve a abrir un mes cerrado. Solo Gerencia."""
    if usuario.get("rol") != "GERENCIA":
        return False, "Solo Gerencia puede reabrir un mes."
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo de la reapertura."
    anual = consulta("SELECT estado FROM consolidados_anuales WHERE area=? AND anio=?", (area, periodo[:4]))
    if anual and anual[0]["estado"] == "CERRADO_ANUAL":
        return False, "El año está cerrado: no se puede reabrir el mes."
    with conexion(True) as con:
        n = con.execute("UPDATE consolidados_mensuales SET estado='REABIERTO', reabierto_por_cedula=?, fecha_reapertura=?, "
                        "motivo_reapertura=? WHERE area=? AND periodo=? AND estado='CERRADO_MENSUAL'",
                        (usuario.get("cedula"), ahora_txt(), motivo, area, periodo)).rowcount
        if n:
            registrar_auditoria(con, usuario, "GERENCIA", "consolidados_mensuales", f"{area}|{periodo}", "EDITAR", "estado",
                                "CERRADO_MENSUAL", "REABIERTO", motivo)
    if n:
        _acumular_anual(area, periodo[:4], usuario)
    return (True, f"Mes {periodo} reabierto para {area}. Los días siguen cerrados: reabra los que necesite.") if n else \
        (False, "El mes no estaba cerrado.")


def _acumular_anual(area, anio, usuario):
    """Actualiza el consolidado del año con los meses cerrados."""
    meses = consulta("SELECT periodo, snapshot FROM consolidados_mensuales WHERE area=? AND periodo LIKE ? AND "
                     "estado='CERRADO_MENSUAL' ORDER BY periodo", (area, f"{anio}-%"))
    hojas: dict[str, list] = {}
    for m in meses:
        if m["snapshot"]:
            partes = deserializar_snapshot(m["snapshot"])
        else:                                   # el consolidado de ese mes se borró: se arma de nuevo con los datos que siguen en la base
            fin = RV.sumar_meses(date(int(m["periodo"][:4]), int(m["periodo"][5:]), 1), 1) - timedelta(days=1)
            partes = snapshot_area(area, f"{m['periodo']}-01", fin.isoformat(), incluir_liquidacion=(area == "CONTABILIDAD"))
        for nombre, df in partes.items():
            df = df.copy()
            df.insert(0, "PERIODO", m["periodo"])
            hojas.setdefault(nombre, []).append(df)
    combinado = {n: pd.concat(lst, ignore_index=True) for n, lst in hojas.items()}
    blob, sha = _serializar(combinado) if combinado else (None, None)
    n = sum(len(df) for df in combinado.values())
    with conexion(True) as con:
        prev = con.execute("SELECT estado FROM consolidados_anuales WHERE area=? AND anio=?", (area, anio)).fetchone()
        if prev and prev[0] == "CERRADO_ANUAL":
            return
        con.execute("INSERT INTO consolidados_anuales (area, anio, estado, meses_incluidos, n_registros, resumen, snapshot, sha256, "
                    "actualizado_por_cedula, fecha_actualizacion) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(area, anio) DO UPDATE SET "
                    "eliminado=0, meses_incluidos=excluded.meses_incluidos, n_registros=excluded.n_registros, resumen=excluded.resumen, "
                    "snapshot=excluded.snapshot, sha256=excluded.sha256, actualizado_por_cedula=excluded.actualizado_por_cedula, "
                    "fecha_actualizacion=excluded.fecha_actualizacion",
                    (area, anio, "ACUMULANDO", json.dumps([m["periodo"] for m in meses]), n,
                     json.dumps(_resumen_hojas(combinado)), blob, sha, usuario.get("cedula"), ahora_txt()))
        registrar_auditoria(con, usuario, area, "consolidados_anuales", f"{area}|{anio}", "EDITAR", "meses_incluidos", None,
                            [m["periodo"] for m in meses], "Acumulado anual actualizado")


def cerrar_anio(area, anio, usuario) -> tuple[bool, str]:
    """Cierra el año."""
    if usuario.get("rol") != "GERENCIA":
        return False, "Solo Gerencia ejecuta el cierre anual."
    r = consulta("SELECT * FROM consolidados_anuales WHERE area=? AND anio=?", (area, str(anio)))
    if not r:
        return False, "Aún no hay meses cerrados en ese año."
    if r[0]["estado"] == "CERRADO_ANUAL":
        return False, "El año ya está cerrado."
    with conexion(True) as con:
        con.execute("UPDATE consolidados_anuales SET estado='CERRADO_ANUAL', cerrado_por_cedula=?, fecha_cierre=? WHERE area=? AND anio=?",
                    (usuario.get("cedula"), ahora_txt(), area, str(anio)))
        registrar_auditoria(con, usuario, "GERENCIA", "consolidados_anuales", f"{area}|{anio}", "CIERRE_ANUAL", None,
                            "ACUMULANDO", "CERRADO_ANUAL", f"Cierre anual · meses {r[0]['meses_incluidos']}")
    return True, f"Año {anio} cerrado para {area}."


def obtener_consolidado(nivel, area, periodo) -> tuple[dict | None, dict | None]:
    """Consolidado guardado de un día, mes o año."""
    tabla, col = {"DIARIO": ("consolidados_diarios", "fecha"), "MENSUAL": ("consolidados_mensuales", "periodo"),
                  "ANUAL": ("consolidados_anuales", "anio")}[nivel]
    r = consulta(f"SELECT * FROM {tabla} WHERE area=? AND {col}=?", (area, str(periodo)))
    if not r or not r[0].get("snapshot") or r[0].get("eliminado"):
        return None, ({k: v for k, v in r[0].items() if k != "snapshot"} if r else None)
    meta = {k: v for k, v in r[0].items() if k != "snapshot"}
    blob = r[0]["snapshot"]
    hojas = deserializar_snapshot(blob)
    crudo = gzip.decompress(blob)
    meta["integro"] = hashlib.sha256(crudo).hexdigest() == r[0]["sha256"]
    return hojas, meta


def df_consolidados(nivel, area=None) -> pd.DataFrame:
    """Lista de consolidados guardados de un área."""
    tabla, col = {"DIARIO": ("consolidados_diarios", "fecha"), "MENSUAL": ("consolidados_mensuales", "periodo"),
                  "ANUAL": ("consolidados_anuales", "anio")}[nivel]
    q = f"SELECT * FROM {tabla} WHERE eliminado=0" + (" AND area=?" if area else "") + f" ORDER BY {col} DESC"
    df = df_sql(q, (area,) if area else ())
    return df.drop(columns=["snapshot"], errors="ignore")


# ============================================================
# Hallazgos de auditoría
# ============================================================
COLS_HALLAZGO = ["SEVERIDAD", "AREA", "CATEGORIA", "TABLA", "REGISTRO_ID", "FECHA", "MATRICULA", "DETALLE",
                 "ACCION_SUGERIDA", "RESPONSABLE_CEDULA", "RESPONSABLE_NOMBRE", "ULTIMO_EDITOR_CEDULA", "ULTIMO_EDITOR_NOMBRE"]


def guardar_auditoria(ambito, desde, hasta, hallazgos: pd.DataFrame, resumen, uso_ia, usuario) -> int:
    """Guarda el resultado de una revisión automática."""
    with conexion(True) as con:
        cur = con.execute("INSERT INTO auditorias_ia (fecha, ambito, desde, hasta, ejecutada_por_cedula, ejecutada_por_nombre, "
                          "n_hallazgos, resumen, uso_ia) VALUES (?,?,?,?,?,?,?,?,?)",
                          (ahora_txt(), ambito, str(desde), str(hasta), usuario.get("cedula"), usuario.get("nombre"),
                           len(hallazgos), R.texto(resumen)[:20000], 1 if uso_ia else 0))
        aid = cur.lastrowid
        for h in hallazgos.to_dict("records"):
            con.execute("INSERT INTO hallazgos (auditoria_id, severidad, area, categoria, tabla, registro_id, fecha_ref, matricula, "
                        "detalle, accion_sugerida, responsable_cedula, responsable_nombre, ultimo_editor_cedula, ultimo_editor_nombre) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [aid] + [None if R.es_vacio(h.get(c)) else str(h.get(c)) for c in COLS_HALLAZGO])
        registrar_auditoria(con, usuario, ambito, "auditorias_ia", aid, "AUDITORIA_IA", None, None,
                            {"hallazgos": len(hallazgos), "desde": str(desde), "hasta": str(hasta), "uso_ia": bool(uso_ia)},
                            f"Auditoría {ambito}")
    return aid


def df_auditorias(ambito=None) -> pd.DataFrame:
    """Revisiones automáticas anteriores."""
    q = "SELECT * FROM auditorias_ia" + (" WHERE ambito=?" if ambito else "") + " ORDER BY id DESC"
    return df_sql(q, (ambito,) if ambito else ())


def df_hallazgos_recientes(desde=None, hasta=None) -> pd.DataFrame:
    """Hallazgos de la auditoría más reciente de cada ámbito (sin duplicar el mismo registro/categoría)."""
    ids = [r["id"] for r in consulta("SELECT MAX(id) id FROM auditorias_ia GROUP BY ambito") if r["id"]]
    if not ids:
        return pd.DataFrame(columns=["auditoria_id"] + [c.lower() for c in COLS_HALLAZGO])
    q = f"SELECT * FROM hallazgos WHERE auditoria_id IN ({','.join('?' * len(ids))})"
    df = df_sql(q, tuple(ids))
    if desde or hasta:
        d, h = _rango(desde, hasta)
        df = df[df["fecha_ref"].fillna("").between(d, h) | df["fecha_ref"].isna()]
    return df.drop_duplicates(subset=["categoria", "tabla", "registro_id"])


# ============================================================
# Respaldos
# ============================================================
def respaldo_db(motivo="manual") -> Path:
    """Copia la base en la carpeta de respaldos del servidor."""
    RESPALDOS_DIR.mkdir(parents=True, exist_ok=True)
    seguro = re.sub(r"[^A-Za-z0-9_-]", "_", motivo)[:60]
    destino = RESPALDOS_DIR / f"moon_{ahora():%Y%m%d_%H%M%S}_{seguro}.db"
    src = sqlite3.connect(DB_PATH, timeout=30)
    dst = sqlite3.connect(destino)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    retener = int(get_param("respaldo_retencion", 60) or 60)
    archivos = sorted([a for a in RESPALDOS_DIR.glob("moon_*.db") if "_antes_v" not in a.name], key=lambda p: p.stat().st_mtime, reverse=True)
    for viejo in archivos[retener:]:
        try:
            viejo.unlink()
        except OSError:
            pass
    return destino


def respaldo_diario_si_corresponde():
    """Hace la copia del día si todavía no existe."""
    if get_meta("ultimo_respaldo_diario") != hoy().isoformat():
        respaldo_db("diario")
        set_meta("ultimo_respaldo_diario", hoy().isoformat())


def listar_respaldos() -> list[dict]:
    """Copias guardadas en el servidor."""
    return [{"archivo": p.name, "tamano_kb": round(p.stat().st_size / 1024, 1),
             "fecha": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")}
            for p in sorted(RESPALDOS_DIR.glob("moon_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)]


def bytes_respaldo_actual() -> bytes:
    """Copia completa de la base, lista para descargar."""
    p = respaldo_db("descarga_gerencia")
    return p.read_bytes()


# ============================================================
# Datasets analíticos (Gerencia)
# ============================================================
def dataset_vuelos(desde=None, hasta=None) -> pd.DataFrame:
    """Un registro por vuelo (fila del plano) enriquecido con libro, tripulación, flota y libras usadas."""
    d, h = _rango(desde, hasta)
    df = df_sql(
        "SELECT p.id, p.fecha_local, p.hora_local_min, p.matricula, p.tipo_equipo, p.nro_vuelo, p.origen, p.destino, p.tipo_vuelo, "
        "p.pax_bordo, p.pax_transito, p.sillas_ofrecidas, p.carga_ofrecida, p.carga_bordo, p.carga_real, p.combustible_consumido, "
        "p.horas_bloque, p.horas_vuelo, p.fuente, t.lbs_comb_usado, t.tiempo_vuelo_min, t.tiempo_total_min, "
        "l.piloto_nombre, l.piloto_cedula, l.copiloto_nombre, l.copiloto_cedula, a.modelo_codigo, m.factor_conversion_lbs_gal "
        "FROM operaciones_plano p LEFT JOIN tramos_vuelo t ON t.id=p.tramo_id LEFT JOIN libros_vuelo l ON l.id=t.libro_id "
        "LEFT JOIN aeronaves a ON a.matricula = ('HK-' || SUBSTR(p.matricula, 3)) "
        "LEFT JOIN modelos_aeronave m ON m.codigo = COALESCE(a.modelo_codigo, p.tipo_equipo) "
        "WHERE p.eliminado=0 AND COALESCE(p.fecha_local,'') BETWEEN ? AND ?", (d, h))
    if df.empty:
        return df
    df["FECHA"] = pd.to_datetime(df["fecha_local"], errors="coerce")
    df = df[df["FECHA"].notna()].copy()
    df["MES"] = df["FECHA"].dt.strftime("%Y-%m")
    df["ANIO"] = df["FECHA"].dt.year.astype(str)
    df["MES_NUM"] = df["FECHA"].dt.month
    df["MATRICULA"] = df["matricula"].fillna("").map(lambda m: R.norm_matricula(m) or "SIN DATO")
    df["MODELO"] = df["modelo_codigo"].fillna(df["tipo_equipo"]).fillna("SIN MODELO")
    df["TIPO_VUELO"] = df["tipo_vuelo"].fillna("SIN TIPO")
    df["ORIGEN"] = df["origen"].fillna("SIN DATO")
    df["RUTA"] = df["origen"].fillna("?") + "-" + df["destino"].fillna("?")
    df["NRO_VUELO"] = df["nro_vuelo"].fillna("")
    df["PILOTO"] = df["piloto_nombre"].fillna("").map(lambda s: R.texto(s).title() or "SIN DATO")
    df["COPILOTO"] = df["copiloto_nombre"].fillna("").map(lambda s: R.texto(s).title() or "SIN DATO")
    num = lambda c: pd.to_numeric(df[c], errors="coerce")
    df["PAX"] = num("pax_bordo").fillna(0)
    df["SILLAS"] = num("sillas_ofrecidas")
    df["CARGA_BORDO"] = num("carga_bordo").fillna(0)
    df["CARGA_OFRECIDA"] = num("carga_ofrecida")
    df["GAL_ESTANDAR"] = num("combustible_consumido")
    factor = num("factor_conversion_lbs_gal")
    lbs = num("lbs_comb_usado")
    df["GAL_REAL"] = (lbs / factor).where((factor > 0) & lbs.notna())
    df["MIN_VUELO"] = num("tiempo_vuelo_min").fillna(df["horas_vuelo"].map(R.parse_duracion))
    df["MIN_BLOQUE"] = num("tiempo_total_min").fillna(df["horas_bloque"].map(R.parse_duracion))
    df["MIN_VUELO"] = pd.to_numeric(df["MIN_VUELO"], errors="coerce").fillna(0)
    df["MIN_BLOQUE"] = pd.to_numeric(df["MIN_BLOQUE"], errors="coerce").fillna(0)
    df["GAL"] = df["GAL_REAL"].fillna(df["GAL_ESTANDAR"])
    df["VUELOS"] = 1
    return df


def dataset_combustible(desde=None, hasta=None) -> pd.DataFrame:
    """Recibos preparados para los gráficos."""
    df = df_tiquetes(desde, hasta)
    if df.empty:
        return df
    df["FECHA"] = pd.to_datetime(df["fecha_consumo"], errors="coerce")
    df = df[df["FECHA"].notna()].copy()
    df["MES"] = df["FECHA"].dt.strftime("%Y-%m")
    df["ANIO"] = df["FECHA"].dt.year.astype(str)
    df["MES_NUM"] = df["FECHA"].dt.month
    df["ESTACION"] = df["estacion"].fillna("SIN DATO")
    df["MATRICULA"] = df["matricula"].fillna("SIN DATO")
    df["PILOTO"] = df["piloto_nombre"].fillna("").map(lambda s: R.texto(s).title() or "SIN DATO")
    df["GALONES"] = pd.to_numeric(df["galones"], errors="coerce").fillna(0)
    df["VALOR_TOTAL"] = pd.to_numeric(df["valor_total"], errors="coerce")
    df["VALOR_UNIT"] = pd.to_numeric(df["valor_unit"], errors="coerce")
    return df


# ============================================================
# ============================================================
# VERSIÓN 4 · Tablas de gestión editables, tarifas, OKR/KPI, vencimientos, peso y balance,
#             itinerario, facturación del proveedor, Siigo y respaldos externos
# ============================================================
# ============================================================
def version_datos() -> int:
    """Cambia con cualquier escritura del sistema: sirve como llave de caché de los tableros."""
    return _VERSION_DATOS


# ------------------------------------------------------------
# Tablas de gestión: guardado genérico con lista blanca, validación, bitácora y borrado lógico
# ------------------------------------------------------------
TABLAS_GESTION = {
    "tarifas_combustible": {"etiqueta": "Tarifa de combustible", "obligatorios": ["producto", "vigente_desde"],
                            "campos": {"proveedor": "mayus", "producto": "producto", "estacion": "iata", "vigente_desde": "fecha", "vigente_hasta": "fecha",
                                       "precio_galon": "real", "fuente": "texto", "notas": "texto"}},
    "tarifas_tripulacion": {"etiqueta": "Tarifa de tripulación", "obligatorios": ["vigente_desde", "valor_hora"],
                            "campos": {"categoria": "enum:PTL|PCA", "cedula": "digitos", "nombre": "texto", "valor_hora": "real",
                                       "vigente_desde": "fecha", "vigente_hasta": "fecha", "notas": "texto"}},
    "okr_objetivos": {"etiqueta": "Objetivo (OKR)", "obligatorios": ["periodo", "empleado_cedula", "titulo"],
                      "campos": {"periodo": "mayus", "area": "mayus", "empleado_cedula": "digitos", "titulo": "texto",
                                 "descripcion": "texto", "peso": "real", "estado": "enum:ACTIVO|CERRADO|CANCELADO"}},
    "okr_resultados": {"etiqueta": "Resultado clave", "obligatorios": ["objetivo_id", "descripcion"],
                       "campos": {"objetivo_id": "entero", "descripcion": "texto", "unidad": "texto", "valor_inicial": "real",
                                  "meta": "real", "valor_actual": "real", "sentido": "enum:MAYOR|MENOR", "peso": "real",
                                  "nota_avance": "texto"}},
    "kpi_definiciones": {"etiqueta": "KPI", "obligatorios": ["nombre"],
                         "campos": {"area": "mayus", "empleado_cedula": "digitos", "nombre": "texto", "descripcion": "texto",
                                    "unidad": "texto", "meta": "real", "sentido": "enum:MAYOR|MENOR",
                                    "frecuencia": "enum:MENSUAL|TRIMESTRAL", "peso": "real"}},
    "kpi_mediciones": {"etiqueta": "Medición de KPI", "obligatorios": ["kpi_id", "periodo"],
                       "campos": {"kpi_id": "entero", "periodo": "mayus", "valor": "real", "nota": "texto"}},
    "okr_tareas": {"etiqueta": "Tarea", "obligatorios": ["empleado_cedula", "titulo"],
                   "campos": {"empleado_cedula": "digitos", "area": "mayus", "objetivo_id": "entero", "kpi_id": "entero",
                              "titulo": "texto", "descripcion": "texto", "fecha_limite": "fecha",
                              "estado": "enum:PENDIENTE|CUMPLIDA|NO_CUMPLIDA", "comentario_empleado": "texto",
                              "validacion_director": "enum:PENDIENTE|APROBADA|RECHAZADA", "comentario_director": "texto"}},
    "vencimientos": {"etiqueta": "Vencimiento", "obligatorios": ["tipo_entidad", "entidad", "documento"],
                     "campos": {"tipo_entidad": "enum:AERONAVE|TRIPULANTE", "entidad": "texto", "nombre_entidad": "texto",
                                "documento": "texto", "numero": "texto", "fecha_expedicion": "fecha", "fecha_vencimiento": "fecha",
                                "critico": "bool", "notas": "texto"}},
    "aeropuertos": {"etiqueta": "Aeropuerto", "obligatorios": ["iata"],
                    "campos": {"iata": "iata", "nombre": "texto", "ciudad": "texto", "longitud_pista_m": "real",
                               "peso_max_despegue_kg": "real", "notas": "texto"}},
    "itinerario": {"etiqueta": "Vuelo programado", "obligatorios": ["fecha"],
                   "campos": {"fecha": "fecha", "matricula": "matricula", "numero_vuelo": "digitos", "origen": "iata",
                              "destino": "iata", "hora_salida_min": "hora", "hora_llegada_min": "hora", "tipo_vuelo": "enum:R|A|C",
                              "estado": "enum:PROGRAMADO|CANCELADO", "notas": "texto"}},
    "centros_costo": {"etiqueta": "Centro de costos", "obligatorios": ["matricula", "codigo"],
                      "campos": {"matricula": "matricula", "codigo": "texto", "nombre": "texto"}},
    "catalogo_rutas": {"etiqueta": "Vuelo del catálogo", "obligatorios": ["numero_vuelo"],
                       "campos": {"numero_vuelo": "digitos", "origen": "iata", "destino": "iata", "hora": "hora_txt",
                                  "tipo_vuelo": "enum:R|A|C", "combustible_estandar": "real", "ruta": "texto", "fuente": "texto",
                                  "vigente_desde": "fecha"}},
    "rutas_charter": {"etiqueta": "Ruta chárter", "obligatorios": ["origen", "destino", "combustible_galones"],
                      "campos": {"origen": "iata", "destino": "iata", "modelo_codigo": "mayus", "combustible_galones": "real"}},
    "facturas_combustible": {"etiqueta": "Línea de factura", "obligatorios": [],
                             "campos": {"numero_factura": "texto", "recibo": "texto", "fecha": "fecha", "estacion": "texto",
                                        "producto": "producto", "matricula": "matricula", "galones": "real", "precio_galon": "real",
                                        "valor_total": "real"}},
}
TABLAS_GESTION.update({
    "proveedores_combustible": {"etiqueta": "Proveedor", "obligatorios": ["nombre"],
                                "campos": {"nombre": "mayus", "nit": "texto", "limite_pesos": "real", "limite_dias": "real",
                                           "bolsa_desde": "fecha", "notas": "texto"}},
    "bolsa_combustible_movimientos": {"etiqueta": "Movimiento de la bolsa", "obligatorios": ["proveedor", "fecha", "tipo", "valor"],
                                      "campos": {"proveedor": "mayus", "fecha": "fecha", "tipo": "enum:RECARGA|AJUSTE", "valor": "real",
                                                 "nota": "texto", "soporte": "texto"}},
    "tratamiento_iva_destino": {"etiqueta": "Tratamiento del IVA", "obligatorios": ["destino", "tratamiento"],
                                "campos": {"destino": "iata", "tratamiento": "enum:IVA DESCONTABLE|IVA MAYOR VALOR DEL GASTO",
                                           "cuenta_gasto": "texto", "cuenta_iva": "texto", "notas": "texto"}},
    "facturas_iva": {"etiqueta": "Factura electrónica", "obligatorios": ["numero"],
                     "campos": {"numero": "texto", "fecha": "fecha", "proveedor": "mayus", "nit": "texto", "galones": "real",
                                "base": "real", "iva": "real", "total": "real", "archivo": "texto"}},
    "tiempos_ruta_pilotos": {"etiqueta": "Tiempo por ruta", "obligatorios": ["origen", "destino", "minutos", "vigente_desde"],
                             "campos": {"origen": "iata", "destino": "iata", "minutos": "entero", "vigente_desde": "fecha",
                                        "vigente_hasta": "fecha", "notas": "texto"}},
    "cxp_documentos": {"etiqueta": "Cuenta por pagar", "obligatorios": ["empresa", "saldo"],
                       "campos": {"empresa": "texto", "moneda": "mayus", "nit": "texto", "proveedor": "texto", "codigo": "mayus",
                                  "documento": "texto", "vencimiento": "fecha", "saldo": "real", "estado": "enum:PENDIENTE|NO PAGAR|PAGADA",
                                  "nota": "texto", "archivo": "texto"}},
    "catalogo_licencias": {"etiqueta": "Licencia o curso", "obligatorios": ["nombre"],
                           "campos": {"nombre": "texto", "tipo": "texto", "aplica_a": "texto", "entidad_emisora": "texto",
                                      "vigencia_meses": "entero", "dias_aviso": "entero", "critico_para_volar": "bool"}},
    "licencias_personal": {"etiqueta": "Licencia de la persona", "obligatorios": ["cedula", "licencia_id"],
                           "campos": {"cedula": "digitos", "licencia_id": "entero", "numero_documento": "texto", "fecha_realizacion": "fecha",
                                      "fecha_vencimiento": "fecha", "dias_aviso": "entero", "soporte": "texto", "notas": "texto",
                                      "vigente": "entero"}},
    "tipos_solicitud": {"etiqueta": "Tipo de solicitud", "obligatorios": ["nombre", "familia"],
                        "campos": {"nombre": "texto", "familia": "enum:PQRS|COMPRA", "dias_respuesta": "entero"}},
    "buzon_categorias": {"etiqueta": "Categoría", "obligatorios": ["nombre"], "campos": {"nombre": "texto"}},
})
TABLAS_GESTION.update(V6.TABLAS_GESTION)
for _t, _c in V6.CAMPOS_NUEVOS.items():
    TABLAS_GESTION[_t]["campos"].update(_c)
_ORDEN_GESTION = {"proveedores_servicio": "empresa", "cxp_abonos": "fecha DESC, id DESC", "subequipos": "nombre", "okr_comentarios": "id DESC",
                  "proveedores_combustible": "nombre", "bolsa_combustible_movimientos": "fecha DESC, id DESC", "tratamiento_iva_destino": "destino",
                  "facturas_iva": "fecha DESC, id DESC", "tiempos_ruta_pilotos": "origen, destino, vigente_desde",
                  "cxp_documentos": "proveedor, vencimiento", "catalogo_licencias": "nombre", "licencias_personal": "fecha_vencimiento",
                  "tipos_solicitud": "id", "buzon_categorias": "id","tarifas_combustible": "vigente_desde DESC, producto, estacion", "tarifas_tripulacion": "vigente_desde DESC",
                  "vencimientos": "fecha_vencimiento", "aeropuertos": "iata", "itinerario": "fecha, hora_salida_min",
                  "centros_costo": "matricula", "okr_objetivos": "periodo DESC, id", "okr_tareas": "fecha_limite, id",
                  "kpi_definiciones": "id", "kpi_mediciones": "periodo DESC", "okr_resultados": "id",
                  "facturas_combustible": "fecha, id", "catalogo_rutas": "CAST(numero_vuelo AS INTEGER), numero_vuelo",
                  "rutas_charter": "origen, destino"}


def _normalizar_gestion(tabla: str, campo: str, v):
    """Convierte un dato de una tabla de gestión a su tipo."""
    tipo = TABLAS_GESTION[tabla]["campos"][campo]
    if tipo == "bool":
        if R.es_vacio(v):
            return None
        return 1 if (v is True or R.sin_tildes(R.texto(v)).upper() in ("1", "SI", "S", "X", "TRUE", "VERDADERO")) else 0
    if tipo == "hora_txt":
        h = R.parse_hora(v)
        return R.fmt_hora(h) if h is not None else None
    if tabla == "vencimientos" and campo == "entidad":
        t = R.texto(v)
        return (R.norm_matricula(t) if t.upper().replace("-", "").startswith("HK") else (R.solo_digitos(t) or t.upper())) or None
    return R.normalizar_valor(tipo, v)


def df_gestion(tabla: str, where: str = "", params=(), incluir_inactivos=False) -> pd.DataFrame:
    """Filas activas de una tabla de gestión (ver TABLAS_GESTION)."""
    if tabla not in TABLAS_GESTION and tabla != "evaluaciones_desempeno":
        raise ValueError("Tabla no permitida")
    q = f"SELECT * FROM {tabla} WHERE " + ("1=1" if incluir_inactivos else "activo=1") + (f" AND ({where})" if where else "")
    return df_sql(q + f" ORDER BY {_ORDEN_GESTION.get(tabla, 'id')}", tuple(params))


def _completar_gestion(tabla: str, fila: dict) -> dict:
    """Campos derivados que el sistema mantiene coherentes (no se digitan)."""
    if tabla == "catalogo_rutas":
        o, d = fila.get("origen"), fila.get("destino")
        fila["ruta"] = f"{o}-{d}" if o and d else fila.get("ruta")
        fila["fuente"] = fila.get("fuente") or "MANUAL"
    return fila


def _validar_fila_gestion(tabla: str, fila: dict) -> list[str]:
    """Lista de errores de una fila antes de guardarla."""
    errores = [f"falta {c.replace('_', ' ')}" for c in TABLAS_GESTION[tabla]["obligatorios"] if R.es_vacio(fila.get(c))]
    d, h = R.parse_fecha(fila.get("vigente_desde")), R.parse_fecha(fila.get("vigente_hasta"))
    if d and h and h < d:
        errores.append("la vigencia 'hasta' es anterior a 'desde'")
    for c in ("precio_galon", "valor_hora", "meta", "peso_max_despegue_kg", "longitud_pista_m"):
        if c in fila and fila.get(c) is not None and R.a_float(fila.get(c)) is not None and R.a_float(fila.get(c)) < 0:
            errores.append(f"{c.replace('_', ' ')} no puede ser negativo")
    if tabla == "tarifas_tripulacion" and R.es_vacio(fila.get("categoria")) and R.es_vacio(fila.get("cedula")):
        errores.append("indique la categoría (PTL/PCA) o la cédula del tripulante")
    if tabla == "bolsa_combustible_movimientos":
        v = R.a_float(fila.get("valor"))
        if fila.get("tipo") == "RECARGA" and (v or 0) <= 0:
            errores.append("la recarga debe ser mayor que cero")
        if fila.get("tipo") == "AJUSTE" and len(R.texto(fila.get("nota"))) < 5:
            errores.append("explique el motivo del ajuste en la nota")
    if tabla == "tiempos_ruta_pilotos" and not 0 < (R.a_int(fila.get("minutos")) or 0) < 1000:
        errores.append("los minutos deben estar entre 1 y 999")
    if tabla == "catalogo_rutas" and fila.get("origen") and fila.get("destino") and (len(fila["origen"]) != 3 or len(fila["destino"]) != 3):
        errores.append("origen y destino deben tener 3 letras")
    if tabla == "okr_resultados" and R.a_float(fila.get("meta")) is not None and R.a_float(fila.get("valor_inicial")) is not None \
            and R.a_float(fila.get("meta")) == R.a_float(fila.get("valor_inicial")):
        errores.append("la meta debe ser distinta del valor inicial")
    return errores


def guardar_gestion(tabla: str, nuevas: list[dict], editadas: dict, eliminadas: list, usuario: dict, motivo: str,
                    modulo: str, fijos: dict | None = None) -> tuple[bool, str, list[str]]:
    """Guarda de una sola vez (todo o nada) las filas nuevas, editadas {id: {campo: valor}} y eliminadas (lógico).
    'fijos' son valores que el sistema impone a las filas nuevas (p. ej. el empleado o el objetivo)."""
    if tabla not in TABLAS_GESTION:
        return False, "Tabla no editable.", []
    spec = TABLAS_GESTION[tabla]
    if len(R.texto(motivo)) < 5:
        return False, "Escriba el motivo (mínimo 5 caracteres).", []
    if eliminadas and tabla in V6.PAPELERA and not puede_borrar(usuario, V6.PAPELERA[tabla]["permiso"]):
        return False, "No tiene permiso para borrar aquí. Pídalo a su director o a Gerencia. No se guardó nada.", []
    errores, inserts, updates = [], [], []
    for i, fila in enumerate(nuevas or [], 1):
        if all(R.es_vacio(v) for k, v in fila.items() if k in spec["campos"]):
            continue
        limpio = {}
        for c in spec["campos"]:
            v = (fijos or {}).get(c, fila.get(c))
            nv = _normalizar_gestion(tabla, c, v)
            if nv is None and not R.es_vacio(v):
                errores.append(f"Fila nueva {i}: '{v}' no es válido en {c.replace('_', ' ')}.")
            limpio[c] = nv
        limpio = _completar_gestion(tabla, limpio)
        errs = _validar_fila_gestion(tabla, limpio)
        errores += [f"Fila nueva {i}: {e}." for e in errs]
        inserts.append(limpio)
    for rid, camb in (editadas or {}).items():
        rid = int(rid)
        limpio = {}
        for c, v in camb.items():
            if c not in spec["campos"]:
                continue
            nv = _normalizar_gestion(tabla, c, v)
            if nv is None and not R.es_vacio(v):
                errores.append(f"Registro #{rid}: '{v}' no es válido en {c.replace('_', ' ')}.")
            limpio[c] = nv
        updates.append((rid, limpio))
    if errores:
        return False, "No se guardó nada: corrija los datos señalados.", errores
    n_ins = n_upd = n_del = 0
    t = ahora_txt()
    try:
        with conexion(True) as con:
            for fila in inserts:
                presentes = {k: v for k, v in fila.items() if v is not None}   # lo vacío toma el valor por defecto de la tabla
                cols = list(presentes) + ["activo", "creado_por_cedula", "creado_por_nombre", "fecha_creacion", "hash_integridad"]
                vals = list(presentes.values()) + [1, usuario.get("cedula"), usuario.get("nombre"), t, R.huella(fila)]
                cur = con.execute(f"INSERT INTO {tabla} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
                registrar_auditoria(con, usuario, modulo, tabla, cur.lastrowid, "CREAR", None, None, fila, motivo)
                n_ins += 1
            for rid, limpio in updates:
                actual = _fila(con, f"SELECT * FROM {tabla} WHERE id=? AND activo=1", (rid,))
                if not actual:
                    raise ValueError(f"El registro #{rid} ya no existe.")
                cambios = {k: v for k, v in limpio.items()
                           if str(v if v is not None else "") != str(actual.get(k) if actual.get(k) is not None else "")
                           and not (isinstance(v, (int, float)) and R.a_float(actual.get(k)) is not None
                                    and abs(float(v) - float(R.a_float(actual.get(k)))) < 1e-9)}
                if not cambios:
                    continue
                final = _completar_gestion(tabla, {**{k: actual.get(k) for k in spec["campos"]}, **cambios})
                for k in spec["campos"]:
                    if k not in cambios and str(final.get(k)) != str(actual.get(k)) and final.get(k) is not None:
                        cambios[k] = final[k]
                errs = _validar_fila_gestion(tabla, final)
                if errs:
                    raise ValueError(f"Registro #{rid}: " + "; ".join(errs) + ".")
                if tabla == "catalogo_rutas" and set(cambios) & {"tipo_vuelo", "combustible_estandar", "origen", "destino"}:
                    # Un vuelo que cambia no reescribe el pasado: se cierra la versión anterior y nace una nueva
                    desde = cambios.get("vigente_desde") or hoy().replace(day=1).isoformat()
                    if desde > (actual.get("vigente_desde") or ""):
                        _cerrar_vigencia(con, actual, desde, usuario)
                        nid = _insertar_vuelo_catalogo(con, final, desde, usuario, "MANUAL")
                        for k, v in cambios.items():
                            registrar_auditoria(con, usuario, modulo, tabla, nid, "EDITAR", k, actual.get(k), v, motivo)
                        n_upd += 1
                        continue
                todo = {**cambios, "actualizado_por_cedula": usuario.get("cedula"), "fecha_actualizacion": t,
                        "hash_integridad": R.huella(final)}
                con.execute(f"UPDATE {tabla} SET {','.join(k + '=?' for k in todo)} WHERE id=?", list(todo.values()) + [rid])
                for k, v in cambios.items():
                    registrar_auditoria(con, usuario, modulo, tabla, rid, "EDITAR", k, actual.get(k), v, motivo)
                n_upd += 1
            for rid in eliminadas or []:
                rid = int(rid)
                if con.execute(f"UPDATE {tabla} SET activo=0, actualizado_por_cedula=?, fecha_actualizacion=? WHERE id=? AND activo=1",
                               (usuario.get("cedula"), t, rid)).rowcount:
                    registrar_auditoria(con, usuario, modulo, tabla, rid, "ELIMINAR", None, None, None, motivo)
                    _a_papelera(con, tabla, rid, usuario, motivo)
                    n_del += 1
    except sqlite3.IntegrityError as exc:
        txt = str(exc)
        if "NOT NULL" in txt:
            campo = txt.rsplit(".", 1)[-1].replace("_", " ")
            return False, f"Falta el dato obligatorio '{campo}'. No se guardó nada.", []
        return False, "Ya existe un registro activo con esos mismos datos clave (duplicado). No se guardó nada.", []
    except ValueError as exc:
        return False, str(exc), []
    partes = [f"{n} {t2}" for n, t2 in ((n_ins, "nuevo(s)"), (n_upd, "editado(s)"), (n_del, "enviado(s) a la papelera")) if n]
    return True, f"{spec['etiqueta']}: " + (", ".join(partes) if partes else "sin cambios") + ".", []


# ------------------------------------------------------------
# Tarifas
# ------------------------------------------------------------
def precio_vigente(producto, estacion, fecha, proveedor=None) -> tuple[float | None, dict | None]:
    """Precio del galón para un producto, aeropuerto y fecha."""
    return R.precio_combustible_vigente(_lista(df_gestion("tarifas_combustible")), producto, estacion, fecha, proveedor)


def calcular_valor_combustible(galones, precio_galon) -> tuple[float | None, str | None]:
    """Valor del recibo con la fórmula configurada."""
    p = params_dict()
    return R.valor_combustible(galones, precio_galon, p.get("formula_valor_combustible"),
                               {"sobretasa_galon": p.get("sobretasa_galon"), "iva_pct": p.get("iva_pct"),
                                "descuento_pct": p.get("descuento_pct")})


def valorizar_tiquetes_pendientes(desde, hasta, usuario, motivo, modulo="CONTABILIDAD") -> tuple[int, list[str], int]:
    """Aplica la tarifa vigente (estación + fecha) a los recibos sin precio. Devuelve (aplicados, errores, sin_tarifa)."""
    tiq = df_tiquetes(desde, hasta)
    tiq = tiq[tiq["valor_unit"].isna()] if not tiq.empty else tiq
    tarifas = _lista(df_gestion("tarifas_combustible"))
    n, errores, sin = 0, [], 0
    for q in _lista(tiq):
        precio, t = R.precio_combustible_vigente(tarifas, q.get("producto"), q.get("estacion"), q.get("fecha_consumo"), q.get("proveedor"))
        if precio is None:
            sin += 1
            continue
        ok, msg, k = actualizar_registro("combustible_tiquetes", q["id"], {"valor_unit": precio}, usuario,
                                         f"{motivo} · tarifa vigente #{t.get('id')}", modulo)
        n += 1 if ok and k else 0
        if not ok:
            errores.append(msg)
    return n, errores, sin


def recalcular_valores_combustible(desde, hasta, usuario, motivo) -> tuple[int, list[str]]:
    """Recalcula VALOR TOTAL de los recibos con precio cuando cambia la fórmula del valor del combustible."""
    tiq = df_tiquetes(desde, hasta)
    n, errores = 0, []
    for q in _lista(tiq):
        if q.get("valor_unit") is None:
            continue
        vt, err = calcular_valor_combustible(q.get("galones"), q.get("valor_unit"))
        if err:
            return n, [f"La fórmula no se puede evaluar: {err}"]
        if vt is not None and R.a_float(q.get("valor_total")) != vt:
            ok, msg, k = actualizar_registro("combustible_tiquetes", q["id"], {"valor_total": vt}, usuario, motivo, "CONTABILIDAD")
            n += 1 if ok and k else 0
            if not ok:
                errores.append(msg)
    return n, errores


def tiquete_para_vuelo(fila_plano: dict) -> tuple[dict | None, list[dict]]:
    """Recibo que corresponde a una fila del plano: primero el recibo anotado en el tramo, luego la estación de
    origen del vuelo y la hora más cercana antes de la salida. Devuelve (mejor, todos_los_del_dia)."""
    fecha, mat = fila_plano.get("fecha_local"), R.norm_matricula(fila_plano.get("matricula"))
    del_dia = consulta("SELECT t.*, d.ruta_archivo FROM combustible_tiquetes t LEFT JOIN documentos d ON d.id=t.documento_id "
                       "WHERE t.eliminado=0 AND t.fecha_consumo=? AND t.matricula=? ORDER BY t.hora_min", (fecha, mat))
    if not del_dia:
        return None, []
    recibo = None
    if not R.es_vacio(fila_plano.get("tramo_id")):
        r = consulta("SELECT recibo_combustible, hora_salida_min FROM tramos_vuelo WHERE id=?", (int(fila_plano["tramo_id"]),))
        recibo = R.solo_digitos(r[0]["recibo_combustible"]) if r else None
    origen, hora = R.norm_iata(fila_plano.get("origen")), R.a_int(fila_plano.get("hora_local_min"))
    mejor, mejor_s = None, -1.0
    for q in del_dia:
        s = 0.0
        rq = {R.solo_digitos(q.get("recibo"))[-5:], R.solo_digitos(q.get("numero_boleto"))[-5:]} - {""}
        if recibo and recibo[-5:] in rq:
            s += 200
        if origen and R.norm_iata(q.get("estacion")) == origen:
            s += 80
        hq = R.a_int(q.get("hora_min"))
        if hora is not None and hq is not None:
            dif = hora - hq
            s += max(0.0, 40 - abs(dif) / 6) + (10 if dif >= 0 else 0)  # el tanqueo suele ser antes de salir
        if s > mejor_s:
            mejor, mejor_s = q, s
    return (mejor if mejor_s >= 80 or len(del_dia) == 1 else None), del_dia


# ------------------------------------------------------------
# OKR y KPI · visibilidad: empleado = lo suyo · director = su área · Gerencia = todo
# ------------------------------------------------------------
def cedulas_visibles(usuario: dict) -> list[str] | None:
    """None = todas (Gerencia/maestro)."""
    u = usuario if usuario.get("permisos") is not None else enriquecer_usuario(usuario)
    if u.get("es_maestro"):
        return None
    if u.get("director"):
        return [u["cedula"]] + equipo_de(u)["cedula"].tolist()
    return [u["cedula"]]


def puede_gestionar_empleado(usuario: dict, cedula) -> bool:
    """¿La persona dirige a ese empleado? Gerencia, a todos."""
    u = usuario if usuario.get("permisos") is not None else enriquecer_usuario(usuario)
    ced = R.solo_digitos(cedula)
    if u.get("es_maestro"):
        return True
    if not u.get("director") or ced == u.get("cedula"):
        return False
    return ced in equipo_de(u)["cedula"].tolist()


def _filtro_cedulas(col: str, cedulas: list[str] | None) -> tuple[str, tuple]:
    """Condición SQL para limitar a ciertas personas."""
    if cedulas is None:
        return "", ()
    if not cedulas:
        return "1=0", ()
    return f"{col} IN ({','.join('?' * len(cedulas))})", tuple(cedulas)


def okr_datos(usuario: dict, periodo: str | None = None, cedulas: list[str] | None = None) -> dict:
    """Objetivos, resultados clave, KPI, mediciones, tareas y evaluaciones visibles para el usuario."""
    vis = cedulas_visibles(usuario)
    if cedulas is not None:
        vis = [c for c in cedulas if vis is None or c in vis]
    w, pr = _filtro_cedulas("empleado_cedula", vis)
    obj = df_gestion("okr_objetivos", w, pr)
    if periodo and not obj.empty:
        # Un objetivo trimestral cubre sus meses; uno mensual pertenece a su trimestre
        validos = {periodo, R.periodo_trimestre(R.rango_periodo(periodo)[0])} if R.rango_periodo(periodo)[0] else {periodo}
        if re.fullmatch(r"\d{4}-T[1-4]", R.texto(periodo).upper()):
            validos |= set(R.meses_de_periodo(periodo))
        obj = obj[obj["periodo"].isin(validos)]
    ids = obj["id"].astype(int).tolist() if not obj.empty else []
    krs = df_gestion("okr_resultados", f"objetivo_id IN ({','.join('?' * len(ids))})", tuple(ids)) if ids else df_gestion("okr_resultados", "1=0")
    kpi = df_gestion("kpi_definiciones", w, pr)
    kids = kpi["id"].astype(int).tolist() if not kpi.empty else []
    med = df_gestion("kpi_mediciones", f"kpi_id IN ({','.join('?' * len(kids))})", tuple(kids)) if kids else df_gestion("kpi_mediciones", "1=0")
    tar = df_gestion("okr_tareas", w, pr)
    ev = df_gestion("evaluaciones_desempeno", w, pr)
    return {"objetivos": obj, "resultados": krs, "kpi": kpi, "mediciones": med, "tareas": tar, "evaluaciones": ev}


def pesos_desempeno() -> dict:
    """Cuánto pesa cada componente en el puntaje."""
    p = params_dict()
    return {"okr": R.a_float(p.get("okr_peso_okr"), 35.0), "kpi": R.a_float(p.get("okr_peso_kpi"), 35.0),
            "tareas": R.a_float(p.get("okr_peso_tareas"), 15.0), "director": R.a_float(p.get("okr_peso_director"), 15.0)}


def resultado_kpi(kpi: dict, mediciones: list[dict], periodo: str) -> tuple[float | None, list[str]]:
    """(promedio de lo medido en el periodo, meses medidos). Un KPI trimestral vale para los tres meses de su trimestre,
    aunque se haya medido en uno solo."""
    ini, _ = R.rango_periodo(periodo)
    base = R.periodo_trimestre(ini) if ini and R.texto(kpi.get("frecuencia")).upper() == "TRIMESTRAL" else periodo
    meses = set(R.meses_de_periodo(base)) | {periodo, base}
    m = [(x["periodo"], R.a_float(x["valor"])) for x in mediciones if x["kpi_id"] == kpi["id"] and x["periodo"] in meses and R.a_float(x["valor"]) is not None]
    return (sum(v for _, v in m) / len(m) if m else None), sorted(p for p, _ in m)


def resumen_desempeno(usuario: dict, periodo: str, cedulas: list[str] | None = None) -> pd.DataFrame:
    """Una fila por empleado visible con avance OKR, cumplimiento KPI, tareas y puntaje final del periodo."""
    datos = okr_datos(usuario, periodo, cedulas)
    vis = cedulas_visibles(usuario)
    gente = df_usuarios()
    if vis is not None:
        gente = gente[gente["cedula"].isin(vis)]
    if cedulas is not None:
        gente = gente[gente["cedula"].isin(cedulas)]
    gente = gente[(gente["activo"].fillna(1).astype(int) == 1) & (gente["con_acceso"].fillna(1).astype(int) == 1)]      # los contactos no se evalúan
    ini, fin = R.rango_periodo(periodo)
    umbral = (R.a_float(get_param("kpi_umbral_amarillo_pct"), 90.0) or 90.0) / 100
    pesos = pesos_desempeno()
    obj, krs, kpi, med, tar, ev = (datos[k] for k in ("objetivos", "resultados", "kpi", "mediciones", "tareas", "evaluaciones"))
    lista_med = _lista(med)
    filas = []
    for g in gente.itertuples():
        o = obj[obj["empleado_cedula"] == g.cedula] if not obj.empty else obj
        prog_obj = []
        for ob in o.itertuples():
            k = krs[krs["objetivo_id"] == ob.id] if not krs.empty else krs
            prog_obj.append((R.progreso_objetivo(_lista(k)), ob.peso))
        p_okr = R.promedio_ponderado(prog_obj)
        kk = kpi[kpi["empleado_cedula"] == g.cedula] if not kpi.empty else kpi
        cumpl = []
        rojos = 0
        for k in _lista(kk):
            r = R.cumplimiento_kpi(resultado_kpi(k, lista_med, periodo)[0], k["meta"], k["sentido"])
            if r is not None:
                cumpl.append((min(1.0, r), k["peso"]))
                rojos += 1 if R.semaforo(r, umbral) == "ROJO" else 0
        p_kpi = R.promedio_ponderado(cumpl)
        tt = tar[tar["empleado_cedula"] == g.cedula] if not tar.empty else tar
        if not tt.empty and ini:
            fl = pd.to_datetime(tt["fecha_limite"], errors="coerce").dt.date
            tt = tt[(fl.isna()) | ((fl >= ini) & (fl <= fin))]
        et = R.evaluar_tareas(_lista(tt), hoy())
        e = ev[(ev["empleado_cedula"] == g.cedula) & (ev["periodo"] == periodo)] if not ev.empty else ev
        p_dir = R.a_float(e.iloc[0]["puntaje_director"]) / 100 if not e.empty and R.a_float(e.iloc[0]["puntaje_director"]) is not None else None
        final = R.puntaje_final({"okr": p_okr, "kpi": p_kpi, "tareas": et["puntaje"], "director": p_dir}, pesos)
        filas.append({"CEDULA": g.cedula, "NOMBRE": g.nombre, "AREA": g.area or "SIN ÁREA", "CARGO": g.cargo,
                      "OBJETIVOS": len(o), "AVANCE OKR %": None if p_okr is None else round(p_okr * 100, 1),
                      "KPI MEDIDOS": len(cumpl), "KPI EN ROJO": rojos,
                      "CUMPLIMIENTO KPI %": None if p_kpi is None else round(p_kpi * 100, 1),
                      "TAREAS": et["total"], "TAREAS CUMPLIDAS": et["cumplidas"], "TAREAS NO CUMPLIDAS": et["no_cumplidas"],
                      "TAREAS VENCIDAS": et["vencidas"], "TAREAS PENDIENTES": et["pendientes"],
                      "POR VALIDAR": et["por_validar"], "CUMPLIMIENTO TAREAS %": None if et["puntaje"] is None else round(et["puntaje"] * 100, 1),
                      "VALORACIÓN DIRECTOR": None if p_dir is None else round(p_dir * 100, 1), "PUNTAJE": final,
                      "CALIFICACIÓN": R.calificacion_texto(final),
                      "EVALUACIÓN": (e.iloc[0]["estado"] if not e.empty else "SIN EVALUAR")})
    return pd.DataFrame(filas)


def marcar_tarea(usuario: dict, tarea_id: int, estado: str, comentario: str) -> tuple[bool, str]:
    """El empleado marca su tarea como cumplida o no cumplida (queda pendiente de validación del director)."""
    t = _fila_unica("SELECT * FROM okr_tareas WHERE id=? AND activo=1", (int(tarea_id),))
    if not t:
        return False, "Tarea no encontrada."
    if t["empleado_cedula"] != R.solo_digitos(usuario.get("cedula")) and not puede_gestionar_empleado(usuario, t["empleado_cedula"]):
        return False, "Solo el responsable de la tarea o su director puede marcarla."
    estado = R.texto(estado).upper()
    if estado not in R.ESTADOS_TAREA:
        return False, "Estado no válido."
    with conexion(True) as con:
        con.execute("UPDATE okr_tareas SET estado=?, comentario_empleado=?, marcado_por_cedula=?, fecha_marcado=?, "
                    "validacion_director='PENDIENTE', actualizado_por_cedula=?, fecha_actualizacion=? WHERE id=?",
                    (estado, R.texto(comentario)[:1000] or None, usuario.get("cedula"), ahora_txt(), usuario.get("cedula"),
                     ahora_txt(), int(tarea_id)))
        registrar_auditoria(con, usuario, "OKR", "okr_tareas", tarea_id, "EDITAR", "estado", t["estado"], estado,
                            R.texto(comentario) or "Marcado por el responsable")
    return True, "Tarea actualizada. Su director la validará."


def validar_tarea(usuario: dict, tarea_id: int, decision: str, comentario: str) -> tuple[bool, str]:
    """El líder aprueba o rechaza una tarea marcada."""
    t = _fila_unica("SELECT * FROM okr_tareas WHERE id=? AND activo=1", (int(tarea_id),))
    if not t:
        return False, "Tarea no encontrada."
    if not puede_gestionar_empleado(usuario, t["empleado_cedula"]):
        return False, "Solo el director del área o Gerencia valida tareas."
    decision = R.texto(decision).upper()
    if decision not in ("APROBADA", "RECHAZADA"):
        return False, "Decisión no válida."
    with conexion(True) as con:
        con.execute("UPDATE okr_tareas SET validacion_director=?, comentario_director=?, validado_por_cedula=?, fecha_validacion=?, "
                    "actualizado_por_cedula=?, fecha_actualizacion=? WHERE id=?",
                    (decision, R.texto(comentario)[:1000] or None, usuario.get("cedula"), ahora_txt(), usuario.get("cedula"),
                     ahora_txt(), int(tarea_id)))
        registrar_auditoria(con, usuario, "OKR", "okr_tareas", tarea_id, "EDITAR", "validacion_director",
                            t["validacion_director"], decision, R.texto(comentario) or "Validación del director")
    return True, f"Tarea {decision.lower()}."


def guardar_evaluacion(usuario: dict, cedula, periodo: str, datos: dict, publicar: bool) -> tuple[bool, str]:
    """Evaluación del periodo: puntajes calculados + valoración del director (0-100) + comentarios."""
    ced = R.solo_digitos(cedula)
    if not puede_gestionar_empleado(usuario, ced):
        return False, "Solo el director del área o Gerencia evalúa."
    pdir = R.a_float(datos.get("puntaje_director"))
    if pdir is not None and not (0 <= pdir <= 100):
        return False, "La valoración del director va de 0 a 100."
    emp = obtener_usuario(ced) or {}
    res = resumen_desempeno(usuario, periodo, [ced])
    fila = res.iloc[0].to_dict() if not res.empty else {}
    comps = {"okr": R.a_float(fila.get("AVANCE OKR %")), "kpi": R.a_float(fila.get("CUMPLIMIENTO KPI %")),
             "tareas": R.a_float(fila.get("CUMPLIMIENTO TAREAS %")), "director": pdir}
    final = R.puntaje_final({k: (v / 100 if v is not None else None) for k, v in comps.items()}, pesos_desempeno())
    valores = {"empleado_cedula": ced, "area": emp.get("area"), "periodo": R.texto(periodo).upper(), "puntaje_okr": comps["okr"],
               "puntaje_kpi": comps["kpi"], "puntaje_tareas": comps["tareas"], "puntaje_director": pdir, "puntaje_final": final,
               "fortalezas": R.texto(datos.get("fortalezas")) or None, "oportunidades": R.texto(datos.get("oportunidades")) or None,
               "compromisos": R.texto(datos.get("compromisos")) or None, "estado": "PUBLICADA" if publicar else "BORRADOR",
               "evaluador_cedula": usuario.get("cedula"), "evaluador_nombre": usuario.get("nombre"),
               "fecha_publicacion": ahora_txt() if publicar else None}
    previo = _fila_unica("SELECT * FROM evaluaciones_desempeno WHERE empleado_cedula=? AND periodo=? AND activo=1",
                         (ced, valores["periodo"]))
    with conexion(True) as con:
        if previo:
            con.execute(f"UPDATE evaluaciones_desempeno SET {','.join(k + '=?' for k in valores)}, actualizado_por_cedula=?, "
                        "fecha_actualizacion=?, hash_integridad=? WHERE id=?",
                        list(valores.values()) + [usuario.get("cedula"), ahora_txt(), R.huella(valores), previo["id"]])
            registrar_auditoria(con, usuario, "OKR", "evaluaciones_desempeno", previo["id"], "EDITAR", "evaluacion",
                                {k: previo.get(k) for k in ("puntaje_final", "estado")}, {k: valores[k] for k in ("puntaje_final", "estado")},
                                "Evaluación de desempeño actualizada")
        else:
            cols = list(valores) + ["activo", "creado_por_cedula", "creado_por_nombre", "fecha_creacion", "hash_integridad"]
            cur = con.execute(f"INSERT INTO evaluaciones_desempeno ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                              list(valores.values()) + [1, usuario.get("cedula"), usuario.get("nombre"), ahora_txt(), R.huella(valores)])
            registrar_auditoria(con, usuario, "OKR", "evaluaciones_desempeno", cur.lastrowid, "CREAR", None, None,
                                {k: valores[k] for k in ("empleado_cedula", "periodo", "puntaje_final", "estado")}, "Evaluación de desempeño")
    return True, ("Evaluación publicada: el empleado ya puede verla." if publicar else "Borrador guardado (el empleado aún no lo ve).")


# ------------------------------------------------------------
# Vencimientos de documentos (aeronaves y tripulación)
# ------------------------------------------------------------
def df_vencimientos(tipo_entidad=None) -> pd.DataFrame:
    """Documentos con vencimiento y sus días restantes."""
    df = df_gestion("vencimientos", "tipo_entidad=?" if tipo_entidad else "", (tipo_entidad,) if tipo_entidad else ())
    if df.empty:
        return df
    dias = R.a_int(get_param("vencimientos_alerta_dias"), 30) or 30
    est = [R.estado_vencimiento(f, hoy(), dias) for f in df["fecha_vencimiento"]]
    df["estado"] = [e[0] for e in est]
    df["dias_restantes"] = [e[1] for e in est]
    return df


def vencidos_para_vuelo(fecha, matricula, cedulas: list) -> list[dict]:
    """Documentos críticos vencidos en la fecha del vuelo: del avión (vencimientos) y de la tripulación (licencias y cursos)."""
    out = R.documentos_vencidos(_lista(df_gestion("vencimientos", "tipo_entidad='AERONAVE'")), R.norm_matricula(matricula), fecha)
    f = R.normalizar_valor("fecha", fecha)
    for c in {R.solo_digitos(x) for x in cedulas if R.solo_digitos(x)}:
        for r in consulta("SELECT l.*, c.nombre documento, u.nombre nombre_entidad FROM licencias_personal l "
                          "JOIN catalogo_licencias c ON c.id=l.licencia_id LEFT JOIN usuarios u ON u.cedula=l.cedula "
                          "WHERE l.activo=1 AND l.vigente=1 AND c.critico_para_volar=1 AND l.cedula=? AND l.fecha_vencimiento<?", (c, f)):
            out.append({**r, "entidad": c})
    return out


# ------------------------------------------------------------
# Peso y balance por vuelo
# ------------------------------------------------------------
def dataset_peso_balance(desde, hasta) -> pd.DataFrame:
    """Peso estimado de despegue por vuelo (ficha + libro + modelo + aeropuerto). Lo que falte queda pendiente."""
    p = params_dict()
    fichas = _lista(df_fichas(desde, hasta))
    tramos = _lista(df_tramos(desde, hasta))
    pares = R.emparejar_fichas(tramos, fichas)
    tramo_id = {t["id"]: t for t in tramos}
    por_ficha = {fid: tramo_id[tid] for tid, fid in pares.items() if tid in tramo_id}
    aer, mods = aeronaves_dict(), modelos_dict()
    aptos = {r["iata"]: r for r in _lista(df_gestion("aeropuertos"))}
    filas = []
    for f in fichas:
        mat = R.norm_matricula(f.get("matricula"))
        a = aer.get(mat) or {}
        m = mods.get(a.get("modelo_codigo")) or {}
        t = por_ficha.get(f["id"]) or {}
        tripulantes = R.a_int(m.get("tripulantes_cabina"))
        if tripulantes is None and t:
            tripulantes = sum(1 for x in (t.get("piloto_nombre"), t.get("copiloto_nombre")) if R.texto(x)) or None
        fuel = R.a_float(t.get("lbs_comb_salida"))
        fuente_fuel = "libro (lbs salida)"
        if fuel is None and R.a_float(f.get("combustible_basico_lbs")) is not None:
            fuel = R.a_float(f.get("combustible_basico_lbs")) + (R.a_float(m.get("reserva_combustible_lbs"), 0.0) or 0.0)
            fuente_fuel = "manifiesto (básico + reserva)"
        tow, det, falt = R.peso_despegue(R.a_float(a.get("peso_vacio_kg"), R.a_float(m.get("peso_vacio_operativo_kg"))),
                                         tripulantes, p.get("wb_peso_tripulante_kg"), f.get("pax_total"), p.get("wb_peso_pax_kg"),
                                         f.get("bebes"), p.get("wb_peso_bebe_kg"), f.get("carga_a_bordo_kg"),
                                         f.get("carga_transito_kg"), fuel)
        apto = aptos.get(R.norm_iata(f.get("origen"))) or {}
        lim, margen, estado = R.margen_peso(tow, m.get("mtow_kg"), apto.get("peso_max_despegue_kg"))
        filas.append({"FICHA_ID": f["id"], "FECHA": f.get("fecha"), "MATRICULA": mat, "MODELO": a.get("modelo_codigo"),
                      "VUELO": f.get("numero_vuelo"), "RUTA": f"{f.get('origen') or ''}-{f.get('destino') or ''}",
                      "PAX": f.get("pax_total"), "CARGA KG": det["carga_kg"], "COMBUSTIBLE LBS": fuel, "FUENTE COMBUSTIBLE": fuente_fuel if fuel is not None else None,
                      "PESO DESPEGUE KG": tow, "LÍMITE KG": lim, "MARGEN KG": margen, "ESTADO": estado,
                      "PENDIENTE": ", ".join(falt) or None, "LÍMITE POR": ("pista " + R.norm_iata(f.get("origen")))
                      if apto.get("peso_max_despegue_kg") and lim == R.a_float(apto.get("peso_max_despegue_kg")) else ("MTOW modelo" if lim else None)})
    return pd.DataFrame(filas)


# ------------------------------------------------------------
# Itinerario programado vs. ejecutado
# ------------------------------------------------------------
def estado_itinerario(desde, hasta) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Vuelos programados con sus documentos, y vuelos volados sin programar."""
    prog = _lista(df_gestion("itinerario", "fecha BETWEEN ? AND ?", _rango(desde, hasta)))
    tramos = _lista(df_tramos(desde, hasta))
    fichas = _lista(df_fichas(desde, hasta))
    res, no_prog = R.cruzar_itinerario(prog, tramos, fichas, ahora(), get_param("itinerario_horas_alerta", 6))
    return pd.DataFrame(res), pd.DataFrame(no_prog)


def generar_itinerario_desde_catalogo(fecha, usuario, motivo) -> tuple[bool, str]:
    """Programa en la fecha los vuelos regulares del catálogo (hoja BD) que aún no estén en el itinerario."""
    f = R.parse_fecha(fecha)
    if not f:
        return False, "Fecha no válida."
    existentes = {R.solo_digitos(r["numero_vuelo"]) for r in consulta(
        "SELECT numero_vuelo FROM itinerario WHERE activo=1 AND fecha=?", (f.isoformat(),))}
    nuevas = [{"fecha": f.isoformat(), "numero_vuelo": r["numero_vuelo"], "origen": r["origen"], "destino": r["destino"],
               "hora_salida_min": R.parse_hora(r["hora"]), "tipo_vuelo": r["tipo_vuelo"] or "R", "estado": "PROGRAMADO"}
              for r in consulta("SELECT * FROM catalogo_rutas WHERE activo=1 AND COALESCE(tipo_vuelo,'R')='R'")
              if R.solo_digitos(r["numero_vuelo"]) not in existentes]
    if not nuevas:
        return True, "No hay vuelos regulares nuevos para programar."
    ok, msg, errs = guardar_gestion("itinerario", nuevas, {}, [], usuario, motivo, "OPERACIONES")
    return ok, msg if ok else (msg + " " + " ".join(errs))


# ------------------------------------------------------------
# Facturación del proveedor (conciliación a 3 vías)
# ------------------------------------------------------------
def leer_archivo_factura(nombre: str, contenido: bytes) -> tuple[pd.DataFrame, list[str]]:
    """Lee Excel o CSV del proveedor detectando la fila de encabezados (las primeras filas suelen ser títulos)."""
    nombre_l = (nombre or "").lower()
    if nombre_l.endswith((".xlsx", ".xlsm", ".xls")):
        crudo = pd.read_excel(io.BytesIO(contenido), header=None, dtype=object)
    else:
        texto_csv = contenido.decode("utf-8-sig", errors="replace")
        sep = ";" if texto_csv.count(";") > texto_csv.count(",") else ","
        crudo = pd.read_csv(io.StringIO(texto_csv), header=None, dtype=object, sep=sep)
    crudo = crudo.dropna(how="all").dropna(axis=1, how="all")
    mejor, mejor_n = 0, -1
    for i in range(min(15, len(crudo))):
        enc = [R.texto(x) for x in crudo.iloc[i].tolist()]
        n = len(R.detectar_columnas_factura([e for e in enc if e]))
        if n > mejor_n:
            mejor, mejor_n = i, n
    enc = [R.texto(x) or f"Columna {j + 1}" for j, x in enumerate(crudo.iloc[mejor].tolist())]
    vistos = {}
    for j, e in enumerate(enc):
        if e in vistos:
            enc[j] = f"{e} ({j + 1})"
        vistos[e] = 1
    datos = crudo.iloc[mejor + 1:].copy()
    datos.columns = enc
    datos = datos.dropna(how="all").reset_index(drop=True)
    return datos, enc


def importar_factura(nombre: str, contenido: bytes, mapa: dict, usuario, motivo) -> tuple[bool, str, int]:
    """Carga el archivo de facturación del proveedor."""
    sha = hashlib.sha256(contenido).hexdigest()
    if consulta("SELECT 1 FROM facturas_combustible WHERE sha_archivo=? AND activo=1 LIMIT 1", (sha,)):
        return False, "Este mismo archivo de facturación ya fue cargado.", 0
    datos, _ = leer_archivo_factura(nombre, contenido)
    filas = [R.normalizar_fila_factura(r, mapa) for r in datos.to_dict("records")]
    filas = [f for f in filas if f.get("galones") or f.get("valor_total")]
    if not filas:
        return False, "No se encontraron líneas con galones o valor. Revise la correspondencia de columnas.", 0
    n = 0
    with conexion(True) as con:
        for f in filas:
            cols = list(f) + ["archivo", "sha_archivo", "activo", "creado_por_cedula", "creado_por_nombre", "fecha_creacion", "hash_integridad"]
            con.execute(f"INSERT INTO facturas_combustible ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        list(f.values()) + [nombre[:200], sha, 1, usuario.get("cedula"), usuario.get("nombre"), ahora_txt(), R.huella(f)])
            n += 1
        registrar_auditoria(con, usuario, "CONTABILIDAD", "facturas_combustible", None, "CREAR", None, None,
                            {"archivo": nombre, "lineas": n, "sha256": sha}, motivo)
    set_param("factura_mapa_columnas", mapa, usuario, "Correspondencia de columnas usada en la carga de facturación", "CONTABILIDAD")
    return True, f"{n} línea(s) de facturación cargadas.", n


def conciliacion_tres_vias(desde, hasta) -> pd.DataFrame:
    """Compara factura, recibo y libro de vuelo."""
    p = params_dict()
    fac = _lista(df_gestion("facturas_combustible", "fecha BETWEEN ? AND ? OR fecha IS NULL", _rango(desde, hasta)))
    d0, h0 = R.parse_fecha(desde), R.parse_fecha(hasta)
    tiq = _lista(df_tiquetes((d0 - timedelta(days=3)) if d0 else None, (h0 + timedelta(days=3)) if h0 else None))
    conc, _ = R.conciliar_combustible(tiq, _lista(df_tramos(desde, hasta)), p.get("tolerancia_galones_pct") or 2,
                                      p.get("tolerancia_galones_abs") or 2)
    res = R.conciliar_facturas(fac, tiq, {c["tiquete_id"]: c for c in conc}, p.get("tolerancia_galones_pct") or 2,
                               p.get("tolerancia_galones_abs") or 2)
    return pd.DataFrame(res)


def aplicar_precios_factura(filas: list[dict], usuario, motivo) -> tuple[int, list[str]]:
    """Lleva al recibo conciliado el precio y el valor exactos facturados (con bitácora)."""
    n, errores = 0, []
    for f in filas:
        if not f.get("tiquete_id") or f.get("estado_factura") != "CONCILIADO":
            continue
        cambios = {}
        if R.a_float(f.get("precio_galon")) is not None:
            cambios["valor_unit"] = R.a_float(f.get("precio_galon"))
        if R.a_float(f.get("valor_total")) is not None:
            cambios["valor_total"] = R.a_float(f.get("valor_total"))
        if not cambios:
            continue
        ok, msg, k = actualizar_registro("combustible_tiquetes", int(f["tiquete_id"]), cambios, usuario,
                                         f"{motivo} · factura {f.get('numero_factura') or ''} recibo {f.get('recibo') or ''}", "CONTABILIDAD")
        n += 1 if ok and k else 0
        if not ok:
            errores.append(msg)
        if ok and f.get("id"):
            with conexion(True) as con:
                con.execute("UPDATE facturas_combustible SET tiquete_id=?, estado_3v=?, dif_gal=? WHERE id=?",
                            (int(f["tiquete_id"]), f.get("estado_3v"), f.get("dif_gal"), int(f["id"])))
    return n, errores


# ------------------------------------------------------------
# Plano contable Siigo
# ------------------------------------------------------------
def config_siigo() -> dict:
    """Cuentas, centros de costo y columnas de Siigo."""
    p = params_dict()
    g = lambda k: p.get(f"siigo_{k}")
    return {"tipo_comprobante": g("tipo_comprobante"), "sucursal": g("sucursal"), "nit_proveedor": g("nit_proveedor"),
            "cuenta_gasto_combustible": g("cuenta_gasto_combustible"), "cuenta_proveedor": g("cuenta_proveedor"),
            "cuenta_gasto_honorarios": g("cuenta_gasto_honorarios"), "cuenta_honorarios_por_pagar": g("cuenta_honorarios_por_pagar"),
            "cuenta_retencion_honorarios": g("cuenta_retencion_honorarios"), "retencion_honorarios_pct": g("retencion_honorarios_pct"),
            "centro_costo_tripulacion": g("centro_costo_tripulacion"), "centro_costo_defecto": g("centro_costo_defecto"),
            "consecutivo_inicial": g("consecutivo_inicial") or 1, "layout": g("layout") or R.SIIGO_LAYOUT_DEFECTO}


def plano_siigo(periodo: str, incluir_combustible=True, incluir_honorarios=True) -> tuple[list[dict], list[str]]:
    """Comprobantes del mes para Siigo. Devuelve (líneas, avisos)."""
    cfg = config_siigo()
    ini, fin = R.rango_periodo(periodo)
    centros = {r["matricula"]: r["codigo"] for r in _lista(df_gestion("centros_costo"))}
    lineas = []
    if incluir_combustible:
        lineas += R.asientos_combustible(_lista(df_tiquetes(ini, fin)), cfg, centros)
    if incluir_honorarios:
        liq, _ = datos_liquidacion(ini, fin, periodo if re.fullmatch(r"\d{4}-\d{2}", periodo) else None)
        sig = max([R.a_int(li.get("consecutivo"), 0) for li in lineas] + [R.a_int(cfg["consecutivo_inicial"], 1) - 1]) + 1
        lineas += R.asientos_honorarios(_lista(liq), periodo, cfg, sig)
    return lineas, R.validar_asientos(lineas)


# ------------------------------------------------------------
# Registro de respaldos externos
# ------------------------------------------------------------
def registrar_respaldo_externo(tipo, destino, archivos, nbytes, estado, detalle, ejecutado_por="SISTEMA"):
    """Anota el resultado de una copia externa."""
    with conexion(True) as con:
        con.execute("INSERT INTO respaldos_externos (fecha, tipo, destino, archivos, bytes, estado, detalle, ejecutado_por) "
                    "VALUES (?,?,?,?,?,?,?,?)", (ahora_txt(), tipo, destino, archivos, nbytes, estado, R.texto(detalle)[:2000], ejecutado_por))
        registrar_auditoria(con, {"cedula": ejecutado_por, "nombre": "Respaldo externo", "rol": "SISTEMA"}, "SISTEMA",
                            "respaldos_externos", None, "RESPALDO", None, None, {"tipo": tipo, "estado": estado, "archivos": archivos},
                            R.texto(detalle)[:300])


def df_respaldos_externos(limite=200) -> pd.DataFrame:
    """Historial de copias externas."""
    return df_sql(f"SELECT * FROM respaldos_externos ORDER BY id DESC LIMIT {int(limite)}")
