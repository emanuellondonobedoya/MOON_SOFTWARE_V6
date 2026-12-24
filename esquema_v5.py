# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Esquema y valores iniciales de la versión 5 (esquema_v5.py)

Para qué sirve: aquí están SOLO las tablas, columnas y parámetros que la versión 5 agrega a la base de la versión 4.
No borra ni renombra nada: database.py ejecuta estas sentencias al arrancar (todas son "IF NOT EXISTS").
Para agregar una tabla nueva: póngala en TABLAS; para una columna nueva en una tabla existente: en COLUMNAS.
"""
from __future__ import annotations

import json

GESTION = """
    activo INTEGER NOT NULL DEFAULT 1, creado_por_cedula TEXT, creado_por_nombre TEXT, fecha_creacion TEXT,
    actualizado_por_cedula TEXT, fecha_actualizacion TEXT, hash_integridad TEXT"""

TABLAS = [
    # ---- Bitácora: papelera y tramos retirados (para que la cadena de seguridad siga verificable) ----
    """CREATE TABLE IF NOT EXISTS audit_lotes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, desde TEXT, hasta TEXT, registros INTEGER, enviado_por_cedula TEXT,
        enviado_por_nombre TEXT, motivo TEXT, fecha_envio TEXT, vence TEXT, estado TEXT NOT NULL DEFAULT 'EN PAPELERA',
        fecha_estado TEXT)""",
    """CREATE TABLE IF NOT EXISTS audit_papelera (
        id INTEGER PRIMARY KEY, lote_id INTEGER NOT NULL REFERENCES audit_lotes(id), fecha_hora TEXT NOT NULL,
        usuario_cedula TEXT, usuario_nombre TEXT, rol TEXT, modulo TEXT, tabla_afectada TEXT, registro_id TEXT,
        accion TEXT NOT NULL, campo_modificado TEXT, valor_anterior TEXT, valor_nuevo TEXT, motivo_cambio TEXT,
        hash_anterior TEXT, hash_registro TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_papelera_lote ON audit_papelera(lote_id)",
    """CREATE TABLE IF NOT EXISTS audit_saltos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, lote_id INTEGER, id_desde INTEGER, id_hasta INTEGER, hash_previo TEXT,
        hash_ultimo TEXT)""",
    # ---- Documentos ----
    """CREATE TABLE IF NOT EXISTS lecturas_documento (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT, tipo TEXT, metodo TEXT, exito INTEGER, modelo TEXT)""",
    # ---- Contabilidad ----
    f"""CREATE TABLE IF NOT EXISTS proveedores_combustible (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, nit TEXT, limite_pesos REAL, limite_dias REAL,
        bolsa_desde TEXT, notas TEXT, {GESTION})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_proveedor ON proveedores_combustible(nombre) WHERE activo=1",
    f"""CREATE TABLE IF NOT EXISTS bolsa_combustible_movimientos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, proveedor TEXT NOT NULL, fecha TEXT NOT NULL, tipo TEXT NOT NULL,
        valor REAL NOT NULL, nota TEXT, soporte TEXT, {GESTION})""",
    f"""CREATE TABLE IF NOT EXISTS tratamiento_iva_destino (
        id INTEGER PRIMARY KEY AUTOINCREMENT, destino TEXT NOT NULL, tratamiento TEXT NOT NULL, cuenta_gasto TEXT,
        cuenta_iva TEXT, notas TEXT, {GESTION})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_iva_destino ON tratamiento_iva_destino(destino) WHERE activo=1",
    f"""CREATE TABLE IF NOT EXISTS facturas_iva (
        id INTEGER PRIMARY KEY AUTOINCREMENT, numero TEXT NOT NULL, fecha TEXT, proveedor TEXT, nit TEXT, galones REAL,
        base REAL, iva REAL, total REAL, archivo TEXT, {GESTION})""",
    f"""CREATE TABLE IF NOT EXISTS tiempos_ruta_pilotos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, origen TEXT NOT NULL, destino TEXT NOT NULL, minutos INTEGER NOT NULL,
        vigente_desde TEXT NOT NULL, vigente_hasta TEXT, notas TEXT, {GESTION})""",
    f"""CREATE TABLE IF NOT EXISTS cxp_documentos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, empresa TEXT NOT NULL, moneda TEXT NOT NULL DEFAULT 'COP', nit TEXT,
        proveedor TEXT, codigo TEXT, documento TEXT, vencimiento TEXT, saldo REAL, estado TEXT NOT NULL DEFAULT 'PENDIENTE',
        metodo_pago TEXT, fecha_pago TEXT, pagado_por TEXT, nota TEXT, archivo TEXT, {GESTION})""",
    "CREATE INDEX IF NOT EXISTS ix_cxp ON cxp_documentos(empresa, estado)",
    # ---- Operaciones: licencias y cursos ----
    f"""CREATE TABLE IF NOT EXISTS catalogo_licencias (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, tipo TEXT, aplica_a TEXT, entidad_emisora TEXT,
        vigencia_meses INTEGER, dias_aviso INTEGER, critico_para_volar INTEGER NOT NULL DEFAULT 0, {GESTION})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_cat_lic ON catalogo_licencias(nombre) WHERE activo=1",
    f"""CREATE TABLE IF NOT EXISTS licencias_personal (
        id INTEGER PRIMARY KEY AUTOINCREMENT, cedula TEXT NOT NULL, licencia_id INTEGER NOT NULL REFERENCES catalogo_licencias(id),
        numero_documento TEXT, fecha_realizacion TEXT, fecha_vencimiento TEXT, dias_aviso INTEGER, soporte TEXT, notas TEXT,
        vigente INTEGER NOT NULL DEFAULT 1, {GESTION})""",
    "CREATE INDEX IF NOT EXISTS ix_lic_persona ON licencias_personal(cedula, licencia_id)",
    # ---- Solicitudes (PQRS y compras comparten el mismo motor) ----
    f"""CREATE TABLE IF NOT EXISTS tipos_solicitud (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, familia TEXT NOT NULL DEFAULT 'PQRS', dias_respuesta INTEGER,
        {GESTION})""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_tipo_sol ON tipos_solicitud(nombre) WHERE activo=1",
    """CREATE TABLE IF NOT EXISTS solicitudes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, radicado TEXT NOT NULL UNIQUE, familia TEXT NOT NULL, tipo TEXT NOT NULL,
        fecha_radicado TEXT NOT NULL, solicitante_cedula TEXT NOT NULL, solicitante_nombre TEXT, area_origen TEXT,
        area_destino TEXT, asunto TEXT NOT NULL, descripcion TEXT, urgencia TEXT, cantidad REAL, fecha_requerida TEXT,
        estado TEXT NOT NULL, responsable_cedula TEXT, respuesta TEXT, fecha_cierre TEXT, tarea_id INTEGER)""",
    "CREATE INDEX IF NOT EXISTS ix_sol_estado ON solicitudes(familia, estado)",
    """CREATE TABLE IF NOT EXISTS solicitud_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, solicitud_id INTEGER NOT NULL REFERENCES solicitudes(id), fecha TEXT NOT NULL,
        usuario_cedula TEXT, usuario_nombre TEXT, estado TEXT, comentario TEXT)""",
    """CREATE TABLE IF NOT EXISTS solicitud_adjuntos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, solicitud_id INTEGER NOT NULL REFERENCES solicitudes(id), nombre TEXT, ruta TEXT,
        fecha TEXT)""",
    # ---- Buzón de quejas y denuncias. En los casos anónimos NO existe ninguna columna que identifique a la persona. ----
    f"""CREATE TABLE IF NOT EXISTS buzon_categorias (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, {GESTION})""",
    """CREATE TABLE IF NOT EXISTS buzon_casos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, codigo_hash TEXT NOT NULL UNIQUE, anonimo INTEGER NOT NULL, cedula TEXT,
        nombre TEXT, categoria TEXT, descripcion TEXT NOT NULL, fecha TEXT NOT NULL, estado TEXT NOT NULL,
        excluidos TEXT, respuesta TEXT, fecha_cierre TEXT)""",
    """CREATE TABLE IF NOT EXISTS buzon_mensajes (
        id INTEGER PRIMARY KEY AUTOINCREMENT, caso_id INTEGER NOT NULL REFERENCES buzon_casos(id), autor TEXT NOT NULL,
        fecha TEXT NOT NULL, texto TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS buzon_adjuntos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, caso_id INTEGER NOT NULL REFERENCES buzon_casos(id), ruta TEXT)""",
    # ---- MIA ----
    """CREATE TABLE IF NOT EXISTS mia_preguntas (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT, modulo TEXT, pregunta TEXT, con_ia INTEGER, util INTEGER)""",
    "CREATE TABLE IF NOT EXISTS mia_uso (cedula TEXT NOT NULL, dia TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (cedula, dia))",
]

