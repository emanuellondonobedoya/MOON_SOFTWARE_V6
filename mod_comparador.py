# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Comparador (mod_comparador.py)

Para qué sirve: armar un gráfico eligiendo QUÉ medir (galones, pasajeros, pago, puntaje…) y ENTRE QUÉ comparar (meses, empleados,
áreas, rutas, aviones…). Siempre trae la tabla y su Excel con portada. Es la pestaña «Comparar» del Tablero ejecutivo.

Cómo agregar una fuente de datos nueva: escriba una función que devuelva (DataFrame, medidas, dimensiones) y súmela a FUENTES.
  medidas     → {"Nombre": (columna que se suma, columna divisor o None, formato)}. Con divisor da un promedio (ej. pasajeros ÷ sillas).
  dimensiones → {"Nombre": columna}
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import database as db
import exports as X
import rules_engine as R
import ui_comun as C
import ui_styles as U
from ui_comun import _tabla


@st.cache_data(show_spinner="Buscando datos…", ttl=900, max_entries=24)
def _vuelos(desde, hasta, version):
    """Vuelos: pasajeros, galones, horas y ocupación."""
    d = db.dataset_vuelos(desde, hasta)
    if not d.empty:
        d = d.assign(HORAS=d["MIN_BLOQUE"] / 60, HORAS_VUELO=d["MIN_VUELO"] / 60, PAX100=d["PAX"] * 100)
    return d, {"Vuelos": ("VUELOS", None, ",.0f"), "Pasajeros": ("PAX", None, ",.0f"), "Ocupación %": ("PAX100", "SILLAS", ",.1f"), "Galones": ("GAL", None, ",.0f"),
               "Horas bloque": ("HORAS", None, ",.1f"), "Galones por hora de vuelo": ("GAL", "HORAS_VUELO", ",.1f"), "Carga (kg)": ("CARGA_BORDO", None, ",.0f")}, \
        {"Mes": "MES", "Ruta": "RUTA", "Avión": "MATRICULA", "Modelo": "MODELO", "Piloto": "PILOTO", "Copiloto": "COPILOTO", "Aeropuerto de salida": "ORIGEN", "Tipo de vuelo": "TIPO_VUELO"}


@st.cache_data(show_spinner="Buscando datos…", ttl=900, max_entries=24)
def _combustible(desde, hasta, version):
    """Recibos de combustible: galones, valor y precio promedio."""
    d = db.dataset_combustible(desde, hasta)
    if not d.empty:
        d = d.assign(RECIBOS=1, GAL_PRECIO=d["GALONES"].where(d["VALOR_TOTAL"].notna()), PROV=d["proveedor"].fillna("SIN DATO") if "proveedor" in d else "SIN DATO")
    return d, {"Valor (COP)": ("VALOR_TOTAL", None, "$,.0f"), "Galones": ("GALONES", None, ",.0f"), "Precio promedio por galón": ("VALOR_TOTAL", "GAL_PRECIO", "$,.0f"),
               "Recibos": ("RECIBOS", None, ",.0f")}, {"Mes": "MES", "Proveedor": "PROV", "Aeropuerto": "ESTACION", "Avión": "MATRICULA", "Piloto": "PILOTO"}


@st.cache_data(show_spinner="Calculando el pago de pilotos…", ttl=900, max_entries=12)
def _pilotos(desde, hasta, version):
    """Pago de pilotos por mes y persona."""
    filas, mes = [], max(desde, hasta.replace(year=hasta.year - 2)).replace(day=1)
    while mes <= hasta:
        ini, fin = C.limites_mes(f"{mes:%Y-%m}")
        for g in db._lista(db.datos_liquidacion(ini, fin, f"{mes:%Y-%m}")[0]):
            filas.append({"MES": f"{mes:%Y-%m}", "PERSONA": g["NOMBRE"], "MIN": g["MIN VOLADOS"] or 0, "EXC": max(0, (g["MIN VOLADOS"] or 0) - (R.a_float(g["MIN SMLV"], 0) or 0)), "PAGO": g["TOTAL A PAGAR (COP)"] or 0})
        mes = fin + timedelta(days=1)
    return pd.DataFrame(filas, columns=["MES", "PERSONA", "MIN", "EXC", "PAGO"]), \
        {"Pago (COP)": ("PAGO", None, "$,.0f"), "Minutos volados": ("MIN", None, ",.0f"), "Minutos adicionales": ("EXC", None, ",.0f")}, {"Persona": "PERSONA", "Mes": "MES"}


