# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Bolsa de combustible (mod_bolsa.py)

Para qué sirve: cuánto dinero queda con cada proveedor de combustible o cuánto se le debe. Las recargas se registran aquí y cada
recibo guardado se descuenta solo. La pestaña «Anticipos» es la misma tabla de 13 columnas del Excel CONTROL ANTICIPO.

Cada fila de esa tabla puede juntar dos datos: un pago (tabla bolsa_combustible_movimientos) y un recibo (combustible_tiquetes).
El cálculo del saldo está en rules_v6.filas_anticipo().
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
import rules_engine as R
import rules_v6 as R6
import ui_comun as C
import ui_styles as U
from ui_comun import _editor, flash, guardar_con_clausula, ss

COLOR_ESTADO = {"VERDE": "🟢", "AMARILLO": "🟡", "ROJO": "🔴", "SIN BOLSA": "⚪"}
# Columna de la tabla → (qué registro se corrige, campo)
CELDAS = {"FECHA PAGO": ("mov", "fecha"), "VALOR": ("mov", "valor"), "FACTURA": ("recibo", "numero_factura"), "RECIBO": ("recibo", "recibo"),
          "FECHA DE CONSUMO": ("recibo", "fecha_consumo"), "MATRICULA": ("recibo", "matricula"), "PRODUCTO": ("recibo", "producto"),
          "CONSUMO": ("recibo", "galones"), "VALOR UNIT": ("recibo", "valor_unit"), "VALOR TOTAL": ("recibo", "valor_total"), "IVA": ("recibo", "iva_valor"),
          "VALOR SIN IVA": ("recibo", "valor_sin_iva"), "OBSERVACION": ("recibo", "observacion")}


def modulo_bolsa(u):
    """Pantalla de la bolsa. La edita quien tenga permiso en Bolsa o en Contabilidad."""
    U.encabezado("bolsa")
    contexto = "contabilidad" if not db.puede(u, "bolsa", R.EDITAR) and db.puede(u, "contabilidad", R.EDITAR) else "bolsa"
    with C.permiso(contexto):
        t1, t2, t3, t4, t5 = st.tabs(["📊 Saldos", "📒 Anticipos", "➕ Recargas y ajustes", "📦 Consolidados guardados", "🏢 Proveedores y límites"])
        with t1:
            _saldos()
        with t2:
            _anticipos(u)
        with t3:
            _recargas(u)
        with t4:
            _consolidados(u)
        with t5:
            C.editor_gestion(db.df_gestion("proveedores_combustible"), tabla="proveedores_combustible", key="bol_prov", usuario=u, modulo="CONTABILIDAD",
                             columnas=[("PROVEEDOR", "nombre", "texto"), ("NIT", "nit", "texto"),
                                       ("LÍMITE DE ALERTA (COP)", "limite_pesos", "real", None, "Amarillo cuando el saldo baje de este valor"),
                                       ("LÍMITE (DÍAS DE COBERTURA)", "limite_dias", "real", None, "Amarillo cuando alcance para menos días"),
                                       ("BOLSA DESDE", "bolsa_desde", "fecha", None, "Desde esta fecha se descuentan los recibos"), ("NOTAS", "notas", "texto")])


