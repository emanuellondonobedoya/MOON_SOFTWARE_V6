# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Cuentas por pagar (mod_cxp.py)

Para qué sirve: saber qué se debe, a quién, cuándo vence y qué se ha abonado, con semáforo. Las cuentas llegan de dos formas:
  * escritas a mano («➕ Nueva cuenta»), o
  * del reporte de Siigo («📥 Cargar reporte de Siigo»), que actualiza saldos sin tocar las escritas a mano.
Los días del semáforo los cambia Contabilidad en «⚙️ Semáforo». Los datos están en datos_contabilidad.py.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import database as db
import datos_contabilidad as DC
import datos_v5 as DV
import exports as X
import rules_engine as R
import rules_v5 as RV
import rules_v6 as R6
import ui_comun as C
import ui_styles as U
from ui_comun import _editor, _tabla, flash, guardar_con_clausula, ss

EMPRESAS = [e for e, _ in DV.EMPRESAS_CXP]


def modulo_cxp(u):
    """Entrada desde el menú, para quien tiene Cuentas por pagar pero no el resto de Contabilidad."""
    U.encabezado("cxp")
    render_cxp(u)


def render_cxp(u):
    """Contenido del submódulo (también se abre dentro de Contabilidad)."""
    C.requiere("cxp")
    with C.permiso("cxp"):
        t1, t2, t3, t4 = st.tabs(["📊 Tablero y pagos", "➕ Nueva cuenta", "📥 Cargar reporte de Siigo", "⚙️ Semáforo"])
        with t1:
            _tablero(u)
        with t2:
            _nueva(u)
        with t3:
            _cargar(u)
        with t4:
            _semaforo(u)


def _fmt(moneda):
    """Función para escribir dinero en pesos o en dólares."""
    return (lambda v: "—" if v is None else f"USD {v:,.2f}") if moneda == "USD" else U.cop


# ============================================================
# Tablero, abonos y pagos
# ============================================================
def _tablero(u):
    """Totales, recordatorios, gráficos y tabla de cuentas."""
    empresa = st.segmented_control("Empresa", EMPRESAS, default=EMPRESAS[0], key="cxp_tab_emp", required=True)
    df = DC.df_cxp(empresa)
    if df.empty:
        U.vacio("🧾", "Sin cuentas por pagar en esta empresa", "Escriba una en «Nueva cuenta» o cargue el reporte de Siigo.")
        return
    moneda = dict(DV.EMPRESAS_CXP)[empresa]
    fmt = _fmt(moneda)
    r = RV.resumen_cxp(db._lista(df), db.hoy())
    activas = df[~df["estado"].isin(["PAGADA", "NO PAGAR"])]
    activas = activas[[RV.grupo_cxp(x) == "FACTURA" for x in activas.to_dict("records")]] if not activas.empty else activas
    cuenta, valor = activas["semaforo"].value_counts(), activas.groupby("semaforo")["saldo"].sum()
    p = db.params_dict()
    U.kpi_fila([{"label": "Total por pagar", "value": fmt(r["total"]), "tono": "oro"}] + [
        {"label": f"{R6.ICONO_SEMAFORO[k]} {et}", "value": fmt(float(valor.get(k, 0))), "nota": f"{int(cuenta.get(k, 0))} cuenta(s)", "tono": tono if cuenta.get(k, 0) else ""}
        for k, et, tono in (("VENCIDA", "Vencidas", "mal"), ("ROJO", f"Vencen en {R.a_int(p.get('cxp_dias_rojo'), 5)} días o menos", "mal"),
                            ("AMARILLO", f"En {R.a_int(p.get('cxp_dias_amarillo'), 15)} días o menos", "alerta"), ("VERDE", "Con tiempo", "bien"))])
    U.kpi_fila([{"label": "Abonado", "value": fmt(float(df["abonado"].sum()))}, {"label": "Gastos de viaje y no pagar", "value": fmt(r["viajes"])},
                {"label": "Anticipos y saldos a favor", "value": fmt(r["anticipos"])}])
    _recordatorios(empresa, fmt)
    g1, g2 = st.columns(2)
    with g1:
        ant = pd.DataFrame({"TRAMO": list(r["antiguedad"]), "VALOR": list(r["antiguedad"].values())})
        fig = go.Figure(go.Bar(x=ant["TRAMO"], y=ant["VALOR"], marker_color=[U.PALETA[1], "#E07B39", "#D64545", "#8E2A2A"], text=[fmt(v) for v in ant["VALOR"]],
                               textposition="outside", cliponaxis=False))
        fig.update_layout(title="Hace cuánto venció lo vencido")
        U.mostrar(U.estilo(fig, 320) if r["vencido"] else None, "Nada vencido.", key="cxp_ant")
    with g2:
        sem = pd.DataFrame([{"SEMANA": f"{k:%d/%m}", "VALOR": v} for k, v in sorted(r["semanas"].items())][:10])
        fig = None
        if not sem.empty:
            fig = go.Figure(go.Bar(x=sem["SEMANA"], y=sem["VALOR"], marker_color=U.SERIE, text=[fmt(v) for v in sem["VALOR"]], textposition="outside", cliponaxis=False))
            fig.update_layout(title="Lo que vence cada semana (lunes)")
            fig = U.estilo(fig, 320)
        U.mostrar(fig, "Sin vencimientos futuros.", key="cxp_sem")
    _detalle(u, df, empresa, moneda, fmt, r)


