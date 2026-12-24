# -*- coding: utf-8 -*-
"""
Moon Aerolínea · PQRS y solicitudes de compra (mod_solicitudes.py)

Para qué sirve: radicar una petición, queja, reclamo, sugerencia o tarea para otra área, y pedir una compra.
Cada solicitud tiene número (PQRS-2026-0001 o COMPRA-2026-0001), fecha que no se puede cambiar y un historial de estados.
Quien pidió ve en qué va, la fecha estimada de entrega y las observaciones. Quien atiende tiene un semáforo con lo que se vence.
Una solicitud cerrada (resuelta, entregada o rechazada) se puede borrar: va a la papelera.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

import database as db
import datos_v5 as DV
import exports as X
import rules_engine as R
import rules_v5 as RV
import rules_v6 as R6
import ui_comun as C
import ui_styles as U
import vision_ocr as V
from ui_comun import _tabla, flash

ETIQUETA = {"PQRS": "PQRS", "COMPRA": "compra"}
NOMBRE_ESTADO = {"EN COMPRA": "EN PROCESO DE COMPRA"}          # como lo lee la persona


def _estado(e) -> str:
    """Icono y nombre del estado."""
    return f"{RV.ICONO_SOL.get(e, '')} {NOMBRE_ESTADO.get(e, e)}"


def _dia(v) -> str:
    """Fecha corta: 24/12/2026."""
    f = R.parse_fecha(str(v)[:10]) if v else None
    return f"{f:%d/%m/%Y}" if f else "—"


def modulo_solicitudes(u, familia="PQRS"):
    """Pantalla de PQRS o de compras (comparten el mismo motor)."""
    U.encabezado("solicitudes" if familia == "PQRS" else "compras")
    tipos = [t["nombre"] for t in db.consulta("SELECT nombre FROM tipos_solicitud WHERE activo=1 AND familia=? ORDER BY id", (familia,))]
    atiende = _puede_ver_bandeja(u, familia)
    tabs = st.tabs([f"➕ Nueva {ETIQUETA[familia]}", "📋 Mis solicitudes"] + (["📥 Atender"] if atiende else []))
    with tabs[0]:
        _nueva(u, familia, tipos)
    with tabs[1]:
        _mias(u, familia)
    if atiende:
        with tabs[2]:
            _atender(u, familia)


def _puede_ver_bandeja(u, familia) -> bool:
    """Compras: quien aprueba o gestiona. PQRS: quien atiende su área, o quien fue asignado como responsable de alguna."""
    if u.get("es_maestro"):
        return True
    if familia == "COMPRA":
        return db.puede(u, "compras_aprobar", R.EDITAR) or db.puede(u, "compras", R.EDITAR)
    asignada = db.consulta("SELECT 1 FROM solicitudes WHERE eliminado=0 AND familia='PQRS' AND responsable_cedula=? LIMIT 1", (u["cedula"],))
    return db.puede(u, "pqrs", R.EDITAR) or bool(asignada)


# ============================================================
# Radicar
# ============================================================
def _nueva(u, familia, tipos):
    """Formulario para radicar, con los datos de contacto y el líder de quien pide."""
    if not tipos:
        st.info("Gerencia debe crear los tipos de solicitud en Configuración.")
        return
    areas = db.areas_empresa()
    yo = (db.consulta("SELECT telefono, whatsapp, email, area, jefe_cedula FROM usuarios WHERE cedula=?", (u["cedula"],)) or [{}])[0]
    lideres = {r["cedula"]: r["nombre"] for r in db.consulta("SELECT cedula, nombre FROM usuarios WHERE activo=1 AND eliminado=0 AND (es_director=1 OR rol='GERENCIA') ORDER BY nombre")}
    with st.form(f"nueva_{familia}", border=True, clear_on_submit=False):
        a, b = st.columns(2)
        tipo = a.selectbox("Tipo", tipos)
        destino = b.selectbox("Área que debe responder", areas) if familia == "PQRS" else "COMPRAS"
        asunto = st.text_input("¿Qué necesita? *", max_chars=200, placeholder="En pocas palabras")
        descripcion = st.text_area("Explique el motivo *", height=120, placeholder="Qué pasó, desde cuándo y por qué lo necesita.")
        a, b, c = st.columns(3)
        urgencia = a.selectbox("Urgencia", ["NORMAL", "ALTA", "URGENTE"])
        requerida = b.date_input("¿Para cuándo la necesita?", None, format="DD/MM/YYYY")
        cantidad = c.text_input("Cantidad") if familia == "COMPRA" else None
        st.markdown("**Sus datos, para poder responderle**")
        a, b, c, d = st.columns(4)
        tel = a.text_input("Celular", yo.get("whatsapp") or yo.get("telefono") or "")
        mail = b.text_input("Correo", yo.get("email") or "")
        mia = R.texto(yo.get("area") or u.get("area"))
        origen = c.selectbox("Su área", areas, index=areas.index(mia) if mia in areas else 0)
        op = [""] + list(lideres)
        lider = d.selectbox("Su líder", op, index=op.index(yo["jefe_cedula"]) if yo.get("jefe_cedula") in op else 0, format_func=lambda x: lideres.get(x, "—"))
        adjuntos = st.file_uploader("Soportes (opcional: fotos o PDF)", accept_multiple_files=True, type=["pdf", "jpg", "jpeg", "png", "webp"])
        enviar = st.form_submit_button("Enviar solicitud", type="primary")
    if enviar:
        adj = [(x.name, x.getvalue(), x.name.rsplit(".", 1)[-1].lower()) for x in adjuntos or []]
        ok, msg = DV.crear_solicitud(u, tipo, destino, asunto, descripcion, urgencia, cantidad, requerida, adj, tel, mail, lider, origen)
        if ok:
            flash(f"Quedó radicada con el número {msg}. Puede seguirla en «Mis solicitudes».")
            st.rerun()
        st.error(msg)


def _historial(sid):
    """Línea de tiempo de la solicitud."""
    ev = pd.DataFrame(DV.eventos(sid))
    _tabla(pd.DataFrame({"FECHA": ev["fecha"].str[:16], "ESTADO": ev["estado"].map(_estado), "QUIÉN": ev["usuario_nombre"], "COMENTARIO": ev["comentario"]}),
           hide_index=True, width="stretch")


def _mias(u, familia):
    """Lo que pidió la persona: estado, entrega estimada, observaciones y respuesta."""
    df = DV.df_solicitudes("s.solicitante_cedula=? AND s.familia=?", (u["cedula"], familia))
    if df.empty:
        U.vacio("📋", "Aún no ha pedido nada", "Use la primera pestaña para empezar.")
        return
    q = st.text_input("🔎 Buscar en mis solicitudes", key=f"mi_q_{familia}", placeholder="Número o asunto") if len(df) > 5 else ""
    for r in db._lista(df):
        if q and R.sin_tildes(q).lower() not in R.sin_tildes(f"{r['radicado']} {r['asunto']} {r['estado']}").lower():
            continue
        with st.container(border=True):
            a, b = st.columns([3, 1.3])
            a.markdown(f"**{r['asunto']}**  \n{r['radicado']} · {r['tipo']} · radicada el {_dia(r['fecha_radicado'])}")
            b.markdown(f"**{_estado(r['estado'])}**")
            if r["estado"] not in RV.CERRADOS:
                if r.get("fecha_estimada"):
                    b.markdown(f"📅 Entrega estimada: **{_dia(r['fecha_estimada'])}**")
                elif familia == "COMPRA":
                    b.caption("Sin fecha de entrega todavía")
            if R.texto(r.get("observacion")):
                st.markdown(f"📝 {r['observacion']}")
            if R.texto(r.get("respuesta")):
                st.info("Respuesta: " + r["respuesta"])
            with st.expander("Historial"):
                _historial(r["id"])


# ============================================================
# Atender
# ============================================================
def _atender(u, familia):
    """Bandeja de quien responde: semáforo, tabla con filtros, detalle, observaciones, estados y borrado de lo cerrado."""
    df = DV.df_solicitudes("s.familia=?", (familia,))
    if familia == "PQRS" and not u.get("es_maestro") and not df.empty:
        area = R.texto(u.get("area")) if db.puede(u, "pqrs", R.EDITAR) else None
        df = df[(df["area_destino"] == area) | (df["responsable_cedula"] == u["cedula"])]
    if df.empty:
        U.vacio("📥", "Nada por atender", "Aquí aparecen las solicitudes que le llegan a su área.")
        return
    abiertas = df[~df["estado"].isin(RV.CERRADOS)]
    n = abiertas["semaforo"].value_counts()
    U.kpi_fila([{"label": "Pendientes", "value": f"{len(abiertas)}"}] + [
        {"label": f"{R6.ICONO_SEMAFORO[k]} {et}", "value": f"{int(n.get(k, 0))}", "tono": tono if n.get(k, 0) else ""}
        for k, et, tono in (("VENCIDA", "Vencidas", "mal"), ("ROJO", "Por vencer", "mal"), ("AMARILLO", "Se acercan", "alerta"), ("VERDE", "Con tiempo", "bien"))] +
        ([{"label": "⚪ Sin fecha", "value": f"{int(n.get('SIN FECHA', 0))}"}] if n.get("SIN FECHA") else []))
    if familia == "COMPRA":
        _dias_compra(u)
    ver = st.segmented_control("Ver", ["Abiertas", "Cerradas", "Todas"], default="Abiertas", key=f"at_f_{familia}", required=True)
    v = {"Abiertas": abiertas, "Cerradas": df[df["estado"].isin(RV.CERRADOS)], "Todas": df}[ver].copy()
    if v.empty:
        st.caption("No hay solicitudes en esa lista.")
        return
    v["_o"] = v["semaforo"].map({k: i for i, k in enumerate(R6.ORDEN_SEMAFORO)})
    v = v.sort_values(["_o", "faltan", "id"])
    tabla = pd.DataFrame({"ID": v["id"].astype(int), "SEMÁFORO": [f"{R6.ICONO_SEMAFORO[s]} {s}" for s in v["semaforo"]], "NÚMERO": v["radicado"], "ESTADO": v["estado"].map(_estado),
                          "QUÉ PIDE": v["asunto"], "TIPO": v["tipo"], "URGENCIA": v["urgencia"], "QUIÉN PIDE": v["solicitante_nombre"], "ÁREA": v["area_origen"],
                          "LÍDER": v["lider_nombre"], "CELULAR": v["contacto_telefono"], "CORREO": v["contacto_email"], "RADICADA": v["fecha_radicado"].str[:10],
                          "LA NECESITA EL": v["fecha_requerida"], "ENTREGA ESTIMADA": v["fecha_estimada"], "DÍAS HÁBILES": v["dias"], "OBSERVACIÓN": v["observacion"]})
    if familia == "PQRS":
        tabla = tabla.rename(columns={"ENTREGA ESTIMADA": "RESPUESTA ESTIMADA"})
    if ver == "Cerradas":
        C.tabla_borrable(tabla.drop(columns=["SEMÁFORO"]), tabla="solicitudes", key=f"at_t_{familia}", usuario=u, modulo="SOLICITUDES")
    else:
        tabla = C.filtro_tabla(tabla, f"at_t_{familia}_{ver}")
        _tabla(tabla.drop(columns=["ID"]), hide_index=True, width="stretch", height=min(420, 74 + 35 * len(tabla)))
        if ver == "Abiertas":
            st.caption("Para borrar una solicitud primero ciérrela (resuelta, entregada o rechazada) y búsquela en «Cerradas».")
    C.descargar("⬇️ Descargar Excel", lambda: X.tabla(tabla.drop(columns=["ID"]), "PQRS" if familia == "PQRS" else "Compras", C.portada(
        "PQRS por atender" if familia == "PQRS" else "Solicitudes de compra", resumen=[("Solicitudes", len(tabla), "num"), ("Abiertas", len(abiertas), "num")],
        datos=[("Lista", ver)], titulo=f"{'PQRS' if familia == 'PQRS' else 'Solicitudes de compra'} al {db.hoy():%d/%m/%Y}")),
        f"Moon_{familia.title()}_{db.hoy():%Y%m%d}.xlsx", f"at_dl_{familia}")
    if not tabla.empty:
        U.titulo("Abrir una solicitud")
        et = {int(r["ID"]): f"{r['NÚMERO']} · {r['QUÉ PIDE']}" for r in tabla.to_dict("records")}
        sid = st.selectbox("Solicitud", list(et), format_func=et.get, key=f"at_sel_{familia}_{ver}", label_visibility="collapsed")
        _detalle(u, familia, sid)


def _dias_compra(u):
    """Días con que se pone rojo o amarillo el semáforo de compras."""
    p = db.params_dict()
    antes = (R.a_int(p.get("compras_dias_rojo"), 2), R.a_int(p.get("compras_dias_amarillo"), 5))
    if not db.puede(u, "compras", R.EDITAR):
        return
    with st.expander("⚙️ Días del semáforo"):
        st.caption("El semáforo mira la entrega estimada; si no la hay, la fecha en que la persona lo necesita.")
        a, b = st.columns(2)
        rojo = a.number_input("🔴 Rojo cuando falten estos días o menos", 0, 60, antes[0], key="cmp_dr")
        ama = b.number_input("🟡 Amarillo cuando falten estos días o menos", 0, 120, antes[1], key="cmp_da")
        if (rojo, ama) != antes and st.button("Guardar días", key="cmp_dg", type="primary", disabled=ama < rojo):
            db.set_param("compras_dias_rojo", rojo, u, "Semáforo de compras", "COMPRAS")
            db.set_param("compras_dias_amarillo", ama, u, "Semáforo de compras", "COMPRAS")
            flash("Semáforo actualizado.")
            st.rerun()


def _detalle(u, familia, sid):
    """Datos completos de una solicitud y lo que puede hacer quien la atiende."""
    s = db.consulta("SELECT * FROM solicitudes WHERE id=?", (int(sid),))[0]
    with st.container(border=True):
        a, b = st.columns([2, 1])
        a.markdown(f"**{s['asunto']}** · {_estado(s['estado'])}")
        a.write(s["descripcion"] or "")
        if s.get("cantidad"):
            a.markdown(f"Cantidad: **{U.num(s['cantidad'], 0 if float(s['cantidad']).is_integer() else 2)}**")
        b.markdown(f"**{s['solicitante_nombre']}**  \nÁrea: {s['area_origen'] or '—'}  \nLíder: {s['lider_nombre'] or '—'}  \n"
                   f"Celular: {s['contacto_telefono'] or '—'}  \nCorreo: {s['contacto_email'] or '—'}")
        link = RV.enlace_whatsapp(s["contacto_telefono"]) if s["contacto_telefono"] else None
        if link:
            b.link_button("💬 WhatsApp", link)
        for x in DV.adjuntos(sid):
            raw = V.leer_evidencia(x["ruta"])
            if raw:
                st.download_button(f"📎 {x['nombre']}", raw, x["nombre"], key=f"adj_{x['id']}")
        with st.expander("Historial"):
            _historial(sid)
    atiende, abierta = DV.puede_atender(u, s), s["estado"] not in RV.CERRADOS
    if abierta and (atiende or DV.puede_gestionar(u, s)):
        with st.container(border=True):
            st.markdown("**Observación y entrega** (las ve quien pidió)")
            a, b, c = st.columns([1, 2, 1], vertical_alignment="bottom")
            fe = a.date_input("Entrega estimada" if familia == "COMPRA" else "Respuesta estimada", R.parse_fecha(s["fecha_estimada"]), key=f"at_fe_{sid}", format="DD/MM/YYYY")
            obs = b.text_input("Observación", s["observacion"] or "", key=f"at_obs_{sid}")
            if c.button("Guardar", key=f"at_og_{sid}", width="stretch"):
                ok, msg = DV.anotar_solicitud(u, sid, obs, fe)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
    siguientes = list(RV.FLUJO[familia].get(s["estado"], ()))
    if atiende and siguientes:
        with st.container(border=True):
            a, b, c = st.columns([1.2, 2, 1], vertical_alignment="bottom")
            nuevo = a.selectbox("Pasar a", siguientes, format_func=lambda e: NOMBRE_ESTADO.get(e, e), key=f"at_nuevo_{sid}_{s['estado']}")
            exige = nuevo in RV.EXIGE_RESPUESTA
            com = b.text_input("Respuesta para quien pidió" + (" *" if exige else " (opcional)"), key=f"at_com_{sid}_{s['estado']}")
            if c.button(f"Pasar a {NOMBRE_ESTADO.get(nuevo, nuevo).lower()}", key=f"at_go_{sid}", type="primary", width="stretch", disabled=exige and len(com.strip()) < 5):
                ok, msg = DV.cambiar_estado(u, int(sid), nuevo, com)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
    elif abierta and not atiende:
        st.caption("Este paso le corresponde a otra persona" + (": una compra la aprueba la dirección administrativa y nadie aprueba la suya." if familia == "COMPRA" else "."))
    if familia == "PQRS" and atiende and abierta:
        with st.expander("Asignar a una persona o convertir en tarea"):
            per = {p["cedula"]: p["nombre"] for p in DV.personas_activas() if p["con_acceso"]}
            op = list(per)
            ced = st.selectbox("Responsable", op, index=op.index(s["responsable_cedula"]) if s["responsable_cedula"] in op else 0, format_func=per.get, key=f"at_res_{sid}")
            a, b = st.columns(2)
            if a.button("Asignar responsable", key=f"at_asig_{sid}", width="stretch"):
                ok, msg = DV.asignar_responsable(u, int(sid), ced)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
            if b.button("Crear tarea en sus metas", key=f"at_tar_{sid}", width="stretch"):
                ok, msg = DV.solicitud_a_tarea(u, s, ced, R.parse_fecha(s["fecha_estimada"]))
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
