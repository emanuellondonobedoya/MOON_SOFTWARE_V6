# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Secciones de gestión (ui_gestion.py)

  * Mi equipo: personas con y sin acceso, contacto, permisos de ver/editar y permiso para borrar.
  * Precios con vigencia (combustible por aeropuerto, valor hora de tripulación) y fórmulas.
  * Facturación del proveedor (comparación con recibos y libros) y archivo contable para Siigo.
  * Itinerario programado y ejecutado, vencimientos, peso y balance.
  * Configuración de Gerencia: flota, rutas, metas, sistema, IA y copias (en el servidor y externas cifradas).
"""
from __future__ import annotations

import io
import json
import zipfile
from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import database as db
import esquema_v6 as V6
import exports as X
import papelera as PAP
import respaldo_externo as RX
import rules_engine as R
import rules_v5 as RV
import ui_comun as C
import ui_styles as U
import vision_ocr as V
from ui_comun import _editor, _tabla, a_numero, a_objeto, flash, guardar_con_clausula, rango_fechas, selector_mes, ss

CORTO_MOD = {"pilotos": "DOCUMENTOS", "contabilidad": "CONTABILIDAD", "operaciones": "OPERACIONES", "oma": "OMA",
             "tablero": "TABLERO", "gerencia": "GERENCIA", "tarifas": "PRECIOS", "formulas": "FÓRMULAS",
             "bolsa": "BOLSA", "cxp": "CXP", "licencias": "LICENCIAS", "compras_aprobar": "APRUEBA COMPRAS",
             "compras": "COMPRAS", "pqrs": "PQRS", "buzon": "BUZÓN"}


def _txt_nivel(v) -> str:
    """Nivel guardado → texto de la tabla de permisos."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return C.OPC_NIVEL[0]
    return {0: "Sin acceso", 1: "Ver", 2: "Editar", 3: "Director"}.get(int(v), C.OPC_NIVEL[0])


def _clave_temporal():
    """Muestra una sola vez la clave temporal recién creada."""
    if ss.get("clave_temporal"):
        ced, clave = ss["clave_temporal"]
        with st.container(border=True):
            st.success(f"Clave temporal para la cédula {ced}. Entréguela por un canal seguro: se pedirá cambiarla en el primer "
                       "ingreso. No se volverá a mostrar.")
            st.code(clave, language=None)
            if st.button("Ya la entregué · ocultar", key="par_ocultar"):
                del ss["clave_temporal"]
                st.rerun()


# ============================================================
# Mi equipo y permisos
# ============================================================
def modulo_equipo(u):
    """Pantalla «Mi equipo» del menú."""
    if not (u.get("director") or u.get("es_maestro")):
        st.error("🔒 Esta sección es para directores de área y Gerencia.")
        st.stop()
    U.encabezado("equipo")
    render_equipo(u)


def render_equipo(u):
    """Personas, altas, permisos y claves. La usan «Mi equipo» y Gerencia → Configuración."""
    maestro = bool(u.get("es_maestro"))
    _clave_temporal()
    if maestro:
        for a in db.avisos_maestro():
            st.info("👑 " + a)
    else:
        mods = [R.MODULOS_PERMISO[m] for m, n in (u.get("permisos") or {}).items() if n >= R.DIRECTOR]
        st.caption(f"Usted dirige **{R.texto(u.get('area')).title()}**. Puede crear personas de su área y darles permiso en: {', '.join(mods) or '—'}. "
                   "Solo Gerencia nombra directores.")
    eq = db.equipo_de(u)
    n = lambda c: int(eq[c].fillna(0).astype(int).sum()) if not eq.empty else 0
    U.kpi_fila([{"label": "Personas", "value": f"{len(eq)}"}, {"label": "Activas", "value": f"{n('activo')}"}, {"label": "Con acceso al sistema", "value": f"{n('con_acceso')}"},
                {"label": "Directores", "value": f"{n('es_director')}"}])
    t1, t2, t3, t4 = st.tabs(["👥 Personas", "➕ Agregar", "🔐 Permisos", "🔑 Claves y accesos"])
    with t1:
        _personas(u, eq, maestro)
    with t2:
        _agregar(u, maestro)
    with t3:
        _permisos(u, eq, maestro)
    with t4:
        _claves(u, eq, maestro)


def _personas(u, eq, maestro):
    """Tabla del equipo: datos, contacto y borrado (persona retirada → papelera)."""
    if eq.empty:
        U.vacio("👥", "Aún no hay personas en su equipo", "Agréguelas en la pestaña «Agregar».")
        return
    v = pd.DataFrame({"ID": eq["id"].astype(int), "CÉDULA": eq["cedula"], "NOMBRE": eq["nombre"], "CARGO": eq["cargo"], "ÁREA": eq["area"], "PERFIL": eq["rol"],
                      "CELULAR": eq["telefono"], "WHATSAPP": eq["whatsapp"], "CORREO": eq["email"], "ESCRIBIR": [RV.enlace_whatsapp(x) if R.texto(x) else None for x in eq["whatsapp"]],
                      "LÍDER (CÉDULA)": eq["jefe_cedula"], "DIRIGE EL ÁREA": eq["es_director"].fillna(0).astype(int).astype(bool), "CARGO DE VUELO": eq["cargo_vuelo"],
                      "LICENCIA": eq["licencia"], "ACTIVA": eq["activo"].fillna(1).astype(int).astype(bool), "ACCESO AL SISTEMA": ["Sí" if x else "No" for x in eq["con_acceso"]],
                      "ÚLTIMO INGRESO": eq["ultimo_acceso"]})
    v = a_objeto(v, ["ÁREA", "CARGO", "LÍDER (CÉDULA)", "CARGO DE VUELO", "LICENCIA", "CORREO", "CELULAR", "WHATSAPP", "ÚLTIMO INGRESO"])
    C.editor_personas(v, u, "eq_tab", {"NOMBRE": "nombre", "PERFIL": "rol", "ÁREA": "area", "CARGO": "cargo", "DIRIGE EL ÁREA": "es_director", "LÍDER (CÉDULA)": "jefe_cedula",
                                       "CARGO DE VUELO": "cargo_vuelo", "LICENCIA": "licencia", "CORREO": "email", "CELULAR": "telefono", "WHATSAPP": "whatsapp", "ACTIVA": "activo"},
                      {"PERFIL": st.column_config.SelectboxColumn(options=list(R.ROLES), help="Permisos con que empieza la persona"),
                       "ÁREA": st.column_config.SelectboxColumn(options=db.areas_empresa()), "CARGO DE VUELO": st.column_config.SelectboxColumn(options=["PTL", "PCA"]),
                       "ESCRIBIR": st.column_config.LinkColumn("ESCRIBIR", display_text="💬 WhatsApp", help="Vacío = sin WhatsApp")},
                      bloqueadas=[] if maestro else ["ÁREA", "DIRIGE EL ÁREA"], borrar=True)
    st.caption("✏️ Doble clic para corregir. «Activa» apagada = no puede ingresar, pero conserva su historia. Borrar = va a la papelera con sus licencias.")
    C.descargar("⬇️ Descargar equipo (Excel)", lambda: X.libro({"Personas": v.drop(columns=["ID", "ESCRIBIR"])}, C.portada(
        "Personas del equipo", None, resumen=[("Personas", len(v), "num")], titulo=f"Personas al {db.hoy():%d/%m/%Y}")), f"Moon_Personas_{db.hoy():%Y%m%d}.xlsx", "eq_dl")


def _agregar(u, maestro):
    """Alta de una persona, con o sin acceso al sistema, con su contacto."""
    con_acceso = st.segmented_control("¿Va a usar el sistema?", ["Sí, con su cédula y clave", "No, solo datos y contacto"], default="Sí, con su cédula y clave", key="nu_modo", required=True)
    areas = db.areas_empresa()
    mi_area = R.texto(u.get("area")).upper()
    if con_acceso.startswith("No"):
        st.caption("Sirve para licencias, cursos y contacto. No puede ingresar. Después le puede dar acceso en «Claves y accesos».")
        C.formulario_contacto(u, "nc", areas, None if maestro else mi_area)
        return
    roles = list(R.ROLES) if maestro else sorted({R.ROL_BASE_AREA.get(mi_area), "COLABORADOR"} - {None})
    a, b, c = st.columns(3)
    ced = a.text_input("Cédula *", max_chars=12, key="nu_ced")
    nombre = b.text_input("Nombre completo *", key="nu_nom")
    cargo = c.text_input("Cargo", key="nu_cargo", placeholder="Ej.: Auxiliar contable")
    rol = a.selectbox("Perfil", roles, key="nu_rol", help="Permisos con que empieza. COLABORADOR: metas, solicitudes, directorio y su perfil.")
    area_def = R.AREA_POR_ROL.get(rol) or (mi_area if not maestro else "COMERCIAL")
    area = b.selectbox("Área", areas, index=areas.index(area_def) if area_def in areas else 0, key=f"nu_area_{rol}") if maestro else b.text_input("Área", mi_area, disabled=True, key="nu_area_ro")
    jefes = {r["cedula"]: r["nombre"] for r in db.consulta("SELECT cedula, nombre FROM usuarios WHERE activo=1 AND eliminado=0 AND (es_director=1 OR rol='GERENCIA') ORDER BY nombre")}
    jefe = c.selectbox("Líder", [""] + list(jefes), format_func=lambda x: jefes.get(x, "—"), key="nu_jefe") if maestro else u["cedula"]
    cel, wa, mail = C.campos_contacto("nu")
    director = a.toggle("Dirige su área", key="nu_dir") if maestro else False
    cargo_v = b.selectbox("Cargo de vuelo", ["", "PTL", "PCA"], key="nu_cargo_v", format_func=lambda x: x or "—", help="PTL piloto al mando · PCA copiloto") if rol == "PILOTO" else None
    lic = c.text_input("Número de licencia", key="nu_lic") if rol == "PILOTO" else None
    pulsado, _ = guardar_con_clausula(u, "nu", "Crear persona y su clave temporal", motivo=False, extra_ok=bool(R.solo_digitos(ced) and R.texto(nombre)))
    if pulsado:
        ok, msg, temp = db.crear_usuario(ced, nombre, rol, u, cargo_v or None, lic, mail, area, cargo, 1 if director else 0, jefe, cel, wa)
        if ok:
            ss["clave_temporal"] = (R.solo_digitos(ced), temp)
            for k in ("nu_ced", "nu_nom", "nu_cargo", "nu_cel", "nu_wa", "nu_mail", "nu_lic"):
                ss.pop(k, None)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()