def _recordatorios(empresa, fmt):
    """Lo que hay que mirar hoy: vencidas, en rojo o con recordatorio cumplido."""
    rec = [f for f in DC.recordatorios_cxp() if f["empresa"] == empresa]
    if not rec:
        return
    with st.expander(f"🔔 Para recordar hoy ({len(rec)})", expanded=True):
        for f in rec[:12]:
            cuando = "sin fecha" if f["dias"] is None else f"venció hace {-int(f['dias'])} día(s)" if f["dias"] < 0 else "vence hoy" if f["dias"] == 0 else f"vence en {int(f['dias'])} día(s)"
            st.markdown(f"{R6.ICONO_SEMAFORO[f['semaforo']]} **{f['proveedor'] or f['nit']}** · {f['documento'] or 's/n'} · {cuando} · debe **{fmt(f['saldo'])}**"
                        + (f" · 📌 {f['nota']}" if R.texto(f.get("nota")) else ""))
        if len(rec) > 12:
            st.caption(f"Y {len(rec) - 12} más en la tabla.")


def _detalle(u, df, empresa, moneda, fmt, r):
    """Tabla de cuentas con filtros, pagos, abonos, borrado y descargas."""
    U.titulo("Cuentas", "Marque las que va a pagar, abonar o cambiar. Las columnas con ✍️ se corrigen con doble clic.")
    c1, c2 = st.columns([1.4, 1])
    ver = c1.segmented_control("Ver", ["Por pagar", "Vencidas y en rojo", "Viajes, anticipos y no pagar", "Pagadas", "Todas"], default="Por pagar", key="cxp_tipo", required=True)
    por_fecha = c2.toggle("Filtrar por fecha de vencimiento", key="cxp_por_fecha")
    desde, hasta = C.rango_fechas("cxp_rg", futuro=1) if por_fecha else (None, None)
    v = df.copy()
    v["grupo"] = [RV.grupo_cxp(x) for x in v.to_dict("records")]
    abiertas = (v["estado"] != "PAGADA") & (v["estado"] != "NO PAGAR") & (v["grupo"] == "FACTURA")
    v = v[{"Por pagar": abiertas, "Vencidas y en rojo": abiertas & v["semaforo"].isin(["VENCIDA", "ROJO"]), "Pagadas": v["estado"] == "PAGADA",
           "Viajes, anticipos y no pagar": (v["estado"] != "PAGADA") & ((v["grupo"] != "FACTURA") | (v["estado"] == "NO PAGAR")), "Todas": v["id"] > 0}[ver]]
    if por_fecha:
        v = v[v["vencimiento"].fillna("").between(desde.isoformat(), hasta.isoformat())]
    tabla = pd.DataFrame({"ID": v["id"].astype(int), "SEMÁFORO": [f"{R6.ICONO_SEMAFORO[s]} {s}" for s in v["semaforo"]], "DÍAS": pd.to_numeric(v["dias"], errors="coerce"),
                          "PROVEEDOR": v["proveedor"], "NIT": v["nit"], "DOCUMENTO": v["documento"], "V/P/G/A": v["codigo"], "CONCEPTO": v["concepto"],
                          "VENCE": pd.to_datetime(v["vencimiento"], errors="coerce").dt.date, "VALOR": pd.to_numeric(v["valor_total"], errors="coerce"),
                          "ABONADO": pd.to_numeric(v["abonado"], errors="coerce"), "DEBE": pd.to_numeric(v["saldo"], errors="coerce"), "ESTADO": v["estado"],
                          "RECORDAR EL": pd.to_datetime(v["fecha_recordatorio"], errors="coerce").dt.date, "NOTA": v["nota"], "ORIGEN": v["origen"]})
    tabla = C.a_objeto(tabla, ["PROVEEDOR", "NIT", "DOCUMENTO", "V/P/G/A", "CONCEPTO", "NOTA", "VENCE", "RECORDAR EL"])
    tabla = C.filtro_tabla(tabla, "cxp_t")
    if tabla.empty:
        st.caption("Ninguna cuenta con ese filtro.")
        return
    todas = st.toggle(f"Marcar las {len(tabla)} que se ven", key="cxp_todas")
    vista = tabla.copy()
    vista.insert(0, "✔", bool(todas))
    editable = {"CONCEPTO": "concepto", "VENCE": "vencimiento", "RECORDAR EL": "fecha_recordatorio", "NOTA": "nota"} if C.puede_editar() else {}
    k = f"cxp_ed_{ss.get('cxp_v', 0)}_{C._huella_filas(vista)}"
    dinero = "localized" if moneda == "COP" else "%.2f"
    fecha = lambda et: st.column_config.DateColumn(et, format="DD/MM/YYYY")
    ed = _editor(vista, key=k, hide_index=True, width="stretch", height=420, disabled=[c for c in vista.columns if c != "✔" and c not in editable],
                 column_config={"ID": None, "✔": st.column_config.CheckboxColumn(width="small"), "DÍAS": st.column_config.NumberColumn(format="%d", width="small"),
                                "V/P/G/A": st.column_config.TextColumn(width="small", help="Tipo de Siigo: V vencida · P por vencer · G gasto de viaje · A anticipo o saldo a favor"),
                                "VALOR": st.column_config.NumberColumn(format=dinero), "ABONADO": st.column_config.NumberColumn(format=dinero),
                                "DEBE": st.column_config.NumberColumn(format=dinero), "VENCE": fecha("✍️ VENCE"), "RECORDAR EL": fecha("✍️ RECORDAR EL"),
                                "CONCEPTO": st.column_config.TextColumn("✍️ CONCEPTO"), "NOTA": st.column_config.TextColumn("✍️ NOTA")})
    sel = ed[ed["✔"]]
    _guardar_celdas(u, vista, k, editable)
    if C.puede_editar() and not sel.empty:
        _acciones(u, sel, fmt)
    ids = sel["ID"].astype(int).tolist()
    if ids and C.PAP.puede_borrar(u, "cxp_documentos"):
        with st.expander(f"🗑️ Borrar {len(ids)} cuenta(s)"):
            C.borrar_marcadas("cxp_documentos", ids, u, "CONTABILIDAD", "cxp_del", lambda: ss.update(cxp_v=ss.get("cxp_v", 0) + 1))
    _descargas(tabla, sel, empresa, fmt, r, desde, hasta, ver)