COLUMNAS = {
    "usuarios": {"telefono": "TEXT", "whatsapp": "TEXT", "extension": "TEXT", "foto_ruta": "TEXT",
                 "mostrar_contacto": "INTEGER NOT NULL DEFAULT 0", "fecha_actualizacion_perfil": "TEXT",
                 "tema": "TEXT NOT NULL DEFAULT 'CLARO'", "guias_vistas": "TEXT"},
    "documentos": {"paginas": "INTEGER", "pagina": "INTEGER", "sha_origen": "TEXT", "nombre_original": "TEXT"},
    "combustible_tiquetes": {"proveedor": "TEXT", "origen": "TEXT", "hora_fin_min": "INTEGER", "operador_nombre": "TEXT",
                             "iva_valor": "REAL", "valor_sin_iva": "REAL", "numero_factura": "TEXT", "origen_campos": "TEXT"},
    "libros_vuelo": {"codigo_formato": "TEXT", "revision_formato": "TEXT", "fecha_formato": "TEXT", "origen_campos": "TEXT"},
    "tramos_vuelo": {"tipo_novedad": "TEXT", "minutos_adicionales": "INTEGER"},
    "fichas_vuelo": {"pagan": "INTEGER", "zona_adulto": "INTEGER", "zona_nimed": "INTEGER", "bodega_carga_lb": "REAL",
                     "pod_carga_lb": "REAL", "bodega_equipaje_lb": "REAL", "pod_equipaje_lb": "REAL", "peso_carga_lb": "REAL",
                     "peso_equipaje_lb": "REAL", "copiloto_nombre": "TEXT", "valido": "INTEGER", "motivo_validacion": "TEXT",
                     "origen_campos": "TEXT"},
    "operaciones_plano": {"manual_detalle": "TEXT", "sugerencia": "TEXT"},
    "aeronaves": {"uso_aeronave": "TEXT", "tipo_combustible": "TEXT", "metodo_medicion": "TEXT"},
    "catalogo_rutas": {"vigente_desde": "TEXT", "vigente_hasta": "TEXT"},
    "tarifas_combustible": {"proveedor": "TEXT"},
}

