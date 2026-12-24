# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Esquema y valores iniciales de la versión 6 (esquema_v6.py)

Para qué sirve: aquí están SOLO las tablas, columnas y parámetros que la versión 6 agrega, y el catálogo de la papelera
(qué se puede borrar, quién lo puede borrar y qué se va con cada cosa). No borra ni renombra nada de versiones anteriores.

Cómo agregar algo:
  * Tabla nueva               → TABLAS
  * Columna en tabla existente → COLUMNAS
  * Que una tabla use papelera → PAPELERA (lea la explicación que está encima)
"""
from __future__ import annotations

from esquema_v5 import GESTION

VERSION = 6

TABLAS = [
    # ---- Papelera general: una fila por cada cosa borrada. El dato sigue en su tabla, oculto, hasta que vence ----
    """CREATE TABLE IF NOT EXISTS papelera (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tabla TEXT NOT NULL, registro_id INTEGER NOT NULL, etiqueta TEXT, detalle TEXT,
        fecha_dato TEXT, borrado_por_cedula TEXT, borrado_por_nombre TEXT, motivo TEXT, fecha_borrado TEXT NOT NULL,
        vence TEXT NOT NULL, estado TEXT NOT NULL DEFAULT 'EN PAPELERA', fecha_estado TEXT, estado_por TEXT, huellas TEXT)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_papelera ON papelera(tabla, registro_id) WHERE estado='EN PAPELERA'",
    "CREATE INDEX IF NOT EXISTS ix_papelera_vence ON papelera(estado, vence)",
    # ---- Quién puede borrar en cada módulo (lo dan Gerencia y los directores) ----
    """CREATE TABLE IF NOT EXISTS permisos_borrado (
        cedula TEXT NOT NULL, modulo TEXT NOT NULL, permitido INTEGER NOT NULL, otorgado_por_cedula TEXT,
        otorgado_por_nombre TEXT, fecha TEXT, PRIMARY KEY (cedula, modulo))""",
    # ---- Contabilidad ----
    f"""CREATE TABLE IF NOT EXISTS cxp_abonos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, documento_id INTEGER NOT NULL REFERENCES cxp_documentos(id), fecha TEXT NOT NULL,
        valor REAL NOT NULL, metodo TEXT, nota TEXT, {GESTION})""",
    "CREATE INDEX IF NOT EXISTS ix_abono_doc ON cxp_abonos(documento_id)",
    """CREATE TABLE IF NOT EXISTS bolsa_consolidados (
        id INTEGER PRIMARY KEY AUTOINCREMENT, titulo TEXT NOT NULL, periodo TEXT NOT NULL, desde TEXT NOT NULL, hasta TEXT NOT NULL,
        proveedores TEXT NOT NULL, n_registros INTEGER, resumen TEXT, snapshot BLOB, sha256 TEXT, creado_por_cedula TEXT,
        creado_por_nombre TEXT, fecha_creacion TEXT, eliminado INTEGER NOT NULL DEFAULT 0)""",
    # ---- Licencias: empresas que renuevan licencias, cursos y certificados ----
    f"""CREATE TABLE IF NOT EXISTS proveedores_servicio (
        id INTEGER PRIMARY KEY AUTOINCREMENT, empresa TEXT NOT NULL, servicio TEXT, contacto TEXT, telefono TEXT, whatsapp TEXT,
        email TEXT, ciudad TEXT, notas TEXT, {GESTION})""",
    # ---- Equipos: grupos de trabajo que arma cada líder ----
    f"""CREATE TABLE IF NOT EXISTS subequipos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, descripcion TEXT, area TEXT, lider_cedula TEXT NOT NULL, {GESTION})""",
    """CREATE TABLE IF NOT EXISTS subequipo_miembros (
        subequipo_id INTEGER NOT NULL REFERENCES subequipos(id), cedula TEXT NOT NULL, PRIMARY KEY (subequipo_id, cedula))""",
    # ---- Comentarios y sugerencias sobre metas, indicadores y tareas ----
    f"""CREATE TABLE IF NOT EXISTS okr_comentarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT, empleado_cedula TEXT NOT NULL, sobre TEXT NOT NULL, sobre_id INTEGER,
        tipo TEXT NOT NULL DEFAULT 'COMENTARIO', texto TEXT NOT NULL, autor_cedula TEXT, autor_nombre TEXT, fecha TEXT, {GESTION})""",
    "CREATE INDEX IF NOT EXISTS ix_coment_emp ON okr_comentarios(empleado_cedula)",
    # ---- Uso de la IA: cuántas veces, quién y para qué. Nunca se guarda aquí la pregunta ni el documento ----
    """CREATE TABLE IF NOT EXISTS ia_uso (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, cedula TEXT, nombre TEXT, area TEXT, tipo TEXT NOT NULL,
        exito INTEGER NOT NULL DEFAULT 1)""",
    "CREATE INDEX IF NOT EXISTS ix_ia_uso ON ia_uso(fecha, area)",
]

