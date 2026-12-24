# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Buzón de quejas y denuncias (mod_buzon.py)

Para qué sirve: contar algo que está mal, de forma confidencial o anónima. Si es anónimo, el sistema NO guarda nombre,
cédula ni hora exacta, y no escribe nada en el historial de cambios. Se entrega un código BZ-… para seguir el caso.
Solo lo leen las personas que Gerencia eligió (permiso «Buzón»). Quien denuncia puede excluir a personas concretas.
Un caso cerrado se puede borrar: va a la papelera y se conserva un mínimo de meses (parámetro buzon_meses_minimo) por si hay un proceso legal.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import database as db
import datos_v5 as DV
import rules_engine as R
import rules_v5 as RV
import esquema_v5 as ESQ
import ui_comun as C
import ui_styles as U
import vision_ocr as V
from ui_comun import flash


def modulo_buzon(u):
    """Pantalla del buzón. La pestaña de casos solo aparece a quienes Gerencia autorizó."""
    U.encabezado("buzon")
    lector = db.puede(u, "buzon")
    tabs = st.tabs(["✉️ Enviar una queja o denuncia", "🔎 Consultar con mi código"] + (["🔐 Casos recibidos"] if lector else []))
    with tabs[0]:
        _enviar(u)
    with tabs[1]:
        _consultar()
    if lector:
        with tabs[2]:
            _casos(u)


def _enviar(u):
    """Formulario para contar lo que pasó, con soportes y personas que no deben leerlo."""
    cats = [c["nombre"] for c in db.consulta("SELECT nombre FROM buzon_categorias WHERE activo=1 ORDER BY id")] or list(ESQ.CATEGORIAS_BUZON)
    st.caption("Escriba lo que pasó. Puede adjuntar fotos o PDF. Las fotos se limpian de datos ocultos (ubicación, autor).")
    anonimo = st.toggle("Enviar de forma anónima", value=True, key="bz_anon",
                        help="Si lo activa, el sistema no guarda su cédula, su nombre ni la hora exacta.")
    with st.form("bz_form", border=True):
        cat = st.selectbox("¿De qué se trata?", cats, key="bz_cat")
        desc = st.text_area("Cuente qué pasó", height=160, key="bz_desc", max_chars=8000)
        adj = st.file_uploader("Soportes (opcional)", accept_multiple_files=True, type=["pdf", "jpg", "jpeg", "png", "webp"], key="bz_adj")
        personas = DV.directorio()
        excl_nombres = st.multiselect("¿Hay personas que NO deban leer este caso? (opcional)", [p["nombre"] for p in personas if p["cedula"] != (u or {}).get("cedula")],
                                      key="bz_excl", help="Si la denuncia es sobre alguien, márquelo aquí.")
        excluir = [p["cedula"] for p in personas if p["nombre"] in excl_nombres]
        enviar = st.form_submit_button("Enviar", type="primary")
    if enviar:
        raws = [a.getvalue() for a in adj or []]
        ok, msg = DV.crear_caso(None if anonimo else u, cat, desc, raws, excluir)
        if ok:
            st.success(f"Su caso quedó registrado. **Guarde este código de seguimiento:** `{msg}`")
            st.caption("No lo podemos recuperar si lo pierde. Con él puede ver el estado y responder sin identificarse.")
        else:
            st.error(msg)


def _consultar():
    """Estado del caso con el código, y mensajes sin identificarse."""
    codigo = st.text_input("Código de seguimiento (BZ-…)", key="bz_cod")
    if not codigo.strip():
        st.caption("Escriba el código que recibió al enviar el caso.")
        return
    c = DV.caso_por_codigo(codigo)
    if not c:
        st.error("No encontramos un caso con ese código. Revise que esté completo.")
        return
    st.markdown(f"**Caso {c['categoria']}** · recibido el {c['fecha']} · estado: **{c['estado']}**")
    st.write(c["descripcion"])
    if R.texto(c.get("respuesta")):
        st.info("Respuesta del comité: " + c["respuesta"])
    for m in DV.mensajes_caso(c["id"]):
        st.markdown(f"**{m['autor'].title()}** · {m['fecha']}: {m['texto']}")
    with st.form("bz_resp", border=True):
        txt = st.text_input("Escribir un mensaje de seguimiento (sin nombre ni cédula)", key="bz_resp_txt")
        if st.form_submit_button("Enviar mensaje"):
            ok, msg = DV.escribir_en_caso(c["id"], "QUIEN RADICÓ", txt)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()