def _tabla_permisos(u, v, columnas, cfg, key, guardar, etiqueta):
    """Tabla de permisos: guarda celda por celda con un solo motivo. guardar(cédula, columna, valor, motivo) → (ok, mensaje)."""
    v = C.filtro_tabla(v, key)
    k = f"{key}_{ss.get(f'{key}_v', 0)}_{abs(hash(tuple(v['CÉDULA']))) % 99991}"
    _editor(v, key=k, hide_index=True, width="stretch", disabled=[c for c in v.columns if c not in columnas], column_config=cfg, num_rows="fixed")
    cambios = (ss.get(k) or {}).get("edited_rows") or {}
    if not cambios:
        return
    with st.container(border=True):
        pulsado, motivo = guardar_con_clausula(u, f"{k}_g", etiqueta)
        if pulsado:
            errores, n = [], 0
            for i, cols in cambios.items():
                f = v.iloc[int(i)]
                for col, val in cols.items():
                    ok, msg = guardar(f["CÉDULA"], col, val, motivo)
                    n += 1 if ok else 0
                    errores += [] if ok else [f"{f['NOMBRE']} · {col}: {msg}"]
            ss[f"{key}_v"] = ss.get(f"{key}_v", 0) + 1
            flash(f"{n} permiso(s) actualizados." if n else "", errores)
            st.rerun()


def _permisos(u, eq, maestro):
    """Qué puede ver, editar y borrar cada persona."""
    modulos = list(R.MODULOS_PERMISO) if maestro else [m for m, n in (u.get("permisos") or {}).items() if n >= R.DIRECTOR]
    cand = eq[(eq["rol"] != "GERENCIA") & (eq["con_acceso"] == 1)] if not eq.empty else eq
    if not maestro and not cand.empty:
        cand = cand[cand["es_director"].fillna(0).astype(int) == 0]
    if cand.empty or not modulos:
        st.caption("No hay personas o módulos para asignar.")
        return
    mat = db.matriz_permisos(cand["cedula"].tolist())
    base = {"CÉDULA": mat["cedula"], "NOMBRE": mat["nombre"], "PERFIL": mat["rol"]}
    corto = {CORTO_MOD[m]: m for m in modulos}
    U.titulo("Ver y editar", "«— por rol» usa el perfil de la persona. Lo que elija aquí manda sobre el perfil.")
    v = pd.DataFrame({**base, **{c: mat[f"exp_{m}"].map(_txt_nivel).values for c, m in corto.items()}})
    _tabla_permisos(u, v, list(corto), {c: st.column_config.SelectboxColumn(c, options=C.OPC_NIVEL if maestro else C.OPC_NIVEL[:4], help=R.MODULOS_PERMISO[m]) for c, m in corto.items()},
                    "perm_tab", lambda ced, col, val, mot: db.asignar_permiso(u, ced, corto[col], R.nivel_desde_texto(val), mot), "🔐 Guardar permisos")
    U.titulo("Borrar", "Quién puede enviar registros a la papelera en cada módulo. Gerencia y los directores del módulo ya pueden. Vaciar la papelera es solo de Gerencia.")
    con_borrado = {m for d in V6.PAPELERA.values() for m in d["permiso"]} & set(modulos)
    cb = {c: m for c, m in corto.items() if m in con_borrado}
    gente = {r["cedula"]: r for r in db.consulta("SELECT * FROM usuarios WHERE eliminado=0")}
    enr = {c: db.enriquecer_usuario(gente[c]) for c in mat["cedula"]}
    w = pd.DataFrame({**base, **{c: [db.puede_borrar(enr[x], m) for x in mat["cedula"]] for c, m in cb.items()}})
    _tabla_permisos(u, w, list(cb), {c: st.column_config.CheckboxColumn(c, help=f"Puede borrar en {R.MODULOS_PERMISO[m]}") for c, m in cb.items()}, "perm_bor",
                    lambda ced, col, val, mot: PAP.dar_permiso_borrar(u, ced, cb[col], bool(val)), "🗑️ Guardar permisos para borrar")
    with st.expander("👁️ Resultado final por persona"):
        ef = pd.DataFrame({"NOMBRE": mat["nombre"], "PERFIL": mat["rol"], "ÁREA": mat["area"], **{CORTO_MOD[m]: mat[f"efe_{m}"].map(C.selector_nivel_html).values for m in R.MODULOS_PERMISO}})
        _tabla(ef, hide_index=True, width="stretch")
    if maestro:
        with st.expander("📜 Historial de permisos"):
            _tabla(db.df_sql("SELECT usuario_cedula AS cédula, modulo AS módulo, nivel, otorgado_por_nombre AS lo_dio, fecha, motivo, activo AS vigente "
                             "FROM permisos_usuario ORDER BY id DESC LIMIT 500"), hide_index=True, width="stretch")


def _claves(u, eq, maestro):
    """Dar acceso a quien solo era contacto y restablecer claves (solo Gerencia)."""
    sin = eq[(eq["con_acceso"] == 0) & (eq["activo"].fillna(1).astype(int) == 1)] if not eq.empty else eq
    U.titulo("Dar acceso al sistema", "Para personas que están en la base, pero todavía no pueden ingresar.")
    if sin.empty:
        st.caption("Todas las personas de su equipo ya tienen acceso.")
    else:
        nom = dict(zip(sin["cedula"], sin["nombre"]))
        ced = st.selectbox("Persona", list(nom), format_func=lambda c: f"{nom[c]} · {c}", key="da_sel")
        pulsado, motivo = guardar_con_clausula(u, "da", "Dar acceso y crear clave temporal")
        if pulsado:
            ok, msg, temp = db.dar_acceso(ced, u, motivo)
            if ok:
                ss["clave_temporal"] = (ced, temp)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
    if not maestro:
        st.caption("Si una persona olvidó su clave, Gerencia la restablece.")
        return
    U.titulo("Restablecer una clave", "Genera una clave temporal y desbloquea la cuenta. También sirve para Gerencia.")
    todos = db.df_usuarios()
    todos = todos[todos["con_acceso"] == 1]
    et = {r["cedula"]: f"{r['nombre']} · {r['cedula']} · {r['rol'].title()}" for r in db._lista(todos)}
    if not et:
        return
    sel = st.selectbox("Persona", list(et), format_func=et.get, key="rc_sel")
    pulsado, motivo = guardar_con_clausula(u, f"rc_{sel}", "🔑 Generar clave temporal", tipo="secondary")
    if pulsado:
        ok, msg, temp = db.resetear_clave(sel, u, motivo)
        if ok:
            ss["clave_temporal"] = (sel, temp)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()