_MARCA = {"eliminado": "INTEGER NOT NULL DEFAULT 0"}
COLUMNAS = {
    # con_acceso=0 → persona que solo existe como contacto: no puede ingresar al sistema
    "usuarios": {**_MARCA, "con_acceso": "INTEGER NOT NULL DEFAULT 1"},
    "solicitudes": {**_MARCA, "contacto_telefono": "TEXT", "contacto_email": "TEXT", "lider_cedula": "TEXT", "lider_nombre": "TEXT",
                    "fecha_estimada": "TEXT", "observacion": "TEXT"},
    "buzon_casos": dict(_MARCA),
    "consolidados_diarios": dict(_MARCA), "consolidados_mensuales": dict(_MARCA), "consolidados_anuales": dict(_MARCA),
    "cxp_documentos": {"origen": "TEXT NOT NULL DEFAULT 'SIIGO'", "valor_total": "REAL", "concepto": "TEXT", "fecha_factura": "TEXT",
                       "fecha_recordatorio": "TEXT", "fecha_carga": "TEXT"},
    "catalogo_licencias": {"proveedor_id": "INTEGER"},
    "licencias_personal": {"proveedor_id": "INTEGER"},
    "okr_objetivos": {"grupo": "TEXT", "subequipo_id": "INTEGER"},
    "kpi_definiciones": {"grupo": "TEXT", "subequipo_id": "INTEGER"},
    "okr_tareas": {"grupo": "TEXT", "subequipo_id": "INTEGER"},
}

PARAMETROS = [
    # clave, valor, tipo, grupo, descripción
    ("papelera_dias", "30", "entero", "PAPELERA", "Días que lo borrado permanece en la papelera antes de eliminarse solo."),
    ("buzon_meses_minimo", "12", "entero", "PAPELERA",
     "Meses mínimos que se conserva un caso cerrado del buzón antes de eliminarlo del todo (por si hay un proceso legal)."),
    ("cxp_dias_rojo", "5", "entero", "CXP", "Días antes del vencimiento para el rojo en cuentas por pagar."),
    ("cxp_dias_amarillo", "15", "entero", "CXP", "Días antes del vencimiento para el amarillo en cuentas por pagar."),
    ("compras_dias_rojo", "2", "entero", "COMPRAS", "Días antes de la fecha de entrega para el rojo en compras."),
    ("compras_dias_amarillo", "5", "entero", "COMPRAS", "Días antes de la fecha de entrega para el amarillo en compras."),
]

