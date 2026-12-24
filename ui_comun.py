# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Utilidades de interfaz compartidas (ui_comun.py)

  * Mensajes, selectores de periodo, visor de evidencias, conversión de tipos para tablas.
  * Contexto de permisos: cada módulo/sección declara qué permiso aplica; las tablas y botones de guardado se
    vuelven de solo lectura automáticamente si la persona solo tiene permiso de "Ver".
  * rango_fechas: el mismo selector (día, semana, mes, año, personalizado y total) en todas las pantallas.
  * filtro_tabla: buscar en toda la tabla o filtrar por una columna.
  * editor_auditado y editor_gestion: tablas que se editan, se filtran y donde se marcan filas para enviarlas a la papelera.
  * portada, descargar y descarga_doble: botones de Excel con la portada de la compañía.
"""
from __future__ import annotations

import contextlib
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

import database as db
import esquema_v6 as V6
import exports as X
import papelera as PAP
import rules_engine as R
import rules_v6 as R6
import ui_styles as U
import vision_ocr as V
import lector_pdf as PDF

ss = st.session_state
def _iconos_oscuro(datos):
    """En modo oscuro la tabla se dibuja con la luz invertida y el círculo amarillo se vería café: se usa el naranja, que queda ámbar."""
    if U.tema() != "OSCURO" or not isinstance(datos, pd.DataFrame):
        return datos
    cols = [c for c in datos.columns if datos[c].dtype == object and any(isinstance(v, str) and "🟡" in v for v in datos[c])]
    return datos.assign(**{c: [v.replace("🟡", "🟠") if isinstance(v, str) else v for v in datos[c]] for c in cols}) if cols else datos


def _editor(datos, **opciones):
    """Tabla editable; las celdas vacías se ven en blanco."""
    return st.data_editor(_iconos_oscuro(datos), placeholder="", **opciones)


def _tabla(datos, **opciones):
    """Tabla de consulta; las celdas vacías se ven con una raya."""
    return st.dataframe(_iconos_oscuro(datos), placeholder="—", **opciones)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OPC_NIVEL = ["— por rol", "Sin acceso", "Ver", "Editar", "Director"]


# ============================================================
# Mensajes
# ============================================================
def flash(msg: str, errores: list | None = None):
    """Deja un mensaje para mostrarlo después de recargar la pantalla."""
    ss["flash"] = (msg, errores or [])


def mostrar_flash():
    """Muestra el mensaje pendiente."""
    if ss.get("flash"):
        msg, errores = ss.pop("flash")
        if msg:
            st.toast(msg, icon="✅")
        for e in errores:
            st.error(e)


# ============================================================
# Permisos en la interfaz
# ============================================================
def usuario_actual() -> dict | None:
    """Persona que está usando el sistema."""
    return ss.get("usuario")


def nivel(modulo: str) -> int:
    """Nivel de la persona actual en un módulo."""
    return db.nivel(usuario_actual(), modulo)


@contextlib.contextmanager
def permiso(modulo: str):
    """Dentro del bloque, las tablas y botones de guardado respetan el nivel de la persona en 'modulo'."""
    previo = ss.get("_ctx_modulo")
    ss["_ctx_modulo"] = modulo
    try:
        yield nivel(modulo)
    finally:
        ss["_ctx_modulo"] = previo


def puede_editar(modulo: str | None = None) -> bool:
    """¿La persona puede editar en el módulo actual?"""
    m = modulo or ss.get("_ctx_modulo")
    return True if m is None else nivel(m) >= R.EDITAR


def requiere(modulo: str, minimo: int = R.VER):
    """Detiene la pantalla si la persona no tiene permiso."""
    if nivel(modulo) < minimo:
        st.error("🔒 No tiene permisos para acceder a este módulo. Si lo necesita, pídale acceso a su director o a Gerencia.")
        st.stop()


def aviso_solo_lectura(texto="🔒 Solo lectura: su permiso en este módulo es «Ver». Para editar, pídale permiso a su director o a Gerencia."):
    """Avisa que solo puede ver."""
    st.caption(texto)


# ============================================================
# Periodos
# ============================================================
PERIODOS = ("Día", "Semana", "Mes", "Año", "Personalizado", "Total")


def rango_fechas(key, defecto="Mes", opciones=PERIODOS, futuro: int = 0) -> tuple[date, date]:
    """Selector de periodo. Devuelve (desde, hasta). La semana va de lunes a domingo.
    futuro: años hacia adelante que se pueden consultar (para vencimientos y programación)."""
    hoy = db.hoy()
    c1, c2 = st.columns([2.2, 1.4], vertical_alignment="bottom")
    sel = c1.segmented_control("Periodo", list(opciones), default=defecto, key=f"{key}_preset", required=True) or defecto
    if sel == "Día":
        d = c2.date_input("Día", hoy, key=f"{key}_dia", format="DD/MM/YYYY")
        return d, d
    if sel == "Semana":
        d, h = R6.semana_de(c2.date_input("Cualquier día de la semana", hoy, key=f"{key}_sem", format="DD/MM/YYYY"))
        c1.caption(f"Semana del lunes {d:%d/%m/%Y} al domingo {h:%d/%m/%Y}")
        return d, h
    if sel == "Mes":
        meses, m = [], date(hoy.year + futuro, hoy.month, 1)
        for _ in range(36 + 12 * futuro):
            meses.append(f"{m:%Y-%m}")
            m = (m - timedelta(days=1)).replace(day=1)
        return limites_mes(c2.selectbox("Mes", meses, index=12 * futuro, key=f"{key}_mes",
                                        format_func=lambda p: f"{R.MESES_ES[int(p[5:])]} {p[:4]}"))
    if sel == "Año":
        a = int(c2.selectbox("Año", list(range(hoy.year + futuro, hoy.year - 8, -1)), index=futuro, key=f"{key}_anio"))
        return date(a, 1, 1), date(a, 12, 31)
    if sel == "Personalizado":
        r = c2.date_input("Desde y hasta", value=(hoy.replace(day=1), hoy), key=f"{key}_rango", format="DD/MM/YYYY")
        r = r if isinstance(r, (list, tuple)) else (r, r)
        if len(r) < 2:
            c1.caption("Elija también la fecha final.")
        return (r[0], r[-1]) if r else (hoy.replace(day=1), hoy)
    if sel == "Próximos 7 días":
        return hoy, hoy + timedelta(days=6)
    return date(2000, 1, 1), date(hoy.year + futuro, 12, 31) if futuro else hoy       # Total


def selector_mes(key, etiqueta="Mes", n=24):
    """Lista de meses recientes. Devuelve '2026-12'."""
    hoy = db.hoy().replace(day=1)
    meses, d = [], hoy
    for _ in range(n):
        meses.append(d.strftime("%Y-%m"))
        d = (d - timedelta(days=1)).replace(day=1)
    return st.selectbox(etiqueta, meses, key=key, format_func=lambda p: f"{R.MESES_ES[int(p[5:])]} {p[:4]}")


def selector_periodo(key, etiqueta="Periodo"):
    """Lista de trimestres y meses."""
    opciones = R.periodos_recientes(db.hoy())
    return st.selectbox(etiqueta, opciones, key=key, format_func=R.nombre_periodo)


def limites_mes(periodo: str) -> tuple[date, date]:
    """Primer y último día de un mes '2026-12'."""
    a, m = int(periodo[:4]), int(periodo[5:])
    return date(a, m, 1), (date(a + (m == 12), m % 12 + 1, 1) - timedelta(days=1))


# ============================================================
# Evidencias y tipos
# ============================================================
def visor(ruta_rel, caption=None):
    """Muestra la foto o el PDF de un registro."""
    raw = V.leer_evidencia(ruta_rel) if not R.es_vacio(ruta_rel) else None
    if not raw:
        U.vacio("🖼️", "Sin imagen de soporte", "Este registro no tiene evidencia asociada o el archivo no está disponible.")
        return
    if PDF.es_pdf(raw):
        try:
            paginas = PDF.paginas_utiles(raw) or [0]
            pag = paginas[0]
            if len(paginas) > 1:
                pag = st.number_input("Página del soporte", min_value=1, max_value=len(paginas) + 0, value=1, step=1,
                                      key=f"vis_pag_{Path(str(ruta_rel)).name}") - 1
            st.image(PDF.imagen_pagina(raw, pag, 150), caption=caption or f"{Path(str(ruta_rel)).name} · página {pag + 1}",
                     width="stretch")
        except Exception:
            st.error("⚠️ El PDF de soporte no se pudo abrir. Puede estar dañado o alterado.")
        return
    try:
        V.abrir_imagen(raw)
    except V.ImagenInvalida:
        st.error("⚠️ La evidencia existe pero está dañada o fue alterada (no es una imagen válida). "
                 "Ejecute la auditoría general y restaure el archivo desde el respaldo.")
        return
    st.image(raw, caption=caption or Path(str(ruta_rel)).name, width="stretch")


def a_objeto(df: pd.DataFrame, cols) -> pd.DataFrame:
    """Columnas de texto que admiten celdas vacías."""
    for c in cols:
        if c in df.columns:
            df[c] = df[c].astype(object).where(df[c].notna(), None)
    return df


def a_numero(df: pd.DataFrame, cols) -> pd.DataFrame:
    """Columnas numéricas que admiten celdas vacías."""
    for c in cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    return df


# ============================================================
# Guardado con cláusula
# ============================================================
def guardar_con_clausula(usuario, key, etiqueta="💾 Guardar", motivo=True, extra_ok=True, tipo="primary") -> tuple[bool, str]:
    """Bloque estándar: (motivo) + cláusula + botón deshabilitado hasta cumplir. Devuelve (pulsado, motivo).
    Si la persona no tiene permiso de edición en el contexto actual, no se muestra el bloque."""
    if not puede_editar():
        aviso_solo_lectura()
        return False, ""
    txt = U.campo_motivo(f"{key}_mot") if motivo else "Registro nuevo"
    ok = U.clausula_responsabilidad(usuario, f"{key}_cl")
    habil = ok and extra_ok and (not motivo or len(txt.strip()) >= 5)
    pulsado = st.button(etiqueta, type=tipo, disabled=not habil, key=f"{key}_btn", width="stretch")
    if motivo and not len(txt.strip()) >= 5:
        st.caption("Escriba el motivo (mínimo 5 caracteres) y marque la cláusula para habilitar el botón.")
    return pulsado, txt


# ============================================================
# Buscar, filtrar y borrar filas
# ============================================================
MARCA = "🗑️"          # columna para marcar filas


def filtro_tabla(df: pd.DataFrame, key: str, minimo: int = 6) -> pd.DataFrame:
    """Barra para buscar en toda la tabla o filtrar por una columna. Devuelve solo las filas que coinciden."""
    activo = ss.get(f"{key}_q") or ss.get(f"{key}_col")
    if df.empty or (len(df) < minimo and not activo):
        return df
    c1, c2, c3 = st.columns([1.6, 1, 1.4], vertical_alignment="bottom")
    q = c1.text_input("🔎 Buscar en la tabla", key=f"{key}_q", placeholder="Nombre, cédula, número, ruta…")
    columnas = [c for c in df.columns if c not in ("ID", MARCA)]
    col = c2.selectbox("Filtrar por columna", [""] + columnas, key=f"{key}_col", format_func=lambda c: c or "Todas")
    out = df
    if col:
        valores = sorted({R.texto(v) or "(vacío)" for v in df[col]}, key=lambda x: R.sin_tildes(x).lower())[:500]
        elegidos = c3.multiselect("Valores", valores, key=f"{key}_val_{col}", placeholder="Elija uno o varios")
        if elegidos:
            out = out[[(R.texto(v) or "(vacío)") in elegidos for v in out[col]]]
    if R.texto(q):
        partes = R.sin_tildes(q).lower().split()
        filas = out[columnas].astype(str).agg(" ".join, axis=1).map(lambda t: R.sin_tildes(t).lower())
        out = out[[all(x in t for x in partes) for t in filas]]
    if len(out) < len(df):
        st.caption(f"Se ven {len(out)} de {len(df)} filas.")
    return out.reset_index(drop=True)


def _huella_filas(vista: pd.DataFrame) -> str:
    """Cambia cuando cambian las filas visibles: así una edición nunca cae en la fila equivocada."""
    return format(hash(tuple(vista["ID"].tolist())) & 0xFFFFFF, "x") if "ID" in vista else "0"


def _con_marca(vista: pd.DataFrame, key: str, borra: bool) -> pd.DataFrame:
    """Agrega la casilla para marcar filas y el interruptor «Marcar todas»."""
    if not borra or vista.empty:
        return vista
    todas = st.toggle(f"Marcar las {len(vista)} filas que se ven", key=f"{key}_todas", help="Marca todo lo filtrado para enviarlo a la papelera.")
    vista = vista.copy()
    vista.insert(0, MARCA, bool(todas))
    return vista


def _marcadas(vista: pd.DataFrame, editadas: dict) -> list[int]:
    """IDs de las filas con la casilla marcada."""
    if MARCA not in vista:
        return []
    out = []
    for i, (rid, base) in enumerate(zip(vista["ID"], vista[MARCA])):
        if (editadas.get(i) or editadas.get(str(i)) or {}).get(MARCA, base):
            out.append(int(rid))
    return out


def borrar_marcadas(tabla: str, ids: list[int], usuario, modulo: str | None, key: str, al_terminar=None) -> None:
    """Recuadro que envía a la papelera las filas marcadas, con motivo y confirmación."""
    if not ids:
        return
    with st.container(border=True):
        st.markdown(f"**{len(ids)} fila(s) marcada(s) para la papelera.** Se pueden recuperar durante {R.a_int(db.get_param('papelera_dias'), 30)} días.")
        motivo = U.campo_motivo(f"{key}_bmot", "¿Por qué se borra? (obligatorio)")
        ok = U.clausula_responsabilidad(usuario, f"{key}_bcl")
        if st.button(f"🗑️ Enviar {len(ids)} a la papelera", key=f"{key}_bbtn", disabled=not (ok and len(motivo.strip()) >= 5), width="stretch"):
            with st.spinner("Enviando a la papelera…"):
                n, errores = PAP.borrar(tabla, ids, usuario, motivo, modulo)
            if al_terminar:
                al_terminar()
            flash(f"{n} registro(s) en la papelera." if n else "", errores)
            st.rerun()


def tabla_borrable(vista: pd.DataFrame, *, tabla: str, key: str, usuario, modulo: str | None = None, column_config: dict | None = None,
                   height=None) -> list[int]:
    """Tabla de consulta con buscador, donde se marcan filas para borrarlas. Necesita la columna «ID». Devuelve los IDs marcados."""
    vista = filtro_tabla(vista, key)
    if not PAP.puede_borrar(usuario, tabla):
        _tabla(vista.drop(columns=["ID"]), hide_index=True, width="stretch", column_config=column_config or {}, height=height or "auto")
        return []
    vista = _con_marca(vista, key, True)
    k = f"{key}_{ss.get(f'{key}_v', 0)}_{_huella_filas(vista)}"
    _editor(vista, key=k, hide_index=True, width="stretch", num_rows="fixed", disabled=[c for c in vista.columns if c != MARCA], height=height or "auto",
            column_config={"ID": None, MARCA: st.column_config.CheckboxColumn(MARCA, help="Marque para borrar", width="small"), **(column_config or {})})
    ids = _marcadas(vista, (ss.get(k) or {}).get("edited_rows") or {})

    def limpiar():
        ss[f"{key}_v"] = ss.get(f"{key}_v", 0) + 1
        ss.pop(f"{key}_todas", None)
    borrar_marcadas(tabla, ids, usuario, modulo, key, limpiar)
    return ids


# ============================================================
# Descargas en Excel
# ============================================================
def portada(documento: str, area: str | None = None, desde=None, hasta=None, resumen=(), datos=(), titulo=None) -> X.Portada:
    """Portada con quien está usando el sistema. area vacía = el área de la persona."""
    u = usuario_actual() or {}
    return X.Portada(documento, area or R.texto(u.get("area")).title() or "General", u, desde, hasta, list(resumen), list(datos), titulo)


def descargar(etiqueta: str, generar, archivo: str, key: str, tipo="secondary", mime=XLSX, donde=None, ayuda=None) -> None:
    """Botón de descarga. 'generar' es una función sin parámetros: el archivo se arma solo cuando alguien pulsa, así la pantalla es rápida."""
    (donde or st).download_button(etiqueta, generar, archivo, mime, key=key, type=tipo, width="stretch", help=ayuda)


def descarga_doble(generar, portada_: X.Portada, archivo: str, key: str, mime=XLSX, generar_informe=None) -> None:
    """Para archivos que se cargan en otro sistema: el botón principal da el formato exacto y el segundo agrega la portada."""
    c1, c2 = st.columns(2)
    descargar("⬇️ Descargar para cargar", generar, archivo, f"{key}_carga", "primary", mime, c1, "Formato exacto, sin cambios.")
    informe = generar_informe or (lambda: X.con_portada(generar(), portada_))
    descargar("📄 Descargar con portada informativa", informe, archivo.rsplit(".", 1)[0] + "_con_portada.xlsx", f"{key}_info", donde=c2,
              ayuda="Para revisar, archivar o enviar.")
    st.caption("⚠️ La versión con portada no se debe cargar en el otro sistema: use la primera.")


# ============================================================
# Tablas de registros (recibos, libros, manifiestos, plano)
# ============================================================
def editor_auditado(df_vista: pd.DataFrame, *, key: str, tabla: str, mapa: dict, modulo: str, usuario: dict,
                    column_config: dict | None = None, height=None, column_order=None, filtrar=True, borrar=True):
    """Tabla editable: las columnas de 'mapa' se editan con motivo y confirmación. Trae buscador y casillas para borrar filas.
    Las horas, duraciones y fechas escritas como texto se interpretan al guardar; un valor que no se entiende se rechaza con mensaje."""
    if filtrar:
        df_vista = filtro_tabla(df_vista, key)
    puede, borra = puede_editar(), borrar and PAP.puede_borrar(usuario, tabla)
    if not puede and not borra:
        _tabla(df_vista, hide_index=True, width="stretch", column_config=column_config or {}, height=height or "auto", column_order=column_order)
        aviso_solo_lectura()
        return
    vista = _con_marca(df_vista, key, borra)
    version = ss.get(f"{key}_v", 0)
    k = f"{key}_{version}_{_huella_filas(vista)}"
    editables = (set(mapa) if puede else set()) | {MARCA}
    cfg = {MARCA: st.column_config.CheckboxColumn(MARCA, help="Marque para borrar", width="small"), **(column_config or {})}
    _editor(vista, key=k, hide_index=True, width="stretch", num_rows="fixed", disabled=[c for c in vista.columns if c not in editables],
            column_config=cfg, height=height or "auto", column_order=column_order)
    filas = (ss.get(k) or {}).get("edited_rows") or {}
    cambios: dict[int, dict] = {}
    for idx, cols in filas.items():
        rid = int(vista.iloc[int(idx)]["ID"])
        for col, val in cols.items():
            if col in mapa:
                cambios.setdefault(rid, {})[mapa[col]] = val

    def limpiar():
        ss[f"{key}_v"] = version + 1
        ss.pop(f"{key}_todas", None)
    borrar_marcadas(tabla, _marcadas(vista, filas), usuario, modulo, k, limpiar)
    if not cambios:
        st.caption("✏️ Doble clic en una celda para corregirla." + (f" Marque {MARCA} para borrar filas." if borra else ""))
        return
    n = sum(len(v) for v in cambios.values())
    with st.container(border=True):
        st.markdown(f"**{n} cambio(s) sin guardar en {len(cambios)} registro(s).**")
        motivo = U.campo_motivo(f"{k}_motivo")
        ok = U.clausula_responsabilidad(usuario, f"{k}_cl")
        c1, c2 = st.columns(2)
        guardar = c1.button("💾 Guardar cambios", type="primary", key=f"{k}_save", width="stretch",
                            disabled=not (ok and len(motivo.strip()) >= 5))
        if c2.button("↩️ Descartar cambios", key=f"{k}_desc", width="stretch"):
            limpiar()
            st.rerun()
    if guardar:
        errores, total = [], 0
        for rid, camb in cambios.items():
            ok2, msg, n2 = db.actualizar_registro(tabla, rid, camb, usuario, motivo, modulo)
            if ok2:
                total += n2
            else:
                errores.append(msg)
        if errores and not total:
            for e in errores:
                st.error(e)
            return
        limpiar()
        flash(f"{total} dato(s) guardados.", errores)
        st.rerun()


def bloque_eliminar(tabla, ids: list, etiquetas: dict, usuario, modulo, key):
    """Borrar UN registro cuando no hay una tabla donde marcarlo (por ejemplo, el libro que se está viendo)."""
    if not ids or not PAP.puede_borrar(usuario, tabla):
        return
    with st.expander("🗑️ Enviar a la papelera"):
        rid = ids[0] if len(ids) == 1 else st.selectbox("Registro", ids, format_func=lambda i: etiquetas.get(i, str(i)), key=f"{key}_sel")
        if len(ids) == 1:
            st.markdown(f"**{etiquetas.get(rid, rid)}**")
        borrar_marcadas(tabla, [int(rid)], usuario, modulo, f"{key}_{rid}")


# ============================================================
# Tablas de gestión (filas nuevas + edición + borrado lógico)
# ============================================================
def _col_cfg(etiqueta, tipo, opciones=None, ayuda=None):
    """Configuración de una columna según su tipo."""
    if tipo == "fecha":
        return st.column_config.DateColumn(etiqueta, format="DD/MM/YYYY", help=ayuda)
    if tipo in ("real", "entero"):
        e = R.sin_tildes(etiqueta).upper()
        fmt = "%d" if tipo == "entero" else (
            "localized" if any(k in e for k in ("COP", "PRECIO", "VALOR", "TARIFA")) else
            "%.1f" if any(k in e for k in ("GAL", "LBS")) else "%.0f" if any(k in e for k in (" KG", "(KG)", "(M)", "KG)")) else None)
        return st.column_config.NumberColumn(etiqueta, help=ayuda, format=fmt)
    if tipo == "bool":
        return st.column_config.CheckboxColumn(etiqueta, help=ayuda)
    if tipo == "select":
        return st.column_config.SelectboxColumn(etiqueta, options=opciones or [], help=ayuda)
    if tipo == "hora":
        return st.column_config.TextColumn(etiqueta, help=ayuda or "HH:MM (hora Colombia)", max_chars=5)
    return st.column_config.TextColumn(etiqueta, help=ayuda)


def editor_gestion(df: pd.DataFrame, *, tabla: str, columnas: list[tuple], key: str, usuario: dict, modulo: str,
                   fijos: dict | None = None, permitir_agregar=True, permitir_borrar=True, solo_lectura_cols=(),
                   extra_vista: dict | None = None, height=None, etiqueta_guardar="💾 Guardar cambios", filtrar=True) -> None:
    """
    Tabla para agregar, editar, buscar y borrar.
    columnas: [(ETIQUETA, campo_bd, tipo, opciones?, ayuda?)] con tipo en texto|real|entero|fecha|hora|bool|select.
    fijos: valores que se imponen a las filas nuevas (no se muestran como columna editable).
    extra_vista: {ETIQUETA: serie} columnas calculadas de solo lectura que se agregan a la derecha.
    """
    spec = [(c[0], c[1], c[2], c[3] if len(c) > 3 else None, c[4] if len(c) > 4 else None) for c in columnas]
    vista = pd.DataFrame({"ID": df["id"].astype(int) if not df.empty else pd.Series(dtype=int)})
    for et, campo, tipo, _, _ in spec:
        serie = df[campo] if (not df.empty and campo in df) else pd.Series([None] * len(df), dtype=object)
        if tipo == "fecha":
            serie = pd.to_datetime(serie, errors="coerce").dt.date
            serie = serie.astype(object).where(serie.notna(), None)
        elif tipo == "hora":
            serie = serie.map(lambda v: R.fmt_hora(v) or None if not R.es_vacio(v) else None).astype(object)
        elif tipo in ("real", "entero"):
            serie = pd.to_numeric(serie, errors="coerce").astype(float)
        elif tipo == "bool":
            serie = serie.map(lambda v: bool(R.a_int(v, 0)) if not R.es_vacio(v) else False).astype(bool)
        else:
            serie = serie.astype(object).where(serie.notna(), None)
        vista[et] = serie.values if len(serie) == len(vista) else None
    for et, serie in (extra_vista or {}).items():
        vista[et] = list(serie) if len(serie) == len(vista) else None
    cfg = {et: _col_cfg(et, tipo, op, ay) for et, _, tipo, op, ay in spec}
    cfg["ID"] = st.column_config.NumberColumn("ID", format="%d", disabled=True, width="small")
    cfg[MARCA] = st.column_config.CheckboxColumn(MARCA, help="Marque para borrar", width="small")
    if filtrar:
        vista = filtro_tabla(vista, key)
    puede = puede_editar()
    borra = permitir_borrar and tabla in V6.PAPELERA and PAP.puede_borrar(usuario, tabla)
    if not puede and not borra:
        _tabla(vista, hide_index=True, width="stretch", column_config=cfg, height=height or "auto")
        aviso_solo_lectura()
        return
    permitir_agregar = permitir_agregar and puede
    vista = _con_marca(vista, key, borra)
    version = ss.get(f"{key}_v", 0)
    k = f"{key}_{version}_{_huella_filas(vista)}"
    deshab = ["ID"] + list(solo_lectura_cols) + list((extra_vista or {}).keys()) + ([] if puede else [et for et, *_ in spec])
    _editor(vista, key=k, hide_index=True, width="stretch", num_rows="add" if permitir_agregar else "fixed",
            disabled=deshab, column_config=cfg, height=height or "auto")
    estado = ss.get(k) or {}
    mapa = {et: campo for et, campo, *_ in spec}
    editadas, nuevas = {}, []
    for idx, cols in (estado.get("edited_rows") or {}).items():
        c = {mapa[col]: val for col, val in cols.items() if col in mapa}
        if c:
            editadas[int(vista.iloc[int(idx)]["ID"])] = c
    if permitir_agregar:
        for fila in estado.get("added_rows") or []:
            n = {mapa[col]: val for col, val in fila.items() if col in mapa}
            if any(not R.es_vacio(v) and v is not False for v in n.values()):
                nuevas.append(n)

    def limpiar():
        ss[f"{key}_v"] = version + 1
        ss.pop(f"{key}_todas", None)
    borrar_marcadas(tabla, _marcadas(vista, estado.get("edited_rows") or {}), usuario, modulo, k, limpiar)
    if not editadas and not nuevas:
        st.caption("✏️ Doble clic para editar" + (" · fila vacía al final para agregar" if permitir_agregar else "") +
                   (f" · marque {MARCA} para borrar" if borra and len(vista) else "") + ".")
        return
    with st.container(border=True):
        partes = [f"{n} {t}" for n, t in ((len(nuevas), "nueva(s)"), (len(editadas), "editada(s)")) if n]
        st.markdown("**Cambios sin guardar: " + ", ".join(partes) + ".**")
        motivo = U.campo_motivo(f"{k}_motivo")
        ok = U.clausula_responsabilidad(usuario, f"{k}_cl")
        c1, c2 = st.columns(2)
        guardar = c1.button(etiqueta_guardar, type="primary", key=f"{k}_save", width="stretch",
                            disabled=not (ok and len(motivo.strip()) >= 5))
        if c2.button("↩️ Descartar", key=f"{k}_desc", width="stretch"):
            limpiar()
            st.rerun()
    if guardar:
        ok2, msg, errores = db.guardar_gestion(tabla, nuevas, editadas, [], usuario, motivo, modulo, fijos)
        if not ok2:
            st.error(msg)
            for e in errores:
                st.warning(e)
            return
        limpiar()
        flash(msg)
        st.rerun()


def selector_nivel_html(n) -> str:
    """Nivel de permiso con su icono."""
    return {0: "⛔ Sin acceso", 1: "👁️ Ver", 2: "✏️ Editar", 3: "⭐ Director", 4: "👑 Maestro"}.get(int(n or 0), "—")


# ============================================================
# Personas (Licencias y Mi equipo)
# ============================================================
def campos_contacto(key: str, columnas=None) -> tuple[str, str, str]:
    """Celular, WhatsApp (con la casilla «es el mismo») y correo. Devuelve los tres textos."""
    a, b, c = columnas or st.columns(3)
    cel = a.text_input("Celular", key=f"{key}_cel", placeholder="300 123 4567")
    mismo = b.checkbox("El WhatsApp es el mismo celular", value=True, key=f"{key}_mismo")
    wa = cel if mismo else b.text_input("WhatsApp (10 números)", key=f"{key}_wa", placeholder="300 123 4567")
    return cel, wa, c.text_input("Correo", key=f"{key}_mail")


def formulario_contacto(u, key: str, areas: list[str], area_fija: str | None = None) -> None:
    """Agrega una persona SIN acceso al sistema: nombre, cédula, cargo, área, líder y contacto."""
    a, b, c = st.columns(3)
    ced = a.text_input("Cédula *", max_chars=12, key=f"{key}_ced")
    nombre = b.text_input("Nombre completo *", key=f"{key}_nom")
    cargo = c.text_input("Cargo", key=f"{key}_cargo")
    area = area_fija or a.selectbox("Área", areas, key=f"{key}_area")
    jefes = {r["cedula"]: r["nombre"] for r in db.consulta("SELECT cedula, nombre FROM usuarios WHERE activo=1 AND eliminado=0 AND (es_director=1 OR rol='GERENCIA') ORDER BY nombre")}
    op = [""] + list(jefes)
    jefe = b.selectbox("Líder", op, index=op.index(u["cedula"]) if u["cedula"] in op else 0, format_func=lambda x: jefes.get(x, "—"), key=f"{key}_jefe")
    cel, wa, mail = campos_contacto(key)
    if st.button("Agregar persona", type="primary", key=f"{key}_ok", disabled=not (R.solo_digitos(ced) and R.texto(nombre))):
        ok, msg = db.crear_contacto(ced, nombre, u, area, cargo, jefe, cel, wa, mail)
        if ok:
            for k in ("ced", "nom", "cargo", "cel", "wa", "mail"):
                ss.pop(f"{key}_{k}", None)
            flash(msg)
            st.rerun()
        st.error(msg)


def editor_personas(vista: pd.DataFrame, u, key: str, mapa: dict, column_config: dict, bloqueadas=(), borrar=False) -> None:
    """Tabla de personas con buscador. Necesita las columnas ID y CÉDULA. Guarda con database.actualizar_usuario (respeta quién puede cambiar qué)."""
    vista = filtro_tabla(vista, key)
    if vista.empty:
        st.caption("Nadie coincide con ese filtro.")
        return
    puede = puede_editar()
    vista = _con_marca(vista, key, borrar and PAP.puede_borrar(u, "usuarios"))
    k = f"{key}_{ss.get(f'{key}_v', 0)}_{_huella_filas(vista)}"
    editables = {c for c in mapa if c not in bloqueadas} if puede else set()
    _editor(vista, key=k, hide_index=True, width="stretch", num_rows="fixed", disabled=[c for c in vista.columns if c not in editables | {MARCA}],
            column_config={"ID": None, MARCA: st.column_config.CheckboxColumn(MARCA, width="small", help="Marque para borrar"), **column_config})
    filas = (ss.get(k) or {}).get("edited_rows") or {}

    def limpiar():
        ss[f"{key}_v"] = ss.get(f"{key}_v", 0) + 1
        ss.pop(f"{key}_todas", None)
    cambios = {vista.iloc[int(i)]["CÉDULA"]: {mapa[c]: v for c, v in cols.items() if c in mapa} for i, cols in filas.items() if set(cols) & set(mapa)}
    if cambios:
        with st.container(border=True):
            pulsado, motivo = guardar_con_clausula(u, f"{k}_g", f"💾 Guardar cambios de {len(cambios)} persona(s)")
            if pulsado:
                errores, n = [], 0
                for ced, camb in cambios.items():
                    ok, msg = db.actualizar_usuario(ced, camb, u, motivo)
                    n += 1 if ok else 0
                    errores += [] if ok else [f"{ced}: {msg}"]
                limpiar()
                flash(f"{n} persona(s) actualizadas." if n else "", errores)
                st.rerun()
    borrar_marcadas("usuarios", _marcadas(vista, filas), u, "PERMISOS", k, limpiar)
