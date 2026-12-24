# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Gerencia y configuración (mod_gerencia.py)

Para qué sirve: revisión general de los datos, desempeño, configuración del sistema, uso de la IA, consolidados e historial de cambios.
Quién lo usa: Gerencia (rol GERENCIA) y quien tenga permiso en el módulo «gerencia»; las secciones sensibles son solo de Gerencia.
"""
from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

import audit_ai as A
import database as db
import exports as X
import mod_cierres as MCI
import mod_contabilidad as MCO
import rules_engine as R
import ui_comun as C
import ui_gestion as G
import ui_styles as U
import vision_ocr as V
from ui_comun import _tabla, flash, guardar_con_clausula, rango_fechas, ss, visor

TIPOS_IA = {"DOCUMENTO": "Leer recibos, manifiestos y libros", "PREGUNTA": "Preguntas a MIA", "REVISION": "Revisión automática de datos"}


def modulo_gerencia(u):
    """Menú de secciones de Gerencia."""
    C.requiere("gerencia")
    maestro = bool(u.get("es_maestro"))
    U.encabezado("gerencia")
    if u.get("maestro"):
        st.warning("👑 Está usando el usuario maestro de los propietarios. Sirve para recuperar accesos: por ejemplo, restablecer la clave de Gerencia "
                   "en Configuración → Usuarios. Todo lo que haga queda registrado.")
    secciones = (["⚙️ Configuración"] if maestro else []) + ["🛡️ Revisión general"] + (["🏅 Desempeño en el sistema", "🤖 Uso de la IA"] if maestro else []) + \
                ["📦 Cierres y consolidados", "📜 Historial de cambios"]
    sec = st.segmented_control("Sección", secciones, default=secciones[0], key="ger_sec", required=True, label_visibility="collapsed")
    with C.permiso("gerencia"):
        if sec.startswith("🏅"):
            tab_desempeno(u)
        elif sec.startswith("🤖"):
            tab_uso_ia()
        elif sec.startswith("🛡️"):
            tab_auditoria_general(u)
        elif sec.startswith("⚙️"):
            tab_parametrizacion(u)
        elif sec.startswith("📦"):
            area = st.segmented_control("Área", list(db.AREAS_CIERRE), default="CONTABILIDAD", key="ger_cons_area", required=True)
            MCI.render_consolidados(area, u, f"gc_{area}")
        else:
            tab_bitacora(u)


def tab_uso_ia():
    """Cuántas veces se ha usado la IA, por área y por persona. Solo cantidades: ni preguntas, ni documentos, ni dinero."""
    st.caption("Cuántas veces se usó la IA. No se guarda qué preguntó cada persona ni hay límite de uso.")
    desde, hasta = rango_fechas("ia_rg")
    df = pd.DataFrame(db.consulta("SELECT fecha, cedula, COALESCE(nombre,'Sin nombre') nombre, COALESCE(area,'Sin área') area, tipo, exito FROM ia_uso "
                                  "WHERE SUBSTR(fecha,1,10) BETWEEN ? AND ?", (desde.isoformat(), hasta.isoformat())),
                      columns=["fecha", "cedula", "nombre", "area", "tipo", "exito"])
    if df.empty:
        U.vacio("🤖", "Sin usos en el periodo", "Aparece cuando alguien lea un documento con IA o le pregunte a MIA.")
        return
    df["tipo"] = df["tipo"].map(lambda t: TIPOS_IA.get(t, t))
    df["area"] = df["area"].str.capitalize()
    U.kpi_fila([{"label": "Usos en el periodo", "value": U.num(len(df))}, {"label": "Personas", "value": f"{df['cedula'].nunique()}"},
                {"label": "Áreas", "value": f"{df['area'].nunique()}"}, {"label": "Sin respuesta", "value": f"{int((df['exito'] == 0).sum())}", "nota": "La IA no contestó"}])
    g1, g2 = st.columns(2)
    with g1:
        U.mostrar(U.barras_h(df.assign(N=1), "area", "N", "Usos por área", ",.0f"), key="ia_area")
    with g2:
        U.mostrar(U.barras_h(df.assign(N=1), "nombre", "N", "Usos por persona", ",.0f"), key="ia_persona")
    d = df.assign(DIA=df["fecha"].str[:10]).groupby(["DIA", "tipo"], as_index=False).size()
    fig = px.bar(d, x="DIA", y="size", color="tipo", title="Usos por día", color_discrete_sequence=U.PALETA, labels={"size": "Usos", "DIA": "", "tipo": ""})
    fig.update_xaxes(type="category")
    U.mostrar(U.estilo(fig), key="ia_dia")
    por_area = df.pivot_table(index="area", columns="tipo", values="fecha", aggfunc="count", fill_value=0, margins=True, margins_name="TOTAL").reset_index().rename(columns={"area": "ÁREA"})
    por_persona = df.pivot_table(index=["nombre", "area"], columns="tipo", values="fecha", aggfunc="count", fill_value=0).reset_index()
    por_persona["TOTAL"] = por_persona.drop(columns=["nombre", "area"]).sum(axis=1)
    por_persona = por_persona.sort_values("TOTAL", ascending=False).rename(columns={"nombre": "PERSONA", "area": "ÁREA"})
    U.titulo("Suma por área")
    _tabla(por_area, hide_index=True, width="stretch")
    U.titulo("Suma por persona")
    vista = C.filtro_tabla(por_persona, "ia_t")
    _tabla(vista, hide_index=True, width="stretch")
    C.descargar("⬇️ Descargar uso de la IA (Excel)", lambda: X.libro({"Por persona": vista, "Por área": por_area}, C.portada(
        "Uso de la inteligencia artificial", "Gerencia", desde, hasta, [("Usos en el periodo", len(df), "num"), ("Personas", df["cedula"].nunique(), "num")])),
        f"Moon_Uso_IA_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "ia_dl")


def tab_parametrizacion(u):
    """Configuración del sistema (solo Gerencia)."""
    secciones = ["👥 Usuarios y permisos", "🧩 Módulos encendidos", "💾 Sistema y copias", "✈️ Flota, modelos y aeropuertos", "🗺️ Vuelos y rutas",
                 "💲 Precios y fórmulas", "🧾 Cuentas de Siigo", "🎯 Metas, áreas y avisos"]
    sec = st.segmented_control("Parámetros", secciones, default=secciones[0], key="par_sec", required=True, label_visibility="collapsed")
    if sec.startswith("👥"):
        G.render_equipo(u)
    elif sec.startswith("✈️"):
        G.render_flota(u)
    elif sec.startswith("🗺️"):
        G.render_rutas(u)
    elif sec.startswith("💲"):
        G.render_tarifas(u, "GERENCIA", MCO.editor_tiempo_pilotos)
    elif sec.startswith("🧾"):
        G.render_siigo_config(u)
    elif sec.startswith("🎯"):
        G.render_param_okr(u)
    elif sec.startswith("🧩"):
        tab_modulos(u)
    else:
        G.render_sistema(u)


def tab_desempeno(u):
    """Productividad, oportunidad y errores de quienes registran información."""
    st.caption("🔒 Solo Gerencia. Los errores salen de la última «Revisión general»: ejecútela para actualizarlos.")
    desde, hasta = rango_fechas("des_rg")
    df = A.desempeno_empleados(desde, hasta)
    if df.empty:
        U.vacio("🏅", "Sin empleados evaluables", "Cree personas de Pilotos, Contabilidad y Operaciones en Configuración → Usuarios y permisos.")
        return
    roles = st.pills("Rol", ["PILOTO", "CONTABILIDAD", "OPERACIONES"], selection_mode="multi", key="des_roles")
    if roles:
        df = df[df["ROL"].isin(roles)]
    activos = df[(df["REGISTROS CREADOS"] + df["EDICIONES"] + df["CIERRES"]) > 0]
    U.kpi_fila([{"label": "Empleados evaluados", "value": f"{len(df)}"}, {"label": "Con actividad", "value": f"{len(activos)}"},
                {"label": "Registros procesados", "value": U.num(df["REGISTROS CREADOS"].sum())},
                {"label": "% a tiempo (promedio)", "value": f"{U.num(df['% A TIEMPO'].dropna().mean(), 1)} %" if df["% A TIEMPO"].notna().any() else "—"},
                {"label": "Tasa de error (promedio)", "value": f"{U.num(df['TASA DE ERROR %'].dropna().mean(), 1)} %" if df["TASA DE ERROR %"].notna().any() else "—"}])
    df = C.filtro_tabla(df, "des_t")
    g1, g2 = st.columns(2)
    with g1:
        m = df.melt(id_vars=["NOMBRE"], value_vars=["REGISTROS CREADOS", "EDICIONES", "CIERRES"], var_name="TIPO", value_name="N")
        m = m[m["N"] > 0]
        fig = px.bar(m, x="N", y="NOMBRE", color="TIPO", orientation="h", title="Productividad: registros, validaciones y cierres",
                     color_discrete_sequence=U.PALETA) if not m.empty else None
        U.mostrar(U.estilo(fig, max(300, 70 + 30 * df["NOMBRE"].nunique())) if fig else None, key="d_prod")
    with g2:
        o = df.dropna(subset=["% A TIEMPO"])
        fig = None
        if not o.empty:
            fig = px.bar(o.sort_values("% A TIEMPO"), x="% A TIEMPO", y="NOMBRE", orientation="h", text="% A TIEMPO", color="ROL",
                         title="Oportunidad: % de registros y cierres a tiempo", color_discrete_sequence=U.PALETA)
            fig.update_traces(texttemplate="%{text:.0f} %", textposition="outside", cliponaxis=False)
            fig = U.estilo(fig, max(300, 70 + 30 * len(o)))
        U.mostrar(fig, key="d_opo")
    g1, g2 = st.columns(2)
    with g1:
        c = df.dropna(subset=["TASA DE ERROR %"])
        fig = None
        if not c.empty:
            fig = px.bar(c.sort_values("TASA DE ERROR %"), x="TASA DE ERROR %", y="NOMBRE", orientation="h", text="TASA DE ERROR %",
                         title="Calidad: tasa de error detectada por la auditoría IA", color_discrete_sequence=[U.ESTADO_GRAF['ROJO']])
            fig.update_traces(texttemplate="%{text:.1f} %", textposition="outside", cliponaxis=False)
            fig = U.estilo(fig, max(300, 70 + 30 * len(c)))
        U.mostrar(fig, key="d_cal")
    with g2:
        s = df[(df["REGISTROS CREADOS"] + df["EDICIONES"]) > 0]
        fig = None
        if not s.empty:
            fig = px.scatter(s, x="REGISTROS CREADOS", y="TASA DE ERROR %", size=s["REPROCESOS"] + 1, color="ROL", hover_name="NOMBRE",
                             title="Productividad vs. calidad (tamaño = reprocesos)", color_discrete_sequence=U.PALETA)
            fig = U.estilo(fig)
        U.mostrar(fig, key="d_scatter")
    _tabla(df, hide_index=True, width="stretch")
    C.descargar("⬇️ Descargar evaluación (Excel)", lambda: X.libro({"Desempeño": df}, C.portada("Evaluación de desempeño en el sistema", "Gerencia", desde, hasta,
                [("Empleados evaluados", len(df), "num"), ("Con actividad", len(activos), "num"), ("Registros procesados", float(df["REGISTROS CREADOS"].sum()), "num")])),
                f"Moon_Desempeno_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "des_dl")
    with st.expander("🔎 Historial de acciones de un empleado"):
        sel = st.selectbox("Empleado", df["CEDULA"].tolist(), format_func=lambda c: f"{df.loc[df['CEDULA'] == c, 'NOMBRE'].iloc[0]} · {c}",
                           key="des_emp")
        _tabla(db.df_auditoria(desde, hasta, cedula=sel, limite=500), hide_index=True, width="stretch")


def ruta_evidencia_registro(tabla, rid) -> str | None:
    """Ruta de la foto o PDF de donde salió un registro."""
    if R.es_vacio(rid) or not R.solo_digitos(rid):
        return None
    rid = int(R.solo_digitos(rid))
    q = {"combustible_tiquetes": "SELECT d.ruta_archivo r FROM combustible_tiquetes x JOIN documentos d ON d.id=x.documento_id WHERE x.id=?",
         "libros_vuelo": "SELECT d.ruta_archivo r FROM libros_vuelo x JOIN documentos d ON d.id=x.documento_id WHERE x.id=?",
         "tramos_vuelo": "SELECT d.ruta_archivo r FROM tramos_vuelo t JOIN libros_vuelo x ON x.id=t.libro_id JOIN documentos d ON d.id=x.documento_id WHERE t.id=?",
         "fichas_vuelo": "SELECT d.ruta_archivo r FROM fichas_vuelo x JOIN documentos d ON d.id=x.documento_id WHERE x.id=?",
         "operaciones_plano": "SELECT d.ruta_archivo r FROM operaciones_plano p JOIN tramos_vuelo t ON t.id=p.tramo_id JOIN libros_vuelo x "
                              "ON x.id=t.libro_id JOIN documentos d ON d.id=x.documento_id WHERE p.id=?",
         "documentos": "SELECT ruta_archivo r FROM documentos WHERE id=?"}.get(tabla)
    if not q:
        return None
    r = db.consulta(q, (rid,))
    return r[0]["r"] if r else None


def tab_auditoria_general(u):
    """Revisa toda la información y, si se quiere, vuelve a leer las imágenes originales con IA."""
    st.caption("Busca errores, duplicados y faltantes en toda la información, y comprueba que las fotos y PDF no hayan cambiado.")
    desde, hasta = rango_fechas("ag_rg")
    ia_ok, ia_msg = V.ia_disponible()
    n = int(db.get_param("ia_max_imagenes_auditoria", 12) or 12)
    revisar = st.toggle(f"Volver a leer las imágenes originales con IA (hasta {n} por vez, primero las nunca revisadas)", value=ia_ok,
                        disabled=not ia_ok, key="ag_img")
    if not ia_ok:
        st.info("🤖 " + ia_msg + " Las demás revisiones sí se hacen.")
    if C.puede_editar() and st.button("🛡️ Revisar todo ahora", type="primary", key="ag_run"):
        barra = st.progress(0.0, "Revisando la información…")
        res = A.ejecutar_auditoria("GENERAL", desde, hasta, u, revisar_imagenes=revisar,
                                   progreso=lambda f, t: barra.progress(min(1.0, float(f)), t))
        barra.empty()
        res["rango"] = (desde, hasta)
        ss["ag_res"] = res
    res = ss.get("ag_res")
    if res:
        h = res["hallazgos"]
        cuenta = h["SEVERIDAD"].value_counts() if not h.empty else {}
        U.kpi_fila([{"label": "Hallazgos", "value": f"{len(h)}"},
                    {"label": "Altos", "value": f"{cuenta.get('Alta', 0)}", "tono": "mal" if cuenta.get("Alta", 0) else "bien"},
                    {"label": "Medios", "value": f"{cuenta.get('Media', 0)}", "tono": "alerta" if cuenta.get("Media", 0) else ""},
                    {"label": "Bajos", "value": f"{cuenta.get('Baja', 0)}"},
                    {"label": "Imágenes releídas con IA", "value": f"{res.get('imagenes_revisadas', 0)}"}])
        with st.container(border=True):
            st.markdown("**Informe" + (" (IA)" if res["uso_ia"] else " automático") + "**")
            st.text(res["resumen"])
        if not h.empty:
            g1, g2 = st.columns(2)
            with g1:
                g = h.groupby(["CATEGORIA", "SEVERIDAD"], as_index=False).size()
                fig = px.bar(g, x="size", y="CATEGORIA", color="SEVERIDAD", orientation="h", title="Hallazgos por categoría",
                             color_discrete_map={"Alta": U.ESTADO_GRAF["ROJO"], "Media": U.ESTADO_GRAF["AMARILLO"], "Baja": U.PALETA[7]})
                U.mostrar(U.estilo(fig, max(320, 60 + 28 * g["CATEGORIA"].nunique())), key="ag_cat")
            with g2:
                r = h.assign(RESP=h["RESPONSABLE_NOMBRE"].fillna("Sin responsable"), N=1)
                U.mostrar(U.barras_h(r, "RESP", "N", "Hallazgos por responsable del registro", ",.0f"), key="ag_resp")
            f1, f2 = st.columns(2)
            sev = f1.segmented_control("Severidad", ["Todos", "Alta", "Media", "Baja"], default="Todos", key="ag_sev", required=True)
            area = f2.segmented_control("Área", ["Todas", "CONTABILIDAD", "OPERACIONES", "GENERAL"], default="Todas", key="ag_area", required=True)
            vista = h if sev == "Todos" else h[h["SEVERIDAD"] == sev]
            vista = vista if area == "Todas" else vista[vista["AREA"] == area]
            _tabla(vista, hide_index=True, width="stretch", height=380)
            with st.expander("📜 Historial de cambios de los registros con hallazgos"):
                _tabla(res["historial"], hide_index=True, width="stretch")
            with st.expander("🔎 Ver la evidencia de un hallazgo"):
                opciones = list(range(len(vista)))
                if opciones:
                    i = st.selectbox("Hallazgo", opciones, format_func=lambda j: f"{vista.iloc[j]['CATEGORIA']} · {vista.iloc[j]['TABLA']} "
                                                                                    f"#{vista.iloc[j]['REGISTRO_ID']}", key="ag_vis")
                    visor(ruta_evidencia_registro(vista.iloc[i]["TABLA"], vista.iloc[i]["REGISTRO_ID"]))
            d, hh = res["rango"]
            C.descargar("⬇️ Descargar informe (Excel)", lambda: X.excel_auditoria("GENERAL", d, hh, vista, res["historial"], res["resumen"], u),
                        f"Moon_Revision_General_{d:%Y%m%d}_{hh:%Y%m%d}.xlsx", "ag_dl", "primary")
        else:
            st.success("Sin hallazgos: la información y sus soportes están bien.")
    with st.expander("Revisiones anteriores"):
        _tabla(db.df_auditorias(), hide_index=True, width="stretch")


def tab_bitacora(u):
    """Historial de cambios: encender/apagar, borrar por rango de fechas (va a la papelera) y recuperar."""
    activa = bool(R.a_int(db.get_param("bitacora_activa"), 0))
    dias = R.a_int(db.get_param("bitacora_dias_papelera"), 30)
    st.caption("El historial guarda quién cambió qué y cuándo. Viene apagado para no llenar el almacenamiento: "
               "al encenderlo, cada cambio queda encadenado con SHA-256. Lo que se borra va a la papelera y se puede recuperar.")
    c1, c2 = st.columns([1, 2])
    nuevo_estado = c1.toggle("Historial de cambios encendido", value=activa, key="bit_on")
    if nuevo_estado != activa and C.puede_editar():
        pulsado, motivo = guardar_con_clausula(u, "bit_on_g", "Confirmar el cambio", tipo="primary")
        if pulsado:
            ok, msg = db.cambiar_estado_bitacora(nuevo_estado, u)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
    with c2:
        nuevos_dias = st.number_input("Días que se conserva el historial borrado", min_value=1, max_value=3650, value=dias,
                                      step=1, key="bit_dias")
        if int(nuevos_dias) != dias:
            pulsado, motivo = guardar_con_clausula(u, "bit_dias_g2", "Guardar los días de la papelera")
            if pulsado:
                ok, msg = db.set_param("bitacora_dias_papelera", int(nuevos_dias), u, motivo, "GERENCIA")
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
    uso = db.uso_disco()
    if uso:
        st.caption("Almacenamiento usado: " + ", ".join(f"{k}: {v}" for k, v in uso.items()))
    desde, hasta = rango_fechas("bit_rg", defecto="Mes")
    cant = db.contar_bitacora(desde, hasta)
    st.markdown(f"**{cant:,} registro(s)** entre {desde:%d/%m/%Y} y {hasta:%d/%m/%Y}.")
    with st.expander("🗑️ Borrar el historial de un rango de fechas (va a la papelera)"):
        st.caption("Solo Gerencia. Se puede recuperar hasta que se cumplan los días.")
        if u.get("rol") == "GERENCIA" or u.get("maestro"):
            pulsado, motivo = guardar_con_clausula(u, "bit_del", f"Enviar {cant:,} registro(s) a la papelera", tipo="secondary",
                                                   extra_ok=cant > 0)
            if pulsado:
                ok, msg = db.enviar_bitacora_papelera(desde, hasta, u, motivo)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
        else:
            st.caption("Solo Gerencia puede borrar el historial.")
    with st.expander("♻️ Papelera del historial"):
        pap = db.df_papelera_bitacora()
        if pap.empty:
            st.caption("La papelera está vacía.")
        else:
            _tabla(pap, hide_index=True, width="stretch")
            lote = st.selectbox("Lote a recuperar", pap["id"].tolist(), key="bit_lote")
            c3, c4 = st.columns(2)
            if c3.button("↩️ Recuperar este lote", key="bit_rest"):
                ok, msg = db.restaurar_bitacora(int(lote), u)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
            if c4.button("🧹 Borrar la papelera ya", key="bit_vaciar", help="Borra definitivamente lo que hay en la papelera"):
                ok, msg = db.vaciar_papelera_bitacora(u)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
    df = C.filtro_tabla(db.df_auditoria(desde, hasta, None, None, None), "bit_t")
    _tabla(df, hide_index=True, width="stretch", height=420)
    c1, c2 = st.columns(2)
    C.descargar("⬇️ Descargar historial (Excel)", lambda: X.libro({"Historial": df}, C.portada("Historial de cambios", "Gerencia", desde, hasta, [("Registros", len(df), "num")])),
                f"Moon_Historial_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx", "bit_dl", donde=c1)
    if c2.button("🔐 Verificar que nadie alteró el historial", key="bit_ver", width="stretch"):
        r = db.verificar_cadena_auditoria()
        (st.success if r["ok"] else st.error)(r["mensaje"])



MODULOS_APAGABLES = {"oma": "OMA · Mantenimiento (viene apagado; sus datos se conservan)",
                     "bolsa": "Bolsa de combustible", "cxp": "Cuentas por pagar", "licencias": "Licencias y cursos",
                     "compras": "Solicitar una compra", "solicitudes": "PQRS", "buzon": "Buzón de quejas y denuncias"}


def tab_modulos(u):
    """Encender o apagar módulos. Apagar no borra datos: el módulo solo deja de aparecer en el menú."""
    act = db.get_param("modulos_activos") or {}
    st.caption("Un módulo apagado no aparece en el menú, pero sus datos se conservan y se puede volver a encender.")
    nuevos = {}
    for k, etiqueta in MODULOS_APAGABLES.items():
        nuevos[k] = st.toggle(etiqueta, value=bool(act.get(k, k != "oma")), key=f"mod_{k}")
    if any(nuevos[k] != bool(act.get(k, k != "oma")) for k in nuevos):
        pulsado, motivo = guardar_con_clausula(u, "mod_g", "Guardar módulos encendidos")
        if pulsado:
            ok, msg = db.set_param("modulos_activos", nuevos, u, motivo, "GERENCIA")
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