# ============================================================
# Precios y fórmulas
# ============================================================
def _param_txt(p, k) -> str:
    """Valor de un parámetro como texto (sin .0 en los enteros)."""
    v = p.get(k)
    if v is None:
        return ""
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def render_tarifas(u, area: str, editor_tiempo_pilotos=None):
    """Precio del combustible, valor hora de tripulación y fórmulas."""
    p = db.params_dict()
    with C.permiso("tarifas"):
        U.titulo("⛽ Precio del combustible por aeropuerto y fecha",
                 "El precio de un aeropuerto manda sobre el general (aeropuerto vacío). Se aplica solo al guardar un recibo.")
        C.editor_gestion(db.df_gestion("tarifas_combustible"), tabla="tarifas_combustible", key="tar_comb", usuario=u, modulo=area,
                         columnas=[("PRODUCTO", "producto", "select", R.PRODUCTOS), ("AEROPUERTO", "estacion", "texto", None,
                                                                                    "Código de 3 letras (EOH, UIB…). Vacío = todos"),
                                   ("VIGENTE DESDE", "vigente_desde", "fecha"), ("VIGENTE HASTA", "vigente_hasta", "fecha", None, "Vacío = sin fin"),
                                   ("PRECIO COP/GAL", "precio_galon", "real"), ("FUENTE", "fuente", "texto", None, "Factura, cotización…"),
                                   ("NOTAS", "notas", "texto")])
        with st.expander("🔎 Consultar el precio que se aplicaría"):
            c1, c2, c3 = st.columns(3)
            prod = c1.selectbox("Producto", R.PRODUCTOS, key="tq_prod")
            est = c2.text_input("Aeropuerto", key="tq_est", placeholder="EOH")
            fec = c3.date_input("Fecha", db.hoy(), key="tq_fec", format="DD/MM/YYYY")
            precio, fila = db.precio_vigente(prod, est, fec)
            if precio is None:
                U.aviso_manual("Sin precio para esa fecha: el recibo queda pendiente hasta registrarlo.")
            else:
                st.success(f"{U.cop(precio)} por galón ({'aeropuerto ' + fila['estacion'] if fila.get('estacion') else 'precio general'}, desde {fila.get('vigente_desde')}).")

        U.titulo("👨‍✈️ Valor hora de la tripulación",
                 "Por cargo (PTL piloto al mando · PCA copiloto) o para una persona por su cédula. El de la persona manda.")
        C.editor_gestion(db.df_gestion("tarifas_tripulacion"), tabla="tarifas_tripulacion", key="tar_trip", usuario=u, modulo=area,
                         columnas=[("CATEGORÍA", "categoria", "select", ["PTL", "PCA"]),
                                   ("CÉDULA (tarifa personal)", "cedula", "texto"), ("NOMBRE", "nombre", "texto"),
                                   ("VALOR HORA COP", "valor_hora", "real"), ("VIGENTE DESDE", "vigente_desde", "fecha"),
                                   ("VIGENTE HASTA", "vigente_hasta", "fecha"), ("NOTAS", "notas", "texto")])
        c1, c2 = st.columns([1, 2])
        smlv = c1.text_input("Minutos que ya cubre el salario al mes", _param_txt(p, "min_smlv"), key="tar_smlv",
                             help="En blanco = sin mínimo (dato pendiente).")
        if R.texto(smlv) != _param_txt(p, "min_smlv"):
            pulsado, motivo = guardar_con_clausula(u, "tar_smlv_g", "Guardar minutos SMLV")
            if pulsado:
                ok, msg = db.set_param("min_smlv", smlv, u, motivo, area)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()

    with C.permiso("formulas"):
        U.titulo("🧮 Fórmulas", "Si falta un dato, el resultado queda en blanco.")
        c1, c2 = st.columns(2)
        with c1:
            with st.container(border=True):
                st.markdown("**Valor de cada recibo de combustible**")
                f1 = st.text_input("Fórmula", p.get("formula_valor_combustible") or R.FORMULA_VALOR_COMBUSTIBLE_DEFECTO, key="fx_comb",
                                   help="Variables: " + ", ".join(R.VARS_VALOR_COMBUSTIBLE) + ". Ej.: galones * precio_galon * (1 + iva_pct/100)")
                a, b, c = st.columns(3)
                extra = {"sobretasa_galon": a.text_input("sobretasa_galon", _param_txt(p, "sobretasa_galon"), key="fx_sob"),
                         "iva_pct": b.text_input("iva_pct", _param_txt(p, "iva_pct"), key="fx_iva"),
                         "descuento_pct": c.text_input("descuento_pct", _param_txt(p, "descuento_pct"), key="fx_desc")}
                err1 = R.validar_formula(f1, R.VARS_VALOR_COMBUSTIBLE) if R.texto(f1) else None
                if err1:
                    st.error(err1)
                else:
                    ej, e2 = R.valor_combustible(100, 15000, f1, extra)
                    st.caption(f"Ejemplo: 100 gal a $ 15.000 → {U.cop(ej) if ej is not None else 'pendiente (' + (e2 or 'falta un dato') + ')'}")
        with c2:
            with st.container(border=True):
                st.markdown("**TOTAL A PAGAR por tripulante**")
                f2 = st.text_input("Fórmula", p.get("liq_formula_total") or "", key="fx_liq",
                                   help="Variables: " + ", ".join(R.VARS_LIQUIDACION) + ". En blanco = digitación manual.")
                err2 = R.validar_formula(f2, R.VARS_LIQUIDACION) if R.texto(f2) else None
                if err2:
                    st.error(err2)
                elif R.texto(f2):
                    vh = 250000.0
                    ej, _ = R.evaluar_formula(f2, {"min_piloto": 2100, "min_copiloto": 0, "min_volados": 2100, "min_smlv": 1800,
                                                   "min_excedentes": 300, "valor_hora": vh, "valor_minuto": vh / 60, "tarifa_ptl": vh,
                                                   "tarifa_pca": 110000.0, "horas_excedentes": 5.0})
                    st.caption(f"Ejemplo: 2.100 min volados, mínimo 1.800, $ 250.000/h → {U.cop(ej)}")
        cambios = {"formula_valor_combustible": f1, "liq_formula_total": f2, **extra}
        distintos = {k: v for k, v in cambios.items() if R.texto(v) != _param_txt(p, k)}
        if distintos:
            pulsado, motivo = guardar_con_clausula(u, "fx_g", f"Guardar {len(distintos)} cambio(s) de fórmulas", extra_ok=not err1 and not err2)
            if pulsado:
                errores = [msg for k, v in distintos.items() for ok, msg in [db.set_param(k, v, u, motivo, area)] if not ok]
                flash("Fórmulas actualizadas. Para aplicarlas a recibos que ya tienen valor, use «Recalcular».", errores)
                st.rerun()
        if editor_tiempo_pilotos:
            editor_tiempo_pilotos(u, f"{area.lower()}_tp", area)
        if C.puede_editar():
            with st.expander("♻️ Recalcular el valor de los recibos con la fórmula actual"):
                d, h = rango_fechas("fx_rec", defecto="Mes")
                pulsado, motivo = guardar_con_clausula(u, "fx_rec_g", "Recalcular valores del periodo")
                if pulsado:
                    n, errores = db.recalcular_valores_combustible(d, h, u, motivo)
                    flash(f"{n} recibo(s) recalculados.", errores)
                    st.rerun()


# ============================================================
# Facturación del proveedor (3 vías)
# ============================================================
def render_facturas(u):
    """Compara tres fuentes: la factura del proveedor, el recibo y el libro de vuelo."""
    U.titulo("🧾 Facturación del proveedor", "Compara la factura con los recibos y los libros de vuelo.")
    with st.expander("📥 Cargar archivo de facturación (Excel o CSV del proveedor)", expanded=False):
        archivo = st.file_uploader("Archivo de facturación", type=["xlsx", "xls", "csv"], key="fac_up")
        if archivo is not None:
            try:
                datos, enc = db.leer_archivo_factura(archivo.name, archivo.getvalue())
            except Exception as exc:
                st.error(f"No se pudo leer el archivo: {exc}")
                datos, enc = pd.DataFrame(), []
            if enc:
                auto = R.detectar_columnas_factura(enc)
                guardado = db.get_param("factura_mapa_columnas") or {}
                st.caption("Indique qué columna del archivo corresponde a cada dato (se propone automáticamente).")
                cols = st.columns(3)
                mapa = {}
                for i, (campo, etq) in enumerate(R.CAMPOS_FACTURA.items()):
                    prop = guardado.get(campo) if isinstance(guardado, dict) and guardado.get(campo) in enc else auto.get(campo)
                    op = [""] + enc
                    mapa[campo] = cols[i % 3].selectbox(etq, op, index=op.index(prop) if prop in op else 0, key=f"fac_map_{campo}") or None
                mapa = {k: v for k, v in mapa.items() if v}
                prev = pd.DataFrame([R.normalizar_fila_factura(r, mapa) for r in datos.head(12).to_dict("records")])
                st.markdown(f"**Vista previa** ({len(datos)} filas en el archivo)")
                _tabla(prev, hide_index=True, width="stretch")
                faltan = [R.CAMPOS_FACTURA[c] for c in ("galones", "fecha") if c not in mapa]
                if faltan:
                    st.warning("Para conciliar se necesitan al menos: " + ", ".join(faltan) + ".")
                pulsado, motivo = guardar_con_clausula(u, "fac_imp", "Cargar facturación", extra_ok=not faltan)
                if pulsado:
                    ok, msg, _ = db.importar_factura(archivo.name, archivo.getvalue(), mapa, u, motivo)
                    flash(msg if ok else "", [] if ok else [msg])
                    st.rerun()
    desde, hasta = rango_fechas("fac_rg")
    res = db.conciliacion_tres_vias(desde, hasta)
    if not res.empty:
        res["estado_3v"] = res["estado_3v"].replace("SIN TIQUETE", "SIN RECIBO")
    if res.empty:
        U.vacio("🧾", "Sin facturación cargada en el periodo", "Cargue el Excel/CSV de facturación del proveedor para compararlo con los recibos.")
        return
    n = len(res)
    c3v = int((res["estado_3v"] == "CONCILIADO 3 VÍAS").sum())
    dif = int((res["estado_3v"] == "DIFERENCIA GALONES").sum())
    sin = int((res["estado_3v"] == "SIN RECIBO").sum())
    U.kpi_fila([{"label": "Líneas facturadas", "value": f"{n}"},
                {"label": "Coinciden las tres", "value": f"{c3v}", "tono": "bien" if c3v == n else ""},
                {"label": "Diferencia de galones", "value": f"{dif}", "tono": "mal" if dif else "bien"},
                {"label": "Sin recibo en el sistema", "value": f"{sin}", "tono": "alerta" if sin else "bien"},
                {"label": "Valor facturado", "value": U.cop(pd.to_numeric(res["valor_total"], errors="coerce").sum(min_count=1))}])
    g1, g2 = st.columns([1, 1.4])
    with g1:
        colores = {"CONCILIADO 3 VÍAS": U.ESTADO_GRAF["VERDE"], "DIFERENCIA GALONES": U.ESTADO_GRAF["ROJO"],
                   "SIN RECIBO": U.ESTADO_GRAF["AMARILLO"], "FALTA LIBRO DE VUELO": U.PALETA[7], "REVISAR LIBRO": U.PALETA[4]}
        U.mostrar(U.dona(res.assign(N=1), "estado_3v", "N", "Resultado de la comparación", f"{n}<br>líneas", colores), key="fac_dona")
    with g2:
        vista = pd.DataFrame({"ESTADO": res["estado_3v"].map(U.con_icono), "FACTURA": res["numero_factura"], "RECIBO": res["recibo"],
                              "FECHA": res["fecha"], "ESTACIÓN": res["estacion"], "MATRÍCULA": res["matricula"],
                              "GAL FACTURA": pd.to_numeric(res["galones"], errors="coerce"),
                              "GAL RECIBO": pd.to_numeric(res["gal_tiquete"], errors="coerce"),
                              "DIF GAL": pd.to_numeric(res["dif_gal"], errors="coerce"),
                              "PRECIO": pd.to_numeric(res["precio_galon"], errors="coerce"),
                              "VALOR": pd.to_numeric(res["valor_total"], errors="coerce"), "LIBRO": res["estado_libro"],
                              "RECIBO EN EL SISTEMA": res["tiquete_id"]})
        vista = C.filtro_tabla(vista, "fac_t")
        _tabla(vista, hide_index=True, width="stretch", height=360,
               column_config={"PRECIO": st.column_config.NumberColumn(format="localized"), "VALOR": st.column_config.NumberColumn(format="localized"),
                              "GAL FACTURA": st.column_config.NumberColumn(format="%.1f"), "GAL RECIBO": st.column_config.NumberColumn(format="%.1f"),
                              "DIF GAL": st.column_config.NumberColumn(format="%+.1f"), "RECIBO EN EL SISTEMA": st.column_config.NumberColumn(format="%d")})
    conc = res[res["estado_factura"] == "CONCILIADO"]
    if not conc.empty:
        with st.container(border=True):
            st.markdown(f"**Llevar el precio y el valor facturados a {len(conc)} recibo(s) que coinciden** (reemplaza la digitación manual).")
            pulsado, motivo = guardar_con_clausula(u, "fac_apl", "💲 Aplicar precios facturados")
            if pulsado:
                k, errores = db.aplicar_precios_factura(db._lista(conc), u, motivo)
                flash(f"{k} recibo(s) actualizados con el valor facturado.", errores)
                st.rerun()
    with st.expander("✏️ Corregir líneas de facturación cargadas"):
        df = db.df_gestion("facturas_combustible", "fecha BETWEEN ? AND ? OR fecha IS NULL", db._rango(desde, hasta))
        C.editor_gestion(df, tabla="facturas_combustible", key=f"fac_ed_{desde}_{hasta}", usuario=u, modulo="CONTABILIDAD",
                         permitir_agregar=False,
                         columnas=[("FACTURA", "numero_factura", "texto"), ("RECIBO", "recibo", "texto"), ("FECHA", "fecha", "fecha"),
                                   ("ESTACIÓN", "estacion", "texto"), ("PRODUCTO", "producto", "select", R.PRODUCTOS),
                                   ("MATRÍCULA", "matricula", "texto"), ("GALONES", "galones", "real"), ("PRECIO", "precio_galon", "real"),
                                   ("VALOR TOTAL", "valor_total", "real")])


