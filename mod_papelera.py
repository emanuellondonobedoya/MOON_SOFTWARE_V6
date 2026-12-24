# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Papelera (mod_papelera.py)

Para qué sirve: ver lo que se borró, recuperarlo, borrar información vieja por fechas y, solo Gerencia, eliminar del todo o cambiar
los días que se conserva. Las reglas (qué se puede borrar y qué se va con cada cosa) están en papelera.py y esquema_v6.PAPELERA.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import database as db
import papelera as PAP
import rules_engine as R
import ui_comun as C
import ui_styles as U
from ui_comun import _editor, flash, ss


def modulo_papelera(u):
    """Pantalla del menú «Papelera». La ve cualquiera que pueda borrar algo; cada quien ve lo suyo y Gerencia ve todo."""
    U.encabezado("papelera")
    pestanas = ["🗑️ En la papelera", "📅 Borrar por fechas"] + (["⚙️ Días y vaciado"] if u.get("es_maestro") else [])
    tabs = st.tabs(pestanas)
    with tabs[0]:
        _contenido(u)
    with tabs[1]:
        _por_fechas(u)
    if len(tabs) > 2:
        with tabs[2]:
            _configurar(u)


def _contenido(u):
    """Lista de lo borrado, con casillas para recuperar o (Gerencia) eliminar del todo."""
    df = PAP.listar(u)
    if df.empty:
        U.vacio("🗑️", "La papelera está vacía", "Lo que borre en cualquier módulo aparece aquí y se puede recuperar.")
        return
    U.kpi_fila([{"label": "En la papelera", "value": f"{len(df)}"},
                {"label": "Se eliminan en 7 días o menos", "value": f"{int((df['dias'] <= 7).sum())}", "tono": "alerta" if (df["dias"] <= 7).any() else "bien"}])
    v = pd.DataFrame({"ID": df["id"].astype(int), "QUÉ ES": df["etiqueta"], "DETALLE": df["detalle"], "FECHA DEL DATO": df["fecha_dato"], "LO BORRÓ": df["borrado_por_nombre"],
                      "MOTIVO": df["motivo"], "BORRADO EL": df["fecha_borrado"].str[:16], "DÍAS QUE LE QUEDAN": df["dias"].astype(int)})
    v = C.filtro_tabla(v, "pap")
    if v.empty:
        return
    todas = st.toggle(f"Marcar las {len(v)} que se ven", key="pap_todas")
    v.insert(0, "✔", bool(todas))
    k = f"pap_ed_{ss.get('pap_v', 0)}_{C._huella_filas(v)}"
    ed = _editor(v, key=k, hide_index=True, width="stretch", height=430, disabled=[c for c in v.columns if c != "✔"],
                 column_config={"ID": None, "✔": st.column_config.CheckboxColumn(width="small")})
    ids = ed.loc[ed["✔"], "ID"].astype(int).tolist()
    if not ids:
        st.caption("Marque lo que quiere recuperar" + (" o eliminar del todo." if u.get("es_maestro") else "."))
        return

    def fin(msg, errores=()):
        ss["pap_v"] = ss.get("pap_v", 0) + 1
        ss.pop("pap_todas", None)
        flash(msg, list(errores))
        st.rerun()
    c1, c2 = st.columns(2)
    if c1.button(f"↩️ Recuperar {len(ids)}", type="primary", key="pap_rec", width="stretch"):
        n, err = PAP.recuperar(ids, u)
        fin(f"{n} registro(s) recuperados." if n else "", err)
    if u.get("es_maestro"):
        with c2.popover(f"❌ Eliminar {len(ids)} del todo", width="stretch"):
            st.markdown("**No se podrá recuperar.** También se borran sus fotos y PDF. Solo queda constancia de quién lo eliminó y cuándo.")
            if st.checkbox("Entiendo que no se puede deshacer", key="pap_seguro") and st.button("Eliminar del todo", key="pap_elim", type="primary"):
                n, msg = PAP.eliminar_definitivo(ids, u)
                fin(msg)


def _por_fechas(u):
    """Envía a la papelera un grupo completo de información entre dos fechas."""
    grupos = PAP.grupos_para(u)
    if not grupos:
        st.info("Aún no tiene permiso para borrar. Lo dan su director o Gerencia en «Mi equipo → Permisos».")
        return
    st.caption("Útil para liberar espacio: primero descargue el Excel del periodo en su módulo y después borre aquí.")
    grupo = st.selectbox("Qué desea borrar", grupos, key="pap_grupo")
    desde, hasta = C.rango_fechas("pap_rg", defecto="Personalizado")
    ids = PAP.ids_en_rango(u, grupo, desde, hasta)
    if not ids:
        st.caption(f"No hay «{grupo}» que usted pueda borrar entre el {desde:%d/%m/%Y} y el {hasta:%d/%m/%Y}.")
        return
    from esquema_v6 import GRUPOS_RANGO
    C.borrar_marcadas(GRUPOS_RANGO[grupo], ids, u, None, f"pap_rango_{grupo}")


def _configurar(u):
    """Días que dura la papelera y botón para vaciarla. Solo Gerencia."""
    dias = R.a_int(db.get_param("papelera_dias"), 30)
    c1, c2 = st.columns([1, 2], vertical_alignment="bottom")
    nuevo = c1.number_input("Días que se conserva lo borrado", 0, 3650, dias, key="pap_dias", help="Vale para lo que se borre de aquí en adelante")
    if c2.button("Guardar días", key="pap_dias_g", disabled=nuevo == dias, type="primary"):
        ok, msg = PAP.cambiar_plazo(nuevo, u)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()
    meses = R.a_int(db.get_param("buzon_meses_minimo"), 12)
    st.caption(f"Los casos cerrados del buzón se conservan como mínimo {meses} meses aunque se borren antes, por si hay un proceso legal.")
    n = len(PAP.listar(u))
    U.titulo("Vaciar la papelera")
    if not n:
        st.caption("No hay nada que vaciar.")
        return
    st.markdown(f"Elimina del todo **{n} registro(s)** con sus fotos y PDF. No se puede deshacer.")
    if st.text_input("Escriba VACIAR para confirmar", key="pap_conf").strip().upper() == "VACIAR" and st.button("❌ Vaciar la papelera", key="pap_vaciar", type="primary"):
        flash(PAP.vaciar(u)[1])
        st.rerun()
