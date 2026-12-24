# -*- coding: utf-8 -*-
"""
Moon Aerolínea · OMA, mantenimiento (mod_oma.py)

Para qué sirve: reportes de mantenimiento, horas y ciclos, componentes y documentos de los aviones.
El módulo viene APAGADO (parámetro 'modulos_activos'); sus datos se conservan y Gerencia lo puede encender cuando quiera.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import database as db
import rules_engine as R
import ui_comun as C
import ui_gestion as G
import ui_styles as U
from ui_comun import a_objeto, editor_auditado, flash, guardar_con_clausula, visor


def modulo_oma(u):
    """Entrada del menú (exige permiso de OMA)."""
    C.requiere("oma")
    with C.permiso("oma"):
        _modulo_oma(u)


def _modulo_oma(u):
    """Semáforo de flota y secciones de mantenimiento."""
    U.encabezado("oma")
    p = db.params_dict()
    aer = db.df_aeronaves()
    mant = db.df_mantenimiento()
    abiertos = int((mant["estado"] == "ABIERTO").sum()) if not mant.empty else 0
    rii = int((mant["rii"] == "SI").sum()) if not mant.empty else 0
    criticas = 0
    if not aer.empty:
        rest = pd.to_numeric(aer["proxima_inspeccion_horas"], errors="coerce") - pd.to_numeric(aer["horas_totales"], errors="coerce")
        criticas = int((rest <= float(p.get("oma_umbral_amarillo_h") or 50)).sum())
    U.kpi_fila([{"label": "Aeronaves", "value": f"{len(aer)}"}, {"label": "Ítems abiertos", "value": f"{abiertos}", "tono": "alerta" if abiertos else "bien"},
                {"label": "Ítems con RII", "value": f"{rii}"},
                {"label": "Inspecciones próximas", "value": f"{criticas}", "tono": "mal" if criticas else "bien"}])
    U.titulo("Semáforo de flota", "Verde > umbral amarillo · Amarillo ≤ umbral · Rojo ≤ umbral rojo (horas restantes, parametrizable).")
    U.tarjetas_flota(aer, float(p.get("oma_umbral_amarillo_h") or 50), float(p.get("oma_umbral_rojo_h") or 10))
    sec = st.segmented_control("Sección", ["🛠️ Ítems de mantenimiento", "⏲️ Horas, ciclos e inspecciones", "➕ Registrar ítem",
                                           "🔩 Trazabilidad de componentes", "📑 Vencimientos de aeronaves"],
                               default="🛠️ Ítems de mantenimiento", key="oma_sec", required=True, label_visibility="collapsed")
    if sec.startswith("📑"):
        G.render_vencimientos(u, "AERONAVE", "OMA")
        return
    if sec.startswith("🛠️"):
        c1, c2 = st.columns(2)
        mat = c1.selectbox("Matrícula", ["Todas"] + aer["matricula"].tolist(), key="oma_mat")
        est = c2.segmented_control("Estado", ["Todos", "ABIERTO", "CERRADO"], default="ABIERTO", key="oma_est", required=True)
        df = db.df_mantenimiento(None if mat == "Todas" else mat, None if est == "Todos" else est)
        if df.empty:
            U.vacio("🛠️", "Sin ítems", "Los reportes del libro de vuelo aparecen aquí automáticamente.")
            return
        v = pd.DataFrame({"ID": df["id"], "FECHA": df["fecha"], "MATRICULA": df["matricula"], "LIBRO Nº": df["numero_libro"],
                          "ITEM": df["item"], "REPORTE": df["reporte"], "ACCIÓN CORRECTIVA": df["accion_correctiva"],
                          "P/N ON": df["pn_on"], "S/N ON": df["sn_on"], "P/N OFF": df["pn_off"], "S/N OFF": df["sn_off"],
                          "POSICIÓN": df["posicion"], "RII": df["rii"], "TÉCNICO": df["tecnico_nombre"], "LICENCIA TÉC.": df["tecnico_licencia"],
                          "BASE": df["base"], "ESTADO": df["estado"]})
        v = a_objeto(v, list(v.columns.drop("ID")))
        editor_auditado(v, key="oma_ed", tabla="mantenimiento_oma", modulo="OMA", usuario=u,
                        column_config={"ESTADO": st.column_config.SelectboxColumn(options=["ABIERTO", "CERRADO"]),
                                       "RII": st.column_config.SelectboxColumn(options=["SI", "NO"])},
                        mapa={"FECHA": "fecha", "ITEM": "item", "REPORTE": "reporte", "ACCIÓN CORRECTIVA": "accion_correctiva",
                              "P/N ON": "pn_on", "S/N ON": "sn_on", "P/N OFF": "pn_off", "S/N OFF": "sn_off", "POSICIÓN": "posicion",
                              "RII": "rii", "TÉCNICO": "tecnico_nombre", "LICENCIA TÉC.": "tecnico_licencia", "BASE": "base", "ESTADO": "estado"})
        with st.expander("🔎 Ver la hoja del libro de vuelo del ítem"):
            etiquetas = {int(r.id): f"#{r.id} · {r.fecha} · {r.matricula} · {R.texto(r.reporte)[:60]}" for r in df.itertuples()}
            sel = st.selectbox("Ítem", list(etiquetas), format_func=etiquetas.get, key="oma_vis")
            visor(df.loc[df["id"] == sel, "ruta_archivo"].iloc[0])
    elif sec.startswith("⏲️"):
        if aer.empty:
            U.vacio("✈️", "Sin aeronaves registradas", "Gerencia registra los aviones en Configuración.")
            return
        mat = st.selectbox("Aeronave", aer["matricula"].tolist(), key="oma_hc_mat")
        a = aer[aer["matricula"] == mat].iloc[0]
        c1, c2, c3, c4 = st.columns(4)
        datos = {"matricula": mat, "horas_totales": c1.text_input("Horas totales", R.texto(a["horas_totales"]), key=f"oma_ht_{mat}"),
                 "ciclos_totales": c2.text_input("Ciclos totales", R.texto(a["ciclos_totales"]), key=f"oma_ct_{mat}"),
                 "proxima_inspeccion_horas": c3.text_input("Próxima inspección (horas)", R.texto(a["proxima_inspeccion_horas"]), key=f"oma_pih_{mat}"),
                 "proxima_inspeccion_ciclos": c4.text_input("Próxima inspección (ciclos)", R.texto(a["proxima_inspeccion_ciclos"]), key=f"oma_pic_{mat}")}
        modelo = db.modelos_dict().get(a["modelo_codigo"]) or {}
        if modelo.get("ciclo_inspeccion_horas") and R.a_float(datos["horas_totales"]) and not R.a_float(datos["proxima_inspeccion_horas"]):
            st.info(f"Sugerencia: próxima inspección a {R.a_float(datos['horas_totales']) + modelo['ciclo_inspeccion_horas']:,.1f} h "
                    f"(ciclo del modelo {modelo['codigo']}: {modelo['ciclo_inspeccion_horas']:,.0f} h).")
        pulsado, motivo = guardar_con_clausula(u, f"oma_hc_{mat}", "Actualizar horas / ciclos / inspección")
        if pulsado:
            ok, msg = db.guardar_aeronave(datos, u, motivo, "OMA")
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
        rest = (pd.to_numeric(aer["proxima_inspeccion_horas"], errors="coerce") - pd.to_numeric(aer["horas_totales"], errors="coerce"))
        g = pd.DataFrame({"MATRICULA": aer["matricula"], "HORAS RESTANTES": rest}).dropna()
        if not g.empty:
            am, rj = float(p.get("oma_umbral_amarillo_h") or 50), float(p.get("oma_umbral_rojo_h") or 10)
            g["COLOR"] = g["HORAS RESTANTES"].map(lambda x: U.BAD if x <= rj else (U.WARN if x <= am else U.OK))
            fig = go.Figure(go.Bar(x=g["HORAS RESTANTES"], y=g["MATRICULA"], orientation="h", marker_color=g["COLOR"],
                                   text=g["HORAS RESTANTES"].map(lambda x: f"{x:,.1f} h"), textposition="outside"))
            fig.update_layout(title="Horas restantes para la próxima inspección")
            U.mostrar(U.estilo(fig, 320), key="oma_g")
    elif sec.startswith("➕"):
        c1, c2, c3 = st.columns(3)
        datos = {"fecha": c1.date_input("Fecha", db.hoy(), key="omn_f", format="DD/MM/YYYY"),
                 "matricula": c2.selectbox("Matrícula", aer["matricula"].tolist() or [""], key="omn_m"),
                 "item": c3.text_input("Ítem", key="omn_i"), "reporte": st.text_area("Reporte", key="omn_r"),
                 "accion_correctiva": st.text_area("Acción correctiva", key="omn_a")}
        c1, c2, c3, c4 = st.columns(4)
        datos.update({"pn_on": c1.text_input("P/N ON", key="omn_pn1"), "sn_on": c2.text_input("S/N ON", key="omn_sn1"),
                      "pn_off": c3.text_input("P/N OFF", key="omn_pn2"), "sn_off": c4.text_input("S/N OFF", key="omn_sn2"),
                      "posicion": c1.selectbox("Posición", ["", "LH", "RH", "N/A"], key="omn_pos"),
                      "rii": c2.selectbox("RII", ["", "SI", "NO"], key="omn_rii"),
                      "tecnico_nombre": c3.text_input("Técnico", key="omn_tec"), "tecnico_licencia": c4.text_input("Licencia técnico", key="omn_lic"),
                      "base": c1.text_input("Base", key="omn_base"), "estado": c2.selectbox("Estado", ["ABIERTO", "CERRADO"], key="omn_est")})
        pulsado, _ = guardar_con_clausula(u, "omn", "Registrar ítem de mantenimiento", motivo=False,
                                          extra_ok=bool(R.texto(datos["reporte"]) and datos["matricula"]))
        if pulsado:
            rid = db.registrar_item_oma(datos, u)
            flash(f"Ítem #{rid} registrado.")
            st.rerun()
    else:
        buscar = st.text_input("Buscar P/N o S/N", key="oma_bus", placeholder="Ej. 124T01-2")
        df = db.df_mantenimiento()
        if not df.empty:
            df = df[df[["pn_on", "pn_off"]].notna().any(axis=1) | df[["sn_on", "sn_off"]].notna().any(axis=1)]
        if buscar and not df.empty:
            b = buscar.strip().upper()
            df = df[df[["pn_on", "sn_on", "pn_off", "sn_off"]].fillna("").apply(lambda r: any(b in str(x).upper() for x in r), axis=1)]
        if df.empty:
            U.vacio("🔩", "Sin cambios de componentes", "Los cambios de P/N y S/N aparecen al registrar libros de vuelo con mantenimiento.")
        else:
            v = pd.DataFrame({"ID": df["id"], "FECHA": df["fecha"], "MATRICULA": df["matricula"], "LIBRO Nº": df["numero_libro"],
                              "ITEM": df["item"], "P/N ON": df["pn_on"], "S/N ON": df["sn_on"], "P/N OFF": df["pn_off"],
                              "S/N OFF": df["sn_off"], "POSICIÓN": df["posicion"], "RII": df["rii"], "TÉCNICO": df["tecnico_nombre"],
                              "ESTADO": df["estado"]})
            v = a_objeto(v, list(v.columns.drop("ID")))
            editor_auditado(v, key=f"oma_comp_{buscar}", tabla="mantenimiento_oma", modulo="OMA", usuario=u,
                            column_config={"ESTADO": st.column_config.SelectboxColumn(options=["ABIERTO", "CERRADO"]),
                                           "RII": st.column_config.SelectboxColumn(options=["SI", "NO"]),
                                           "POSICIÓN": st.column_config.SelectboxColumn(options=["LH", "RH", "N/A"])},
                            mapa={"FECHA": "fecha", "ITEM": "item", "P/N ON": "pn_on", "S/N ON": "sn_on", "P/N OFF": "pn_off",
                                  "S/N OFF": "sn_off", "POSICIÓN": "posicion", "RII": "rii", "TÉCNICO": "tecnico_nombre",
                                  "ESTADO": "estado"})