def _saldos():
    """Tarjetas con el saldo de cada proveedor y gráfico de lo ingresado y consumido por mes."""
    bolsas = DV.bolsas()
    if not bolsas:
        U.vacio("⛽", "Sin proveedores", "Agregue el proveedor en «Proveedores y límites».")
        return
    U.kpi_fila([{"label": f"{COLOR_ESTADO.get(b['estado'], '')} {b['proveedor']}", "value": U.cop(b["saldo"]),
                 "tono": {"ROJO": "mal", "AMARILLO": "alerta", "VERDE": "bien"}.get(b["estado"], ""),
                 "nota": f"Alcanza para {b['dias']:.0f} día(s)" if b["dias"] is not None and b["saldo"] > 0 else
                 "Se le debe al proveedor" if b["estado"] == "ROJO" else "Sin recargas registradas" if b["estado"] == "SIN BOLSA" else None} for b in bolsas])
    U.kpi_fila([{"label": "Consumo de hoy", "value": U.cop(sum(b["hoy"] for b in bolsas))}, {"label": "Consumo del mes", "value": U.cop(sum(b["mes"] for b in bolsas))},
                {"label": "Recibos sin precio", "value": f"{sum(b['sin_valor'] for b in bolsas)}", "nota": "No descuentan hasta tener valor",
                 "tono": "alerta" if any(b["sin_valor"] for b in bolsas) else "bien"}])
    m = pd.DataFrame([{"MES": f"{x['fecha']:%Y-%m}", "PROVEEDOR": b["proveedor"], "TIPO": x["tipo"], "VALOR": abs(x["valor"])}
                      for b in bolsas for x in b["movimientos"] if x["fecha"]])
    g1, g2 = st.columns(2)
    with g1:
        fig = None
        if not m.empty:
            g = m[m["TIPO"].isin(["RECARGA", "CONSUMO"])].groupby(["MES", "TIPO"], as_index=False)["VALOR"].sum()
            meses = sorted(g["MES"].unique())[-12:]
            fig = go.Figure()
            for t, nombre, color in (("RECARGA", "Ingresado", U.PALETA[0]), ("CONSUMO", "Consumido", U.PALETA[1])):
                h = g[(g["TIPO"] == t) & g["MES"].isin(meses)]
                fig.add_bar(x=h["MES"], y=h["VALOR"], name=nombre, marker_color=color)
            fig.update_layout(barmode="group", title="Ingresado y consumido por mes")
            fig.update_xaxes(type="category", tickvals=meses, ticktext=[f"{R.MESES_ES[int(m[5:])][:3]} {m[:4]}" for m in meses])
            fig = U.estilo(fig)
        U.mostrar(fig, "Aparece cuando haya recargas o recibos.", key="bol_g_mes")
    with g2:
        fig = go.Figure()
        for i, b in enumerate(bolsas):
            d = pd.DataFrame([{"F": x["fecha"], "S": x["saldo"]} for x in b["movimientos"] if x["fecha"]])
            if not d.empty:
                d = d.groupby("F", as_index=False).last().tail(180)
                fig.add_scatter(x=d["F"], y=d["S"], mode="lines", name=b["proveedor"], line=dict(color=U.PALETA[i % len(U.PALETA)], width=2, shape="hv"))
        fig.update_layout(title="Saldo de cada proveedor")
        U.mostrar(U.estilo(fig) if fig.data else None, "Aparece cuando haya recargas.", key="bol_g_saldo")


# ============================================================
# Anticipos: tabla de 13 columnas
# ============================================================
def _anticipos(u):
    """Totales, tabla editable de 13 columnas, Excel y guardar consolidado."""
    provs = DV.proveedores()
    if not provs:
        st.info("Primero cree el proveedor en «Proveedores y límites».")
        return
    desde, hasta = C.rango_fechas("bol_rg")
    c1, c2 = st.columns([1.6, 1], vertical_alignment="bottom")
    elegidos = c1.multiselect("Proveedores", provs, default=provs, key="bol_provs", placeholder="Elija uno o varios")
    destino = c2.toggle("Llenar RUTA con el destino del vuelo", key="bol_dest", help="Apagado: RUTA es el aeropuerto donde se tanqueó.")
    if not elegidos:
        st.caption("Elija al menos un proveedor.")
        return
    tablas = DC.anticipos(elegidos, desde, hasta, destino)
    t = DC.totales_anticipos(tablas)
    U.kpi_fila([{"label": "Saldo inicial", "value": U.cop(t["saldo_inicial"])}, {"label": "Ingresado", "value": U.cop(t["ingresado"]), "tono": "bien", "nota": "Pagado a proveedores"},
                {"label": "Consumido", "value": U.cop(t["consumido"])}, {"label": "Saldo final", "value": U.cop(t["saldo_final"]), "tono": "mal" if t["saldo_final"] < 0 else "oro",
                                                                        "nota": "Se debe al proveedor" if t["saldo_final"] < 0 else None}])
    if t["sin_valor"]:
        st.info(f"{t['sin_valor']} recibo(s) sin precio: no descuentan hasta tener valor.")
    prov = st.segmented_control("Proveedor en la tabla", elegidos, default=elegidos[0], key="bol_ver", required=True) if len(elegidos) > 1 else elegidos[0]
    prov = prov if prov in tablas else next(iter(tablas), None)
    if prov:
        _tabla_anticipos(u, prov, tablas[prov], destino)
    U.titulo("Descargar Excel")
    junto = st.toggle("Todos los proveedores en una sola hoja", key="bol_junto") if len(tablas) > 1 else False
    port = C.portada("Control de anticipos de combustible", "Contabilidad", desde, hasta,
                     [("Saldo inicial", t["saldo_inicial"], "cop"), ("Dinero ingresado", t["ingresado"], "cop"), ("Ajustes", t["ajustes"], "cop"),
                      ("Consumido", t["consumido"], "cop"), ("Saldo final", t["saldo_final"], "cop")],
                     [("Proveedores", ", ".join(tablas)), ("Columna RUTA", "Destino del vuelo" if destino else "Aeropuerto donde se tanqueó")])
    c1, c2 = st.columns(2)
    C.descargar("⬇️ Descargar anticipos (Excel)", lambda: X.excel_anticipos(tablas, port, junto), f"Moon_Anticipos_Combustible_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx",
                "bol_dl", "primary", donde=c1)
    if C.puede_editar() and c2.button("📦 Guardar este consolidado", key="bol_cons", width="stretch", help="Queda en «Consolidados guardados» y no cambia aunque se corrijan recibos"):
        ok, msg = DC.guardar_consolidado(tablas, desde, hasta, u)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()


