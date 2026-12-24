# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Cierres, consolidados y revisión automática (mod_cierres.py)

Para qué sirve: cerrar el día, el mes o el año de un área (guarda una foto de la información que ya no cambia), descargar esos
consolidados y borrar los viejos. Borrar un consolidado NO reabre el periodo: solo elimina la copia guardada.
Lo usan Contabilidad, Operaciones y Gerencia.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import audit_ai as A
import database as db
import exports as X
import ui_comun as C
import ui_styles as U
from ui_comun import _tabla, flash, guardar_con_clausula, limites_mes, rango_fechas, selector_mes, ss


def render_consolidados(area: str, usuario: dict, key: str):
    """Consolidado diario, mensual o anual de un área: ver, cerrar, descargar, reabrir y borrar."""
    es_ger = usuario["rol"] == "GERENCIA"
    nivel = st.segmented_control("Nivel", ["📅 Diario", "📆 Mensual", "🗓️ Anual"], default="📅 Diario",
                                 key=f"{key}_nivel", required=True, label_visibility="collapsed")
    if nivel == "📅 Diario":
        c1, c2 = st.columns([1, 2])
        fecha = c1.date_input("Día", db.hoy() - timedelta(days=1), max_value=db.hoy(), key=f"{key}_dia", format="DD/MM/YYYY")
        estado = db.estado_dia(area, fecha)
        with c2:
            U.chips([(estado.replace("_", " "), "ok" if estado != "ABIERTO" else "warn"), (area, "navy")])
        hojas, meta = db.obtener_consolidado("DIARIO", area, fecha.isoformat())
        if estado == "ABIERTO" or hojas is None:
            hojas, meta = db.snapshot_area(area, fecha.isoformat(), fecha.isoformat()), None
            st.caption("Vista en vivo: el día sigue ABIERTO y puede cambiar." if estado == "ABIERTO" else
                       "El consolidado guardado de este día se borró: esto se arma con los datos actuales. El día sigue cerrado.")
        else:
            st.caption(f"Instantánea congelada el {meta.get('fecha_cierre')} por {meta.get('cerrado_por_nombre')} · "
                       f"integridad {'verificada ✅' if meta.get('integro') else '⚠️ NO coincide'}")
        U.kpi_fila([{"label": n, "value": f"{len(df):,}"} for n, df in hojas.items()])
        C.descargar("⬇️ Descargar consolidado diario", lambda: X.excel_consolidado("DIARIO", area, fecha.isoformat(), hojas, meta, usuario, fecha, fecha),
                    X.nombre_consolidado("DIARIO", area, fecha.isoformat()), f"{key}_dl_d")
        if estado == "ABIERTO":
            pulsado, _ = guardar_con_clausula(usuario, f"{key}_cd_{fecha}", f"🔒 Cerrar el día {fecha:%d/%m/%Y}", motivo=False)
            if pulsado:
                ok, msg = db.cerrar_dia(area, fecha, usuario)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
        elif estado == "CERRADO_DIARIO" and es_ger:
            with st.expander("🔓 Reabrir el día (solo Gerencia)"):
                pulsado, motivo = guardar_con_clausula(usuario, f"{key}_rd_{fecha}", "Reabrir día", tipo="secondary")
                if pulsado:
                    ok, msg = db.reabrir_dia(area, fecha, usuario, motivo)
                    flash(msg if ok else "", [] if ok else [msg])
                    st.rerun()
    elif nivel == "📆 Mensual":
        periodo = selector_mes(f"{key}_mes")
        cerrado = db.periodo_mensual_cerrado(area, periodo)
        dias = db.dias_con_datos(area, periodo)
        estados = pd.DataFrame([{"DÍA": d, "ESTADO": db.estado_dia(area, d)} for d in dias])
        c1, c2, c3 = st.columns(3)
        with c1:
            U.kpi("Estado del mes", "CERRADO" if cerrado else "ABIERTO", tono="bien" if cerrado else "alerta")
        with c2:
            U.kpi("Días con datos", f"{len(dias)}")
        with c3:
            U.kpi("Días abiertos", f"{int((estados['ESTADO'] == 'ABIERTO').sum()) if not estados.empty else 0}")
        if not estados.empty:
            with st.expander("Estado por día"):
                _tabla(estados, hide_index=True, width="stretch")
        hojas, meta = db.obtener_consolidado("MENSUAL", area, periodo)
        ini, fin = limites_mes(periodo)
        if not cerrado or hojas is None:
            hojas, meta = db.snapshot_area(area, ini.isoformat(), fin.isoformat(), incluir_liquidacion=(area == "CONTABILIDAD")), None
            st.caption("Vista en vivo del mes." if not cerrado else "El consolidado guardado se borró: esto se arma con los datos actuales. El mes sigue cerrado.")
        C.descargar("⬇️ Descargar consolidado mensual", lambda: X.excel_consolidado("MENSUAL", area, periodo, hojas, meta, usuario, ini, fin),
                    X.nombre_consolidado("MENSUAL", area, periodo), f"{key}_dl_m")
        if not cerrado:
            abiertos = int((estados["ESTADO"] == "ABIERTO").sum()) if not estados.empty else 0
            if abiertos:
                st.info(f"Al cerrar el mes se cerrarán también {abiertos} día(s) que siguen abiertos.")
            pulsado, _ = guardar_con_clausula(usuario, f"{key}_cm_{periodo}", f"🔒 Congelar cierre mensual {periodo}", motivo=False)
            if pulsado:
                with st.spinner("Congelando el mes…"):
                    ok, msg = db.cerrar_mes(area, periodo, usuario)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
        elif es_ger:
            with st.expander("🔓 Reabrir el mes (solo Gerencia)"):
                pulsado, motivo = guardar_con_clausula(usuario, f"{key}_rm_{periodo}", "Reabrir mes", tipo="secondary")
                if pulsado:
                    ok, msg = db.reabrir_mes(area, periodo, usuario, motivo)
                    flash(msg if ok else "", [] if ok else [msg])
                    st.rerun()
    else:
        anio = st.selectbox("Año", [str(db.hoy().year - i) for i in range(6)], key=f"{key}_anio")
        hojas, meta = db.obtener_consolidado("ANUAL", area, anio)
        if hojas is None:
            U.vacio("🗓️", "Sin meses congelados en este año", "El histórico anual se alimenta automáticamente con cada cierre mensual.")
            return
        meses = json.loads(meta.get("meses_incluidos") or "[]")
        U.chips([(meta.get("estado", ""), "ok" if meta.get("estado") == "CERRADO_ANUAL" else "info")] +
                [(m, "navy") for m in meses])
        U.kpi_fila([{"label": n, "value": f"{len(df):,}"} for n, df in hojas.items()])
        C.descargar("⬇️ Descargar consolidado anual", lambda: X.excel_consolidado("ANUAL", area, anio, hojas, meta, usuario, date(int(anio), 1, 1), date(int(anio), 12, 31)),
                    X.nombre_consolidado("ANUAL", area, anio), f"{key}_dl_a")
        if es_ger and meta.get("estado") != "CERRADO_ANUAL":
            pulsado, _ = guardar_con_clausula(usuario, f"{key}_ca_{anio}", f"🔒 Cierre anual {anio}", motivo=False)
            if pulsado:
                ok, msg = db.cerrar_anio(area, anio, usuario)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
    _guardados(area, usuario, key)