# ============================================================
# Siigo
# ============================================================
def render_siigo(u):
    """Comprobantes del mes listos para subir a Siigo."""
    U.titulo("📒 Archivo contable para Siigo", "Comprobantes de combustible por avión y de honorarios por persona.")
    c1, c2, c3 = st.columns([1.2, 1, 1])
    with c1:
        periodo = selector_mes("siigo_mes", "Mes contable")
    comb = c2.toggle("Combustible", True, key="siigo_comb")
    hon = c3.toggle("Honorarios tripulación", True, key="siigo_hon")
    lineas, avisos = db.plano_siigo(periodo, comb, hon)
    cfg = db.config_siigo()
    enc, filas = R.filas_siigo(lineas, cfg["layout"])
    deb = sum(R.a_float(li.get("debito"), 0) or 0 for li in lineas)
    cre = sum(R.a_float(li.get("credito"), 0) or 0 for li in lineas)
    U.kpi_fila([{"label": "Comprobantes", "value": f"{len({(li['origen'], li['consecutivo']) for li in lineas})}"},
                {"label": "Líneas", "value": f"{len(lineas)}"}, {"label": "Débitos", "value": U.cop(deb)},
                {"label": "Créditos", "value": U.cop(cre), "tono": "bien" if abs(deb - cre) < 1 else "mal"},
                {"label": "Avisos", "value": f"{len(avisos)}", "tono": "alerta" if avisos else "bien"}])
    for a in avisos:
        st.warning(a)
    if filas:
        _tabla(pd.DataFrame(filas, columns=enc), hide_index=True, width="stretch", height=360)
        ini, fin = C.limites_mes(periodo)
        port = C.portada("Comprobantes para Siigo", "Contabilidad", ini, fin, [("Líneas", len(filas), "num"), ("Débitos", deb, "cop"), ("Créditos", cre, "cop")],
                         [("Aviso", a) for a in avisos] or [("Avisos", "Ninguno: los comprobantes cuadran")])
        C.descarga_doble(lambda: X.excel_siigo(enc, filas), port, f"Moon_Siigo_{periodo.replace('-', '_')}.xlsx", "siigo_dl")
    else:
        U.vacio("📒", "Sin movimientos en el mes", "Se necesitan recibos con valor o pagos de tripulación.")
    with st.expander("⚙️ Configuración contable (cuentas PUC, terceros, centros de costo y columnas de la plantilla)"):
        render_siigo_config(u)


def render_siigo_config(u):
    """Cuentas contables, centros de costo y columnas de la plantilla de Siigo."""
    p = db.params_dict()
    claves = [("siigo_tipo_comprobante", "Tipo de comprobante"), ("siigo_sucursal", "Sucursal"),
              ("siigo_nit_proveedor", "NIT proveedor de combustible"), ("siigo_cuenta_gasto_combustible", "Cuenta gasto combustible"),
              ("siigo_cuenta_proveedor", "Cuenta por pagar proveedor"), ("siigo_cuenta_gasto_honorarios", "Cuenta gasto honorarios"),
              ("siigo_cuenta_honorarios_por_pagar", "Cuenta honorarios por pagar"),
              ("siigo_cuenta_retencion_honorarios", "Cuenta retención honorarios"), ("siigo_retencion_honorarios_pct", "% retención honorarios"),
              ("siigo_centro_costo_tripulacion", "Centro de costos tripulación"), ("siigo_centro_costo_defecto", "Centro de costos por defecto"),
              ("siigo_consecutivo_inicial", "Primer consecutivo")]
    st.caption("Datos de su plan de cuentas y de Siigo. En blanco = pendiente: el archivo se genera igual y avisa qué falta.")
    cols = st.columns(3)
    nuevos = {k: cols[i % 3].text_input(("✍️ " if not _param_txt(p, k) else "") + et, _param_txt(p, k), key=f"sg_{k}")
              for i, (k, et) in enumerate(claves)}
    distintos = {k: v for k, v in nuevos.items() if R.texto(v) != _param_txt(p, k)}
    if distintos:
        pulsado, motivo = guardar_con_clausula(u, "sg_g", f"Guardar {len(distintos)} dato(s) contables")
        if pulsado:
            errores = [msg for k, v in distintos.items() for ok, msg in [db.set_param(k, v, u, motivo, "CONTABILIDAD")] if not ok]
            flash("Configuración contable guardada.", errores)
            st.rerun()
    U.titulo("Centros de costo por aeronave")
    C.editor_gestion(db.df_gestion("centros_costo"), tabla="centros_costo", key="sg_cc", usuario=u, modulo="CONTABILIDAD",
                     columnas=[("MATRÍCULA", "matricula", "select", db.df_aeronaves()["matricula"].tolist()),
                               ("CÓDIGO CENTRO DE COSTOS", "codigo", "texto"), ("NOMBRE", "nombre", "texto")])
    U.titulo("Columnas de la plantilla de Siigo", "Suba la plantilla vacía que descarga su Siigo para leer sus encabezados exactos.")
    plant = st.file_uploader("Plantilla de Siigo (.xlsx)", type=["xlsx"], key="sg_plant")
    layout = p.get("siigo_layout") or R.SIIGO_LAYOUT_DEFECTO
    if plant is not None:
        try:
            crudo = pd.read_excel(io.BytesIO(plant.getvalue()), header=None, dtype=object, nrows=8)
            fila = max(range(len(crudo)), key=lambda i: crudo.iloc[i].notna().sum())
            layout = R.layout_desde_encabezados([R.texto(x) for x in crudo.iloc[fila].tolist() if R.texto(x)])
            st.success(f"Se leyeron {len(layout)} columnas de la plantilla. Revise la correspondencia y guarde.")
        except Exception as exc:
            st.error(f"No se pudo leer la plantilla: {exc}")
    etiquetas = {c: et for c, et in R.SIIGO_CAMPOS.items()}
    inv = {et: c for c, et in etiquetas.items()}
    dl = pd.DataFrame({"ENCABEZADO EN SIIGO": [h for h, _ in layout], "DATO": [etiquetas.get(c, etiquetas["vacio"]) for _, c in layout]})
    k = f"sg_lay_{ss.get('sg_lay_v', 0)}"
    if C.puede_editar():
        ed = _editor(dl, key=k, hide_index=True, width="stretch", num_rows="dynamic",
                     column_config={"DATO": st.column_config.SelectboxColumn(options=list(etiquetas.values()))})
        nuevo = [[R.texto(r["ENCABEZADO EN SIIGO"]), inv.get(r["DATO"], "vacio")] for _, r in ed.iterrows() if R.texto(r["ENCABEZADO EN SIIGO"])]
        if nuevo != [[h, c] for h, c in layout] or plant is not None:
            pulsado, motivo = guardar_con_clausula(u, "sg_lay_g", "Guardar columnas de la plantilla")
            if pulsado:
                ok, msg = db.set_param("siigo_layout", nuevo, u, motivo, "CONTABILIDAD")
                ss["sg_lay_v"] = ss.get("sg_lay_v", 0) + 1
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
    else:
        _tabla(dl, hide_index=True, width="stretch")


# ============================================================
# Itinerario programado vs. ejecutado
# ============================================================
_ALIAS_IT = {"fecha": ["fecha"], "matricula": ["matricula", "matrícula", "aeronave"], "numero_vuelo": ["vuelo", "numero", "nro"],
             "origen": ["origen"], "destino": ["destino"], "hora_salida_min": ["salida", "hora salida", "std"],
             "hora_llegada_min": ["llegada", "hora llegada", "sta"], "tipo_vuelo": ["tipo"], "notas": ["notas", "observ"]}


def _leer_itinerario(contenido: bytes, nombre: str) -> list[dict]:
    """Lee la programación desde Excel o CSV reconociendo los títulos de las columnas."""
    df = pd.read_excel(io.BytesIO(contenido), dtype=object) if nombre.lower().endswith(("xlsx", "xls")) else \
        pd.read_csv(io.BytesIO(contenido), dtype=object, sep=None, engine="python")
    mapa = {}
    for c in df.columns:
        n = R.sin_tildes(R.texto(c)).lower()
        for campo, alias in _ALIAS_IT.items():
            if campo not in mapa.values() and any(n.startswith(a) or a in n for a in alias):
                mapa[c] = campo
                break
    out = []
    for r in df.to_dict("records"):
        fila = {campo: r.get(col) for col, campo in mapa.items()}
        if any(not R.es_vacio(v) for v in fila.values()):
            fila["tipo_vuelo"] = R.texto(fila.get("tipo_vuelo")).upper()[:1] or None
            out.append(fila)
    return out