def _guardar_celdas(u, vista, k, editable):
    """Guarda las celdas corregidas en la tabla (concepto, vencimiento, recordatorio y nota)."""
    camb = {}
    for i, cols in ((ss.get(k) or {}).get("edited_rows") or {}).items():
        c = {editable[col]: val for col, val in cols.items() if col in editable}
        if c:
            camb[int(vista.iloc[int(i)]["ID"])] = c
    if camb:
        with st.container(border=True):
            pulsado, motivo = guardar_con_clausula(u, f"{k}_g", f"💾 Guardar cambios en {len(camb)} cuenta(s)")
            if pulsado:
                ok, msg, err = db.guardar_gestion("cxp_documentos", [], camb, [], u, motivo, "CONTABILIDAD")
                ss["cxp_v"] = ss.get("cxp_v", 0) + 1
                flash(msg if ok else "", [] if ok else [msg, *err])
                st.rerun()


def _acciones(u, sel, fmt):
    """Botones para las cuentas marcadas: abonar (una), pagar, no pagar o volver a pendiente."""
    ids = sel["ID"].astype(int).tolist()
    with st.container(border=True):
        st.markdown(f"**{len(sel)} cuenta(s) marcada(s) · deben {fmt(float(sel['DEBE'].sum()))}**")
        metodo = st.selectbox("Método de pago", DC.METODOS_PAGO, key="cxp_met")
        c1, c2, c3 = st.columns(3)

        def fin(ok, msg, err=()):
            ss["cxp_v"] = ss.get("cxp_v", 0) + 1
            flash(msg if ok else "", list(err) if ok else [msg, *err])
            st.rerun()
        if c1.button("✅ Marcar pagadas", type="primary", key="cxp_pag", width="stretch", help="Registra un abono por todo lo que falta"):
            n, err = DC.marcar_pagadas(ids, metodo, u)
            fin(bool(n), f"{n} cuenta(s) pagadas." if n else "No se marcó ninguna.", err)
        if c2.button("🚫 No pagar todavía", key="cxp_no", width="stretch", help="Por ejemplo, un gasto de viaje cuyo anticipo no está legalizado"):
            fin(*DC.cambiar_estado_cxp(ids, "NO PAGAR", u, "Marcada como no pagar"))
        if c3.button("↩️ Volver a pendiente", key="cxp_pen", width="stretch"):
            fin(*DC.cambiar_estado_cxp(ids, "PENDIENTE", u, "Vuelve a pendiente"))
        if len(ids) == 1:
            st.markdown("**Abonar a esta cuenta**")
            a, b, c = st.columns(3)
            valor = a.number_input("Valor del abono", min_value=0.0, step=1000.0, format="%.0f", key=f"cxp_ab_{ids[0]}")
            f = b.date_input("Fecha del abono", db.hoy(), max_value=db.hoy(), key=f"cxp_af_{ids[0]}", format="DD/MM/YYYY")
            nota = c.text_input("Nota (opcional)", key=f"cxp_an_{ids[0]}")
            if st.button("💵 Guardar abono", key=f"cxp_ag_{ids[0]}", disabled=not valor):
                fin(*DC.abonar(ids[0], valor, f, metodo, nota, u))
            ab = DC.abonos_de(ids[0])
            if not ab.empty:
                C.tabla_borrable(pd.DataFrame({"ID": ab["id"], "FECHA": ab["fecha"], "ABONO": ab["valor"], "MÉTODO": ab["metodo"], "NOTA": ab["nota"], "REGISTRÓ": ab["creado_por_nombre"]}),
                                 tabla="cxp_abonos", key=f"cxp_abs_{ids[0]}", usuario=u, modulo="CONTABILIDAD",
                                 column_config={"ABONO": st.column_config.NumberColumn(format="localized")})


