# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Sesión, ingreso y cambio de contraseña (sesion.py)

Para qué sirve: control de acceso. Ingreso con cédula y contraseña, cierre por inactividad, cambio obligatorio de la
clave temporal y revisión de que los permisos sigan vigentes en cada clic.
"""
from __future__ import annotations

import time

import streamlit as st

import database as db
import rules_engine as R
import ui_styles as U
import vision_ocr as V
from ui_comun import flash, ss


def cerrar_sesion(motivo=None):
    """Borra todo lo de la sesión y, si hay motivo, lo muestra en el ingreso."""
    u = ss.get("usuario")
    if u:
        try:
            db.auditar(u, "SEGURIDAD", "usuarios", u["cedula"], "LOGOUT", motivo=motivo or "Cierre de sesión")
        except Exception:
            pass
    for k in list(ss.keys()):
        del ss[k]
    if motivo:
        ss["aviso_login"] = motivo


def validar_sesion() -> dict | None:
    """Persona conectada con sus permisos al día, o None. Se ejecuta en cada clic."""
    u = ss.get("usuario")
    if not u:
        return None
    limite = int(db.get_param("sesion_minutos", 30) or 30) * 60
    if time.time() - ss.get("ultimo_mov", time.time()) > limite:
        cerrar_sesion("La sesión se cerró por inactividad.")
        return None
    fresco = db.refrescar_usuario(u)
    if not fresco or not R.a_int(fresco.get("activo"), 1) or fresco.get("rol") != u.get("rol"):
        cerrar_sesion("Sus permisos cambiaron o la cuenta fue desactivada. Ingrese de nuevo.")
        return None
    ss["usuario"] = fresco
    ss["ultimo_mov"] = time.time()
    return fresco


def _sin_gerencia() -> bool:
    """Primer arranque sin la clave de Gerencia: explica qué falta en vez de mostrar un ingreso que no sirve."""
    if db.hay_usuarios():
        return False
    if db.clave_gerencia_configurada():
        db.sembrar_gerencia()
        if db.hay_usuarios():
            return False
    st.warning("Falta un paso para poder ingresar: crear la clave de Gerencia.")
    st.markdown("1. En Streamlit abra **Manage app → Settings → Secrets** (en un servidor propio, el archivo `.streamlit/secrets.toml`).\n"
                "2. Escriba `GERENCIA_CEDULA = \"su cédula\"` y `GERENCIA_PASSWORD = \"una clave propia\"`.\n"
                "3. La clave necesita 10 caracteres o más, con mayúscula, minúscula, número y símbolo. No use la del ejemplo.\n"
                "4. Guarde y recargue esta página.")
    return True


def vista_login():
    """Pantalla de ingreso."""
    c1, c2 = st.columns([1.2, 1], gap="large")
    with c1:
        U.html(f'<div class="login-panel"><div class="login-logo">{U.logo_img(230, negativo=True)}</div>'
               '<div class="lt">Núcleo Unificado de Operaciones</div>'
               '<div class="lc">Documentos de vuelo, contabilidad, archivo de la Aerocivil, licencias, solicitudes y metas '
               'en un solo lugar. Cada dato queda con el nombre de quien lo confirma.</div>'
               f'<div class="login-avion">{U.svg_avion(190, "rgba(255,255,255,.08)", 35, "rgba(244,180,26,.55)")}</div>'
               '<div class="login-pie">El cielo nos une · Moon Aerolínea</div></div>')
    with c2:
        U.html('<div style="height:20px"></div>')
        st.markdown("### Ingreso seguro")
        st.caption("Ingrese con su número de cédula y contraseña personal.")
        if ss.get("aviso_login"):
            st.info(ss.pop("aviso_login"))
        if _sin_gerencia() and not db.maestro_configurado():
            return
        with st.form("login", border=True):
            cedula = st.text_input("Número de cédula", max_chars=12, placeholder="Solo números")
            clave = st.text_input("Contraseña", type="password", max_chars=128)
            entrar = st.form_submit_button("Ingresar", type="primary", width="stretch")
        if entrar:
            with st.spinner("Verificando credenciales…"):
                u, msg = db.autenticar(cedula, clave)
            if u:
                ss["usuario"], ss["ultimo_mov"] = u, time.time()
                st.rerun()
            st.error(msg)
        ok, msg_ia = V.ia_disponible()
        st.caption(("🤖 " if ok else "✍️ ") + msg_ia)
        st.caption("¿Olvidó su clave? Gerencia la restablece. Si Gerencia la olvidó, los propietarios usan el usuario maestro.")


def vista_cambio_clave(u, obligatorio=True):
    """Cambio de contraseña; obligatorio la primera vez."""
    if obligatorio:
        U.page_title("Establezca su contraseña personal")
        st.warning("Por seguridad debe cambiar la clave temporal antes de usar el sistema.")
    with st.form("cambio_clave", border=True):
        actual = st.text_input("Contraseña actual / temporal", type="password", max_chars=128)
        nueva = st.text_input("Nueva contraseña", type="password", max_chars=128)
        confirma = st.text_input("Confirmar nueva contraseña", type="password", max_chars=128)
        st.caption("Mínimo 10 caracteres con mayúscula, minúscula, número y símbolo. No use su cédula ni su nombre.")
        enviar = st.form_submit_button("Guardar contraseña", type="primary", width="stretch")
    if enviar:
        if nueva != confirma:
            st.error("La confirmación no coincide.")
            return
        ok, errores = db.cambiar_clave(u["cedula"], actual, nueva)
        if ok:
            ss["usuario"] = db.obtener_usuario(u["cedula"])
            flash("Contraseña actualizada.")
            st.rerun()
        for e in errores:
            st.error(e)