def _tabla_anticipos(u, prov, t, destino):
    """Tabla editable: cada celda corrige el pago o el recibo de esa fila."""
    if not t["filas"]:
        st.caption(f"Sin movimientos de {prov} en el periodo.")
        return
    ruta = {"RUTA": ("recibo", "destino" if destino else "estacion")}
    celdas = {**CELDAS, **ruta}
    rec = {r["id"]: r for r in db.consulta("SELECT id, iva_valor, valor_sin_iva FROM combustible_tiquetes WHERE proveedor=? AND eliminado=0", (prov,))}
    df = pd.DataFrame(t["filas"])
    df["IVA"] = [R.a_float((rec.get(i) or {}).get("iva_valor")) for i in df["_recibo_id"]]
    df["VALOR SIN IVA"] = [R.a_float((rec.get(i) or {}).get("valor_sin_iva")) for i in df["_recibo_id"]]
    df = C.a_numero(df, ["VALOR", "CONSUMO", "VALOR UNIT", "VALOR TOTAL", "SALDO", "IVA", "VALOR SIN IVA"])
    df = C.a_objeto(df, ["FACTURA", "RECIBO", "MATRICULA", "PRODUCTO", "RUTA", "OBSERVACION", "FECHA PAGO", "FECHA DE CONSUMO"])
    df.insert(0, "ID", range(1, len(df) + 1))
    vista = C.filtro_tabla(df, "bol_t")
    if vista.empty:
        return
    borra = C.PAP.puede_borrar(u, "combustible_tiquetes")
    vista = C._con_marca(vista, "bol_t", borra)
    orden = ([C.MARCA] if borra else []) + R6.COLUMNAS_ANTICIPO + ["IVA", "VALOR SIN IVA"]
    k = f"bol_ed_{ss.get('bol_v', 0)}_{prov}_{C._huella_filas(vista)}_{int(destino)}"
    pesos, fecha = st.column_config.NumberColumn(format="localized", width="small"), st.column_config.DateColumn(format="DD/MM/YYYY", width="small")
    corta = st.column_config.TextColumn(width="small")
    _editor(vista, key=k, hide_index=True, width="stretch", height=430, column_order=orden,
            disabled=["ID", "SALDO"] if C.puede_editar() else [c for c in vista.columns if c != C.MARCA],
            column_config={"VALOR": pesos, "VALOR UNIT": pesos, "VALOR TOTAL": pesos, "SALDO": pesos, "IVA": pesos, "VALOR SIN IVA": pesos, "FECHA PAGO": fecha,
                           "FECHA DE CONSUMO": fecha, "FACTURA": corta, "RECIBO": corta, "MATRICULA": corta, "RUTA": corta, "CONSUMO": st.column_config.NumberColumn("CONSUMO (gal)", format="%.1f"),
                           "PRODUCTO": st.column_config.SelectboxColumn(options=sorted({*R.PRODUCTOS, *[x for x in df["PRODUCTO"].dropna()]})),
                           C.MARCA: st.column_config.CheckboxColumn(C.MARCA, width="small")})
    st.caption("✏️ Doble clic para corregir. FECHA PAGO y VALOR corrigen la recarga; las demás, el recibo. El saldo se recalcula solo.")
    editadas = (ss.get(k) or {}).get("edited_rows") or {}
    _guardar_anticipos(u, vista, k, editadas, celdas)
    marcadas = [int(i) - 1 for i in C._marcadas(vista, editadas)]
    if marcadas:
        fin = lambda: (ss.update(bol_v=ss.get("bol_v", 0) + 1), ss.pop("bol_t_todas", None))
        recibos = [t["filas"][i]["_recibo_id"] for i in marcadas if t["filas"][i]["_recibo_id"]]
        pagos = [t["filas"][i]["_mov_id"] for i in marcadas if t["filas"][i]["_mov_id"]]
        que = st.pills("¿Qué quiere borrar de las filas marcadas?", [x for x, y in (("Los recibos", recibos), ("Los pagos (recargas)", pagos)) if y],
                       default="Los recibos" if recibos else "Los pagos (recargas)", key="bol_que")
        if que == "Los recibos":
            st.caption("El recibo sale también de Contabilidad.")
            C.borrar_marcadas("combustible_tiquetes", recibos, u, "CONTABILIDAD", "bol_del_r", fin)
        elif que:
            C.borrar_marcadas("bolsa_combustible_movimientos", pagos, u, "CONTABILIDAD", "bol_del_m", fin)