# Tiempo fijo que se paga por ruta (hoja RUTAS del Excel de Contabilidad, octubre 2026)
RUTAS_PILOTOS = {"EOH-CAQ": 40, "CAQ-EOH": 40, "BSC-EOH": 45, "EOH-BSC": 45, "EOH-EBG": 40, "EBG-EOH": 40, "UIB-EOH": 40,
                 "EOH-UIB": 40, "UIB-BSC": 30, "BSC-UIB": 30, "APO-UIB": 45, "UIB-APO": 45, "EOH-NQU": 45, "NQU-EOH": 45,
                 "CLO-UIB": 55, "UIB-CLO": 55, "NQU-UIB": 30, "UIB-NQU": 30, "BSC-CRC": 45, "CRC-BSC": 45, "BSC-CLO": 60,
                 "CLO-BSC": 60}
FLOTA = ("HK-4844", "HK-4820", "HK-4854", "HK-4350", "HK-4803", "HK-4947")
PROVEEDORES = ("TERPEL", "ENERGIZAR", "CODIS")
LICENCIAS = [("Certificado médico", "Certificado médico", "Pilotos", "Aerocivil", 12, 1),
             ("Licencia de vuelo", "Licencia", "Pilotos", "Aerocivil", None, 1),
             ("Curso recurrente de pilotos", "Curso", "Pilotos", None, 12, 1),
             ("Curso de evacuación", "Curso", "Tripulantes", None, 12, 0),
             ("Curso general para todo el personal", "Curso", "Todos", None, 24, 0)]
