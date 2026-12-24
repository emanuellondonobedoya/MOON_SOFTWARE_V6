# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Contabilidad (mod_contabilidad.py)

Para qué sirve: combustible con su valor e IVA, pago de pilotos con tiempos fijos por ruta, cuentas por pagar, Siigo y cierres.

Dónde está cada cosa:
  * Combustible y conciliación con el libro → tab_conciliacion() (el plano por recibo y el IVA están en mod_iva.py)
  * Pago de pilotos                         → tab_liquidacion(); el cálculo está en datos_contabilidad.informe_pago_pilotos()
  * Tiempos fijos por ruta                  → tab_tiempos()
  * Cuentas por pagar                       → mod_cxp.py
"""
from __future__ import annotations

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import database as db
import datos_contabilidad as DC
import datos_v5 as DV
import exports as X
import mod_captura as MC
import mod_cierres as MCI
import mod_cxp as MX
import mod_iva as MI
import rules_engine as R
import ui_comun as C
import ui_gestion as G
import ui_styles as U
from ui_comun import _editor, _tabla, a_numero, a_objeto, bloque_eliminar, editor_auditado, flash, guardar_con_clausula, rango_fechas, ss, visor

SECCIONES = ["⛽ Combustible", "🧮 IVA y facturas", "⏱️ Pago de pilotos", "🧾 Cuentas por pagar", "🕐 Tiempos por ruta", "💲 Precios y fórmulas",
             "📒 Siigo", "🗂️ Soportes", "🔍 Revisión automática", "📦 Cierres y consolidados", "📤 Subir soportes"]


def modulo_contabilidad(u):
    """Pantalla de Contabilidad: reparte cada sección a su función."""
    C.requiere("contabilidad")
    U.encabezado("contabilidad")
    secciones = [x for x in SECCIONES if not x.endswith("Cuentas por pagar") or (db.puede(u, "cxp") and DV.modulo_activo("cxp"))]
    sec = st.segmented_control("Sección", secciones, default=secciones[0], key="cont_sec", required=True, label_visibility="collapsed")
    if sec.endswith("Cuentas por pagar"):
        MX.render_cxp(u)                    # tiene su propio permiso
        return
    with C.permiso("contabilidad"):
        if sec.startswith("⛽"):
            tab_conciliacion(u)
        elif sec.startswith("🧮"):
            MI.render_iva(u)
        elif sec.startswith("⏱️"):
            tab_liquidacion(u)
        elif sec.startswith("🕐"):
            tab_tiempos(u)
        elif sec.startswith("💲"):
            G.render_tarifas(u, "CONTABILIDAD", editor_tiempo_pilotos)
        elif sec.startswith("📒"):
            G.render_siigo(u)
        elif sec.startswith("🗂️"):
            tab_soportes_contables(u)
        elif sec.startswith("🔍"):
            MCI.render_auditoria_area("CONTABILIDAD", u, "audc")
        elif sec.startswith("📦"):
            MCI.render_consolidados("CONTABILIDAD", u, "conc")
        else:
            U.titulo("Subir recibo o libro de vuelo", "Para soportes que el piloto no cargó. Queda registrado que los cargó Contabilidad.")
            if C.puede_editar():
                MC.render_captura_documental(u, ["COMB", "LV"], "CONTABILIDAD", "contres")
            else:
                C.aviso_solo_lectura()


MAPA_TIQUETES = {"RECIBO": "recibo", "BOLETO": "numero_boleto", "FECHA": "fecha_consumo", "HORA": "hora_min", "ESTACION": "estacion",
                 "MATRICULA": "matricula", "PRODUCTO": "producto", "GALONES": "galones", "VALOR UNIT": "valor_unit",
                 "VALOR TOTAL": "valor_total", "PILOTO": "piloto_nombre", "OBSERVACION": "observacion"}


def _vista_conciliacion(desde, hasta):
    """Recibos del periodo cruzados con el tanqueo anotado en el libro de vuelo."""
    tiq = db.df_tiquetes(desde, hasta)
    tramos = db.df_tramos(desde, hasta)
    p = db.params_dict()
    conc, sin_tiq = R.conciliar_combustible(db._lista(tiq), db._lista(tramos), p.get("tolerancia_galones_pct") or 2,
                                            p.get("tolerancia_galones_abs") or 2)
    cmap = {c["tiquete_id"]: c for c in conc}
    v = db.vista_tiquetes(tiq)
    if not v.empty:
        v.insert(9, "GAL LIBRO", v["ID"].map(lambda i: cmap.get(i, {}).get("gal_libro")).astype(float))
        v.insert(10, "DIF. GAL", v["ID"].map(lambda i: cmap.get(i, {}).get("dif_gal")).astype(float))
        v.insert(11, "CONCILIACIÓN", v["ID"].map(lambda i: cmap.get(i, {}).get("estado")))
        v.insert(12, "LIBRO Nº", v["ID"].map(lambda i: cmap.get(i, {}).get("numero_libro")))
    return tiq, tramos, v, cmap, sin_tiq


def tab_conciliacion(u):
    """Recibos de combustible: valorizar, comparar con el libro de vuelo, corregir y descargar."""
    desde, hasta = rango_fechas("conc_rg")
    tiq, tramos, v, cmap, sin_tiq = _vista_conciliacion(desde, hasta)
    if v.empty:
        U.vacio("⛽", "Sin recibos en el periodo", "Aparecen cuando se suban recibos de combustible.")
        return
    gal = v["GALONES"].sum()
    valor = v["VALOR TOTAL"].sum(min_count=1)
    sin_precio = int(v["VALOR UNIT"].isna().sum())
    concil = int((v["CONCILIACIÓN"] == "CONCILIADO").sum())
    U.kpi_fila([{"label": "Recibos", "value": f"{len(v):,}"}, {"label": "Galones", "value": U.num(gal, 1)},
                {"label": "Valor", "value": U.cop(valor)},
                {"label": "Sin precio", "value": f"{sin_precio}", "tono": "alerta" if sin_precio else "bien",
                 "nota": "Dato manual pendiente" if sin_precio else "Todos tienen precio"},
                {"label": "Coinciden con el libro", "value": f"{concil}/{len(v)}", "tono": "bien" if concil == len(v) else "alerta"}])
    g1, g2 = st.columns(2)
    with g1:
        U.mostrar(U.barras_h(v, "MATRICULA", "GALONES", "Galones por avión"), key="cont_g_av")
    with g2:
        U.mostrar(U.dona(v.assign(N=1), "CONCILIACIÓN", "N", "Recibos y libros de vuelo", f"{len(v)}<br>recibos"), key="cont_g_conc")

    with st.container(border=True):
        U.titulo("💲 Poner precio a los recibos que no lo tienen", "Se usa el precio del aeropuerto y la fecha de cada recibo, o el precio general.")
        pendientes = v[v["VALOR UNIT"].isna()]
        tarifas = db._lista(db.df_gestion("tarifas_combustible"))
        if pendientes.empty:
            st.caption("Todos los recibos tienen precio.")
        else:
            prev = pd.DataFrame([{"RECIBO": r["RECIBO"], "FECHA": r["FECHA"], "AEROPUERTO": r["ESTACION"], "PRODUCTO": r["PRODUCTO"],
                                  "GALONES": r["GALONES"],
                                  "PRECIO": R.precio_combustible_vigente(tarifas, r["PRODUCTO"], r["ESTACION"], r["FECHA"])[0]}
                                 for _, r in pendientes.iterrows()])
            n_con = int(prev["PRECIO"].notna().sum())
            _tabla(prev, hide_index=True, width="stretch", column_config={
                "PRECIO": st.column_config.NumberColumn("PRECIO (COP por galón)", format="localized"),
                "GALONES": st.column_config.NumberColumn(format="%.1f")})
            if n_con < len(prev):
                U.aviso_manual(f"{len(prev) - n_con} recibo(s) sin precio para su aeropuerto y fecha: regístrelo en "
                               "«Precios y fórmulas» o escríbalo en la tabla.")
            pulsado, motivo = guardar_con_clausula(u, "conc_aplicar", f"Poner el precio a {n_con} recibo(s)",
                                                   extra_ok=n_con > 0)
            if pulsado:
                n, errores, _ = db.valorizar_tiquetes_pendientes(desde, hasta, u, motivo)
                flash(f"{n} recibo(s) con precio.", errores)
                st.rerun()

    U.titulo("Recibos del periodo", "Precio en blanco = pendiente. VALOR TOTAL se recalcula con la fórmula vigente, o se escribe a mano.")
    vista = a_objeto(v.copy(), ["HORA", "ESTACION", "MATRICULA", "RECIBO", "BOLETO", "PRODUCTO", "PILOTO", "OBSERVACION", "CONCILIACIÓN", "LIBRO Nº"])
    cfg = {"GALONES": st.column_config.NumberColumn(format="%.1f"), "GAL LIBRO": st.column_config.NumberColumn(format="%.1f"),
           "DIF. GAL": st.column_config.NumberColumn(format="%+.1f"), "VALOR UNIT": st.column_config.NumberColumn("✍️ VALOR UNIT", format="localized"),
           "VALOR TOTAL": st.column_config.NumberColumn(format="localized"),
           "PRODUCTO": st.column_config.SelectboxColumn(options=R.PRODUCTOS)}
    editor_auditado(vista, key="conc_ed", tabla="combustible_tiquetes", modulo="CONTABILIDAD", usuario=u, column_config=cfg,
                    mapa=MAPA_TIQUETES)
    if sin_tiq:
        st.warning(f"{len(sin_tiq)} tramo(s) del libro de vuelo registran tanqueo sin recibo cargado (documento faltante). "
                   "Puede corregir aquí el dato del libro si fue un error de lectura.")
        st_df = pd.DataFrame([{"ID": t["id"], "FECHA": t["fecha"], "MATRÍCULA": t["matricula"], "LIBRO Nº": t.get("numero_libro"),
                               "VUELO": t.get("numero_vuelo"), "GAL TANQ.": R.a_float(t.get("galones_tanqueados")),
                               "RECIBO EN LIBRO": t.get("recibo_combustible"), "PILOTO": t.get("piloto_nombre")} for t in sin_tiq])
        st_df = a_objeto(st_df, ["FECHA", "MATRÍCULA", "LIBRO Nº", "VUELO", "RECIBO EN LIBRO", "PILOTO"])
        editor_auditado(st_df, key=f"conc_sintiq_{desde}_{hasta}", tabla="tramos_vuelo", modulo="CONTABILIDAD", usuario=u,
                        mapa={"VUELO": "numero_vuelo", "GAL TANQ.": "galones_tanqueados", "RECIBO EN LIBRO": "recibo_combustible"},
                        column_config={"GAL TANQ.": st.column_config.NumberColumn(format="%.1f")})
    with st.expander("🔎 Confrontar recibo y libro de vuelo lado a lado"):
        ids = v["ID"].tolist()
        etiquetas = {int(r.ID): f"#{r.ID} · {r.FECHA} · {r.MATRICULA} · {r.RECIBO} · {r.GALONES:,.1f} gal" for r in v.itertuples()}
        sel = st.selectbox("Recibo", ids, format_func=lambda i: etiquetas.get(i, str(i)), key="conc_vis")
        fila = tiq[tiq["id"] == sel].iloc[0]
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Recibo de combustible**")
            visor(fila["ruta_archivo"])
        with c2:
            st.markdown("**Libro de vuelo conciliado**")
            c = cmap.get(sel, {})
            lib = tramos[tramos["libro_id"] == c.get("libro_id")] if c.get("libro_id") else pd.DataFrame()
            visor(lib.iloc[0]["ruta_archivo"] if not lib.empty else None)
    C.descargar("⬇️ Descargar recibos del periodo (Excel)", lambda: X.libro({"Recibos de combustible": v.drop(columns=["ID"])}, C.portada(
        "Recibos de combustible", "Contabilidad", desde, hasta, [("Recibos", len(v), "num"), ("Galones", R.a_float(gal), "gal"), ("Valor total", R.a_float(valor), "cop"),
                                                                 ("Recibos sin precio", sin_precio, "num")])),
        f"Moon_Combustible_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "conc_dl")


def editor_tiempo_pilotos(u, key, modulo):
    """Regla para calcular el TIEMPO PILOTOS (necesita permiso de fórmulas)."""
    with C.permiso("formulas"):
        _editor_tiempo_pilotos(u, key, modulo)


def _editor_tiempo_pilotos(u, key, modulo):
    """Cómo se calcula el tiempo de cada vuelo: por ruta, a mano, con fórmula o por rangos."""
    p = db.params_dict()
    cfg = db.cfg_tiempo_pilotos(p)
    with st.expander(f"⚙️ Regla TIEMPO PILOTOS · modo actual: **{cfg['modo']}**"):
        if not C.puede_editar():
            st.caption(f"Fórmula: {cfg.get('formula') or '—'} · rangos: {len(cfg.get('rangos') or [])} · base: {cfg.get('base')}")
        st.caption("RUTA = tiempo fijo de la tabla «Tiempos por ruta» (así trabaja Contabilidad). MANUAL = se digita fila por fila. FORMULA = expresión en "
                   "minutos. RANGOS = tabla por rangos de minutos. Un valor digitado a mano siempre manda.")
        modos = ["RUTA", "MANUAL", "FORMULA", "RANGOS"]
        modo = st.radio("Modo", modos, index=modos.index(cfg["modo"]) if cfg["modo"] in modos else 0, horizontal=True, key=f"{key}_modo")
        formula = st.text_input("Fórmula (resultado en minutos)", cfg.get("formula") or "", key=f"{key}_formula",
                                help=f"Variables: {', '.join(R.VARS_TIEMPO_PILOTOS)}. Funciones: si(cond, a, b), min, max, redondear, techo, piso.")
        err = R.validar_formula(formula, R.VARS_TIEMPO_PILOTOS) if R.texto(formula) else None
        if err:
            st.error(err)
        elif R.texto(formula):
            ej, _ = R.evaluar_formula(formula, R.variables_tramo({"tiempo_vuelo_min": 26, "tiempo_total_min": 34}, 0))
            st.caption(f"Ejemplo con vuelo 0:26 y bloque 0:34 → {R.fmt_duracion(ej) if ej is not None else 'sin resultado'}")
        base = st.selectbox("Comparar rangos contra", ["tiempo_vuelo", "tiempo_total"],
                            index=0 if cfg["base"] != "tiempo_total" else 1, key=f"{key}_base")
        rangos = pd.DataFrame(cfg.get("rangos") or [], columns=["desde", "hasta", "resultado"])
        rangos = a_numero(rangos, ["desde", "hasta"])
        rangos["resultado"] = rangos["resultado"].astype(object)
        ed = _editor(rangos, num_rows="dynamic", key=f"{key}_rangos", hide_index=True, width="stretch",
                            column_config={"desde": st.column_config.NumberColumn("Desde (min)"),
                                           "hasta": st.column_config.NumberColumn("Hasta (min)"),
                                           "resultado": st.column_config.TextColumn("Resultado (min o fórmula)")})
        lista, errores = [], []
        for _, r in ed.iterrows():
            if R.es_vacio(r["resultado"]) and R.es_vacio(r["desde"]) and R.es_vacio(r["hasta"]):
                continue
            e2 = R.validar_formula(str(r["resultado"]), R.VARS_TIEMPO_PILOTOS) if not R.es_vacio(r["resultado"]) else "Resultado vacío"
            if e2:
                errores.append(f"Rango {r['desde']}-{r['hasta']}: {e2}")
            lista.append({"desde": R.a_float(r["desde"]), "hasta": R.a_float(r["hasta"]), "resultado": R.texto(r["resultado"])})
        for e2 in errores:
            st.error(e2)
        ajuste = st.number_input("ajuste_min (variable disponible en fórmulas)", value=float(cfg.get("ajuste_min") or 0), step=1.0, key=f"{key}_aj")
        pulsado, motivo = guardar_con_clausula(u, f"{key}_save", "Guardar regla TIEMPO PILOTOS", extra_ok=not err and not errores)
        if pulsado:
            for clave, valor in (("tp_modo", modo), ("tp_formula", formula), ("tp_rangos", json.dumps(lista)),
                                 ("tp_rangos_base", base), ("tp_ajuste_min", ajuste)):
                db.set_param(clave, valor, u, motivo, modulo)
            flash("Regla TIEMPO PILOTOS actualizada.")
            st.rerun()


def _aviso_rutas(desde, hasta):
    """Antes de liquidar: rutas voladas que no tienen tiempo fijo ni manual (esos vuelos no suman)."""
    faltan = DC.rutas_por_configurar(desde, hasta)
    if faltan:
        st.warning("**Rutas sin tiempo configurado:** " + ", ".join(f"{r} ({n})" for r, n in list(faltan.items())[:12]) + ". Esos vuelos no suman hasta que "
                   "escriba el tiempo manual (chárter, adicionales) o agregue la ruta en «🕐 Tiempos por ruta».")


def _descarga_pilotos(u):
    """Excel de pago de pilotos por día, semana, mes o rango, con las mismas hojas que usa Contabilidad."""
    with st.container(border=True):
        U.titulo("Descargar el pago de pilotos", "Trae portada, vuelos y resumen por persona, RUTAS, ACUMULADO POR VUELO y ACUMULADO DIARIO.")
        desde, hasta = rango_fechas("liq_xl")
        inf = DC.informe_pago_pilotos(desde, hasta)
        if not inf["vuelos"]:
            st.caption("No hay vuelos en ese periodo.")
            return
        total = sum(p["total"] or 0 for p in inf["resumen"])
        U.kpi_fila([{"label": "Vuelos", "value": U.num(len(inf["vuelos"]))}, {"label": "Tripulantes", "value": f"{len(inf['resumen'])}"},
                    {"label": "Minutos volados", "value": U.num(sum(p["volados"] for p in inf["resumen"]))},
                    {"label": "Total a pagar", "value": U.cop(total), "tono": "oro"}])
        for n in inf["notas"]:
            st.caption("• " + n)
        port = C.portada("Pago de pilotos y copilotos", "Contabilidad", inf["desde"], inf["hasta"],
                         [("Vuelos", len(inf["vuelos"]), "num"), ("Tripulantes", len(inf["resumen"]), "num"),
                          ("Minutos volados", sum(p["volados"] for p in inf["resumen"]), "num"), ("Total a pagar", total, "cop")],
                         [("Nota", n) for n in inf["notas"][:2]])
        C.descargar("⬇️ Descargar Excel de pago de pilotos", lambda: X.excel_pago_pilotos(inf, port),
                    f"Moon_Pago_Pilotos_{inf['desde']:%Y%m%d}_{inf['hasta']:%Y%m%d}.xlsx", "liq_dl", "primary")


def tab_liquidacion(u):
    """Pago de pilotos del mes: novedades por vuelo, ajustes por persona y descarga."""
    c1, c2 = st.columns([1, 3])
    with c1:
        periodo = C.selector_mes("liq_mes", "Mes que se liquida")
    ini, fin = C.limites_mes(periodo)
    if db.periodo_mensual_cerrado("CONTABILIDAD", periodo):
        st.info(f"El periodo {periodo} está cerrado: para cambiarlo, Gerencia debe reabrirlo.")
    _aviso_rutas(ini, fin)
    liq, det = db.datos_liquidacion(ini, fin, periodo)
    if det.empty:
        U.vacio("⏱️", "Sin vuelos en el mes", "El pago se calcula con los libros de vuelo guardados.")
        _descarga_pilotos(u)
        return
    pend = int(det["_tp"].isna().sum())
    total = pd.to_numeric(liq["TOTAL A PAGAR (COP)"], errors="coerce").sum(min_count=1) if not liq.empty else None
    U.kpi_fila([{"label": "Vuelos del mes", "value": f"{len(det):,}"},
                {"label": "Vuelos sin tiempo", "value": f"{pend}", "tono": "alerta" if pend else "bien",
                 "nota": "Escriba el tiempo manual" if pend else "Completo"},
                {"label": "Tripulantes", "value": f"{len(liq)}"}, {"label": "Total a pagar", "value": U.cop(total)}])

    U.titulo("Vuelos y novedades", "Las rutas fijas se llenan solas. Escriba solo lo especial: tiempo manual (chárter o adicionales) o los minutos adicionales de un "
                                   "sobrevuelo, que se suman al tiempo fijo.")
    vista = det.drop(columns=[c for c in det.columns if c.startswith("_")] + ["LIBRO_ID", "TIEMPO PILOTOS"]).rename(columns={"TRAMO_ID": "ID"})
    vista = a_objeto(vista, [c for c in vista.columns if c not in ("ID", "FIJO RUTA (min)", "MIN ADICIONALES", "TIEMPO MANUAL (min)", "TIEMPO PAGADO (min)",
                                                                   "DIFERENCIA CON EL LIBRO")])
    vista = a_numero(vista, ["FIJO RUTA (min)", "MIN ADICIONALES", "TIEMPO MANUAL (min)", "TIEMPO PAGADO (min)", "DIFERENCIA CON EL LIBRO"])
    entero = lambda et: st.column_config.NumberColumn(et, format="%d")
    editor_auditado(vista, key=f"liq_det_{periodo}", tabla="tramos_vuelo", modulo="CONTABILIDAD", usuario=u, borrar=False, height=420,
                    mapa={"NOVEDAD": "tipo_novedad", "MIN ADICIONALES": "minutos_adicionales", "TIEMPO MANUAL (min)": "tiempo_pilotos_min"},
                    column_config={"NOVEDAD": st.column_config.SelectboxColumn("✍️ NOVEDAD", options=["CHÁRTER", "ADICIONAL", "SOBREVUELO", "REPORTE ADICIONAL DEL PILOTO",
                                                                                                     "NO RECONOCIDO", "OTRO"]),
                                   "MIN ADICIONALES": st.column_config.NumberColumn("✍️ MIN ADICIONALES", format="%d", help="Se suman al tiempo fijo de la ruta"),
                                   "TIEMPO MANUAL (min)": st.column_config.NumberColumn("✍️ TIEMPO MANUAL (min)", format="%d", help="Reemplaza el tiempo fijo"),
                                   "FIJO RUTA (min)": entero("FIJO RUTA (min)"), "TIEMPO PAGADO (min)": entero("TIEMPO PAGADO (min)"),
                                   "DIFERENCIA CON EL LIBRO": entero("DIFERENCIA CON EL LIBRO")})

    U.titulo("Pago por persona", "PTL = piloto · PCA = copiloto. El salario cubre 1.800 minutos (30 horas); se paga lo que pase de ahí. Las celdas ✍️ admiten ajuste con motivo.")
    if liq.empty:
        st.caption("Los libros de este mes no tienen tripulación identificada.")
        _descarga_pilotos(u)
        return
    version = ss.get("liq_tab_v", 0)
    k = f"liq_tab_{periodo}_{version}"
    vliq = liq.drop(columns=["CLAVE"]).copy()
    vliq = a_numero(vliq, ["MIN SMLV", "VALOR HORA", "VALOR MINUTO", "TOTAL A PAGAR (COP)"])
    bloqueadas = list(vliq.columns) if not C.puede_editar() else [c for c in vliq.columns if c not in R.LIQ_EDITABLES]
    _editor(vliq, key=k, hide_index=True, width="stretch", disabled=bloqueadas,
            column_config={"CATEGORIA": st.column_config.SelectboxColumn("✍️ CATEGORIA", options=["PTL", "PCA"]),
                           "MIN PILOTO": st.column_config.NumberColumn("✍️ MIN PILOTO"), "MIN COPILOTO": st.column_config.NumberColumn("✍️ MIN COPILOTO"),
                           "MIN SMLV": st.column_config.NumberColumn("✍️ MIN SMLV"), "VALOR HORA": st.column_config.NumberColumn("✍️ VALOR HORA", format="localized"),
                           "VALOR MINUTO": st.column_config.NumberColumn(format="$ %.2f"),
                           "TOTAL A PAGAR (COP)": st.column_config.NumberColumn("✍️ TOTAL A PAGAR (COP)", format="localized")})
    cambios = (ss.get(k) or {}).get("edited_rows") or {}
    if cambios:
        with st.container(border=True):
            pulsado, motivo = guardar_con_clausula(u, f"{k}_g", "💾 Guardar ajustes")
            if pulsado:
                errores = []
                for idx, cols in cambios.items():
                    clave = liq.iloc[int(idx)]["CLAVE"]
                    for col, val in cols.items():
                        ok, msg = db.guardar_ajuste_liquidacion(periodo, clave, R.LIQ_EDITABLES[col], val, u, motivo)
                        if not ok:
                            errores.append(msg)
                ss["liq_tab_v"] = version + 1
                flash("Ajustes guardados.", errores)
                st.rerun()
    g = liq.sort_values("MIN VOLADOS")
    fig = go.Figure()
    fig.add_bar(y=g["NOMBRE"], x=g["MIN PILOTO"], name="Minutos como piloto", marker_color=U.PALETA[0], orientation="h")
    fig.add_bar(y=g["NOMBRE"], x=g["MIN COPILOTO"], name="Minutos como copiloto", marker_color=U.PALETA[1], orientation="h")
    smlv = db.get_param("min_smlv")
    if smlv:
        fig.add_vline(x=float(smlv), line_dash="dash", line_color=U.tk("MUTED"), annotation_text=f"Cubre el salario: {U.num(smlv)} min", annotation_font_color=U.tk("INK"))
    fig.update_layout(barmode="stack", title="Minutos por tripulante")
    U.mostrar(U.estilo(fig, max(300, 110 + 30 * len(g))), key="liq_graf")
    _descarga_pilotos(u)


# ============================================================
# Tiempos fijos por ruta
# ============================================================
def tab_tiempos(u):
    """Ver, corregir y cargar desde Excel los minutos que se pagan por cada ruta."""
    with C.permiso("formulas"):
        U.titulo("Tiempo que se paga por cada ruta", "Vuelen más o menos, se paga este tiempo. Los chárter y las novedades se digitan en «Pago de pilotos».")
        cfg = db.cfg_tiempo_pilotos()
        if cfg["modo"] != "RUTA":
            st.warning(f"La regla de pago está en modo {cfg['modo']}: esta tabla no se está usando. Cámbiela a RUTA en «💲 Precios y fórmulas».")
        df = db.df_gestion("tiempos_ruta_pilotos")
        C.editor_gestion(df, tabla="tiempos_ruta_pilotos", key="tp_ruta", usuario=u, modulo="CONTABILIDAD", height=420,
                         columnas=[("ORIGEN", "origen", "texto", None, "3 letras, ej. EOH"), ("DESTINO", "destino", "texto"), ("MINUTOS", "minutos", "entero"),
                                   ("VIGENTE DESDE", "vigente_desde", "fecha", None, "Para no cambiar meses ya liquidados"),
                                   ("VIGENTE HASTA", "vigente_hasta", "fecha", None, "Vacío = sigue vigente"), ("NOTAS", "notas", "texto")])
        hoja = pd.DataFrame({"RUTA": df["origen"] + "-" + df["destino"], "TIEMPO PILOTOS (min)": df["minutos"], "VIGENTE DESDE": df["vigente_desde"],
                             "VIGENTE HASTA": df["vigente_hasta"]}) if not df.empty else pd.DataFrame(columns=["RUTA", "TIEMPO PILOTOS (min)"])
        C.descargar("⬇️ Descargar los tiempos (Excel)", lambda: X.libro({"RUTAS": hoja}, C.portada("Tiempos por ruta", "Contabilidad", resumen=[("Rutas", len(hoja), "num")],
                                                                                                titulo="Tiempo de pilotos por ruta")),
                    "Moon_Tiempos_por_ruta.xlsx", "tp_dl")
        if not C.puede_editar():
            return
        with st.expander("📥 Cargar tiempos desde Excel", expanded=df.empty):
            st.caption("Sirve el mismo libro de Contabilidad (hoja RUTAS), aunque la hoja esté oculta, o cualquier Excel con las columnas RUTA y MINUTOS.")
            arch = st.file_uploader("Excel con los tiempos", type=["xlsx", "xlsm"], key="tp_up")
            desde = st.date_input("¿Desde qué fecha rigen los tiempos que cambian?", db.hoy().replace(day=1), key="tp_desde", format="DD/MM/YYYY")
            if arch is None:
                return
            try:
                filas = DC.leer_tiempos_archivo(arch.getvalue(), desde)
            except Exception as exc:
                st.error(f"No se pudo leer el Excel: {exc}")
                return
            if not filas:
                st.error("No encontré una tabla con las columnas RUTA y TIEMPO (o MINUTOS).")
                return
            st.caption(f"Tabla encontrada en la hoja «{filas[0]['hoja']}».")
            _tabla(pd.DataFrame([{"RUTA": f["ruta"], "TIEMPO EN EL EXCEL": f["minutos"], "TIEMPO ACTUAL": f["actual"], "RESULTADO": f["estado"]} for f in filas]),
                   hide_index=True, width="stretch")
            n = sum(f["estado"] in ("NUEVA", "CAMBIA") for f in filas)
            pulsado, motivo = guardar_con_clausula(u, "tp_imp", f"Guardar {n} ruta(s) nuevas o con cambios", extra_ok=n > 0)
            if pulsado:
                k, msg = DC.aplicar_tiempos(filas, desde, u, motivo)
                flash(msg if k else "", [] if k else [msg])
                st.rerun()


def tab_soportes_contables(u):
    """Ver cada libro o recibo junto a sus datos y corregirlos."""
    desde, hasta = rango_fechas("sop_rg")
    tipo = st.segmented_control("Ver", ["📘 Libros de vuelo", "⛽ Recibos de combustible"], default="📘 Libros de vuelo", key="sop_tipo", required=True)
    if tipo.startswith("📘"):
        libros = db.df_libros(desde, hasta)
        if libros.empty:
            U.vacio("📘", "Sin libros de vuelo en el periodo", "Use la carga de respaldo si el piloto no los envió.")
            return
        etiquetas = {int(r.id): f"{r.fecha} · {r.matricula} · Libro Nº {r.numero_libro or 's/n'} · {r.piloto_nombre or ''}"
                     for r in libros.itertuples()}
        sel = st.selectbox("Libro de vuelo", list(etiquetas), format_func=etiquetas.get, key="sop_libro")
        fila = libros[libros["id"] == sel].iloc[0]
        c1, c2 = st.columns([1, 1.4], gap="large")
        with c1:
            visor(fila["ruta_archivo"])
        with c2:
            U.chips([("Descuadre de totales", "bad")] if fila["descuadre_totales"] else [("Totales cuadrados", "ok")])
            cab = pd.DataFrame([{"ID": int(fila["id"]), "LIBRO Nº": fila["numero_libro"], "FECHA": fila["fecha"], "MATRICULA": fila["matricula"],
                                 "PILOTO": fila["piloto_nombre"], "LICENCIA PILOTO": fila["piloto_licencia"], "CÉDULA PILOTO": fila["piloto_cedula"],
                                 "COPILOTO": fila["copiloto_nombre"], "LICENCIA COPILOTO": fila["copiloto_licencia"],
                                 "CÉDULA COPILOTO": fila["copiloto_cedula"], "OBSERVACIONES": fila["observaciones"]}])
            cab = a_objeto(cab, list(cab.columns.drop("ID")))
            editor_auditado(cab, key=f"sop_cab_{sel}", tabla="libros_vuelo", modulo="CONTABILIDAD", usuario=u,
                            mapa={"LIBRO Nº": "numero_libro", "FECHA": "fecha", "MATRICULA": "matricula", "PILOTO": "piloto_nombre",
                                  "LICENCIA PILOTO": "piloto_licencia", "CÉDULA PILOTO": "piloto_cedula", "COPILOTO": "copiloto_nombre",
                                  "LICENCIA COPILOTO": "copiloto_licencia", "CÉDULA COPILOTO": "copiloto_cedula", "OBSERVACIONES": "observaciones"})
        tr = db.df_tramos(fila["fecha"], fila["fecha"])
        tr = tr[tr["libro_id"] == sel]
        vt = db.vista_tramos(tr).drop(columns=["FECHA", "MATRICULA", "LIBRO Nº", "PILOTO", "COPILOTO", "SOPORTE"])
        vt = a_objeto(vt, [c for c in vt.columns if c not in ("ID", "GAL TANQ.", "LBS SALIDA", "PAX TOTAL", "PAX TRÁNSITO", "LBS LLEGADA", "LBS USADO")])
        vt = a_numero(vt, ["GAL TANQ.", "LBS SALIDA", "PAX TOTAL", "PAX TRÁNSITO", "LBS LLEGADA", "LBS USADO"])
        U.titulo("Tramos del libro (editables con motivo)")
        editor_auditado(vt, key=f"sop_tr_{sel}", tabla="tramos_vuelo", modulo="CONTABILIDAD", usuario=u,
                        mapa={"VUELO": "numero_vuelo", "ORIGEN": "origen", "DESTINO": "destino", "GAL TANQ.": "galones_tanqueados",
                              "RECIBO COMB.": "recibo_combustible", "LBS SALIDA": "lbs_comb_salida", "PAX TOTAL": "pax_total",
                              "PAX TRÁNSITO": "pax_transito", "H. SALIDA": "hora_salida_min", "H. DESPEGUE": "hora_despegue_min",
                              "H. ATERRIZAJE": "hora_aterrizaje_min", "H. LLEGADA": "hora_llegada_min", "T. VUELO": "tiempo_vuelo_min",
                              "T. NOCTURNO": "tiempo_nocturno_min", "T. INSTRUM.": "tiempo_instrumentos_min", "T. TOTAL": "tiempo_total_min",
                              "LBS LLEGADA": "lbs_comb_llegada", "LBS USADO": "lbs_comb_usado", "TIEMPO PILOTOS": "tiempo_pilotos_min"})
        bloque_eliminar("libros_vuelo", [int(sel)], {int(sel): etiquetas[sel]}, u, "CONTABILIDAD", f"sop_dl_{sel}")
    else:
        tiq = db.df_tiquetes(desde, hasta)
        if tiq.empty:
            U.vacio("⛽", "Sin recibos en el periodo", "")
            return
        etiquetas = {int(r.id): f"{r.fecha_consumo} · {r.matricula} · {r.recibo} · {R.a_float(r.galones, 0):,.1f} gal" for r in tiq.itertuples()}
        sel = st.selectbox("Recibo", list(etiquetas), format_func=etiquetas.get, key="sop_tiq")
        fila = tiq[tiq["id"] == sel].iloc[0]
        c1, c2 = st.columns([1, 1.4], gap="large")
        with c1:
            visor(fila["ruta_archivo"])
        with c2:
            vt = db.vista_tiquetes(tiq[tiq["id"] == sel])
            vt = a_objeto(vt, ["FECHA", "HORA", "ESTACION", "MATRICULA", "RECIBO", "BOLETO", "PRODUCTO", "PILOTO", "OBSERVACION",
                               "CARGADO POR", "ORIGEN CARGA", "SOPORTE"])
            U.titulo("Datos del recibo (editables con motivo)")
            editor_auditado(vt, key=f"sop_tq_{sel}", tabla="combustible_tiquetes", modulo="CONTABILIDAD", usuario=u, mapa=MAPA_TIQUETES,
                            column_config={"GALONES": st.column_config.NumberColumn(format="%.1f"),
                                           "VALOR UNIT": st.column_config.NumberColumn(format="localized"),
                                           "VALOR TOTAL": st.column_config.NumberColumn(format="localized"),
                                           "PRODUCTO": st.column_config.SelectboxColumn(options=R.PRODUCTOS)})
            bloque_eliminar("combustible_tiquetes", [int(sel)], {int(sel): etiquetas[sel]}, u, "CONTABILIDAD", f"sop_tqd_{sel}")