# ------------------------------------------------------------------------------------------------------------------
# Papelera. Cada tabla dice:
#   etiqueta  → cómo se llama para la persona
#   permiso   → módulos cuyo permiso de borrar sirve (basta uno)
#   marca     → 'eliminado' (1 = borrado) o 'activo' (0 = borrado): cómo se oculta el registro mientras está en la papelera
#   fecha     → columna para borrar por rango de fechas
#   detalle   → expresión SQL que lo describe en la papelera
#   hijos     → [(tabla, columna)] que se eliminan junto con él
#   documento → True si tiene foto o PDF en 'documentos': el archivo se borra cuando ya nadie más lo usa
#   archivo   → columna con la ruta de un archivo propio
#   usado_por → [(tabla, columna)]: si algo más lo usa, la fila se queda oculta para no dañar ese otro dato
#   vaciar    → columnas pesadas que se vacían en vez de borrar la fila (los cierres siguen cerrados)
# ------------------------------------------------------------------------------------------------------------------
PAPELERA = {
    "combustible_tiquetes": {"etiqueta": "Recibo de combustible", "permiso": ("contabilidad", "bolsa"), "marca": "eliminado",
                             "fecha": "fecha_consumo", "documento": True,
                             "detalle": "COALESCE(recibo,'s/n')||' · '||COALESCE(matricula,'')||' · '||COALESCE(galones,'?')||' gal'"},
    "libros_vuelo": {"etiqueta": "Libro de vuelo", "permiso": ("contabilidad",), "marca": "eliminado", "fecha": "fecha", "documento": True,
                     "detalle": "'Libro '||COALESCE(numero_libro,'s/n')||' · '||COALESCE(matricula,'')",
                     "hijos": [("tramos_vuelo", "libro_id"), ("mantenimiento_oma", "libro_id")]},
    "tramos_vuelo": {"etiqueta": "Tramo de vuelo", "permiso": ("contabilidad",), "marca": "eliminado", "fecha": None,
                     "detalle": "COALESCE(numero_vuelo,'')||' · '||COALESCE(origen,'')||'-'||COALESCE(destino,'')",
                     "hijos": [("operaciones_plano", "tramo_id")]},
    "fichas_vuelo": {"etiqueta": "Manifiesto de vuelo", "permiso": ("operaciones",), "marca": "eliminado", "fecha": "fecha", "documento": True,
                     "detalle": "COALESCE(numero_vuelo,'')||' · '||COALESCE(matricula,'')||' · '||COALESCE(origen,'')||'-'||COALESCE(destino,'')"},
    "operaciones_plano": {"etiqueta": "Vuelo del archivo Aerocivil", "permiso": ("operaciones",), "marca": "eliminado", "fecha": "fecha_local",
                          "detalle": "COALESCE(nro_vuelo,'')||' · '||COALESCE(matricula,'')||' · '||COALESCE(origen,'')||'-'||COALESCE(destino,'')"},
    "mantenimiento_oma": {"etiqueta": "Ítem de mantenimiento", "permiso": ("oma",), "marca": "eliminado", "fecha": "fecha",
                          "detalle": "COALESCE(matricula,'')||' · '||SUBSTR(COALESCE(reporte,item,''),1,60)"},
    "consolidados_diarios": {"etiqueta": "Consolidado diario", "permiso": ("gerencia",), "marca": "eliminado", "fecha": "fecha",
                             "detalle": "area||' · '||fecha", "vaciar": ("snapshot", "resumen")},
    "consolidados_mensuales": {"etiqueta": "Consolidado mensual", "permiso": ("gerencia",), "marca": "eliminado", "fecha": "periodo||'-01'",
                               "detalle": "area||' · '||periodo", "vaciar": ("snapshot", "resumen")},
    "consolidados_anuales": {"etiqueta": "Consolidado anual", "permiso": ("gerencia",), "marca": "eliminado", "fecha": "anio||'-01-01'",
                             "detalle": "area||' · '||anio", "vaciar": ("snapshot", "resumen")},
    "bolsa_consolidados": {"etiqueta": "Consolidado de combustible", "permiso": ("bolsa",), "marca": "eliminado", "fecha": "desde",
                           "detalle": "titulo||' · '||proveedores"},
    "bolsa_combustible_movimientos": {"etiqueta": "Recarga o ajuste de combustible", "permiso": ("bolsa",), "marca": "activo", "fecha": "fecha",
                                      "detalle": "proveedor||' · '||tipo||' · $ '||CAST(valor AS INTEGER)"},
    "proveedores_combustible": {"etiqueta": "Proveedor de combustible", "permiso": ("bolsa",), "marca": "activo", "detalle": "nombre"},
    "tratamiento_iva_destino": {"etiqueta": "Tratamiento del IVA", "permiso": ("contabilidad",), "marca": "activo",
                                "detalle": "destino||' · '||tratamiento"},
    "facturas_iva": {"etiqueta": "Factura electrónica", "permiso": ("contabilidad",), "marca": "activo", "fecha": "fecha",
                     "detalle": "numero||' · '||COALESCE(proveedor,'')"},
    "facturas_combustible": {"etiqueta": "Línea de factura", "permiso": ("contabilidad",), "marca": "activo", "fecha": "fecha",
                             "detalle": "COALESCE(numero_factura,'')||' · recibo '||COALESCE(recibo,'')"},
    "tiempos_ruta_pilotos": {"etiqueta": "Tiempo por ruta", "permiso": ("formulas", "contabilidad"), "marca": "activo",
                             "detalle": "origen||'-'||destino||' · '||minutos||' min'"},
    "tarifas_combustible": {"etiqueta": "Precio de combustible", "permiso": ("tarifas",), "marca": "activo", "fecha": "vigente_desde",
                            "detalle": "producto||' · '||COALESCE(estacion,'todas')||' · desde '||vigente_desde"},
    "tarifas_tripulacion": {"etiqueta": "Valor hora de tripulación", "permiso": ("tarifas",), "marca": "activo", "fecha": "vigente_desde",
                            "detalle": "COALESCE(nombre,categoria,'')||' · desde '||vigente_desde"},
    "centros_costo": {"etiqueta": "Centro de costos", "permiso": ("contabilidad",), "marca": "activo", "detalle": "matricula||' · '||COALESCE(codigo,'')"},
    "cxp_documentos": {"etiqueta": "Cuenta por pagar", "permiso": ("cxp",), "marca": "activo", "fecha": "vencimiento",
                       "detalle": "COALESCE(proveedor,nit,'')||' · '||COALESCE(documento,'s/n')", "hijos": [("cxp_abonos", "documento_id")]},
    "cxp_abonos": {"etiqueta": "Abono a una cuenta por pagar", "permiso": ("cxp",), "marca": "activo", "fecha": "fecha",
                   "detalle": "'$ '||CAST(valor AS INTEGER)||' · '||COALESCE(metodo,'')"},
    "catalogo_licencias": {"etiqueta": "Licencia o curso del catálogo", "permiso": ("licencias",), "marca": "activo", "detalle": "nombre",
                           "usado_por": [("licencias_personal", "licencia_id")]},
    "licencias_personal": {"etiqueta": "Licencia de una persona", "permiso": ("licencias",), "marca": "activo", "fecha": "fecha_vencimiento",
                           "detalle": "COALESCE((SELECT nombre FROM usuarios WHERE usuarios.cedula=licencias_personal.cedula),cedula)||' · '||"
                                      "COALESCE((SELECT c.nombre FROM catalogo_licencias c WHERE c.id=licencias_personal.licencia_id),'')"},
    "proveedores_servicio": {"etiqueta": "Empresa que presta el servicio", "permiso": ("licencias",), "marca": "activo", "detalle": "empresa"},
    "vencimientos": {"etiqueta": "Vencimiento de un documento", "permiso": ("operaciones", "oma"), "marca": "activo", "fecha": "fecha_vencimiento",
                     "detalle": "entidad||' · '||documento"},
    "aeropuertos": {"etiqueta": "Aeropuerto", "permiso": ("operaciones",), "marca": "activo", "detalle": "iata||' · '||COALESCE(nombre,'')"},
    "itinerario": {"etiqueta": "Vuelo programado", "permiso": ("operaciones",), "marca": "activo", "fecha": "fecha",
                   "detalle": "COALESCE(numero_vuelo,'')||' · '||COALESCE(origen,'')||'-'||COALESCE(destino,'')"},
    "catalogo_rutas": {"etiqueta": "Vuelo del catálogo", "permiso": ("operaciones",), "marca": "activo", "detalle": "numero_vuelo||' · '||COALESCE(ruta,'')"},
    "rutas_charter": {"etiqueta": "Ruta chárter", "permiso": ("operaciones",), "marca": "activo", "detalle": "origen||'-'||destino"},
    "solicitudes": {"etiqueta": "Solicitud", "permiso": ("pqrs", "compras"), "marca": "eliminado", "fecha": "SUBSTR(fecha_radicado,1,10)",
                    "detalle": "radicado||' · '||asunto", "hijos": [("solicitud_eventos", "solicitud_id"), ("solicitud_adjuntos", "solicitud_id")]},
    "solicitud_adjuntos": {"etiqueta": "Soporte de una solicitud", "permiso": (), "marca": None, "archivo": "ruta", "detalle": "nombre"},
    "tipos_solicitud": {"etiqueta": "Tipo de solicitud", "permiso": ("gerencia",), "marca": "activo", "detalle": "nombre"},
    "buzon_casos": {"etiqueta": "Caso del buzón", "permiso": ("buzon",), "marca": "eliminado", "fecha": "fecha",
                    "detalle": "'Caso #'||id||' · '||COALESCE(categoria,'')",       # nunca el contenido del caso
                    "hijos": [("buzon_mensajes", "caso_id"), ("buzon_adjuntos", "caso_id")]},
    "buzon_adjuntos": {"etiqueta": "Soporte de un caso", "permiso": (), "marca": None, "archivo": "ruta", "detalle": "id"},
    "buzon_categorias": {"etiqueta": "Categoría del buzón", "permiso": ("gerencia",), "marca": "activo", "detalle": "nombre"},
    "okr_objetivos": {"etiqueta": "Objetivo (OKR)", "permiso": ("okr",), "marca": "activo", "fecha": "SUBSTR(fecha_creacion,1,10)",
                      "detalle": "titulo||' · '||periodo", "hijos": [("okr_resultados", "objetivo_id")]},
    "okr_resultados": {"etiqueta": "Resultado clave", "permiso": ("okr",), "marca": "activo", "detalle": "descripcion"},
    "kpi_definiciones": {"etiqueta": "Indicador (KPI)", "permiso": ("okr",), "marca": "activo", "fecha": "SUBSTR(fecha_creacion,1,10)",
                         "detalle": "nombre", "hijos": [("kpi_mediciones", "kpi_id")]},
    "kpi_mediciones": {"etiqueta": "Medición de KPI", "permiso": ("okr",), "marca": "activo", "fecha": "SUBSTR(periodo,1,7)||'-01'",
                       "detalle": "periodo||' · '||COALESCE(valor,'')"},
    "okr_tareas": {"etiqueta": "Tarea", "permiso": ("okr",), "marca": "activo", "fecha": "COALESCE(fecha_limite, SUBSTR(fecha_creacion,1,10))",
                   "detalle": "titulo||' · '||estado"},
    "okr_comentarios": {"etiqueta": "Comentario o sugerencia", "permiso": ("okr",), "marca": "activo", "fecha": "SUBSTR(fecha,1,10)",
                        "detalle": "SUBSTR(texto,1,60)"},
    "subequipos": {"etiqueta": "Subequipo", "permiso": ("equipo",), "marca": "activo", "detalle": "nombre",
                   "hijos": [("subequipo_miembros", "subequipo_id")]},
    "usuarios": {"etiqueta": "Persona", "permiso": ("equipo", "licencias"), "marca": "eliminado", "detalle": "nombre||' · C.C. '||cedula",
                 "archivo": "foto_ruta"},
}

