# -*- coding: utf-8 -*-
"""
Moon Aerolínea · IVA y facturas de combustible (mod_iva.py)

Para qué sirve: el IVA del combustible no es un porcentaje fijo (la base no es visible): llega certificado en la factura electrónica.
Aquí se carga la factura, el IVA se reparte entre sus recibos según los galones y sale el plano contable por recibo.
El destino del vuelo decide si ese IVA es descontable o es mayor valor del gasto (tabla «Tratamiento por destino»).
Es una sección de Contabilidad: la abre mod_contabilidad.py.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import database as db
import datos_v5 as DV
import exports as X
import rules_engine as R
import rules_v5 as RV
import ui_comun as C
import ui_gestion as G
import ui_styles as U
from ui_comun import _editor, _tabla, flash, guardar_con_clausula


def render_iva(u):
    """Pantalla con cuatro pestañas: plano por recibo, factura electrónica, conciliación de la factura y tratamiento por destino."""
    t1, t2, t3, t4 = st.tabs(["📋 Plano por recibo", "📥 Cargar factura electrónica", "🔁 Comparar facturación del proveedor", "⚙️ Tratamiento por destino"])
    with t1:
        _plano(u)
    with t2:
        _factura(u)
    with t3:
        G.render_facturas(u)
    with t4:
        _tratamiento(u)


def _plano(u):
    """Recibo, ruta, galones, valor, IVA y cuenta contable de cada recibo, con descarga."""
    desde, hasta = C.rango_fechas("iva_rg")
    provs = DV.proveedores()
    elegidos = st.multiselect("Proveedores", provs, key="iva_prov", placeholder="Todos")
    df = DV.plano_combustible(desde, hasta)
    if elegidos:
        df = df[df["PROVEEDOR"].isin(elegidos)]
    if df.empty:
        U.vacio("📋", "Sin recibos en el periodo", "Aparecen al guardar recibos de combustible.")
        return
    falta_iva, falta_dest = int((df["ESTADO"] == "IVA pendiente de factura").sum()), int((df["TRATAMIENTO IVA"] == "Falta el destino").sum())
    suma = lambda c: R.a_float(pd.to_numeric(df[c], errors="coerce").sum())
    U.kpi_fila([{"label": "Recibos", "value": f"{len(df)}"}, {"label": "Galones", "value": U.num(suma("GALONES"), 1)},
                {"label": "Valor con IVA", "value": U.cop(suma("VALOR TOTAL"))}, {"label": "IVA", "value": U.cop(suma("IVA"))},
                {"label": "Sin IVA de factura", "value": f"{falta_iva}", "tono": "alerta" if falta_iva else "bien"}])
    if falta_dest:
        st.warning(f"{falta_dest} recibo(s) sin destino: sin él no se sabe si el IVA es descontable. Escríbalo en la tabla «DESTINO» de abajo.")
    vista = C.filtro_tabla(df, "iva_tab")
    dinero = {c: st.column_config.NumberColumn(format="localized") for c in ("PRECIO GALÓN", "VALOR TOTAL", "IVA", "VALOR SIN IVA")}
    _tabla(vista, hide_index=True, width="stretch", height=380, column_config=dinero)
    C.descargar("⬇️ Descargar plano por recibo (Excel)", lambda: X.libro({"Plano de combustible": vista}, C.portada(
        "Plano contable de combustible por recibo", "Contabilidad", desde, hasta,
        [("Recibos", len(vista), "num"), ("Galones", suma("GALONES"), "gal"), ("Valor total con IVA", suma("VALOR TOTAL"), "cop"), ("IVA", suma("IVA"), "cop"),
         ("Valor sin IVA", suma("VALOR SIN IVA"), "cop")], [("Proveedores", ", ".join(elegidos) or "Todos")])),
        f"Moon_Plano_Combustible_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "iva_dl", "primary")
    if C.puede_editar() and falta_dest:
        with st.expander("✏️ Completar los destinos que faltan", expanded=True):
            t = db.df_tiquetes(desde, hasta)
            t = t[t["destino"].isna() | (t["destino"] == "")]
            v = pd.DataFrame({"ID": t["id"], "FECHA": t["fecha_consumo"], "RECIBO": t["recibo"], "MATRICULA": t["matricula"], "ESTACION": t["estacion"],
                              "DESTINO": t["destino"].astype(object).where(t["destino"].notna(), None)})
            C.editor_auditado(v, key="iva_dest", tabla="combustible_tiquetes", mapa={"DESTINO": "destino"}, modulo="CONTABILIDAD", usuario=u, borrar=False)


def _factura(u):
    """Lee el XML de la DIAN (o los datos a mano) y reparte el IVA entre los recibos elegidos."""
    if not C.puede_editar():
        C.aviso_solo_lectura()
        return
    st.caption("Suba el XML que descarga de la DIAN, o escriba los datos de la factura. Después marque los recibos que cobra: el IVA se reparte por galones.")
    arch = st.file_uploader("Factura electrónica (.xml)", type=["xml"], key="iva_xml")
    leida = {}
    if arch is not None:
        try:
            leida = RV.leer_factura_xml(arch.getvalue())
            st.success(f"Factura {leida.get('numero')} de {leida.get('proveedor')} · IVA {U.cop(leida.get('iva'))}")
        except ValueError as exc:
            st.error(str(exc))
    sufijo = R.texto(leida.get("numero")) or "mano"
    c1, c2, c3 = st.columns(3)
    provs = DV.proveedores()
    numero = c1.text_input("Número de la factura", leida.get("numero") or "", key=f"iva_n_{sufijo}")
    iva = c2.text_input("IVA de la factura (COP)", "" if leida.get("iva") is None else f"{leida['iva']:.0f}", key=f"iva_v_{sufijo}")
    prov = c3.selectbox("Proveedor", provs, key=f"iva_p_{sufijo}") if provs else None
    desde, hasta = C.rango_fechas("iva_f_rg")
    t = db.df_tiquetes(desde, hasta)
    t = t[(t["proveedor"] == prov) & t["numero_factura"].fillna("").eq("")] if not t.empty else t
    if t.empty:
        st.caption("No hay recibos de ese proveedor sin factura en el periodo.")
        return
    v = pd.DataFrame({"COBRADO EN ESTA FACTURA": False, "ID": t["id"], "RECIBO": t["recibo"], "FECHA": t["fecha_consumo"], "MATRÍCULA": t["matricula"],
                      "GALONES": pd.to_numeric(t["galones"], errors="coerce"), "VALOR": pd.to_numeric(t["valor_total"], errors="coerce")})
    ed = _editor(v, key=f"iva_rec_{prov}_{desde}_{hasta}_{len(v)}", hide_index=True, width="stretch", disabled=[c for c in v.columns if c != "COBRADO EN ESTA FACTURA"],
                 column_config={"ID": None, "VALOR": st.column_config.NumberColumn(format="localized")})
    ids = ed.loc[ed["COBRADO EN ESTA FACTURA"], "ID"].astype(int).tolist()
    gal = ed.loc[ed["COBRADO EN ESTA FACTURA"], "GALONES"].sum()
    if leida.get("galones") and ids and abs(gal - leida["galones"]) > 1:
        st.warning(f"Los recibos marcados suman {U.num(gal, 1)} galones y la factura dice {U.num(leida['galones'], 1)}.")
    pulsado, motivo = guardar_con_clausula(u, "iva_g", f"Repartir el IVA entre {len(ids)} recibo(s)", extra_ok=bool(ids and R.texto(numero) and R.a_float(iva) is not None))
    if pulsado:
        fac = {"numero": R.texto(numero), "fecha": leida.get("fecha"), "proveedor": prov, "nit": leida.get("nit"), "galones": leida.get("galones") or gal,
               "base": leida.get("base"), "iva": R.a_float(iva), "total": leida.get("total"), "archivo": arch.name if arch else None}
        ok, msg = DV.asociar_factura(fac, ids, u, motivo)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()


def _tratamiento(u):
    """Destinos donde el IVA no es descontable y facturas ya registradas."""
    U.titulo("Tratamiento del IVA por destino", "Los destinos que no estén aquí se toman como IVA descontable.")
    C.editor_gestion(db.df_gestion("tratamiento_iva_destino"), tabla="tratamiento_iva_destino", key="iva_trat", usuario=u, modulo="CONTABILIDAD",
                     columnas=[("DESTINO", "destino", "texto", None, "3 letras, ej. BSC"),
                               ("TRATAMIENTO", "tratamiento", "select", ["IVA DESCONTABLE", "IVA MAYOR VALOR DEL GASTO"]),
                               ("CUENTA DEL GASTO", "cuenta_gasto", "texto"), ("CUENTA DEL IVA", "cuenta_iva", "texto"), ("NOTAS", "notas", "texto")])
    U.titulo("Facturas registradas")
    C.editor_gestion(db.df_gestion("facturas_iva"), tabla="facturas_iva", key="iva_facs", usuario=u, modulo="CONTABILIDAD", permitir_agregar=False,
                     columnas=[("NÚMERO", "numero", "texto"), ("FECHA", "fecha", "fecha"), ("PROVEEDOR", "proveedor", "texto"), ("NIT", "nit", "texto"),
                               ("GALONES", "galones", "real"), ("VALOR BASE", "base", "real"), ("VALOR IVA", "iva", "real"), ("VALOR TOTAL", "total", "real")])