def _guardar_anticipos(u, vista, k, editadas, celdas):
    """Reparte los cambios de la tabla entre recibos y recargas y los guarda con un solo motivo."""
    recibos, pagos, sin_dato = {}, {}, []
    for i, cols in editadas.items():
        fila = vista.iloc[int(i)]
        for col, val in cols.items():
            if col not in celdas:
                continue
            que, campo = celdas[col]
            rid = fila["_recibo_id"] if que == "recibo" else fila["_mov_id"]
            if R.es_vacio(rid):
                sin_dato.append(f"Fila {fila['ID']}, {col}: en esa fila no hay " + ("un recibo." if que == "recibo" else "un pago: regístrelo en «Recargas y ajustes»."))
                continue
            (recibos if que == "recibo" else pagos).setdefault(int(rid), {})[campo] = val
    for e in sin_dato:
        st.warning(e)
    if not recibos and not pagos:
        return
    for rid, c in recibos.items():                    # total − IVA = sin IVA, para no digitarlo dos veces
        if {"iva_valor", "valor_total"} & set(c) and "valor_sin_iva" not in c:
            f = vista[vista["_recibo_id"] == rid].iloc[0]
            total, iva = R.a_float(c.get("valor_total", f["VALOR TOTAL"])), R.a_float(c.get("iva_valor", f["IVA"]))
            c["valor_sin_iva"] = None if total is None or iva is None else total - iva
    with st.container(border=True):
        pulsado, motivo = guardar_con_clausula(u, f"{k}_g", f"💾 Guardar cambios en {len(recibos) + len(pagos)} registro(s)")
    if pulsado:
        errores, n = [], 0
        for rid, c in recibos.items():
            ok, msg, _ = db.actualizar_registro("combustible_tiquetes", rid, c, u, motivo, "CONTABILIDAD")
            n, errores = n + (1 if ok else 0), errores + ([] if ok else [msg])
        if pagos:
            ok, msg, err = db.guardar_gestion("bolsa_combustible_movimientos", [], pagos, [], u, motivo, "CONTABILIDAD")
            n, errores = n + (len(pagos) if ok else 0), errores + ([] if ok else [msg, *err])
        ss["bol_v"] = ss.get("bol_v", 0) + 1
        flash(f"{n} registro(s) actualizados. El saldo se recalculó." if n else "", errores)
        st.rerun()