def _descargas(tabla, sel, empresa, fmt, r, desde, hasta, ver):
    """Excel, PDF y archivo del banco."""
    hoja = tabla.drop(columns=["ID"])
    nombre = f"Moon_CxP_{empresa.replace(' ', '_')}_{db.hoy():%Y%m%d}"
    resumen = [("Total por pagar", r["total"]), ("Vencido", r["vencido"]), ("Por vencer en 7 días", r["por_vencer_7"]), ("Gastos de viaje y no pagar", r["viajes"]),
               ("Anticipos y saldos a favor", r["anticipos"])]
    port = C.portada("Cuentas por pagar", "Contabilidad", desde, hasta, [(k, v, "cop") for k, v in resumen], [("Empresa", empresa), ("Cuentas incluidas", ver)],
                     None if desde else f"Cuentas por pagar al {db.hoy():%d/%m/%Y}")
    d1, d2 = st.columns(2)
    C.descargar("⬇️ Descargar Excel", lambda: X.libro({"Cuentas por pagar": hoja}, port), f"{nombre}.xlsx", "cxp_xl", donde=d1)
    pdf = hoja[["SEMÁFORO", "PROVEEDOR", "NIT", "DOCUMENTO", "VENCE", "DÍAS", "VALOR", "ABONADO", "DEBE", "ESTADO"]].copy()
    pdf["SEMÁFORO"] = pdf["SEMÁFORO"].str.split(" ", n=1).str[-1]
    for c in ("VALOR", "ABONADO", "DEBE"):
        pdf[c] = pdf[c].map(fmt)
    pdf["DÍAS"] = pdf["DÍAS"].map(lambda x: "" if pd.isna(x) else str(int(x)))
    C.descargar("⬇️ Descargar PDF", lambda: X.pdf_tabla(f"Cuentas por pagar · {empresa}", f"{port.texto_titulo()} · descargado por {port.usuario.get('nombre')}",
                                                       [(k, fmt(v)) for k, v in resumen[:4]], pdf, {"VALOR", "ABONADO", "DEBE", "DÍAS"}), f"{nombre}.pdf", "cxp_pdf",
                mime="application/pdf", donde=d2)
    if not sel.empty:
        with st.expander("🏦 Archivo para el banco (cuentas marcadas)"):
            plantillas = db.get_param("bancos_plantillas", {}) or {}
            banco = st.selectbox("Banco", list(plantillas) or ["Bancolombia"], key="cxp_banco")
            filas = [{"nit": x["NIT"], "proveedor": x["PROVEEDOR"], "valor": x["DEBE"], "referencia": x["DOCUMENTO"]} for x in sel.to_dict("records")]
            st.info("Las columnas de cada banco son una propuesta: ajústelas al formato oficial en Gerencia → Configuración → Sistema antes de cargarlo.")
            pagos = pd.DataFrame([{"NIT": f["nit"], "PROVEEDOR": f["proveedor"], "VALOR (COP)": f["valor"], "REFERENCIA": f["referencia"]} for f in filas])
            pb = C.portada("Pagos para el banco", "Contabilidad", resumen=[("Pagos", len(filas), "num"), ("Total", float(sel["DEBE"].sum()), "cop")],
                           datos=[("Banco", banco), ("Empresa", empresa)], titulo=f"Pagos {banco} {db.hoy():%d/%m/%Y}")
            C.descarga_doble(lambda: X.plano_banco(filas, plantillas.get(banco, {})), pb, f"Moon_Pagos_{banco}_{db.hoy():%Y%m%d}.txt", "cxp_bancodl", "text/plain",
                             lambda: X.libro({"Pagos": pagos}, pb))