def _desempeno(desde, hasta, version):
    """Puntaje, OKR, KPI y tareas por persona, área y mes (solo lo que la persona puede ver)."""
    u, filas = C.usuario_actual(), []
    for m in [p for p in reversed(R.periodos_recientes(hasta, n_meses=12, n_trimestres=0)) if f"{desde:%Y-%m}" <= p <= f"{hasta:%Y-%m}"]:
        for g in db._lista(db.resumen_desempeno(u, m)):
            filas.append({"MES": m, "PERSONA": g["NOMBRE"], "AREA": R.texto(g["AREA"]).title(), "P": g["PUNTAJE"], "O": g["AVANCE OKR %"], "K": g["CUMPLIMIENTO KPI %"],
                          "T": g["TAREAS CUMPLIDAS"], "NP": 1 if g["PUNTAJE"] is not None else None, "NO": 1 if g["AVANCE OKR %"] is not None else None,
                          "NK": 1 if g["CUMPLIMIENTO KPI %"] is not None else None})
    return pd.DataFrame(filas, columns=["MES", "PERSONA", "AREA", "P", "O", "K", "T", "NP", "NO", "NK"]), \
        {"Puntaje promedio": ("P", "NP", ",.0f"), "Avance de objetivos %": ("O", "NO", ",.0f"), "Cumplimiento de indicadores %": ("K", "NK", ",.0f"), "Tareas cumplidas": ("T", None, ",.0f")}, \
        {"Área": "AREA", "Persona": "PERSONA", "Mes": "MES"}


# nombre → (función, permiso que se necesita)
FUENTES = {"✈️ Vuelos": (_vuelos, "tablero"), "⛽ Combustible": (_combustible, "tablero"), "👨‍✈️ Pago de pilotos": (_pilotos, "tablero"), "🎯 Metas y desempeño": (_desempeno, "tablero")}


def agregar(df: pd.DataFrame, suma: str, divisor: str | None, por: list[str]) -> pd.DataFrame:
    """Suma la medida por una o dos dimensiones. Con divisor devuelve el cociente de las sumas (promedio ponderado correcto)."""
    cols = [suma] + ([divisor] if divisor else [])
    g = df.assign(**{c: pd.to_numeric(df[c], errors="coerce") for c in cols}).groupby(por, as_index=False)[cols].sum(min_count=1)
    g["VALOR"] = g[suma] / g[divisor].where(g[divisor] > 0) if divisor else g[suma]
    return g[por + ["VALOR"]].dropna(subset=["VALOR"])