TIPOS_SOLICITUD = [("Petición", "PQRS", 5), ("Queja", "PQRS", 5), ("Reclamo", "PQRS", 5), ("Sugerencia", "PQRS", 10),
                   ("Tarea para otra área", "PQRS", 5), ("Solicitud de compra", "COMPRA", 5)]
CATEGORIAS_BUZON = ("Convivencia laboral", "Seguridad operacional", "Fraude o mal uso de recursos", "Trato a pasajeros", "Otro")

PARAMETROS = [
    # clave, valor, tipo, grupo, descripción
    ("modulos_activos", json.dumps({"oma": False}), "json", "SISTEMA",
     "Módulos apagados o encendidos. Apagar un módulo no borra sus datos."),
    ("bitacora_activa", "0", "entero", "BITACORA", "1 = el sistema escribe el historial de cambios · 0 = apagado."),
    ("bitacora_externa_activa", "0", "entero", "BITACORA", "Copia externa del historial (se enciende al pasar a producción)."),
    ("bitacora_dias_papelera", "30", "entero", "BITACORA", "Días que el historial borrado permanece en la papelera."),
    ("captura_mantenimiento", "0", "entero", "OMA", "1 = pedir el bloque de mantenimiento del libro de vuelo · 0 = no pedirlo."),
    ("plano_columnas_aerocivil", None, "json", "PLANO", "Columnas que se exportan (vacío = las 27, de A a AA)."),
    ("decimales_carga_kg_exporte", "0", "entero", "PLANO", "Decimales de la carga a bordo en el Excel de la Aerocivil."),
    ("plano_codigo_formato", "MO-A3-013", "texto", "PLANO", "Código que va impreso arriba a la derecha del plano."),
    ("plano_revision", "Revisión: 01", "texto", "PLANO", "Revisión que va impresa en el plano."),
    ("plano_fecha_formato", "Fecha: 30-01-2026", "texto", "PLANO", "Fecha de la revisión que va impresa en el plano."),
    ("defecto_tipo_trafico", "D", "texto", "PLANO", "Tipo de tráfico si el modelo no lo tiene."),
    ("defecto_uso_aeronave", "M", "texto", "PLANO", "Uso de la aeronave si el avión no lo tiene."),
    ("defecto_tipo_combustible", "JETA1", "texto", "PLANO", "Tipo de combustible si el avión no lo tiene."),
    ("defecto_metodo_medicion", "M3", "texto", "PLANO", "Método de medición si el avión no lo tiene."),
    ("restar_nibra_en_neto", "0", "entero", "PLANO", "1 = restar los bebés (NIBRA) a los pasajeros a bordo · 0 = no restarlos."),
    ("carga_real_obligatoria", "0", "entero", "PLANO", "1 = no deja descargar el plano oficial sin la carga real."),
    ("pagar_pca_a_tarifa_pca", "0", "entero", "LIQUIDACION",
     "1 = los minutos en silla de copiloto se pagan a la tarifa de copiloto · 0 = a la tarifa de la persona (como el Excel)."),
    ("dias_aviso_licencias", "30", "entero", "LICENCIAS", "Días antes del vencimiento para el rojo (urgente)."),
    ("dias_preaviso_licencias", "30", "entero", "LICENCIAS", "Días adicionales para el amarillo (próxima)."),
    ("mia_modelo", None, "texto", "MIA", "Modelo de IA para el asistente MIA (vacío = el más económico disponible)."),
    ("bancos_plantillas", json.dumps({b: {"separador": ";", "columnas": ["nit", "proveedor", "cuenta", "valor", "referencia"]}
                                      for b in ("Bancolombia", "Davivienda", "Colpatria")}), "json", "CXP",
     "Columnas y separador del archivo de pagos de cada banco (ajústelo al formato oficial del banco)."),
]