# ============================================================
# Registro a mano, reporte de Siigo y configuración
# ============================================================
def _nueva(u):
    """Formulario para una cuenta que no viene de Siigo."""
    if not C.puede_editar():
        C.aviso_solo_lectura()
        return
    with st.form("cxp_nueva", border=True, clear_on_submit=False):
        a, b, c = st.columns(3)
        empresa = a.selectbox("Empresa que paga", EMPRESAS)
        proveedor = b.text_input("Proveedor *")
        nit = c.text_input("NIT o cédula")
        documento = a.text_input("Número de factura o documento")
        tipo = b.selectbox("Tipo", ["FACTURA", "GASTO DE VIAJE", "ANTICIPO"], help="Los gastos de viaje y anticipos no suman al total por pagar")
        concepto = c.text_input("Concepto")
        f_fac = a.date_input("Fecha de la factura", db.hoy(), format="DD/MM/YYYY")
        vence = b.date_input("Vence el *", None, format="DD/MM/YYYY")
        recordar = c.date_input("Recordarme el (opcional)", None, format="DD/MM/YYYY")
        valor = a.number_input("Valor total *", min_value=0.0, step=1000.0, format="%.2f")
        abono = b.number_input("¿Ya abonó? (valor)", min_value=0.0, step=1000.0, format="%.2f")
        metodo = c.selectbox("Método del abono", DC.METODOS_PAGO)
        nota = st.text_input("Nota")
        enviar = st.form_submit_button("Guardar cuenta por pagar", type="primary")
    if enviar:
        ok, msg = DC.crear_cxp({"empresa": empresa, "moneda": dict(DV.EMPRESAS_CXP)[empresa], "proveedor": proveedor, "nit": nit, "documento": documento, "tipo": tipo,
                                "concepto": concepto, "fecha_factura": f_fac, "vencimiento": vence, "fecha_recordatorio": recordar, "valor_total": valor, "abono": abono,
                                "metodo": metodo, "nota": nota}, u)
        if ok:
            flash(msg)
            st.rerun()
        st.error(msg)