def _guardados(area: str, usuario: dict, key: str):
    """Consolidados guardados de los tres niveles, con casillas para borrar los que ya no se necesitan."""
    with st.expander("🗂️ Consolidados guardados (ver y borrar)"):
        st.caption("Borrar un consolidado no reabre el periodo ni borra los registros: solo elimina la copia guardada para liberar espacio.")
        for niv, tabla, col in (("Diarios", "consolidados_diarios", "fecha"), ("Mensuales", "consolidados_mensuales", "periodo"), ("Anuales", "consolidados_anuales", "anio")):
            df = db.df_consolidados({"Diarios": "DIARIO", "Mensuales": "MENSUAL", "Anuales": "ANUAL"}[niv], area)
            if df.empty:
                continue
            st.markdown(f"**{niv}**")
            quien = df["cerrado_por_nombre"] if "cerrado_por_nombre" in df else df["actualizado_por_cedula"]
            C.tabla_borrable(pd.DataFrame({"ID": df["id"], "PERIODO": df[col], "ESTADO": df["estado"].str.replace("_", " "), "REGISTROS": df["n_registros"],
                                           "GUARDADO POR": quien, "FECHA": df["fecha_cierre"]}), tabla=tabla, key=f"{key}_{tabla}", usuario=usuario, modulo="GERENCIA")


def render_auditoria_area(area: str, usuario: dict, key: str):
    """Revisión automática de los datos de un área: diferencias, duplicados y faltantes."""
    etiqueta = f"🔍 Revisar los datos de {area.title()}"
    st.caption("Revisa únicamente los datos y soportes de su área. No incluye evaluaciones de desempeño de empleados.")
    desde, hasta = rango_fechas(f"{key}_rg")
    if C.puede_editar() and st.button(etiqueta, type="primary", key=f"{key}_run"):
        with st.spinner("Auditando…"):
            ss[f"{key}_res"] = A.ejecutar_auditoria(area, desde, hasta, usuario)
            ss[f"{key}_res"]["rango"] = (desde, hasta)
    res = ss.get(f"{key}_res")
    if not res:
        U.vacio("🛡️", "Ejecute la auditoría del periodo", "Se revisan diferencias, duplicados, celdas pendientes y documentos faltantes.")
        return
    h = res["hallazgos"]
    cuenta = h["SEVERIDAD"].value_counts() if not h.empty else {}
    U.kpi_fila([{"label": "Hallazgos", "value": f"{len(h)}"},
                {"label": "Altos", "value": f"{cuenta.get('Alta', 0)}", "tono": "mal" if cuenta.get("Alta", 0) else "bien"},
                {"label": "Medios", "value": f"{cuenta.get('Media', 0)}", "tono": "alerta" if cuenta.get("Media", 0) else ""},
                {"label": "Bajos", "value": f"{cuenta.get('Baja', 0)}"}])
    with st.container(border=True):
        st.markdown("**Informe" + (" (IA)" if res["uso_ia"] else " automático") + "**")
        st.text(res["resumen"])
    if h.empty:
        st.success("Sin hallazgos en el periodo.")
        return
    vista = h.drop(columns=["RESPONSABLE_CEDULA", "RESPONSABLE_NOMBRE", "ULTIMO_EDITOR_CEDULA", "ULTIMO_EDITOR_NOMBRE"], errors="ignore")
    sev = st.segmented_control("Severidad", ["Todos", "Alta", "Media", "Baja"], default="Todos", key=f"{key}_sev", required=True)
    if sev != "Todos":
        vista = vista[vista["SEVERIDAD"] == sev]
    _tabla(vista, hide_index=True, width="stretch", height=380)
    d, hh = res["rango"]
    C.descargar("⬇️ Descargar informe", lambda: X.excel_auditoria(area, d, hh, vista, pd.DataFrame(), res["resumen"], usuario),
                f"Moon_Auditoria_{area}_{d:%Y%m%d}_{hh:%Y%m%d}.xlsx", f"{key}_dl")