# Lo que se puede borrar por rango de fechas desde la pantalla Papelera, agrupado como lo entiende la persona
GRUPOS_RANGO = {
    "Recibos de combustible": "combustible_tiquetes", "Libros de vuelo": "libros_vuelo", "Manifiestos de vuelo": "fichas_vuelo",
    "Archivo Aerocivil": "operaciones_plano", "Recargas y ajustes de combustible": "bolsa_combustible_movimientos",
    "Consolidados de combustible": "bolsa_consolidados", "Consolidados diarios": "consolidados_diarios",
    "Consolidados mensuales": "consolidados_mensuales", "Consolidados anuales": "consolidados_anuales",
    "Cuentas por pagar pagadas": "cxp_documentos", "Facturas electrónicas": "facturas_iva", "Licencias y cursos": "licencias_personal",
    "PQRS y compras cerradas": "solicitudes", "Casos cerrados del buzón": "buzon_casos", "Itinerario": "itinerario",
    "Tareas": "okr_tareas", "Objetivos (OKR)": "okr_objetivos", "Indicadores (KPI)": "kpi_definiciones",
    "Comentarios y sugerencias": "okr_comentarios", "Ítems de mantenimiento": "mantenimiento_oma",
}

# Tablas de gestión nuevas (se editan con database.guardar_gestion)
TABLAS_GESTION = {
    "proveedores_servicio": {"etiqueta": "Empresa que presta el servicio", "obligatorios": ["empresa"],
                             "campos": {"empresa": "texto", "servicio": "texto", "contacto": "texto", "telefono": "digitos", "whatsapp": "digitos",
                                        "email": "texto", "ciudad": "texto", "notas": "texto"}},
    "cxp_abonos": {"etiqueta": "Abono", "obligatorios": ["documento_id", "fecha", "valor"],
                   "campos": {"documento_id": "entero", "fecha": "fecha", "valor": "real", "metodo": "texto", "nota": "texto"}},
    "subequipos": {"etiqueta": "Subequipo", "obligatorios": ["nombre", "lider_cedula"],
                   "campos": {"nombre": "texto", "descripcion": "texto", "area": "mayus", "lider_cedula": "digitos"}},
    "okr_comentarios": {"etiqueta": "Comentario", "obligatorios": ["empleado_cedula", "sobre", "texto"],
                        "campos": {"empleado_cedula": "digitos", "sobre": "enum:PERSONA|OBJETIVO|KPI|TAREA", "sobre_id": "entero",
                                   "tipo": "enum:COMENTARIO|SUGERENCIA", "texto": "texto", "autor_cedula": "digitos", "autor_nombre": "texto",
                                   "fecha": "texto"}},
}
# Campos nuevos en tablas de gestión que ya existían
CAMPOS_NUEVOS = {
    "cxp_documentos": {"origen": "enum:SIIGO|MANUAL", "valor_total": "real", "concepto": "texto", "fecha_factura": "fecha",
                       "fecha_recordatorio": "fecha", "metodo_pago": "texto"},
    "catalogo_licencias": {"proveedor_id": "entero"},
    "licencias_personal": {"proveedor_id": "entero"},
    "okr_objetivos": {"grupo": "texto", "subequipo_id": "entero"},
    "kpi_definiciones": {"grupo": "texto", "subequipo_id": "entero"},
    "okr_tareas": {"grupo": "texto", "subequipo_id": "entero"},
}