def _cargar(u):
    """Reporte de cuentas por pagar de Siigo: reconoce las columnas y actualiza saldos."""
    if not C.puede_editar():
        C.aviso_solo_lectura()
        return
    c1, c2 = st.columns([1.2, 1])
    empresa = c1.selectbox("Empresa", EMPRESAS, key="cxp_emp")
    archivo = c2.file_uploader("Reporte de Siigo (Excel o CSV)", type=["xlsx", "xls", "csv"], key="cxp_up")
    if archivo is None:
        st.caption("Suba el reporte tal como lo descarga de Siigo. Las cuentas que ya no vengan en el reporte se retiran; las escritas a mano no se tocan.")
        return
    try:
        datos, enc = DV.leer_cxp(archivo.name, archivo.getvalue())
    except Exception as exc:
        st.error(f"No se pudo leer el archivo: {exc}")
        return
    auto = RV.detectar_columnas_cxp(enc)
    st.caption("Revise qué columna corresponde a cada dato.")
    mapa = {}
    for c, (campo, etiqueta) in zip(st.columns(len(RV.CAMPOS_CXP)), RV.CAMPOS_CXP.items()):
        opciones = ["—"] + enc
        mapa[campo] = c.selectbox(etiqueta, opciones, index=opciones.index(auto[campo]) if campo in auto else 0, key=f"cxp_map_{campo}")
    mapa = {k: v for k, v in mapa.items() if v != "—"}
    _tabla(datos.head(8), hide_index=True, width="stretch")
    faltan = [k for k in ("proveedor", "saldo") if k not in mapa]
    if faltan:
        st.warning("Falta indicar la columna de: " + ", ".join(RV.CAMPOS_CXP[f] for f in faltan))
    pulsado, motivo = guardar_con_clausula(u, "cxp_imp", f"Cargar {len(datos)} filas en {empresa}", extra_ok=not faltan)
    if pulsado:
        ok, msg = DV.importar_cxp(datos, mapa, empresa, dict(DV.EMPRESAS_CXP)[empresa], archivo.name, u, motivo)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()


def _semaforo(u):
    """Días que definen el rojo y el amarillo."""
    p = db.params_dict()
    st.markdown("⚫ **Vencida**: ya pasó la fecha · 🔴 **Rojo**: quedan muy pocos días · 🟡 **Amarillo**: se acerca · 🟢 **Verde**: con tiempo")
    a, b = st.columns(2)
    rojo = a.number_input("🔴 Rojo cuando falten estos días o menos", 0, 90, int(R.a_int(p.get("cxp_dias_rojo"), 5)), key="cxp_dr", disabled=not C.puede_editar())
    ama = b.number_input("🟡 Amarillo cuando falten estos días o menos", 0, 180, int(R.a_int(p.get("cxp_dias_amarillo"), 15)), key="cxp_da", disabled=not C.puede_editar())
    if ama < rojo:
        st.error("El amarillo debe ser igual o mayor que el rojo.")
    elif (rojo, ama) != (R.a_int(p.get("cxp_dias_rojo"), 5), R.a_int(p.get("cxp_dias_amarillo"), 15)):
        pulsado, motivo = guardar_con_clausula(u, "cxp_sem_g", "Guardar los días del semáforo")
        if pulsado:
            db.set_param("cxp_dias_rojo", rojo, u, motivo, "CONTABILIDAD")
            db.set_param("cxp_dias_amarillo", ama, u, motivo, "CONTABILIDAD")
            flash("Semáforo actualizado.")
            st.rerun()
