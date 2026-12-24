# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Personas: mi perfil, directorio y organigrama (mod_personas.py)

Para qué sirve: cada persona sube su foto y sus datos de contacto (y decide si se ven), busca a sus compañeros por área
o cargo, les escribe por WhatsApp y ve el organigrama. También aquí se cambian el color (claro u oscuro) y la contraseña.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import database as db
import datos_v5 as DV
import rules_engine as R
import rules_v5 as RV
import ui_comun as C
import ui_styles as U
import vision_ocr as V
from sesion import vista_cambio_clave
from ui_comun import _tabla, flash


def modulo_cuenta(u):
    """Mi perfil: permisos, color, contacto, foto y contraseña."""
    U.encabezado("cuenta")
    c1, c2 = st.columns([1, 1.3], gap="large")
    with c1:
        with st.container(border=True):
            st.markdown(f"**{u['nombre']}**")
            st.caption(f"C.C. {u['cedula']} · Rol {u['rol']}" + (f" · {u['cargo']}" if u.get("cargo") else "") +
                       (f" · Área {u['area']}" if u.get("area") else ""))
            if u.get("maestro"):
                st.caption("Usuario maestro: no tiene perfil ni permisos propios.")
        with st.container(border=True):
            st.markdown("**Mis permisos**")
            filas = [{"MÓDULO": R.MODULOS_PERMISO[m], "NIVEL": C.selector_nivel_html(n)}
                     for m, n in (u.get("permisos") or {}).items()]
            _tabla(pd.DataFrame(filas), hide_index=True, width="stretch")
        with st.container(border=True):
            st.markdown("**Color de la aplicación**")
            oscuro = st.toggle("Modo oscuro", value=u.get("tema") == "OSCURO", key="cta_tema",
                               help="Solo cambia el color de la pantalla en su equipo. Cada persona elige el suyo.")
            nuevo = "OSCURO" if oscuro else "CLARO"
            if nuevo != st.session_state.get("_tema"):
                st.session_state["_tema"] = nuevo
                DV.guardar_preferencia(u, "tema", nuevo)
                st.rerun()
    with c2:
        if u.get("maestro"):
            st.info("La clave del usuario maestro se cambia en los secretos del servidor, no aquí.")
            return
        st.markdown("**Mi perfil y contacto**")
        p = db.consulta("SELECT * FROM usuarios WHERE cedula=?", (u["cedula"],))[0]
        if p.get("foto_ruta"):
            foto = V.leer_evidencia(p["foto_ruta"])
            if foto:
                st.image(foto, width=120)
        with st.form("perfil", border=True):
            a, b = st.columns(2)
            tel = a.text_input("Teléfono", p.get("telefono") or "")
            wa = b.text_input("WhatsApp (10 números)", p.get("whatsapp") or "", placeholder="300 123 4567")
            ext = a.text_input("Extensión", p.get("extension") or "")
            mail = b.text_input("Correo", p.get("email") or "")
            mostrar = st.checkbox("Autorizo que mis compañeros vean mi teléfono, WhatsApp y correo en el directorio "
                                  "(Ley 1581 de 2012).", value=bool(p.get("mostrar_contacto")))
            foto_nueva = st.file_uploader("Foto (JPG o PNG)", type=["jpg", "jpeg", "png", "webp"])
            guardar = st.form_submit_button("Guardar mi perfil", type="primary")
        if guardar:
            ok, msg = DV.guardar_perfil(u, tel, wa, ext, mail, mostrar, foto_nueva.getvalue() if foto_nueva else None)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
        st.divider()
        vista_cambio_clave(u, obligatorio=False)


def modulo_directorio(u):
    """Personas activas con su contacto (si lo autorizaron) y organigrama."""
    U.encabezado("directorio")
    personas = [r for r in DV.directorio() if r["cedula"] != u["cedula"]] + [r for r in DV.directorio() if r["cedula"] == u["cedula"]]
    c1, c2 = st.columns([2, 1])
    buscar = c1.text_input("Buscar por nombre, cargo o área", key="dir_q", placeholder="Ej.: Contabilidad, Ana…")
    areas = sorted({R.texto(r["area"]) for r in personas if R.texto(r["area"])})
    area = c2.selectbox("Área", ["Todas"] + areas, key="dir_area")
    tab1, tab2 = st.tabs(["👥 Personas", "🗂️ Organigrama"])
    with tab1:
        lista = [r for r in personas if (area == "Todas" or r["area"] == area) and
                 (not buscar or buscar.lower() in " ".join(str(r.get(k) or "") for k in ("nombre", "cargo", "area")).lower())]
        if not lista:
            U.vacio("📇", "Nadie coincide con la búsqueda", "Pruebe con otra palabra o quite el filtro de área.")
        cols = st.columns(3)
        for i, r in enumerate(lista):
            with cols[i % 3]:
                with st.container(border=True):
                    foto = V.leer_evidencia(r["foto_ruta"]) if r.get("foto_ruta") else None
                    if foto:
                        st.image(foto, width=64)
                    st.markdown(f"**{r['nombre']}**")
                    st.caption(f"{r.get('cargo') or '—'} · {r.get('area') or '—'}")
                    wa = R.texto(r.get("whatsapp"))
                    link = RV.enlace_whatsapp(wa) if wa else None
                    if link:
                        st.link_button("💬 WhatsApp", link, width="stretch")
                    elif r.get("telefono"):
                        st.caption(f"Teléfono: {r['telefono']}")
                    if r.get("extension"):
                        st.caption(f"Extensión {r['extension']}")
                    if r.get("email"):
                        st.caption(f"Correo: {r['email']}")
    with tab2:
        st.caption("Cada cuadro es una persona. La flecha va del jefe al equipo.")
        g = ["digraph G {", 'graph [rankdir=TB, fontname="Helvetica", bgcolor="transparent"]', 'node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10, '
             f'fillcolor="{U.tk("SUAVE")}", color="{U.tk("LINE2")}", fontcolor="{U.tk("INK")}"]', f'edge [color="{U.tk("MUTED")}"]']
        ids = {r["cedula"]: i for i, r in enumerate(personas)}        # número propio: la cédula no se escribe en la página
        for r in personas:
            etq = f"{r['nombre']}\\n{r.get('cargo') or ''}".replace('"', "'")
            g.append(f'"n{ids[r["cedula"]]}" [label="{etq}"]')
        for r in personas:
            if r.get("jefe_cedula") in ids:
                g.append(f'"n{ids[r["jefe_cedula"]]}" -> "n{ids[r["cedula"]]}"')
        g.append("}")
        if ids:
            st.graphviz_chart("\n".join(g), width="stretch")
        else:
            U.vacio("🗂️", "Sin personas activas", "Gerencia crea las personas en Mi equipo.")
