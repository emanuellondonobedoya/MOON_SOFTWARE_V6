# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Operaciones (mod_operaciones.py)

Para qué sirve: arma y descarga el archivo para la Aerocivil (27 columnas, formato MO-A3-013) con los libros y manifiestos guardados.
También: manifiestos, itinerario, bases de datos (aviones, modelos, vuelos y rutas chárter), peso y balance y cierres.

Recorrido de un vuelo:  libro + manifiesto → database.sincronizar_plano() → tabla que se revisa aquí → exports.excel_plano_aerocivil()
"""
from __future__ import annotations

import json

import pandas as pd
import streamlit as st

import database as db
import exports as X
import mod_captura as MC
import mod_cierres as MCI
import mod_contabilidad as MCO
import rules_engine as R
import ui_comun as C
import ui_gestion as G
import ui_styles as U
from ui_comun import _tabla, a_numero, a_objeto, editor_auditado, flash, guardar_con_clausula, rango_fechas, visor

SECCIONES = ["📄 Archivo Aerocivil", "🧾 Manifiestos de vuelo", "🗓️ Itinerario", "🗄️ Bases de datos", "⚖️ Peso y balance",
             "💲 Precios y fórmulas", "🔍 Revisión automática", "📦 Cierres y consolidados", "📤 Subir soportes"]


def modulo_operaciones(u):
    """Pantalla de Operaciones: reparte cada sección a su función."""
    C.requiere("operaciones")
    U.encabezado("operaciones")
    sec = st.segmented_control("Sección", SECCIONES, default=SECCIONES[0], key="ops_sec", required=True, label_visibility="collapsed")
    with C.permiso("operaciones"):
        if sec.startswith("📄"):
            tab_plano(u)
        elif sec.startswith("🧾"):
            tab_fichas(u)
        elif sec.startswith("🗓️"):
            G.render_itinerario(u)
        elif sec.startswith("🗄️"):
            tab_bases(u)
        elif sec.startswith("⚖️"):
            G.render_peso_balance(u)
        elif sec.startswith("💲"):
            G.render_tarifas(u, "OPERACIONES", MCO.editor_tiempo_pilotos)
        elif sec.startswith("🔍"):
            MCI.render_auditoria_area("OPERACIONES", u, "audo")
        elif sec.startswith("📦"):
            MCI.render_consolidados("OPERACIONES", u, "opsc")
        else:
            U.titulo("Subir recibo, manifiesto o libro de vuelo", "Para soportes que el piloto no cargó. Queda registrado que los cargó Operaciones.")
            if C.puede_editar():
                MC.render_captura_documental(u, ["COMB", "FV", "LV"], "OPERACIONES", "opsres")
            else:
                C.aviso_solo_lectura()


def tab_bases(u):
    """Aviones, modelos, aeropuertos, catálogo de vuelos (hoja BD) y rutas chárter."""
    que = st.segmented_control("Base de datos", ["🗺️ Vuelos y rutas (hoja BD)", "✈️ Aviones, modelos y aeropuertos"], default="🗺️ Vuelos y rutas (hoja BD)",
                               key="ops_bd", required=True)
    if que.startswith("🗺️"):
        G.render_rutas(u)
    else:
        G.render_flota(u)


def _config_modelo_rapida(u, pl):
    """Aviso y formulario corto para matrículas que aún no tienen modelo (sin él faltan sillas, equipo y carga ofrecida)."""
    aeronaves = db.aeronaves_dict()
    sin_modelo = sorted({R.norm_matricula(m) for m in pl["matricula"].dropna()
                         if not (aeronaves.get(R.norm_matricula(m)) or {}).get("modelo_codigo")})
    if not sin_modelo:
        return
    st.warning("Matrículas sin modelo configurado (equipo, sillas y carga quedan en blanco y editables): " + ", ".join(sin_modelo))
    with st.expander("✈️ Configurar modelo de estas aeronaves (se guarda en el catálogo de flota)"):
        modelos = db.df_modelos()
        c1, c2 = st.columns(2)
        mat = c1.selectbox("Matrícula", sin_modelo, key="ops_cfg_mat")
        opcion = c2.selectbox("Modelo", ["➕ Nuevo modelo"] + modelos["codigo"].tolist(), key="ops_cfg_mod")
        datos = {}
        if opcion == "➕ Nuevo modelo":
            st.caption("Puede dejar campos en blanco: quedarán como dato manual hasta que Gerencia los complete.")
            a, b, c = st.columns(3)
            datos = {"codigo": a.text_input("Código (ej. JS41)", key="ops_cfg_cod"), "nombre": b.text_input("Nombre", key="ops_cfg_nom"),
                     "sillas_ofrecidas": c.text_input("Sillas ofrecidas", key="ops_cfg_sil"),
                     "carga_ofrecida_kg": a.text_input("Carga ofrecida (kg)", key="ops_cfg_car"),
                     "tipo_trafico_default": b.text_input("Tipo tráfico", key="ops_cfg_tt"),
                     "uso_aeronave_default": c.text_input("Uso aeronave", key="ops_cfg_uso"),
                     "tipo_combustible_default": a.text_input("Tipo combustible", key="ops_cfg_tc"),
                     "metodo_medicion_default": b.text_input("Método medición", key="ops_cfg_mm"),
                     "reserva_combustible_lbs": c.text_input("Reserva fija (lbs)", key="ops_cfg_res"),
                     "factor_conversion_lbs_gal": a.text_input("Factor lbs/gal", key="ops_cfg_fac")}
        pulsado, motivo = guardar_con_clausula(u, "ops_cfg", "Guardar configuración de flota",
                                               extra_ok=(opcion != "➕ Nuevo modelo" or bool(R.texto(datos.get("codigo")))))
        if pulsado:
            errores = []
            codigo = opcion
            if opcion == "➕ Nuevo modelo":
                ok, msg = db.guardar_modelo(datos, u, motivo, "OPERACIONES")
                codigo = R.texto(datos["codigo"]).upper().replace(" ", "")
                if not ok:
                    errores.append(msg)
            if not errores:
                ok, msg = db.guardar_aeronave({"matricula": mat, "modelo_codigo": codigo}, u, motivo, "OPERACIONES")
                if not ok:
                    errores.append(msg)
            flash("Flota actualizada. Pulse 'Generar / actualizar' para completar el plano.", errores)
            st.rerun()


def tab_plano(u):
    """Archivo para la Aerocivil: actualizar, revisar, corregir y descargar."""
    _formato_plano(u)
    desde, hasta = rango_fechas("pl_rg")
    b1, b2, b3 = st.columns([1.3, 1, 1])
    if C.puede_editar() and b1.button("🔄 Actualizar con los documentos", type="primary", key="pl_sync", width="stretch"):
        r = db.sincronizar_plano(desde, hasta, u)
        flash(f"Archivo actualizado: {r['creadas']} vuelos nuevos · {r['actualizadas']} actualizados" +
              (f" · {r['cerradas']} en días cerrados" if r["cerradas"] else "") + (f" · {r['eliminadas']} siguen en la papelera" if r["eliminadas"] else "") + ".")
        st.rerun()
    pl = db.plano_ordenado(desde, hasta)
    if pl.empty:
        U.vacio("📄", "Sin vuelos en el periodo", "Los vuelos aparecen al confirmar libros de vuelo, al importar la plantilla o al agregarlos manualmente.")
        _plano_extras(u, desde, hasta, pl)
        return
    f1, f2, f3 = st.columns([1.7, 2, 1])
    tipos = f1.pills("Tipo de vuelo", ["R", "A", "C"], selection_mode="multi", key="pl_tipos",
                     format_func=lambda t: f"{t} · {R.TIPOS_VUELO[t]}")
    mats = f2.multiselect("Matrícula", placeholder="Seleccione…", options=sorted(pl["matricula"].dropna().unique()), key="pl_mats")
    solo_pend = f3.toggle("Ver lo que falta", key="pl_pend", help="Muestra solo los vuelos con celdas vacías")
    vis = pl.copy()
    if tipos:
        vis = vis[vis["tipo_vuelo"].isin(tipos)]
    if mats:
        vis = vis[vis["matricula"].isin(mats)]
    vis["_pend"] = vis["pendientes"].fillna("[]").map(lambda s: [p for p in json.loads(s) if p != "carga_real"])
    if solo_pend:
        vis = vis[vis["_pend"].map(bool)]
    con_pend = int(pl["pendientes"].fillna("[]").map(lambda s: bool([p for p in json.loads(s) if p != "carga_real"])).sum())
    U.kpi_fila([{"label": "Vuelos", "value": f"{len(pl):,}"},
                {"label": "Pasajeros a bordo", "value": U.num(pd.to_numeric(pl["pax_bordo"], errors="coerce").sum())},
                {"label": "Chárter", "value": f"{int((pl['tipo_vuelo'] == 'C').sum())}"},
                {"label": "Filas con celdas pendientes", "value": f"{con_pend}", "tono": "alerta" if con_pend else "bien",
                 "nota": "Dato manual pendiente" if con_pend else "Listo para Aerocivil"},
                {"label": "Sin ficha (pax sin depurar)", "value": f"{int(((pl['fuente'] == 'SOPORTES') & pl['ficha_id'].isna()).sum())}"}])
    _config_modelo_rapida(u, pl)

    _combustible_catalogo(u, desde, hasta)
    U.titulo("Vuelos del archivo (columnas A a AA)", "Regulares, adicionales y chárter, por fecha, matrícula y hora. Todas las celdas se pueden corregir "
                                                     "con doble clic. El NRO se asigna al descargar.")
    v = db.vista_plano(vis)
    v["PENDIENTES"] = vis["_pend"].map(lambda lst: ", ".join(R.PLANO_HEADERS[p] for p in lst) or None).values
    v["FUENTE"] = vis["fuente"].values
    v = a_numero(v, [R.PLANO_HEADERS[c] for c in R.PLANO_NUMERICAS])
    v = a_objeto(v, [R.PLANO_HEADERS[c] for c in R.PLANO_TEXTO] + ["PENDIENTES", "FUENTE"])
    cfg = {R.PLANO_HEADERS[c]: st.column_config.NumberColumn(("✍️ " if c in R.PLANO_SIEMPRE_EDITABLES else "") + R.PLANO_HEADERS[c])
           for c in R.PLANO_NUMERICAS}
    cfg.update({R.PLANO_HEADERS["tipo_vuelo"]: st.column_config.SelectboxColumn(options=["R", "A", "C"]),
                "PENDIENTES": st.column_config.TextColumn("⚠️ PENDIENTES"), "NRO": st.column_config.NumberColumn(format="%d")})
    mapa = {R.PLANO_HEADERS[c]: c for c in R.PLANO_CLAVES if c != "nro"}
    editor_auditado(v, key=f"pl_ed_{desde}_{hasta}", tabla="operaciones_plano", mapa=mapa, modulo="OPERACIONES", usuario=u,
                    column_config=cfg, height=460)
    if con_pend:
        with st.expander(f"🟨 Celdas vacías resaltadas ({con_pend} vuelos)", expanded=solo_pend):
            faltan = vis[vis["_pend"].map(bool)]
            mapa_v = db.vista_plano(faltan).drop(columns=["ID"])
            _tabla(U.resaltar(mapa_v, vacias_cols=list(mapa_v.columns)), hide_index=True, width="stretch", height=360)

    with st.expander("🔎 Ver los soportes de un vuelo (libro, manifiesto y recibo)"):
        etiquetas = {int(r.id): f"{r.fecha_local} · {r.matricula} · {r.hora_utc or '----'} UTC · {r.origen}-{r.destino} · {r.nro_vuelo or ''}"
                     for r in vis.itertuples()}
        if etiquetas:
            sel = st.selectbox("Vuelo", list(etiquetas), format_func=etiquetas.get, key="pl_vis")
            fila = vis[vis["id"] == sel].iloc[0]
            lv = fv = None
            if not R.es_vacio(fila.get("tramo_id")):
                r = db.consulta("SELECT d.ruta_archivo FROM tramos_vuelo t JOIN libros_vuelo l ON l.id=t.libro_id "
                                "JOIN documentos d ON d.id=l.documento_id WHERE t.id=?", (int(fila["tramo_id"]),))
                lv = r[0]["ruta_archivo"] if r else None
            if not R.es_vacio(fila.get("ficha_id")):
                r = db.consulta("SELECT d.ruta_archivo FROM fichas_vuelo f JOIN documentos d ON d.id=f.documento_id WHERE f.id=?",
                                (int(fila["ficha_id"]),))
                fv = r[0]["ruta_archivo"] if r else None
            mejor, del_dia = db.tiquete_para_vuelo(fila.to_dict())
            cb = mejor.get("ruta_archivo") if mejor else None
            c1, c2, c3 = st.columns(3)
            with c1:
                st.markdown("**Libro de vuelo**")
                visor(lv)
            with c2:
                st.markdown("**Manifiesto de vuelo**")
                visor(fv)
            with c3:
                st.markdown("**Recibo de combustible**")
                if len(del_dia) > 1:
                    opciones = {q["id"]: f"{q.get('estacion') or '???'} · {R.fmt_hora(q.get('hora_min')) or '--:--'} · recibo {q.get('recibo')} · "
                                         f"{R.a_float(q.get('galones'), 0):,.1f} gal" for q in del_dia}
                    ids = list(opciones)
                    elegido = st.selectbox(f"{len(del_dia)} tanqueos ese día", ids, index=ids.index(mejor["id"]) if mejor else 0,
                                           format_func=opciones.get, key=f"pl_tq_{sel}",
                                           help="Se propone el recibo del recibo anotado en el libro o de la estación de origen del vuelo.")
                    cb = next((q.get("ruta_archivo") for q in del_dia if q["id"] == elegido), cb)
                elif mejor is None and del_dia:
                    cb = del_dia[0].get("ruta_archivo")
                visor(cb)
            if R.texto(fila.get("notas")):
                st.caption("Notas del motor de reglas: " + fila["notas"])

    U.titulo("Descargar el archivo", "Formato de la hoja MES (27 columnas). Se descarga siempre: las celdas que falten salen en rojo para que usted las revise.")
    filas_exp = R.ordenar_plano(db._lista(vis.drop(columns=["_pend"])))
    if tipos or mats or solo_pend:
        st.caption(f"Se descargan los {len(filas_exp)} vuelos que está viendo (con los filtros de arriba).")
    faltan = int(vis["_pend"].map(bool).sum())
    if faltan:
        st.warning(f"{faltan} vuelo(s) tienen celdas vacías. Puede descargar así o completarlos antes de enviarlo a la Aerocivil.")
    p = db.params_dict()
    por_tipo = vis["tipo_vuelo"].value_counts()
    C.descarga_doble(lambda: X.excel_plano_aerocivil(filas_exp, p),
                     C.portada("Archivo para la Aerocivil · MO-A3-013", "Operaciones", desde, hasta,
                               [("Vuelos", len(filas_exp), "num")] + [(R.TIPOS_VUELO[t], int(por_tipo.get(t, 0)), "num") for t in ("R", "A", "C")] +
                               [("Pasajeros a bordo", R.a_float(pd.to_numeric(vis["pax_bordo"], errors="coerce").sum()), "num"),
                                ("Combustible consumido (gal)", R.a_float(pd.to_numeric(vis["combustible_consumido"], errors="coerce").sum()), "gal"),
                                ("Vuelos con celdas vacías", faltan, "num")]),
                     f"Moon_Plano_Aerocivil_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "pl_dl")
    _plano_extras(u, desde, hasta, pl)


def _formato_plano(u):
    """Código, revisión, fecha y datos fijos del formato: los mantiene Operaciones."""
    p = db.params_dict()
    campos = [("plano_codigo_formato", "Código del formato"), ("plano_revision", "Revisión"), ("plano_fecha_formato", "Fecha de la revisión"),
              ("plano_sigla", "Sigla de la empresa (columna C)"), ("plano_tip", "TIP (columna A)")]
    with st.expander(f"🗂️ Datos del formato · {p.get('plano_codigo_formato') or 'sin código'} · {p.get('plano_revision') or ''} · {p.get('plano_fecha_formato') or ''}"):
        st.caption("Salen impresos arriba a la derecha del Excel. Cámbielos cuando la empresa actualice el formato. La fecha MMAAAA se llena sola con el mes de los vuelos.")
        cols = st.columns(3)
        nuevos = {k: cols[i % 3].text_input(et, p.get(k) or "", key=f"fmt_{k}", disabled=not C.puede_editar()) for i, (k, et) in enumerate(campos)}
        distintos = {k: v for k, v in nuevos.items() if R.texto(v) != R.texto(p.get(k))}
        if distintos:
            pulsado, motivo = guardar_con_clausula(u, "fmt_g", "Guardar datos del formato")
            if pulsado:
                errores = [m for k, v in distintos.items() for ok, m in [db.set_param(k, v, u, motivo, "OPERACIONES")] if not ok]
                flash("Datos del formato guardados.", errores)
                st.rerun()


def _combustible_catalogo(u, desde, hasta):
    """Vuelos regulares y adicionales cuyo combustible no es el FUEL del catálogo, con botón para restaurarlo."""
    dif = db.combustible_distinto_catalogo(desde, hasta)
    if not dif or not C.puede_editar():
        return
    with st.expander(f"⛽ {len(dif)} vuelo(s) con combustible distinto al del catálogo"):
        st.caption("Suele pasar cuando alguien escribió la celda a mano. Al restaurar, la celda toma el FUEL del catálogo y vuelve a llenarse sola. "
                   "Los chárter no aparecen aquí: siempre se escriben a mano.")
        v = pd.DataFrame([{"RESTAURAR": True, "FECHA": f["fecha_local"], "VUELO": f["nro_vuelo"], "MATRÍCULA": f["matricula"], "RUTA": f"{f['origen']}-{f['destino']}",
                           "TIPO": f["tipo_vuelo"], "COMBUSTIBLE ACTUAL": R.a_float(f["combustible_consumido"]), "FUEL DEL CATÁLOGO": f["fuel_catalogo"]} for f in dif])
        ed = C._editor(v, key=f"fuel_{desde}_{hasta}_{len(dif)}", hide_index=True, width="stretch", disabled=[c for c in v.columns if c != "RESTAURAR"])
        ids = [f["id"] for f, si in zip(dif, ed["RESTAURAR"]) if si]
        pulsado, motivo = guardar_con_clausula(u, "fuel_g", f"Restaurar el combustible de {len(ids)} vuelo(s)", extra_ok=bool(ids))
        if pulsado:
            n, errores = db.restaurar_combustible(ids, desde, hasta, u, motivo)
            flash(f"{n} vuelo(s) con el combustible del catálogo." if n else "", errores)
            st.rerun()


def _plano_extras(u, desde, hasta, pl):
    """Agregar un vuelo a mano, rutas chárter frecuentes e importar una plantilla anterior."""
    with st.expander("➕ Agregar vuelo manual (contingencia sin libro de vuelo)"):
        c1, c2, c3, c4 = st.columns(4)
        datos = {"fecha_local": c1.date_input("Fecha (hora Colombia)", db.hoy(), key="plm_f", format="DD/MM/YYYY"),
                 "hora_local": c2.text_input("Hora salida local (HH:MM)", key="plm_h"),
                 "matricula": c3.text_input("Matrícula", key="plm_m"), "nro_vuelo": c4.text_input("Nro vuelo", key="plm_n"),
                 "origen": c1.text_input("Origen", key="plm_o"), "destino": c2.text_input("Destino", key="plm_d"),
                 "pax_bordo": c3.text_input("Pasajeros a bordo", key="plm_p"), "horas_bloque": c4.text_input("Horas bloque (H:MM)", key="plm_hb"),
                 "horas_vuelo": c1.text_input("Horas vuelo (H:MM)", key="plm_hv"), "tipo_vuelo": c2.selectbox("Tipo", ["", "R", "A", "C"], key="plm_t"),
                 "carga_bordo": c3.text_input("Carga a bordo (kg)", key="plm_cb"), "carga_real": c4.text_input("Carga real (kg)", key="plm_cr")}
        modelo = db.modelo_de_matricula(datos["matricula"]) or {}
        nro, charter = R.normalizar_nro_vuelo(datos["nro_vuelo"], datos["matricula"])
        ruta = db.rutas_dict().get(nro) if nro else None
        datos.update({"tip": db.get_param("plano_tip", "TE"), "sigla": db.get_param("plano_sigla", "3CA"),
                      "tipo_equipo": modelo.get("codigo"), "sillas_ofrecidas": modelo.get("sillas_ofrecidas"),
                      "carga_ofrecida": modelo.get("carga_ofrecida_kg"), "tipo_trafico": modelo.get("tipo_trafico_default"),
                      "uso_aeronave": modelo.get("uso_aeronave_default"), "tipo_combustible": modelo.get("tipo_combustible_default"),
                      "metodo_medicion": modelo.get("metodo_medicion_default"), "correo_bordo": 0, "pax_transito": 0, "carga_transito": 0,
                      "nro_vuelo": nro, "tipo_vuelo": datos["tipo_vuelo"] or ("C" if charter else (ruta or {}).get("tipo_vuelo")),
                      "origen": datos["origen"] or (ruta or {}).get("origen"), "destino": datos["destino"] or (ruta or {}).get("destino"),
                      "combustible_consumido": (ruta or {}).get("combustible_estandar") if not charter else None})
        pulsado, _ = guardar_con_clausula(u, "plm", "Agregar vuelo al plano", motivo=False)
        if pulsado:
            ok, msg = db.crear_fila_plano_manual(datos, u)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
    with st.expander("⛽ Guardar ruta chárter frecuente (combustible estándar)"):
        st.caption("Para rutas chárter repetitivas: si el manifiesto no trae combustible básico, se usa este valor.")
        c1, c2, c3, c4 = st.columns(4)
        o, dd = c1.text_input("Origen", key="rc_o"), c2.text_input("Destino", key="rc_d")
        g = c3.text_input("Galones estándar", key="rc_g")
        mods = [""] + db.df_modelos()["codigo"].tolist()
        m = c4.selectbox("Modelo (opcional)", mods, key="rc_m")
        pulsado, motivo = guardar_con_clausula(u, "rc", "Guardar ruta chárter")
        if pulsado:
            ok, msg = db.guardar_ruta_charter(o, dd, g, m or None, u, motivo)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
        rc = db.df_rutas_charter()
        if not rc.empty:
            _tabla(rc[["origen", "destino", "modelo_codigo", "combustible_galones", "fecha_actualizacion"]], hide_index=True, width="stretch")
    with st.expander("📥 Importar histórico desde plantilla MO-A3-013 (hoja MES)"):
        st.caption("Carga los vuelos ya digitados en la plantilla Excel. No se duplican filas existentes.")
        archivo = st.file_uploader("Plantilla .xlsx", type=["xlsx"], key="pl_imp")
        local = db.buscar_plantilla_xlsx()
        if local and not archivo:
            st.caption(f"También se puede usar el archivo del servidor: {local.name}")
        pulsado, _ = guardar_con_clausula(u, "pl_imp_g", "Importar histórico", motivo=False, extra_ok=bool(archivo or local))
        if pulsado:
            fuente = archivo.getvalue() if archivo else local
            try:
                with st.spinner("Importando…"):
                    r = db.importar_mes_plano(fuente, u)
                flash(r["mensaje"])
            except Exception as exc:
                flash("", [f"No se pudo importar la plantilla: {exc}"])
            st.rerun()


def tab_fichas(u):
    """Manifiestos de vuelo guardados: pasajeros y carga, editables y con descarga."""
    desde, hasta = rango_fechas("fi_rg")
    fichas = db.df_fichas(desde, hasta)
    if fichas.empty:
        U.vacio("🧾", "Sin manifiestos en el periodo", "Se cargan en «Subir documentos de vuelo».")
        return
    v = db.vista_fichas(fichas)
    v["PAX A BORDO (cálculo)"] = [R.pax_a_bordo(r["PAX TOTAL"], r["TRIPADIS"], r["BEBÉS"], r["PAX TRÁNSITO"])[0] for _, r in v.iterrows()]
    U.kpi_fila([{"label": "Manifiestos", "value": f"{len(v)}"}, {"label": "Pax totales", "value": U.num(v["PAX TOTAL"].sum())},
                {"label": "Tripadis", "value": U.num(v["TRIPADIS"].sum())}, {"label": "Bebés", "value": U.num(v["BEBÉS"].sum())},
                {"label": "Tránsitos", "value": U.num(v["PAX TRÁNSITO"].sum())}])
    v = a_objeto(v, ["MATRICULA", "VUELO", "ORIGEN", "DESTINO", "HORA", "PILOTO", "OBSERVACIONES", "SOPORTE"])
    editor_auditado(v, key="fi_ed", tabla="fichas_vuelo", modulo="OPERACIONES", usuario=u,
                    mapa={"FECHA": "fecha", "MATRICULA": "matricula", "VUELO": "numero_vuelo", "ORIGEN": "origen", "DESTINO": "destino",
                          "HORA": "hora_min", "PAX TOTAL": "pax_total", "TRIPADIS": "tripadis", "BEBÉS": "bebes",
                          "PAX TRÁNSITO": "pax_transito", "CARGA A BORDO (KG)": "carga_a_bordo_kg", "CARGA TRÁNSITO (KG)": "carga_transito_kg",
                          "COMB. BÁSICO (LBS)": "combustible_basico_lbs", "PILOTO": "piloto_nombre", "OBSERVACIONES": "observaciones"})
    st.caption("Al corregir un manifiesto, el archivo de la Aerocivil de ese día se actualiza solo.")
    C.descargar("⬇️ Descargar manifiestos (Excel)", lambda: X.libro({"Manifiestos": v.drop(columns=["ID"])}, C.portada(
        "Manifiestos de vuelo", "Operaciones", desde, hasta, [("Manifiestos", len(v), "num"), ("Pasajeros", R.a_float(v["PAX TOTAL"].sum()), "num")])),
        f"Moon_Manifiestos_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "fi_dl")
    with st.expander("🔎 Ver el soporte de un manifiesto"):
        etiquetas = {int(r.id): f"{r.fecha} · {r.matricula} · {r.origen}-{r.destino}" for r in fichas.itertuples()}
        sel = st.selectbox("Ficha", list(etiquetas), format_func=etiquetas.get, key="fi_vis")
        visor(fichas.loc[fichas["id"] == sel, "ruta_archivo"].iloc[0])