def comparador(key: str, fuentes: dict, desde, hasta) -> None:
    """Dibuja los selectores, el gráfico, la tabla y la descarga."""
    c = st.columns(4)
    fuente = c[0].selectbox("Información", list(fuentes), key=f"{key}_f")
    df, medidas, dims = fuentes[fuente][0](desde, hasta, db.version_datos())
    medida = c[1].selectbox("Qué medir", list(medidas), key=f"{key}_m_{fuente}")
    por = c[2].selectbox("Comparar entre", list(dims), key=f"{key}_d_{fuente}", format_func=_plural)
    serie = c[3].selectbox("Y separar por (opcional)", [None] + [d for d in dims if d != por], key=f"{key}_s_{fuente}_{por}", format_func=lambda x: _plural(x) if x else "—")
    if df.empty:
        U.vacio("📊", "Sin datos en el periodo", "Cambie las fechas o la información.")
        return
    suma, divisor, fmt = medidas[medida]
    x, s = dims[por], dims.get(serie)
    total = agregar(df, suma, divisor, [x]).sort_values("VALOR", ascending=False)
    if total.empty:
        U.vacio("📊", "Sin datos para esa medida", "Pruebe con otra medida.")
        return
    opciones = sorted(total[x], reverse=True) if por == "Mes" else total[x].tolist()
    elegidos = st.multiselect(f"{_plural(por)} a comparar", opciones, key=f"{key}_e_{fuente}_{por}", placeholder="Vacío = los 15 mayores" if por != "Mes" else "Vacío = todos",
                              format_func=_nombre)
    usar = elegidos or (opciones if por == "Mes" else opciones[:15])
    d = df[df[x].isin(usar)]
    orden = sorted(usar) if por == "Mes" else [o for o in total[x] if o in usar]
    fig = go.Figure()
    numero = "%{y:" + fmt + "}"
    if s:
        t = agregar(d, suma, divisor, [x, s])
        series = agregar(d, suma, divisor, [s]).sort_values("VALOR", ascending=False)[s].tolist()
        if len(series) > 8:
            st.caption(f"Se muestran los 8 mayores de {len(series)} {_plural(serie).lower()}. En la tabla están todos.")
        visibles = sorted(series[:8]) if serie == "Mes" else series[:8]
        for i, v in enumerate(visibles):
            h = t[t[s] == v].set_index(x)["VALOR"].reindex(orden)
            color = U.PALETA[i % len(U.PALETA)]
            eje = [_nombre(o) for o in orden]
            if por == "Mes":
                fig.add_scatter(x=eje, y=h, name=_nombre(v), mode="lines+markers", line=dict(color=color, width=2.4), marker=dict(size=8), hovertemplate="%{x}: " + numero)
            else:
                fig.add_bar(x=eje, y=h, name=_nombre(v), marker_color=color, hovertemplate="%{x}: " + numero)
        tabla = t.pivot(index=x, columns=s, values="VALOR").reindex(orden).reset_index().rename(columns={x: por.upper()}).rename_axis(None, axis=1)
        tabla[por.upper()] = tabla[por.upper()].map(_nombre)
        tabla.columns = [tabla.columns[0]] + [_nombre(q) for q in tabla.columns[1:]]
    else:
        t = agregar(d, suma, divisor, [x]).set_index(x)["VALOR"].reindex(orden)
        eje = [_nombre(o) for o in orden]
        if por == "Mes" and len(orden) > 2:
            fig.add_scatter(x=eje, y=t, mode="lines+markers+text", line=dict(color=U.SERIE, width=2.6), marker=dict(size=9), text=t, texttemplate="%{text:" + fmt + "}",
                            textposition="top center", hovertemplate="%{x}: " + numero + "<extra></extra>", cliponaxis=False)
        else:
            fig.add_bar(x=eje, y=t, marker_color=U.SERIE, text=t, texttemplate="%{text:" + fmt + "}", textposition="outside", cliponaxis=False,
                        hovertemplate="%{x}: " + numero + "<extra></extra>")
        tabla = pd.DataFrame({por.upper(): eje, medida.upper(): t.to_numpy()})
        if t.sum() and not divisor:
            tabla["% DEL TOTAL"] = (t / t.sum() * 100).round(1).to_numpy()
    fig.update_layout(title=f"{medida} por {por.lower()}" + (f" y {serie.lower()}" if serie else ""), barmode="group")
    fig.update_xaxes(type="category")
    fig = U.estilo(fig, 440)
    if fmt.startswith("$"):
        fig.update_yaxes(tickprefix="$ ")
    U.mostrar(fig, key=f"{key}_g")
    _tabla(tabla, hide_index=True, width="stretch", column_config={q: st.column_config.NumberColumn(format="localized" if fmt.startswith("$") else "%.1f" if ".1f" in fmt or q.startswith("%") else "%d")
                                                                  for q in tabla.columns[1:]})
    C.descargar("⬇️ Descargar comparación (Excel)", lambda: X.libro({"Comparación": tabla}, C.portada(
        f"Comparación · {medida}", "Tablero ejecutivo", desde, hasta, [(f"{_plural(por)} comparados", len(orden), "num")],
        [("Información", fuente.split(" ", 1)[-1]), ("Comparado entre", por + (f" y {serie}" if serie else ""))])), f"Moon_Comparacion_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", f"{key}_dl")


def _plural(d: str) -> str:
    """'Mes' → 'Meses' para los títulos."""
    return {"Mes": "Meses", "Ruta": "Rutas", "Avión": "Aviones", "Modelo": "Modelos", "Piloto": "Pilotos", "Copiloto": "Copilotos", "Aeropuerto de salida": "Aeropuertos de salida",
            "Tipo de vuelo": "Tipos de vuelo", "Proveedor": "Proveedores", "Aeropuerto": "Aeropuertos", "Persona": "Personas", "Área": "Áreas"}.get(d, d)


def _nombre(v) -> str:
    """'2026-10' → 'Oct 2026'; lo demás queda igual."""
    t = R.texto(v)
    if len(t) == 7 and t[4] == "-" and t[5:].isdigit():
        return f"{R.MESES_ES[int(t[5:])][:3]} {t[:4]}"
    return {"R": "Regular", "A": "Adicional", "C": "Chárter"}.get(t, t)


def render_comparador(u, key="cmp") -> None:
    """Pestaña «Comparar» del tablero."""
    st.caption("Elija qué medir y entre qué comparar. Por ejemplo: galones entre aviones, separados por mes.")
    desde, hasta = C.rango_fechas(f"{key}_rg", defecto="Año")
    if desde.year <= 2000:
        primero = db.consulta("SELECT MIN(fecha) f FROM (SELECT MIN(fecha_local) fecha FROM operaciones_plano WHERE eliminado=0 UNION ALL "
                              "SELECT MIN(fecha_consumo) FROM combustible_tiquetes WHERE eliminado=0)")[0]["f"]
        desde = R.parse_fecha(primero) or hasta
    comparador(key, {k: v for k, v in FUENTES.items() if db.puede(u, v[1])}, desde, min(hasta, db.hoy()))