# ============================================================
# Recargas y consolidados
# ============================================================
def _recargas(u):
    """Dinero que se paga al proveedor (recarga) y correcciones de la bolsa (ajuste)."""
    provs = DV.proveedores()
    if not provs:
        st.info("Primero cree el proveedor en «Proveedores y límites».")
        return
    if C.puede_editar():
        with st.form("bol_recarga", border=True, clear_on_submit=True):
            st.markdown("**Registrar un pago al proveedor**")
            a, b, c, d = st.columns(4)
            prov = a.selectbox("Proveedor", provs)
            fecha = b.date_input("Fecha del pago", db.hoy(), format="DD/MM/YYYY")
            valor = c.number_input("Valor (COP)", min_value=0.0, step=100000.0, format="%.0f")
            soporte = d.text_input("Comprobante")
            nota = st.text_input("Nota (opcional)")
            if st.form_submit_button("Guardar recarga", type="primary"):
                ok, msg, err = db.guardar_gestion("bolsa_combustible_movimientos", [{"proveedor": prov, "fecha": fecha, "tipo": "RECARGA", "valor": valor or None,
                                                                                     "soporte": soporte, "nota": nota}], {}, [], u, "Recarga registrada", "CONTABILIDAD")
                flash("Recarga guardada." if ok else "", [] if ok else [msg, *err])
                st.rerun()
    U.titulo("Historial de recargas y ajustes", "Un ajuste corrige la bolsa (negativo si resta) y necesita una nota. También sirve para el saldo con que arranca.")
    desde, hasta = C.rango_fechas("bol_mov_rg", defecto="Año")
    C.editor_gestion(db.df_gestion("bolsa_combustible_movimientos", "fecha BETWEEN ? AND ?", (desde.isoformat(), hasta.isoformat())),
                     tabla="bolsa_combustible_movimientos", key="bol_mov", usuario=u, modulo="CONTABILIDAD",
                     columnas=[("PROVEEDOR", "proveedor", "select", provs), ("FECHA", "fecha", "fecha"), ("TIPO", "tipo", "select", ["RECARGA", "AJUSTE"]),
                               ("VALOR (COP)", "valor", "real", None, "Recarga: positivo. Ajuste: negativo si resta."),
                               ("NOTA", "nota", "texto", None, "Obligatoria en los ajustes"), ("SOPORTE", "soporte", "texto", None, "Número de comprobante")])


def _consolidados(u):
    """Consolidados guardados (diarios, semanales, mensuales, anuales o de un rango): descargar o borrar."""
    st.caption("Cada consolidado es una foto del periodo: no cambia aunque después se corrijan recibos. Se guardan desde «Anticipos».")
    df = DC.consolidados_guardados()
    if df.empty:
        U.vacio("📦", "Aún no hay consolidados guardados", "En «Anticipos» elija el periodo y pulse «Guardar este consolidado».")
        return
    res = [json.loads(x or "{}") for x in df["resumen"]]
    dinero = st.column_config.NumberColumn(format="localized")
    C.tabla_borrable(pd.DataFrame({"ID": df["id"], "CONSOLIDADO": df["titulo"], "TIPO": df["periodo"], "PROVEEDORES": df["proveedores"], "MOVIMIENTOS": df["n_registros"],
                                   "INGRESADO": [r.get("ingresado") for r in res], "CONSUMIDO": [r.get("consumido") for r in res],
                                   "SALDO FINAL": [r.get("saldo_final") for r in res], "GUARDADO POR": df["creado_por_nombre"], "FECHA": df["fecha_creacion"]}),
                     tabla="bolsa_consolidados", key="bol_cs", usuario=u, modulo="CONTABILIDAD",
                     column_config={"INGRESADO": dinero, "CONSUMIDO": dinero, "SALDO FINAL": dinero})
    et = {int(r.id): f"{r.titulo} · {r.proveedores} · guardado {r.fecha_creacion[:16]}" for r in df.itertuples()}
    sel = st.selectbox("Volver a descargar", list(et), format_func=et.get, key="bol_cs_sel")

    def generar():
        tablas, r = DC.abrir_consolidado(sel)
        t = json.loads(r["resumen"])
        return X.excel_anticipos(tablas, C.X.Portada("Control de anticipos de combustible", "Contabilidad", usuario, R.parse_fecha(r["desde"]), R.parse_fecha(r["hasta"]),
                                                     [("Saldo inicial", t["saldo_inicial"], "cop"), ("Dinero ingresado", t["ingresado"], "cop"), ("Consumido", t["consumido"], "cop"),
                                                      ("Saldo final", t["saldo_final"], "cop")],
                                                     [("Proveedores", r["proveedores"]), ("Guardado por", f"{r['creado_por_nombre']} · {r['fecha_creacion']}"),
                                                      ("Integridad", "Verificada" if r["integro"] else "NO COINCIDE")]))
    usuario = C.usuario_actual()
    C.descargar("⬇️ Descargar este consolidado", generar, f"Moon_Consolidado_Combustible_{sel}.xlsx", "bol_cs_dl", "primary")