def render_itinerario(u):
    """Programación de vuelos y comparación con lo volado."""
    U.titulo("🗓️ Itinerario programado y ejecutado", "Detecta vuelos que ya aterrizaron y aún no tienen libro de vuelo o ficha cargados.")
    desde, hasta = rango_fechas("it_rg", defecto="Día", opciones=("Día", "Próximos 7 días", "Semana", "Mes", "Personalizado"), futuro=1)
    if C.puede_editar():
        with st.expander("⚙️ Programar vuelos (catálogo, copia de otro día o archivo Excel)"):
            c1, c2 = st.columns(2)
            with c1:
                f = st.date_input("Fecha a programar", db.hoy(), key="it_fecha", format="DD/MM/YYYY")
                pulsado, motivo = guardar_con_clausula(u, "it_cat", "📋 Programar los vuelos regulares del catálogo")
                if pulsado:
                    ok, msg = db.generar_itinerario_desde_catalogo(f, u, motivo)
                    flash(msg if ok else "", [] if ok else [msg])
                    st.rerun()
            with c2:
                origen = st.date_input("Copiar la programación del día", db.hoy() - timedelta(days=7), key="it_copia", format="DD/MM/YYYY")
                base = db._lista(db.df_gestion("itinerario", "fecha=?", (origen.isoformat(),)))
                st.caption(f"{len(base)} vuelo(s) ese día → se copian a la fecha de la izquierda.")
                pulsado, motivo = guardar_con_clausula(u, "it_cp", "📄 Copiar programación", extra_ok=bool(base))
                if pulsado:
                    nuevas = [{k: b.get(k) for k in db.TABLAS_GESTION["itinerario"]["campos"]} | {"fecha": f.isoformat(), "estado": "PROGRAMADO"}
                              for b in base]
                    ok, msg, errs = db.guardar_gestion("itinerario", nuevas, {}, [], u, motivo, "OPERACIONES")
                    flash(msg if ok else "", [] if ok else [msg] + errs)
                    st.rerun()
            st.markdown("---")
            C.descarga_doble(X.plantilla_itinerario, C.portada("Plantilla de itinerario", "Operaciones", titulo="Plantilla para programar vuelos"), "Moon_Plantilla_Itinerario.xlsx", "it_pl")
            arch = st.file_uploader("Cargar itinerario (.xlsx o .csv)", type=["xlsx", "csv"], key="it_up")
            if arch is not None:
                try:
                    filas = _leer_itinerario(arch.getvalue(), arch.name)
                except Exception as exc:
                    filas = []
                    st.error(f"No se pudo leer: {exc}")
                if filas:
                    _tabla(pd.DataFrame(filas).head(15), hide_index=True, width="stretch")
                    pulsado, motivo = guardar_con_clausula(u, "it_upg", f"Cargar {len(filas)} vuelo(s)")
                    if pulsado:
                        ok, msg, errs = db.guardar_gestion("itinerario", [x | {"estado": "PROGRAMADO"} for x in filas], {}, [], u, motivo, "OPERACIONES")
                        flash(msg if ok else "", [] if ok else [msg] + errs)
                        st.rerun()
    res, no_prog = db.estado_itinerario(desde, hasta)
    if not res.empty:
        activos = res[res["estado_soportes"] != "CANCELADO"]
        U.kpi_fila([{"label": "Programados", "value": f"{len(activos)}"},
                    {"label": "Con soportes completos", "value": f"{int((activos['estado_soportes'] == 'COMPLETO').sum())}", "tono": "bien"},
                    {"label": "Incompletos", "value": f"{int((activos['estado_soportes'] != 'COMPLETO').sum())}", "tono": "alerta"},
                    {"label": "Alertas (plazo vencido)", "value": f"{int(activos['alerta'].sum())}",
                     "tono": "mal" if activos["alerta"].any() else "bien"},
                    {"label": "Ejecutados no programados", "value": f"{len(no_prog)}"}])
        vista = pd.DataFrame({"ALERTA": res["alerta"].map(lambda a: "🔔 Plazo vencido" if a else ""),
                              "SOPORTES": res["estado_soportes"].map(U.con_icono), "FALTA": res["faltantes"], "FECHA": res["fecha"],
                              "VUELO": res["numero_vuelo"], "RUTA": res["origen"].fillna("") + "-" + res["destino"].fillna(""),
                              "MATRÍCULA": res["matricula"], "SALIDA": res["hora_salida_min"].map(R.fmt_hora),
                              "LLEGADA": res["hora_llegada_min"].map(R.fmt_hora), "TIPO": res["tipo_vuelo"]})
        vista = C.filtro_tabla(vista, "it_t")
        _tabla(vista, hide_index=True, width="stretch")
        C.descargar("⬇️ Descargar itinerario (Excel)", lambda: X.libro({"Itinerario": vista}, C.portada(
            "Itinerario programado y ejecutado", "Operaciones", desde, hasta, [("Vuelos programados", len(activos), "num"), ("Con documentos completos", int((activos["estado_soportes"] == "COMPLETO").sum()), "num"),
                                                                               ("Volados sin programar", len(no_prog), "num")])), f"Moon_Itinerario_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "it_dl")
    U.titulo("Programación (editable)", "Horas en HH:MM (Colombia). Estado CANCELADO = no genera alertas.")
    df = db.df_gestion("itinerario", "fecha BETWEEN ? AND ?", db._rango(desde, hasta))
    C.editor_gestion(df, tabla="itinerario", key=f"it_ed_{desde}_{hasta}", usuario=u, modulo="OPERACIONES",
                     columnas=[("FECHA", "fecha", "fecha"), ("MATRÍCULA", "matricula", "texto"), ("VUELO", "numero_vuelo", "texto"),
                               ("ORIGEN", "origen", "texto"), ("DESTINO", "destino", "texto"), ("SALIDA", "hora_salida_min", "hora"),
                               ("LLEGADA", "hora_llegada_min", "hora"), ("TIPO", "tipo_vuelo", "select", ["R", "A", "C"]),
                               ("ESTADO", "estado", "select", ["PROGRAMADO", "CANCELADO"]), ("NOTAS", "notas", "texto")])
    if not no_prog.empty:
        with st.expander(f"✈️ {len(no_prog)} tramo(s) volado(s) que no estaban en el itinerario"):
            _tabla(pd.DataFrame({"FECHA": no_prog["fecha"], "MATRÍCULA": no_prog["matricula"], "VUELO": no_prog["numero_vuelo"],
                                 "RUTA": no_prog["origen"].fillna("") + "-" + no_prog["destino"].fillna(""),
                                 "SALIDA": no_prog["hora_salida_min"].map(R.fmt_hora), "PILOTO": no_prog["piloto_nombre"]}),
                   hide_index=True, width="stretch")


# ============================================================
# Vencimientos
# ============================================================
def render_vencimientos(u, tipo: str, modulo: str):
    """Documentos con fecha de vencimiento de aviones o tripulantes."""
    es_avion = tipo == "AERONAVE"
    U.titulo("📑 Vencimientos de documentos de las aeronaves" if es_avion else "🪪 Licencias y certificados de la tripulación",
             "Alerta antes del vencimiento. Un vuelo con documento crítico vencido queda reportado en la auditoría.")
    df = db.df_vencimientos(tipo)
    dias = R.a_int(db.get_param("vencimientos_alerta_dias"), 30)
    modo = db.get_param("vencimientos_modo", "ALERTA")
    if not df.empty:
        U.kpi_fila([{"label": "Documentos", "value": f"{len(df)}"},
                    {"label": "Vencidos", "value": f"{int((df['estado'] == 'VENCIDO').sum())}", "tono": "mal" if (df["estado"] == "VENCIDO").any() else "bien"},
                    {"label": f"Vencen en ≤ {dias} días", "value": f"{int((df['estado'] == 'POR VENCER').sum())}", "tono": "alerta"},
                    {"label": "Sin fecha", "value": f"{int((df['estado'] == 'SIN FECHA').sum())}"}])
        g = df.dropna(subset=["dias_restantes"]).sort_values("dias_restantes").head(15)
        if not g.empty:
            etiquetas = (g["nombre_entidad"].fillna(g["entidad"]) + " · " + g["documento"]).tolist()
            colores = [U.ESTADO_GRAF["ROJO"] if d < 0 else (U.ESTADO_GRAF["AMARILLO"] if d <= dias else U.ESTADO_GRAF["VERDE"])
                       for d in g["dias_restantes"]]
            fig = go.Figure(go.Bar(x=g["dias_restantes"], y=etiquetas, orientation="h", marker_color=colores,
                                   text=[f"{int(d)} d" for d in g["dias_restantes"]], textposition="outside", cliponaxis=False,
                                   hovertemplate="%{y}: %{x} días<extra></extra>"))
            fig.add_vline(x=0, line_color=U.tk("INK"), line_width=1)
            fig.update_layout(title="Días para el vencimiento (rojo = vencido · amarillo = por vencer)", yaxis=dict(autorange="reversed"))
            U.mostrar(U.estilo(fig, max(280, 60 + 28 * len(g))), key=f"venc_g_{tipo}")
    st.caption(f"Modo actual: **{modo}** · alerta con {dias} días de anticipación (Gerencia lo cambia en Configuración → Metas, áreas y avisos).")
    opciones = db.df_aeronaves()["matricula"].tolist() if es_avion else None
    columnas = [("MATRÍCULA" if es_avion else "CÉDULA", "entidad", "select" if es_avion else "texto", opciones),
                ("NOMBRE", "nombre_entidad", "texto", None, "Nombre del tripulante o descripción"),
                ("DOCUMENTO", "documento", "select", R.DOCS_AERONAVE if es_avion else R.DOCS_TRIPULANTE),
                ("NÚMERO", "numero", "texto"), ("EXPEDICIÓN", "fecha_expedicion", "fecha"), ("VENCE", "fecha_vencimiento", "fecha"),
                ("CRÍTICO", "critico", "bool", None, "Si está vencido, el vuelo se reporta como hallazgo alto"), ("NOTAS", "notas", "texto")]
    extra = {"ESTADO": [U.con_icono(x) for x in df["estado"]] if not df.empty else [],
             "DÍAS": [None if pd.isna(x) else int(x) for x in df["dias_restantes"]] if not df.empty else []}
    C.editor_gestion(df, tabla="vencimientos", key=f"venc_{tipo}", usuario=u, modulo=modulo, fijos={"tipo_entidad": tipo},
                     columnas=columnas, extra_vista=extra)


# ============================================================
# Peso y balance
# ============================================================
def render_peso_balance(u):
    """Peso estimado de cada vuelo frente al límite del avión y de la pista."""
    U.titulo("⚖️ Peso y balance estimado por vuelo", "Peso vacío + tripulación + pasajeros + carga + combustible frente al MTOW del modelo "
                                                    "y al límite de la pista de origen. Lo que falte queda pendiente (no se inventa).")
    p = db.params_dict()
    with st.expander("⚙️ Pesos estándar, modelos y aeropuertos", expanded=not p.get("wb_peso_pax_kg")):
        c1, c2, c3 = st.columns(3)
        nuevos = {"wb_peso_pax_kg": c1.text_input("Peso estándar pasajero (kg)", _param_txt(p, "wb_peso_pax_kg"), key="wb_pax"),
                  "wb_peso_tripulante_kg": c2.text_input("Peso estándar tripulante (kg)", _param_txt(p, "wb_peso_tripulante_kg"), key="wb_trip"),
                  "wb_peso_bebe_kg": c3.text_input("Peso bebé en brazos (kg)", _param_txt(p, "wb_peso_bebe_kg"), key="wb_beb")}
        st.caption("Use los pesos estándar de su manual de operaciones / programa de peso y balance aprobado.")
        distintos = {k: v for k, v in nuevos.items() if R.texto(v) != _param_txt(p, k)}
        if distintos:
            pulsado, motivo = guardar_con_clausula(u, "wb_g", "Guardar pesos estándar")
            if pulsado:
                errores = [msg for k, v in distintos.items() for ok, msg in [db.set_param(k, v, u, motivo, "OPERACIONES")] if not ok]
                flash("Pesos estándar guardados.", errores)
                st.rerun()
        U.titulo("Modelos")
        mods = db.df_modelos()
        vm = pd.DataFrame({"CÓDIGO": mods["codigo"], "NOMBRE": mods["nombre"], "MTOW KG": pd.to_numeric(mods["mtow_kg"], errors="coerce"),
                           "PESO VACÍO OPERATIVO KG": pd.to_numeric(mods["peso_vacio_operativo_kg"], errors="coerce"),
                           "TRIPULANTES CABINA": pd.to_numeric(mods["tripulantes_cabina"], errors="coerce"),
                           "RESERVA COMB. LBS": pd.to_numeric(mods["reserva_combustible_lbs"], errors="coerce")})
        _editor_filas(u, vm, "wb_mod", "CÓDIGO", {"MTOW KG": "mtow_kg", "PESO VACÍO OPERATIVO KG": "peso_vacio_operativo_kg",
                                                  "TRIPULANTES CABINA": "tripulantes_cabina", "RESERVA COMB. LBS": "reserva_combustible_lbs"},
                      lambda clave, cambios, motivo: db.guardar_modelo({"codigo": clave, **cambios}, u, motivo, "OPERACIONES"))
        U.titulo("Peso vacío por matrícula (si difiere del modelo)")
        aer = db.df_aeronaves()
        va = pd.DataFrame({"MATRÍCULA": aer["matricula"], "MODELO": aer["modelo_codigo"],
                           "PESO VACÍO KG": pd.to_numeric(aer["peso_vacio_kg"], errors="coerce")})
        _editor_filas(u, va, "wb_aer", "MATRÍCULA", {"PESO VACÍO KG": "peso_vacio_kg"},
                      lambda clave, cambios, motivo: db.guardar_aeronave({"matricula": clave, **cambios}, u, motivo, "OPERACIONES"))
        U.titulo("Aeropuertos y límite de peso por pista")
        C.editor_gestion(db.df_gestion("aeropuertos"), tabla="aeropuertos", key="wb_apt", usuario=u, modulo="OPERACIONES",
                         columnas=[("IATA", "iata", "texto"), ("NOMBRE", "nombre", "texto"), ("CIUDAD", "ciudad", "texto"),
                                   ("PISTA (m)", "longitud_pista_m", "real"), ("PESO MÁX. DESPEGUE (kg)", "peso_max_despegue_kg", "real", None,
                                                                              "Límite operativo por pista corta/altitud. Vacío = solo MTOW"),
                                   ("NOTAS", "notas", "texto")])
    desde, hasta = rango_fechas("wb_rg", defecto="Semana")
    wb = db.dataset_peso_balance(desde, hasta)
    if wb.empty:
        U.vacio("⚖️", "Sin fichas de vuelo en el periodo", "El cálculo usa la ficha (pasajeros, carga, combustible) y el libro de vuelo.")
        return
    U.kpi_fila([{"label": "Vuelos con ficha", "value": f"{len(wb)}"},
                {"label": "Calculados", "value": f"{int(wb['PESO DESPEGUE KG'].notna().sum())}"},
                {"label": "Exceden el límite", "value": f"{int((wb['ESTADO'] == 'EXCEDE').sum())}",
                 "tono": "mal" if (wb["ESTADO"] == "EXCEDE").any() else "bien"},
                {"label": "Pendientes de datos", "value": f"{int((wb['ESTADO'] == 'PENDIENTE').sum())}", "tono": "alerta"}])
    g = wb.dropna(subset=["MARGEN KG"])
    if not g.empty:
        g = g.sort_values("MARGEN KG").head(20)
        etq = (g["FECHA"].astype(str) + " · " + g["MATRICULA"].astype(str) + " · " + g["RUTA"].astype(str)).tolist()
        colores = [U.ESTADO_GRAF["ROJO"] if m < 0 else U.ESTADO_GRAF["VERDE"] for m in g["MARGEN KG"]]
        fig = go.Figure(go.Bar(x=g["MARGEN KG"], y=etq, orientation="h", marker_color=colores, text=[f"{m:,.0f} kg" for m in g["MARGEN KG"]],
                               textposition="outside", cliponaxis=False, hovertemplate="%{y}: margen %{x:,.0f} kg<extra></extra>"))
        fig.add_vline(x=0, line_color=U.tk("INK"), line_width=1)
        fig.update_layout(title="Margen frente al límite (rojo = excede)", yaxis=dict(autorange="reversed"))
        U.mostrar(U.estilo(fig, max(300, 60 + 26 * len(g))), key="wb_graf")
    vista = wb.drop(columns=["FICHA_ID"]).assign(ESTADO=wb["ESTADO"].map(U.con_icono))
    _tabla(vista, hide_index=True, width="stretch",
           column_config={c: st.column_config.NumberColumn(format="%.0f") for c in ("PESO DESPEGUE KG", "LÍMITE KG", "MARGEN KG",
                                                                                    "CARGA KG", "COMBUSTIBLE LBS")})


def _editor_filas(u, vista: pd.DataFrame, key: str, col_clave: str, mapa: dict, guardar_fn):
    """Tabla editable para catálogos con llave propia (modelo, matrícula) guardando fila por fila."""
    if not C.puede_editar():
        _tabla(vista, hide_index=True, width="stretch")
        return
    k = f"{key}_{ss.get(f'{key}_v', 0)}"
    _editor(vista, key=k, hide_index=True, width="stretch", num_rows="fixed", disabled=[c for c in vista.columns if c not in mapa])
    cambios = (ss.get(k) or {}).get("edited_rows") or {}
    if cambios:
        pulsado, motivo = guardar_con_clausula(u, f"{k}_g", "💾 Guardar cambios")
        if pulsado:
            errores, n = [], 0
            for idx, cols in cambios.items():
                clave = vista.iloc[int(idx)][col_clave]
                ok, msg = guardar_fn(clave, {mapa[c]: v for c, v in cols.items() if c in mapa}, motivo)
                n += 1 if ok else 0
                if not ok:
                    errores.append(f"{clave}: {msg}")
            ss[f"{key}_v"] = ss.get(f"{key}_v", 0) + 1
            flash(f"{n} registro(s) actualizados.", errores)
            st.rerun()


# ============================================================
# Configuración de Gerencia: flota, rutas, metas, sistema
# ============================================================
def render_flota(u):
    """Modelos, matrículas y aeropuertos."""
    U.titulo("Modelos de aeronave", "Celdas vacías permitidas (✍️ dato manual). Fórmula chárter: (básico lbs + reserva lbs) ÷ factor lbs/gal.")
    mods = db.df_modelos()
    campos = {"NOMBRE": "nombre", "SILLAS": "sillas_ofrecidas", "CARGA KG": "carga_ofrecida_kg", "TRÁFICO": "tipo_trafico_default",
              "USO": "uso_aeronave_default", "COMBUSTIBLE": "tipo_combustible_default", "MEDICIÓN": "metodo_medicion_default",
              "RESERVA LBS": "reserva_combustible_lbs", "FACTOR LBS/GAL": "factor_conversion_lbs_gal",
              "CICLO INSPECCIÓN H": "ciclo_inspeccion_horas", "MTOW KG": "mtow_kg", "PESO VACÍO OPER. KG": "peso_vacio_operativo_kg",
              "TRIPULANTES": "tripulantes_cabina"}
    vm = pd.DataFrame({"CÓDIGO": mods["codigo"]})
    for et, c in campos.items():
        vm[et] = mods[c].values
    vm = a_numero(vm, ["SILLAS", "CARGA KG", "RESERVA LBS", "FACTOR LBS/GAL", "CICLO INSPECCIÓN H", "MTOW KG", "PESO VACÍO OPER. KG", "TRIPULANTES"])
    vm = a_objeto(vm, ["NOMBRE", "TRÁFICO", "USO", "COMBUSTIBLE", "MEDICIÓN"])
    _editor_filas(u, vm, "pf_mod", "CÓDIGO", campos, lambda clave, cambios, motivo: db.guardar_modelo({"codigo": clave, **cambios}, u, motivo))
    with st.expander("➕ Nuevo modelo"):
        c1, c2 = st.columns(2)
        codigo = c1.text_input("Código (ej. JS41)", key="pf_nuevo_cod")
        nombre = c2.text_input("Nombre", key="pf_nuevo_nom")
        pulsado, motivo = guardar_con_clausula(u, "pf_nuevo", "Crear modelo (los demás datos quedan en blanco y editables)",
                                               extra_ok=bool(R.texto(codigo)))
        if pulsado:
            ok, msg = db.guardar_modelo({"codigo": codigo, "nombre": nombre, "activo": 1}, u, motivo)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
    U.titulo("Matrículas")
    aer = db.df_aeronaves()
    campos_a = {"MODELO": "modelo_codigo", "BASE": "base", "HORAS TOTALES": "horas_totales", "CICLOS": "ciclos_totales",
                "PRÓX. INSPECCIÓN H": "proxima_inspeccion_horas", "PRÓX. INSPECCIÓN CICLOS": "proxima_inspeccion_ciclos",
                "PESO VACÍO KG": "peso_vacio_kg", "ACTIVA": "activo", "NOTAS": "notas"}
    va = pd.DataFrame({"MATRÍCULA": aer["matricula"]})
    for et, c in campos_a.items():
        va[et] = aer[c].values
    va = a_numero(va, ["HORAS TOTALES", "CICLOS", "PRÓX. INSPECCIÓN H", "PRÓX. INSPECCIÓN CICLOS", "PESO VACÍO KG"])
    va = a_objeto(va, ["MODELO", "BASE", "NOTAS"])
    va["ACTIVA"] = va["ACTIVA"].fillna(1).astype(int).astype(bool)
    _editor_filas(u, va, "pf_aer", "MATRÍCULA", campos_a, lambda clave, cambios, motivo: db.guardar_aeronave({"matricula": clave, **cambios}, u, motivo))
    with st.expander("➕ Nueva matrícula"):
        c1, c2 = st.columns(2)
        mat = c1.text_input("Matrícula (HK-1234)", key="pa_nueva")
        mod = c2.selectbox("Modelo", [""] + mods["codigo"].tolist(), key="pa_nueva_mod")
        pulsado, motivo = guardar_con_clausula(u, "pa_nueva_g", "Registrar aeronave", extra_ok=bool(R.texto(mat)))
        if pulsado:
            ok, msg = db.guardar_aeronave({"matricula": mat, "modelo_codigo": mod or None, "activo": 1}, u, motivo)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
    U.titulo("Aeropuertos")
    C.editor_gestion(db.df_gestion("aeropuertos"), tabla="aeropuertos", key="pf_apt", usuario=u, modulo="GERENCIA",
                     columnas=[("IATA", "iata", "texto"), ("NOMBRE", "nombre", "texto"), ("CIUDAD", "ciudad", "texto"),
                               ("PISTA (m)", "longitud_pista_m", "real"), ("PESO MÁX. DESPEGUE (kg)", "peso_max_despegue_kg", "real"),
                               ("NOTAS", "notas", "texto")])


def render_rutas(u):
    """Catálogo de vuelos (hoja BD de la plantilla) y rutas chárter."""
    rutas = db.df_gestion("catalogo_rutas")
    st.caption(f"{len(rutas)} vuelos en el catálogo (la hoja BD de la plantilla).")
    C.editor_gestion(rutas, tabla="catalogo_rutas", key="pr_ed", usuario=u, modulo="GERENCIA", height=380,
                     columnas=[("VUELO", "numero_vuelo", "texto"), ("ORIGEN", "origen", "texto"), ("DESTINO", "destino", "texto"),
                               ("HORA", "hora", "texto", None, "HH:MM"), ("TIPO", "tipo_vuelo", "select", ["R", "A", "C"]),
                               ("FUEL (gal)", "combustible_estandar", "real"), ("RUTA", "ruta", "texto"), ("FUENTE", "fuente", "texto")],
                     solo_lectura_cols=("RUTA", "FUENTE"))
    with st.expander("📥 Importar / actualizar catálogo desde plantilla (hoja BD)"):
        archivo = st.file_uploader("Plantilla .xlsx con hoja BD", type=["xlsx"], key="pr_imp")
        reemplazar = st.toggle("Reemplazar vuelos existentes con los valores del archivo", key="pr_rep")
        pulsado, _ = guardar_con_clausula(u, "pr_i", "Importar catálogo", motivo=False, extra_ok=archivo is not None)
        if pulsado:
            try:
                n = db.importar_catalogo_bd(archivo.getvalue(), u, reemplazar)
                flash(f"{n} vuelo(s) importados/actualizados.")
            except Exception as exc:
                flash("", [f"No se pudo leer la hoja BD: {exc}"])
            st.rerun()
    U.titulo("Rutas chárter frecuentes", "Combustible estándar cuando el manifiesto no trae el combustible básico.")
    C.editor_gestion(db.df_gestion("rutas_charter"), tabla="rutas_charter", key="pr_rc", usuario=u, modulo="GERENCIA",
                     columnas=[("ORIGEN", "origen", "texto"), ("DESTINO", "destino", "texto"),
                               ("MODELO (opcional)", "modelo_codigo", "select", [""] + db.df_modelos()["codigo"].tolist()),
                               ("GALONES ESTÁNDAR", "combustible_galones", "real")])


def render_param_okr(u):
    """Peso de cada componente del desempeño, avisos de vencimiento y áreas de la empresa."""
    p = db.params_dict()
    U.titulo("Ponderación del desempeño", "Peso de cada componente en el puntaje 0-100 (se re-normaliza si falta alguno).")
    c = st.columns(5)
    claves = [("okr_peso_okr", "OKR"), ("okr_peso_kpi", "KPI"), ("okr_peso_tareas", "Tareas"), ("okr_peso_director", "Valoración director"),
              ("kpi_umbral_amarillo_pct", "Umbral amarillo KPI %")]
    nuevos = {k: c[i].text_input(et, _param_txt(p, k), key=f"po_{k}") for i, (k, et) in enumerate(claves)}
    U.titulo("Vencimientos e itinerario")
    c1, c2, c3 = st.columns(3)
    nuevos["vencimientos_alerta_dias"] = c1.text_input("Días de alerta antes del vencimiento", _param_txt(p, "vencimientos_alerta_dias"), key="po_vd")
    modos = ["ALERTA", "BLOQUEO"]
    nuevos["vencimientos_modo"] = c2.selectbox("Si el vuelo tiene documentos vencidos", modos,
                                               index=modos.index(p.get("vencimientos_modo")) if p.get("vencimientos_modo") in modos else 0,
                                               key="po_vm", help="ALERTA: se registra y se reporta · BLOQUEO: exige actualizar el documento antes de guardar")
    nuevos["itinerario_horas_alerta"] = c3.text_input("Horas tras la llegada para alertar soportes faltantes",
                                                      _param_txt(p, "itinerario_horas_alerta"), key="po_ih")
    distintos = {k: v for k, v in nuevos.items() if R.texto(v) != _param_txt(p, k)}
    if distintos:
        pulsado, motivo = guardar_con_clausula(u, "po_g", f"Guardar {len(distintos)} parámetro(s)")
        if pulsado:
            errores = [msg for k, v in distintos.items() for ok, msg in [db.set_param(k, v, u, motivo)] if not ok]
            flash("Parámetros guardados.", errores)
            st.rerun()
    U.titulo("Áreas de la empresa", "Se usan para agrupar equipos, directores y tableros de desempeño.")
    areas = pd.DataFrame({"ÁREA": db.areas_empresa()})
    k = f"po_areas_{ss.get('po_areas_v', 0)}"
    ed = _editor(areas, key=k, hide_index=True, width="stretch", num_rows="dynamic")
    nuevas = [R.sin_tildes(R.texto(a)).upper() for a in ed["ÁREA"].tolist() if R.texto(a)]
    if nuevas != db.areas_empresa():
        pulsado, motivo = guardar_con_clausula(u, "po_areas_g", "Guardar áreas")
        if pulsado:
            ok, msg = db.set_param("areas_empresa", list(dict.fromkeys(nuevas)), u, motivo)
            ss["po_areas_v"] = ss.get("po_areas_v", 0) + 1
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()


def render_sistema(u):
    """Estado de la IA, copias de seguridad y parámetros avanzados."""
    ia_ok, ia_msg = V.ia_disponible()
    tam = db.DB_PATH.stat().st_size / 1024 / 1024 if db.DB_PATH.exists() else 0
    n_ev = sum(1 for f in db.EVIDENCIAS_DIR.rglob("*") if f.is_file()) if db.EVIDENCIAS_DIR.exists() else 0
    ext_ok, ext_msg = RX.configurado()
    ultimo = db.get_meta("respaldo_externo_ultimo_ok")
    U.kpi_fila([{"label": "Lectura IA", "value": "Activa" if ia_ok else "Manual", "tono": "bien" if ia_ok else "alerta", "nota": ia_msg[:80]},
                {"label": "Base de datos", "value": f"{tam:,.1f} MB"}, {"label": "Evidencias", "value": f"{n_ev:,}"},
                {"label": "Respaldo externo", "value": "Activo" if ext_ok else "No configurado", "tono": "bien" if ext_ok else "alerta",
                 "nota": f"Último: {ultimo}" if ultimo else ext_msg[:80]}])
    for a in db.avisos_maestro():
        st.info("👑 " + a)

    U.titulo("🤖 Inteligencia artificial")
    c1, c2 = st.columns([2, 1])
    with c1:
        disponibles, err = V.modelos_disponibles() if ia_ok else ([], ia_msg)
        actual = db.get_param("ia_modelo") or ""
        if disponibles:
            opciones = [""] + disponibles
            elegido = st.selectbox("Modelo de IA", opciones, index=opciones.index(actual) if actual in opciones else 0, key="ia_mod",
                                   format_func=lambda m: m or f"Recomendado del sistema ({V.MODELOS_RESPALDO[0]})")
        else:
            elegido = st.text_input("Modelo de IA (identificador)", actual, key="ia_mod_txt",
                                    help="En blanco = recomendado del sistema. " + (err or ""))
        st.caption(f"En uso: {V.modelo_configurado()}. Si un modelo se retira, el sistema busca automáticamente el más reciente "
                   "disponible en la cuenta.")
        if R.texto(elegido) != R.texto(actual):
            pulsado, motivo = guardar_con_clausula(u, "ia_g", "Guardar modelo de IA")
            if pulsado:
                ok, msg = db.set_param("ia_modelo", elegido, u, motivo)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
    with c2:
        if st.button("🔌 Probar conexión IA", key="ia_test", width="stretch", disabled=not ia_ok):
            with st.spinner("Probando…"):
                ok, msg = V.probar_ia()
            (st.success if ok else st.error)(msg)

    U.titulo("☁️ Respaldo externo cifrado (fuera del servidor)",
             "Copia diaria automática de la base y de las fotos nuevas a un almacenamiento S3 (AWS, Cloudflare R2, Backblaze B2…).")
    if not ext_ok:
        st.warning(ext_msg + " Configure las variables BACKUP_S3_BUCKET, BACKUP_S3_ACCESS_KEY, BACKUP_S3_SECRET_KEY y "
                   "BACKUP_CLAVE_CIFRADO (y BACKUP_S3_ENDPOINT si no usa AWS) en el servidor. Mientras tanto, descargue respaldos a mano.")
    else:
        st.success(ext_msg + " · se ejecuta solo cada día desde la hora configurada (parámetro respaldo_externo_hora).")
        if st.button("☁️ Ejecutar respaldo externo ahora", key="rx_run", type="primary"):
            barra = st.progress(0.0, "Cifrando y subiendo…")
            r = RX.ejecutar_respaldo(u["cedula"], lambda f, t: barra.progress(min(1.0, float(f)), t))
            barra.empty()
            (st.success if r["ok"] else st.error)(r["mensaje"])
        copias = RX.listar_copias_remotas()
        if copias:
            with st.expander(f"Copias de la base en la nube ({len(copias)})"):
                _tabla(pd.DataFrame(copias), hide_index=True, width="stretch")
                sel = st.selectbox("Copia", [c["archivo"] for c in copias], key="rx_sel")
                if st.button("Preparar descarga (cifrada)", key="rx_prep"):
                    ss["rx_bytes"] = (RX.descargar_copia(sel), sel)
                    db.auditar(u, "GERENCIA", "respaldos_externos", None, "EXPORTAR", nuevo=sel, motivo="Descarga de copia externa cifrada")
                if ss.get("rx_bytes") and ss["rx_bytes"][0]:
                    st.download_button("⬇️ Descargar copia cifrada", ss["rx_bytes"][0], ss["rx_bytes"][1], "application/octet-stream", key="rx_dl")
    with st.expander("🔓 Descifrar un respaldo (.enc) para restaurarlo"):
        st.caption("Requiere la frase BACKUP_CLAVE_CIFRADO. El resultado es la base .db o la foto original.")
        enc = st.file_uploader("Archivo cifrado (.enc)", key="rx_enc")
        frase = st.text_input("Frase de cifrado", type="password", key="rx_frase")
        if enc is not None and frase and st.button("Descifrar", key="rx_dec"):
            try:
                plano = RX.descifrar_bytes(enc.getvalue(), frase)
                db.auditar(u, "GERENCIA", "respaldos_externos", None, "EXPORTAR", nuevo=enc.name, motivo="Descifrado de respaldo externo")
                st.download_button("⬇️ Descargar archivo descifrado", plano, enc.name.removesuffix(".enc"), "application/octet-stream", key="rx_dec_dl")
            except ValueError as exc:
                st.error(str(exc))
    ext_log = db.df_respaldos_externos()
    if not ext_log.empty:
        with st.expander("Historial de respaldos externos"):
            _tabla(ext_log, hide_index=True, width="stretch")

    U.titulo("💾 Respaldos en el servidor e integridad")
    c1, c2 = st.columns(2)
    with c1:
        if st.button("🔐 Verificar que nadie alteró el historial", key="ps_cad", width="stretch"):
            r = db.verificar_cadena_auditoria()
            (st.success if r["ok"] else st.error)(r["mensaje"])
        if st.button("💾 Crear respaldo local ahora", key="ps_resp", width="stretch"):
            p = db.respaldo_db("manual")
            db.auditar(u, "GERENCIA", None, None, "RESPALDO", nuevo=p.name, motivo="Respaldo manual")
            flash(f"Respaldo creado: {p.name}")
            st.rerun()
    with c2:
        with st.container(border=True):
            st.markdown("**Descargar copia completa de la base**")
            st.caption("Contiene datos sensibles (incluye las claves cifradas). Guárdela cifrada.")
            ok = U.clausula_responsabilidad(u, "ps_dl_cl")
            if st.button("Preparar copia para descarga", key="ps_prep", disabled=not ok, width="stretch"):
                ss["ps_respaldo"] = (db.bytes_respaldo_actual(), f"moon_respaldo_{db.ahora():%Y%m%d_%H%M}.db")
                db.auditar(u, "GERENCIA", None, None, "EXPORTAR", nuevo=ss["ps_respaldo"][1], motivo="Descarga de respaldo completo")
            if ok and ss.get("ps_respaldo"):
                st.download_button("⬇️ Descargar respaldo .db", ss["ps_respaldo"][0], ss["ps_respaldo"][1],
                                   "application/octet-stream", key="ps_dl", width="stretch")
    with st.expander("🗂️ Exportar evidencias de un mes (ZIP)"):
        periodo = selector_mes("ps_zip_mes")
        carpeta = db.EVIDENCIAS_DIR / periodo[:4] / f"{periodo[5:]}_{R.MESES_ES[int(periodo[5:])]}"
        archivos = sorted(f for f in carpeta.rglob("*") if f.is_file()) if carpeta.exists() else []
        st.caption(f"{len(archivos)} imagen(es) en {carpeta.relative_to(db.DATA_DIR) if carpeta.exists() else 'carpeta inexistente'}.")
        if archivos and st.button("Preparar ZIP", key="ps_zip"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
                for f in archivos:
                    z.write(f, f.relative_to(db.EVIDENCIAS_DIR))
            db.auditar(u, "GERENCIA", "documentos", None, "EXPORTAR", nuevo=f"{len(archivos)} evidencias {periodo}")
            st.download_button("⬇️ Descargar ZIP", buf.getvalue(), f"Moon_Evidencias_{periodo}.zip", "application/zip", key="ps_zip_dl")
    with st.expander("Respaldos automáticos en el servidor"):
        _tabla(pd.DataFrame(db.listar_respaldos()), hide_index=True, width="stretch", height=240)
    with st.expander("🧩 Todos los parámetros (avanzado)"):
        render_parametros_avanzados(u)


def render_parametros_avanzados(u):
    """Todos los parámetros del sistema en una tabla, con validación."""
    st.caption("Edite la columna 'valor'. Celda vacía = parámetro pendiente. Las fórmulas se validan antes de guardar.")
    dfp = db.df_parametros()
    dfp = a_objeto(dfp, list(dfp.columns))
    k = f"par_all_{ss.get('par_all_v', 0)}"
    _editor(dfp, key=k, hide_index=True, width="stretch", disabled=[c for c in dfp.columns if c != "valor"], height=380)
    cambios = (ss.get(k) or {}).get("edited_rows") or {}
    if not cambios:
        return
    pend = {dfp.iloc[int(i)]["clave"]: c.get("valor") for i, c in cambios.items() if "valor" in c}
    validadores = {"liq_formula_total": R.VARS_LIQUIDACION, "tp_formula": R.VARS_TIEMPO_PILOTOS,
                   "formula_valor_combustible": R.VARS_VALOR_COMBUSTIBLE}
    errores = []
    for clave, v in pend.items():
        if clave in validadores and R.texto(v):
            e = R.validar_formula(v, validadores[clave])
            errores += [f"{clave}: {e}"] if e else []
        if clave == "tp_modo" and R.texto(v).upper() not in ("MANUAL", "FORMULA", "RANGOS"):
            errores.append("tp_modo debe ser MANUAL, FORMULA o RANGOS.")
        if clave == "vencimientos_modo" and R.texto(v).upper() not in ("ALERTA", "BLOQUEO"):
            errores.append("vencimientos_modo debe ser ALERTA o BLOQUEO.")
        if (dfp.loc[dfp["clave"] == clave, "tipo"].iloc[0] == "json") and R.texto(v):
            try:
                json.loads(v)
            except ValueError:
                errores.append(f"{clave} debe ser JSON válido.")
    for e in errores:
        st.error(e)
    pulsado, motivo = guardar_con_clausula(u, f"{k}_g", "Guardar parámetros", extra_ok=not errores)
    if pulsado:
        errs = []
        for clave, v in pend.items():
            ok, msg = db.set_param(clave, R.texto(v).upper() if clave in ("tp_modo", "vencimientos_modo") else v, u, motivo)
            if not ok:
                errs.append(msg)
        ss["par_all_v"] = ss.get("par_all_v", 0) + 1
        flash("Parámetros guardados.", errs)
        st.rerun()