def _casos(u):
    """Casos que esta persona puede leer: estado, respuesta, conversación y borrado de los cerrados."""
    casos = DV.casos_para(u)
    cont = pd.Series([c["estado"] for c in casos], dtype=object).value_counts().to_dict()   # solo los suyos: un total mayor delataría un caso oculto
    U.kpi_fila([{"label": "Pendientes", "value": f"{cont.get('PENDIENTE', 0)}", "tono": "alerta" if cont.get("PENDIENTE") else ""},
                {"label": "En trámite", "value": f"{cont.get('EN TRÁMITE', 0)}"},
                {"label": "Resueltos", "value": f"{cont.get('RESUELTO', 0)}"}])
    if u.get("maestro"):
        sin = [c for c in casos if c.get("sin_lector")]
        if sin:
            st.warning(f"{len(sin)} caso(s) quedaron sin lector disponible: Gerencia debe asignar a alguien.")
    if not casos:
        U.vacio("🔐", "Sin casos para usted", "Si alguien excluyó su nombre de un caso, ese caso no aparece aquí.")
        return
    ver = st.segmented_control("Ver", ["Abiertos", "Cerrados"], default="Abiertos", key="bz_ver", required=True)
    casos = [c for c in casos if (c["estado"] in RV.CERRADOS) == (ver == "Cerrados")]
    if not casos:
        st.caption("No hay casos en esa lista.")
        return
    if ver == "Cerrados":
        meses = R.a_int(db.get_param("buzon_meses_minimo"), 12)
        st.caption(f"Los casos borrados se conservan al menos {meses} meses en la papelera, por si hay un proceso legal.")
        C.tabla_borrable(pd.DataFrame([{"ID": c["id"], "CASO": f"#{c['id']}", "TEMA": c["categoria"], "RECIBIDO": c["fecha"], "ESTADO": c["estado"], "CERRADO": c["fecha_cierre"]}
                                       for c in casos]), tabla="buzon_casos", key="bz_t", usuario=u, modulo="BUZON")
    etiquetas = {c["id"]: f"#{c['id']} · {c['categoria']} · {c['fecha']} · {c['estado']}" for c in casos}
    sel = st.selectbox("Abrir caso", list(etiquetas), format_func=etiquetas.get, key=f"bz_sel_{ver}")
    c = next(x for x in casos if x["id"] == sel)
    st.write(c["descripcion"])
    st.caption("Anónimo" if c["anonimo"] else f"Radicado por {c.get('nombre')} · C.C. {c.get('cedula')}")
    for ruta in DV.adjuntos_caso(sel):
        raw = V.leer_evidencia(ruta)
        if raw:
            st.download_button("📎 Descargar soporte", raw, "soporte." + ruta.rsplit(".", 1)[-1], key=f"bz_dl_{ruta[-12:]}")
    for m in DV.mensajes_caso(sel):
        st.markdown(f"**{m['autor'].title()}** · {m['fecha']}: {m['texto']}")
    if db.puede(u, "buzon", R.EDITAR) and c["estado"] not in RV.CERRADOS:
        sig = list(RV.FLUJO["PQRS"].get(c["estado"], ()))
        n1, n2 = st.columns([1, 2])
        nuevo = n1.selectbox("Nuevo estado", sig, key="bz_est")
        resp = n2.text_input("Respuesta (obligatoria si cierra)", key="bz_resp_c")
        if st.button("Guardar estado", key="bz_guardar"):
            ok, msg = DV.estado_caso(u, sel, nuevo, resp)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
        t = st.text_input("Responder en el caso (el autor verá «Comité»)", key="bz_msg")
        if st.button("Enviar respuesta", key="bz_msg_btn") and t:
            DV.escribir_en_caso(sel, "COMITÉ", t)
            st.rerun()
