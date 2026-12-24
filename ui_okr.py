# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Metas, indicadores y tareas (ui_okr.py)

  * El líder define objetivos (OKR) con resultados clave, indicadores (KPI) con meta y tareas: a una persona, a varias, a todo su equipo
    o a un subequipo con nombre.
  * La persona ve SOLO lo suyo (y las tareas de sus subequipos), reporta avance y marca sus tareas.
  * El líder registra el resultado de los indicadores, valida tareas, comenta, evalúa y puede borrar el historial (papelera).
  * Los indicadores se ven en gráficos: cumplimiento frente a la meta y evolución mes a mes.
Los permisos se aplican en la capa de datos (database.cedulas_visibles y datos_equipo.py), no solo en la pantalla.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import database as db
import datos_equipo as DE
import exports as X
import rules_engine as R
import ui_comun as C
import ui_styles as U
from ui_comun import _editor, _tabla, flash, guardar_con_clausula, ss


def modulo_okr(u):
    """Menú de secciones según sea persona, líder o Gerencia."""
    U.encabezado("okr")
    director = bool(u.get("director") or u.get("es_maestro"))
    grupos = [] if u.get("maestro") else DE.mis_subequipos(u["cedula"])
    secciones = ([] if u.get("maestro") else ["🙋 Lo mío"]) + (["👥 Mis subequipos"] if grupos else []) + \
                (["🛠️ Crear y asignar", "✅ Resultados y evaluación"] if director else []) + ["📊 Tablero"] + (["🗑️ Historial"] if director else [])
    sec = st.segmented_control("Sección", secciones, default=secciones[0], key="okr_sec", required=True, label_visibility="collapsed")
    if sec.startswith("🗑️"):
        historial(u)
        return
    if sec.startswith("👥"):
        mis_grupos(u, grupos)
        return
    c1, _ = st.columns([1, 3])
    with c1:
        periodo = C.selector_periodo("okr_periodo", "Periodo")
    if sec.startswith("🙋"):
        mis_objetivos(u, periodo)
    elif sec.startswith("🛠️"):
        crear(u, periodo)
    elif sec.startswith("✅"):
        seguimiento(u, periodo)
    else:
        tablero(u, periodo)


# ============================================================
# Piezas compartidas: indicadores y comentarios
# ============================================================
def panel_kpi(datos: dict, periodo: str, nombres: dict, key: str, varias=False) -> None:
    """Tabla con el resultado de cada indicador, gráfico de cumplimiento frente a la meta y evolución mes a mes."""
    df = DE.resultados_kpi(datos, periodo, nombres)
    if df.empty:
        st.caption("Sin indicadores asignados.")
        return
    medidos = df.dropna(subset=["CUMPLIMIENTO %"]).copy()
    if medidos.empty:
        faltan_meta = (df["ESTADO"] == "Falta la meta").any()
        st.info("Todavía no hay resultados en este periodo. " + ("A algún indicador le falta la meta: sin meta no se puede calcular el cumplimiento." if faltan_meta else
                "El líder los registra en «Resultados y evaluación»."))
    else:
        medidos["ETIQUETA"] = medidos["INDICADOR"] + (" · " + medidos["PERSONA"] if varias else "")
        g = medidos.sort_values("CUMPLIMIENTO %").tail(20)
        g1, g2 = st.columns(2)
        with g1:
            color = {"VERDE": U.ESTADO_GRAF["VERDE"], "AMARILLO": U.ESTADO_GRAF["AMARILLO"], "ROJO": U.ESTADO_GRAF["ROJO"]}
            fig = go.Figure(go.Bar(x=g["CUMPLIMIENTO %"], y=g["ETIQUETA"], orientation="h", marker_color=[color.get(e, U.ESTADO_GRAF["GRIS"]) for e in g["ESTADO"]],
                                   text=[f"{c:.0f}% ({r:.4g} de {m:.4g})" for c, r, m in zip(g["CUMPLIMIENTO %"], g["RESULTADO"], g["META"])], textposition="auto", insidetextanchor="start",
                                   insidetextfont=dict(color=[U.NAVY if e == "AMARILLO" else "#FFFFFF" for e in g["ESTADO"]], size=12),
                                   hovertemplate="%{y}: %{x:.1f}%<extra></extra>"))
            fig.add_vline(x=100, line_dash="dot", line_color=U.tk("MUTED"), annotation_text="Meta", annotation_font_color=U.tk("MUTED"), annotation_position="top")
            fig.update_layout(title="Cumplimiento frente a la meta")
            fig = U.estilo(fig, max(260, 90 + 40 * len(g)))
            fig.update_xaxes(range=[0, max(115, g["CUMPLIMIENTO %"].max() * 1.08)], ticksuffix="%")
            U.mostrar(fig, key=f"{key}_cump")
        with g2:
            _evolucion_kpi(datos, df, nombres, key, varias)
    vista = df.drop(columns=["KPI_ID"] + ([] if varias else ["PERSONA"]))
    vista["ESTADO"] = [U.con_icono(e) if e in ("VERDE", "AMARILLO", "ROJO") else f"⚪ {e}" for e in vista["ESTADO"]]
    _tabla(vista, hide_index=True, width="stretch", column_config={"CUMPLIMIENTO %": st.column_config.ProgressColumn("CUMPLIMIENTO", min_value=0, max_value=150, format="%.0f%%")})


def _evolucion_kpi(datos, df, nombres, key, varias):
    """Línea mes a mes. Con un solo indicador muestra su valor y la meta; con varios, el % de cumplimiento (para que sean comparables)."""
    et = {r["KPI_ID"]: r["INDICADOR"] + (f" · {r['PERSONA']}" if varias else "") for r in df.to_dict("records")}
    ids = list(et)
    elegidos = st.multiselect("Indicadores en la evolución", ids, default=ids[:1], format_func=et.get, key=f"{key}_ids", placeholder="Elija uno o varios")
    serie = DE.serie_kpi(datos, elegidos, nombres if varias else {})
    fig = None
    if not serie.empty:
        fig = go.Figure()
        uno = len(elegidos) == 1
        for i, (n, h) in enumerate(serie.groupby("SERIE", sort=False)):
            y = h["RESULTADO"] if uno else h["CUMPLIMIENTO %"]
            fig.add_scatter(x=[R.nombre_periodo(p) for p in h["PERIODO"]], y=y, name="Resultado" if uno else n, mode="lines+markers" + ("+text" if uno else ""),
                            text=[f"{v:g}" for v in y] if uno else None, textposition="top center", line=dict(color=U.PALETA[i % len(U.PALETA)], width=2.5), marker=dict(size=9), cliponaxis=False)
            if uno and h["META"].notna().any():
                fig.add_scatter(x=[R.nombre_periodo(p) for p in h["PERIODO"]], y=h["META"], name="Meta", mode="lines", line=dict(color=U.PALETA[1], width=2, dash="dash"))
        fig.update_layout(title=f"Evolución · {et[elegidos[0]]}" if uno else "Evolución del cumplimiento (%)")
        fig = U.estilo(fig, 320)
        fig.update_xaxes(type="category")
        if not uno:
            fig.update_yaxes(ticksuffix="%")
    U.mostrar(fig, "Elija un indicador que tenga resultados.", key=f"{key}_evo")


def panel_comentarios(u, cedulas: list[str], datos: dict, nombres: dict, key: str) -> None:
    """Comentarios y sugerencias: los escriben la persona, su líder o Gerencia, y los ven los tres."""
    lista = DE.comentarios(u, cedulas)
    for c in lista[:30]:
        with st.container(border=True):
            a, b = st.columns([6, 1], vertical_alignment="center")
            tema = f" sobre «{c['tema']}»" if R.texto(c.get("tema")) else ""
            quien = f" · para {c['persona']}" if len(cedulas) > 1 else ""
            a.markdown(f"{'💡' if c['tipo'] == 'SUGERENCIA' else '💬'} {c['texto']}")
            a.caption(f"{c['autor_nombre']}{tema}{quien} · {R.texto(c['fecha'])[:16]}")
            if (c["autor_cedula"] == u["cedula"] or C.PAP.puede_borrar(u, "okr_comentarios")) and b.button("🗑️", key=f"{key}_bc_{c['id']}", help="Enviar a la papelera"):
                n, err = C.PAP.borrar("okr_comentarios", [c["id"]], u, "Comentario borrado", "OKR")
                flash("Comentario en la papelera." if n else "", err)
                st.rerun()
    if not lista:
        st.caption("Aún no hay comentarios.")
    with st.form(f"{key}_form", border=True, clear_on_submit=True):
        a, b, c = st.columns(3)
        ced = a.selectbox("Persona", cedulas, format_func=lambda x: nombres.get(x, x)) if len(cedulas) > 1 else cedulas[0]
        tipo = b.selectbox("Tipo", ["COMENTARIO", "SUGERENCIA"], format_func=str.capitalize)
        temas = [("PERSONA", None, "En general")] + [("OBJETIVO", o["id"], f"🎯 {o['titulo']}") for o in db._lista(datos["objetivos"]) if o["empleado_cedula"] in cedulas] + \
                [("KPI", k["id"], f"📏 {k['nombre']}") for k in db._lista(datos["kpi"]) if k["empleado_cedula"] in cedulas] + \
                [("TAREA", t["id"], f"☑️ {t['titulo']}") for t in db._lista(datos["tareas"]) if t["empleado_cedula"] in cedulas][:80]
        i = c.selectbox("Sobre", range(len(temas)), format_func=lambda n: temas[n][2]) if len(cedulas) == 1 else 0
        texto = st.text_area("Escriba el comentario o la sugerencia", height=80, max_chars=2000)
        if st.form_submit_button("Guardar comentario", type="primary"):
            ok, msg = DE.comentar(u, ced, temas[i][0], temas[i][1], tipo, texto)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()


# ============================================================
# Persona: lo propio
# ============================================================
def _krs_html(krs: pd.DataFrame) -> str:
    """Resultados clave con su barra de avance."""
    out = []
    for k in krs.itertuples():
        p = R.progreso_kr(k.valor_inicial, k.meta, k.valor_actual, k.sentido)
        pct = None if p is None else p * 100
        unidad = f" {k.unidad}" if R.texto(k.unidad) else ""
        val = f"{U.num(k.valor_actual, 1)} / {U.num(k.meta, 1)}{unidad}" if R.a_float(k.meta) is not None else "meta pendiente"
        out.append(f'<div class="okr-kr"><div>{U.e(k.descripcion)}{U.barra(pct)}</div><div class="v">{U.e(val)}<br>'
                   f'<b>{"—" if pct is None else f"{pct:.0f}%"}</b></div></div>')
    return "".join(out) or '<div class="d">Sin resultados clave definidos todavía.</div>'


def mis_objetivos(u, periodo):
    """Lo que ve cada persona: su puntaje, objetivos, indicadores, tareas, comentarios y evaluación."""
    datos = db.okr_datos(u, periodo, [u["cedula"]])
    res = db.resumen_desempeno(u, periodo, [u["cedula"]])
    fila = res.iloc[0].to_dict() if not res.empty else {}
    c1, c2 = st.columns([1, 3], vertical_alignment="center")
    with c1:
        U.html(f'<div style="text-align:center">{U.anillo(fila.get("PUNTAJE"), "Mi puntaje")}</div>')
    with c2:
        U.kpi_fila([{"label": "Avance OKR", "value": f"{U.num(fila.get('AVANCE OKR %'), 0)} %" if fila.get("AVANCE OKR %") is not None else "—"},
                    {"label": "Cumplimiento KPI", "value": f"{U.num(fila.get('CUMPLIMIENTO KPI %'), 0)} %" if fila.get("CUMPLIMIENTO KPI %") is not None else "—"},
                    {"label": "Tareas cumplidas", "value": f"{fila.get('TAREAS CUMPLIDAS', 0)}/{fila.get('TAREAS', 0)}",
                     "tono": "alerta" if fila.get("TAREAS VENCIDAS") else ""},
                    {"label": "Calificación", "value": fila.get("CALIFICACIÓN", "Sin datos"), "tono": "oro"}])
    st.caption(f"{R.nombre_periodo(periodo)} · solo usted, su líder y Gerencia ven esta información.")

    U.titulo("Mis objetivos (OKR)")
    obj, krs = datos["objetivos"], datos["resultados"]
    if obj.empty:
        U.vacio("🎯", "Aún no tiene objetivos en este periodo", "Su líder los crea en «Crear y asignar».")
    else:
        cols = st.columns(2)
        for i, o in enumerate(obj.itertuples()):
            k = krs[krs["objetivo_id"] == o.id] if not krs.empty else krs
            p = R.progreso_objetivo(db._lista(k))
            with cols[i % 2]:
                U.html(f'<div class="okr-card"><div class="t">{U.e(o.titulo)}</div><div class="d">{U.e(o.descripcion or "")}</div>'
                       f'{U.barra(None if p is None else p * 100)}<div class="d">Avance {"—" if p is None else f"{p * 100:.0f}%"} · '
                       f'{U.e(R.nombre_periodo(o.periodo))}</div>{_krs_html(k)}</div>')
        if not krs.empty:
            with st.expander("📈 Reportar mi avance en los resultados clave"):
                v = pd.DataFrame({"ID": krs["id"].astype(int), "RESULTADO CLAVE": krs["descripcion"],
                                  "META": pd.to_numeric(krs["meta"], errors="coerce"),
                                  "VALOR ACTUAL": pd.to_numeric(krs["valor_actual"], errors="coerce"), "NOTA": krs["nota_avance"]})
                _edicion_propia(u, v, "okr_resultados", {"VALOR ACTUAL": "valor_actual", "NOTA": "nota_avance"}, "mis_kr")

    U.titulo("Mis indicadores (KPI)")
    panel_kpi(datos, periodo, {}, "mis_kpi")

    U.titulo("Mis tareas", "Marque si cumplió o no. Su líder valida.")
    tar = datos["tareas"]
    if tar.empty:
        st.caption("Sin tareas asignadas.")
    else:
        pend = tar[tar["estado"] == "PENDIENTE"]
        for t in pend.itertuples():
            with st.container(border=True):
                a, b, c = st.columns([3, 1, 1], vertical_alignment="center")
                lim = R.parse_fecha(t.fecha_limite)
                vencida = lim is not None and lim < db.hoy()
                a.markdown(f"**{t.titulo}**" + (" · 👥 en grupo" if R.texto(t.grupo) else "") + f"  \n{R.texto(t.descripcion)}")
                a.caption(("⛔ Vencida · " if vencida else "") + (f"Fecha límite {lim:%d/%m/%Y}" if lim else "Sin fecha límite"))
                coment = a.text_input("Comentario (opcional)", key=f"tc_{t.id}", label_visibility="collapsed", placeholder="Comentario / evidencia")
                if b.button("✅ Cumplí", key=f"tok_{t.id}", width="stretch", type="primary"):
                    ok, msg = db.marcar_tarea(u, t.id, "CUMPLIDA", coment)
                    flash(msg if ok else "", [] if ok else [msg])
                    st.rerun()
                if c.button("❌ No cumplí", key=f"tno_{t.id}", width="stretch"):
                    ok, msg = db.marcar_tarea(u, t.id, "NO_CUMPLIDA", coment)
                    flash(msg if ok else "", [] if ok else [msg])
                    st.rerun()
        hechas = tar[tar["estado"] != "PENDIENTE"]
        if not hechas.empty:
            with st.expander(f"Historial de tareas marcadas ({len(hechas)})"):
                _tabla(pd.DataFrame({"TAREA": hechas["titulo"], "LÍMITE": hechas["fecha_limite"], "MI RESPUESTA": hechas["estado"],
                                     "MI COMENTARIO": hechas["comentario_empleado"], "VALIDACIÓN": hechas["validacion_director"],
                                     "COMENTARIO DEL LÍDER": hechas["comentario_director"]}), hide_index=True, width="stretch")
    U.titulo("Comentarios y sugerencias", "Los ven usted, su líder y Gerencia.")
    panel_comentarios(u, [u["cedula"]], datos, {}, "mis_com")
    ev = datos["evaluaciones"]
    ev = ev[(ev["periodo"] == periodo) & (ev["estado"] == "PUBLICADA")] if not ev.empty else ev
    if not ev.empty:
        e = ev.iloc[0]
        U.titulo("Mi evaluación del periodo")
        with st.container(border=True):
            st.markdown(f"**Puntaje final {U.num(e['puntaje_final'], 1)} · {R.calificacion_texto(R.a_float(e['puntaje_final']))}** · "
                        f"evaluó {e['evaluador_nombre']} el {e['fecha_publicacion']}")
            st.markdown(f"**Fortalezas:** {R.texto(e['fortalezas']) or '—'}  \n**Oportunidades:** {R.texto(e['oportunidades']) or '—'}  \n"
                        f"**Compromisos:** {R.texto(e['compromisos']) or '—'}")


def _edicion_propia(u, vista: pd.DataFrame, tabla: str, mapa: dict, key: str):
    """Tabla donde la persona reporta su propio avance."""
    k = f"{key}_{ss.get(f'{key}_v', 0)}"
    _editor(vista, key=k, hide_index=True, width="stretch", num_rows="fixed", disabled=[c for c in vista.columns if c not in mapa])
    cambios = (ss.get(k) or {}).get("edited_rows") or {}
    if cambios:
        pulsado, motivo = guardar_con_clausula(u, f"{k}_g", "💾 Guardar mi avance")
        if pulsado:
            editadas = {int(vista.iloc[int(i)]["ID"]): {mapa[c]: v for c, v in cols.items() if c in mapa} for i, cols in cambios.items()}
            ok, msg, errs = db.guardar_gestion(tabla, [], editadas, [], u, motivo, "OKR")
            ss[f"{key}_v"] = ss.get(f"{key}_v", 0) + 1
            flash(msg if ok else "", [] if ok else [msg] + errs)
            st.rerun()


# ============================================================
# Director: diseñar
# ============================================================
def _selector_persona(u, key) -> dict | None:
    """Elegir una persona del equipo."""
    eq = db.equipo_de(u)
    eq = eq[(eq["activo"].fillna(1).astype(int) == 1) & (eq["con_acceso"].fillna(1).astype(int) == 1)] if not eq.empty else eq
    if eq.empty:
        U.vacio("👥", "No tiene personas a cargo", "Gerencia asigna el área y quién la dirige en «Mi equipo».")
        return None
    ced = st.selectbox("Persona", eq["cedula"].tolist(), key=key,
                       format_func=lambda c: f"{eq.loc[eq['cedula'] == c, 'nombre'].iloc[0]} · "
                                             f"{R.texto(eq.loc[eq['cedula'] == c, 'cargo'].iloc[0]) or eq.loc[eq['cedula'] == c, 'rol'].iloc[0]} · "
                                             f"{R.texto(eq.loc[eq['cedula'] == c, 'area'].iloc[0])}")
    return eq[eq["cedula"] == ced].iloc[0].to_dict()


def crear(u, periodo):
    """Crear objetivos, indicadores y tareas para una persona, para un grupo, o armar subequipos."""
    modo = st.segmented_control("Para quién", ["👤 Una persona", "👥 Un grupo o todo el equipo", "🧩 Armar subequipos"], default="👤 Una persona", key="okr_modo", required=True)
    if modo.startswith("👤"):
        disenar(u, periodo)
    elif modo.startswith("👥"):
        en_grupo(u, periodo)
    else:
        armar_subequipos(u)


def _gente(u) -> pd.DataFrame:
    """Equipo activo del líder."""
    eq = db.equipo_de(u)
    return eq[(eq["activo"].fillna(1).astype(int) == 1) & (eq["con_acceso"].fillna(1).astype(int) == 1)].reset_index(drop=True) if not eq.empty else eq


def _elegir_personas(u, key: str) -> tuple[list[str], int | None, dict]:
    """Todo el equipo, un subequipo o personas elegidas con filtros. Devuelve (cédulas, subequipo, nombres)."""
    eq = _gente(u)
    if eq.empty:
        U.vacio("👥", "No tiene personas a cargo", "Gerencia asigna el área y quién la dirige en «Mi equipo».")
        return [], None, {}
    nombres = dict(zip(eq["cedula"], eq["nombre"]))
    subs = {s["id"]: s for s in DE.subequipos_de(u)}
    op = ["Todo mi equipo"] + (["Un subequipo"] if subs else []) + ["Elegir personas"]
    quien = st.segmented_control("¿A quiénes?", op, default=op[0], key=f"{key}_quien", required=True)
    if quien == "Un subequipo":
        sid = st.selectbox("Subequipo", list(subs), format_func=lambda i: f"{subs[i]['nombre']} ({len(subs[i]['miembros'])})", key=f"{key}_sub")
        ced = [c for c in subs[sid]["miembros"] if c in nombres or c == u["cedula"]]
        nombres.setdefault(u["cedula"], u.get("nombre"))
        st.caption("Reciben: " + ", ".join(nombres.get(c, c) for c in ced))
        return ced, sid, nombres
    a, b = st.columns(2)
    areas = sorted({R.texto(x) for x in eq["area"] if R.texto(x)})
    fa = a.multiselect("Filtrar por área", areas, key=f"{key}_area", placeholder="Todas") if len(areas) > 1 else []
    cargos = sorted({R.texto(x) for x in eq["cargo"] if R.texto(x)})
    fc = b.multiselect("Filtrar por cargo", cargos, key=f"{key}_cargo", placeholder="Todos") if len(cargos) > 1 else []
    v = eq[(eq["area"].isin(fa) if fa else True) & (eq["cargo"].isin(fc) if fc else True)] if fa or fc else eq
    if quien == "Todo mi equipo":
        st.caption(f"{len(v)} persona(s): " + ", ".join(v["nombre"].head(12)) + ("…" if len(v) > 12 else ""))
        return v["cedula"].tolist(), None, nombres
    return st.multiselect("Personas", v["cedula"].tolist(), format_func=lambda c: f"{nombres[c]} · {c}", key=f"{key}_per", placeholder="Escriba un nombre o una cédula"), None, nombres


def en_grupo(u, periodo):
    """El mismo objetivo, indicador o tarea para varias personas. Cada una recibe su copia y lleva su propio avance."""
    ced, sid, _ = _elegir_personas(u, "grp")
    if not _gente(u).empty:
        tipo = st.segmented_control("Qué va a asignar", ["Tarea", "Objetivo (OKR)", "Indicador (KPI)"], default="Tarea", key="grp_tipo", required=True)
        with st.form(f"grp_{tipo}", border=True):
            krs = []
            if tipo == "Tarea":
                a, b = st.columns([2, 1])
                titulo = a.text_input("Tarea *")
                limite = b.date_input("Fecha límite", db.hoy(), format="DD/MM/YYYY")
                desc = st.text_area("Descripción", height=70)
                datos = {"titulo": titulo, "descripcion": desc, "fecha_limite": limite, "estado": "PENDIENTE", "validacion_director": "PENDIENTE"}
            elif tipo.startswith("Objetivo"):
                a, b = st.columns([2, 1])
                titulo = a.text_input("Objetivo *")
                ops = R.periodos_recientes(db.hoy()) + R.periodos_futuros(db.hoy())
                per = b.selectbox("Periodo", ops, index=ops.index(periodo) if periodo in ops else 0, format_func=R.nombre_periodo)
                desc = st.text_area("Descripción", height=70)
                st.markdown("**Resultados clave** (cómo se sabrá que se cumplió; cada persona reporta su avance)")
                ed = _editor(pd.DataFrame({"RESULTADO CLAVE": [None] * 3, "UNIDAD": [None] * 3, "VALOR INICIAL": [0.0] * 3, "META": [None] * 3}).astype({"RESULTADO CLAVE": object, "UNIDAD": object, "META": float}),
                             key="grp_krs", hide_index=True, width="stretch", num_rows="fixed")
                krs = [{"descripcion": r["RESULTADO CLAVE"], "unidad": r["UNIDAD"], "valor_inicial": r["VALOR INICIAL"], "meta": r["META"], "sentido": "MAYOR"}
                       for r in ed.to_dict("records") if R.texto(r["RESULTADO CLAVE"])]
                datos = {"titulo": titulo, "descripcion": desc, "periodo": per, "estado": "ACTIVO"}
            else:
                a, b, c, d = st.columns(4)
                titulo = a.text_input("Indicador *")
                meta = b.number_input("Meta *", value=None, format="%.2f")
                unidad = c.text_input("Unidad", placeholder="%, vuelos, días…")
                sentido = d.selectbox("Es mejor si el resultado es", ["MAYOR", "MENOR"], format_func=str.capitalize)
                a, b = st.columns([2, 1])
                desc = a.text_input("Cómo se mide")
                frec = b.selectbox("Se mide cada", ["MENSUAL", "TRIMESTRAL"], format_func=lambda x: {"MENSUAL": "Mes", "TRIMESTRAL": "Trimestre"}[x])
                datos = {"nombre": titulo, "descripcion": desc, "meta": meta, "unidad": unidad, "sentido": sentido, "frecuencia": frec}
            enviar = st.form_submit_button(f"Asignar a {len(ced)} persona(s)", type="primary")
        if enviar:
            if not R.texto(titulo) or not ced or (tipo.startswith("Indicador") and datos["meta"] is None):
                st.error("Faltan datos: escriba el nombre" + (", la meta" if tipo.startswith("Indicador") else "") + " y elija las personas.")
            else:
                ok, msg = DE.asignar_en_grupo(u, {"T": "TAREA", "O": "OBJETIVO", "I": "KPI"}[tipo[0]], datos, ced, sid, krs)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()


def armar_subequipos(u):
    """Subequipos con nombre: sus miembros ven las tareas que se le asignen al subequipo."""
    eq = _gente(u)
    subs = {s["id"]: s for s in DE.subequipos_de(u)}
    nombres = dict(zip(eq["cedula"], eq["nombre"])) if not eq.empty else {}
    nombres.setdefault(u["cedula"], u.get("nombre"))
    op = [None] + list(subs)
    sid = st.selectbox("Subequipo", op, format_func=lambda i: "➕ Nuevo subequipo" if i is None else f"{subs[i]['nombre']} ({len(subs[i]['miembros'])} personas)", key="sub_sel")
    s = subs.get(sid, {})
    with st.form(f"sub_{sid}", border=True):
        a, b = st.columns(2)
        nombre = a.text_input("Nombre del subequipo *", s.get("nombre") or "", placeholder="Ej.: Turno de la mañana")
        desc = b.text_input("Para qué es", s.get("descripcion") or "")
        previos = [c for c in s.get("miembros", []) if c in nombres]
        miembros = st.multiselect("Personas *", list(nombres), default=previos, format_func=lambda c: nombres.get(c, c), placeholder="Elija las personas")
        if st.form_submit_button("Guardar subequipo", type="primary"):
            ok, msg = DE.guardar_subequipo(u, sid, nombre, desc, miembros)
            flash(msg if ok else "", [] if ok else [msg])
            st.rerun()
    if subs:
        C.tabla_borrable(pd.DataFrame([{"ID": i, "SUBEQUIPO": x["nombre"], "PARA QUÉ ES": x["descripcion"], "PERSONAS": ", ".join(nombres.get(c, c) for c in x["miembros"])}
                                       for i, x in subs.items()]), tabla="subequipos", key="sub_t", usuario=u, modulo="EQUIPO")


def mis_grupos(u, grupos):
    """Subequipos donde está la persona, con las tareas de todos sus miembros."""
    for s in grupos:
        with st.container(border=True):
            st.markdown(f"**👥 {s['nombre']}**" + (f" · {s['descripcion']}" if R.texto(s["descripcion"]) else ""))
            t = DE.tareas_de_subequipo(u, s["id"])
            if t.empty:
                st.caption("Este subequipo aún no tiene tareas.")
                continue
            hechas = int((t["estado"] == "CUMPLIDA").sum())
            U.html(U.barra(hechas / len(t) * 100))
            st.caption(f"{hechas} de {len(t)} tareas cumplidas")
            _tabla(pd.DataFrame({"TAREA": t["titulo"], "QUIÉN": t["nombre"], "FECHA LÍMITE": t["fecha_limite"],
                                 "ESTADO": t["estado"].map({"PENDIENTE": "🟡 Pendiente", "CUMPLIDA": "🟢 Cumplida", "NO_CUMPLIDA": "🔴 No cumplida"})}), hide_index=True, width="stretch")
    st.caption("Sus propias tareas se marcan en «Lo mío».")


def historial(u):
    """Todo lo asignado al equipo, con buscador, para borrar lo que ya no sirve (va a la papelera)."""
    datos = db.okr_datos(u, None)
    nombres = {r["cedula"]: r["nombre"] for r in db._lista(db.df_usuarios())}
    que = st.segmented_control("Ver", ["Tareas", "Objetivos", "Indicadores", "Mediciones", "Comentarios"], default="Tareas", key="his_q", required=True)
    persona = lambda d: d["empleado_cedula"].map(lambda c: nombres.get(c, c))
    en_grupo_ = lambda d: d["grupo"].map(lambda g: "Sí" if R.texto(g) else "")
    if que == "Tareas":
        d, tabla = datos["tareas"], "okr_tareas"
        v = pd.DataFrame({"ID": d["id"], "PERSONA": persona(d), "TAREA": d["titulo"], "FECHA LÍMITE": d["fecha_limite"], "ESTADO": d["estado"], "VALIDACIÓN": d["validacion_director"], "EN GRUPO": en_grupo_(d)})
    elif que == "Objetivos":
        d, tabla = datos["objetivos"], "okr_objetivos"
        v = pd.DataFrame({"ID": d["id"], "PERSONA": persona(d), "OBJETIVO": d["titulo"], "PERIODO": d["periodo"], "ESTADO": d["estado"], "EN GRUPO": en_grupo_(d)})
    elif que == "Indicadores":
        d, tabla = datos["kpi"], "kpi_definiciones"
        v = pd.DataFrame({"ID": d["id"], "PERSONA": persona(d), "INDICADOR": d["nombre"], "META": d["meta"], "UNIDAD": d["unidad"], "EN GRUPO": en_grupo_(d)})
    elif que == "Mediciones":
        d, tabla = datos["mediciones"], "kpi_mediciones"
        k = {x["id"]: x for x in db._lista(datos["kpi"])}
        v = pd.DataFrame({"ID": d["id"], "PERSONA": [nombres.get(k[i]["empleado_cedula"], "") for i in d["kpi_id"]], "INDICADOR": [k[i]["nombre"] for i in d["kpi_id"]],
                          "PERIODO": d["periodo"], "RESULTADO": d["valor"], "NOTA": d["nota"]})
    else:
        tabla = "okr_comentarios"
        v = pd.DataFrame([{"ID": c["id"], "PERSONA": c["persona"], "TIPO": c["tipo"].capitalize(), "TEXTO": c["texto"], "ESCRIBIÓ": c["autor_nombre"], "FECHA": R.texto(c["fecha"])[:16]}
                          for c in DE.comentarios(u, list(nombres))])
    if v.empty:
        st.caption("Nada para mostrar.")
        return
    C.tabla_borrable(v.astype({"ID": int}), tabla=tabla, key=f"his_{que}", usuario=u, modulo="OKR", height=430)
    st.caption("Lo borrado va a la papelera y se puede recuperar. Borrar un objetivo o un indicador también quita sus resultados cuando la papelera se vence.")


def disenar(u, periodo):
    """Tablas editables con todo lo de una persona."""
    p = _selector_persona(u, "okr_dis_persona")
    if not p:
        return
    ced, area = p["cedula"], p.get("area")
    datos = db.okr_datos(u, periodo, [ced])
    obj = datos["objetivos"]
    U.titulo("Objetivos (OKR)", "Un objetivo inspira; sus resultados clave lo hacen medible.")
    C.editor_gestion(obj, tabla="okr_objetivos", key=f"okr_obj_{ced}_{periodo}", usuario=u, modulo="OKR",
                     fijos={"empleado_cedula": ced, "area": area},
                     columnas=[("OBJETIVO", "titulo", "texto"), ("DESCRIPCIÓN", "descripcion", "texto"),
                               ("PERIODO", "periodo", "select", R.periodos_recientes(db.hoy()) + R.periodos_futuros(db.hoy())),
                               ("PESO", "peso", "real", None, "Importancia relativa (vacío = 1)"),
                               ("ESTADO", "estado", "select", ["ACTIVO", "CERRADO", "CANCELADO"])])
    if not obj.empty:
        sel = st.selectbox("Resultados clave del objetivo", obj["id"].astype(int).tolist(), key=f"okr_obj_sel_{ced}",
                           format_func=lambda i: obj.loc[obj["id"] == i, "titulo"].iloc[0])
        krs = datos["resultados"]
        krs = krs[krs["objetivo_id"] == sel] if not krs.empty else krs
        C.editor_gestion(krs, tabla="okr_resultados", key=f"okr_kr_{sel}", usuario=u, modulo="OKR", fijos={"objetivo_id": sel},
                         columnas=[("RESULTADO CLAVE", "descripcion", "texto"), ("UNIDAD", "unidad", "texto"),
                                   ("VALOR INICIAL", "valor_inicial", "real"), ("META", "meta", "real"), ("VALOR ACTUAL", "valor_actual", "real"),
                                   ("SENTIDO", "sentido", "select", ["MAYOR", "MENOR"], "MAYOR = más es mejor · MENOR = menos es mejor"),
                                   ("PESO", "peso", "real"), ("NOTA", "nota_avance", "texto")])
    U.titulo("Indicadores (KPI)", "La meta es obligatoria para calcular el cumplimiento.")
    C.editor_gestion(datos["kpi"], tabla="kpi_definiciones", key=f"okr_kpi_{ced}", usuario=u, modulo="OKR",
                     fijos={"empleado_cedula": ced, "area": area},
                     columnas=[("KPI", "nombre", "texto"), ("CÓMO SE MIDE", "descripcion", "texto"), ("UNIDAD", "unidad", "texto"),
                               ("META", "meta", "real"), ("SENTIDO", "sentido", "select", ["MAYOR", "MENOR"]),
                               ("FRECUENCIA", "frecuencia", "select", ["MENSUAL", "TRIMESTRAL"]), ("PESO", "peso", "real")])
    U.titulo("Tareas", "La persona las marca como cumplidas o no; usted las valida.")
    tar = datos["tareas"]
    objetivos = {int(i): t for i, t in zip(obj["id"], obj["titulo"])} if not obj.empty else {}
    C.editor_gestion(tar, tabla="okr_tareas", key=f"okr_tar_{ced}", usuario=u, modulo="OKR", fijos={"empleado_cedula": ced, "area": area},
                     columnas=[("TAREA", "titulo", "texto"), ("DESCRIPCIÓN", "descripcion", "texto"), ("FECHA LÍMITE", "fecha_limite", "fecha"),
                               ("OBJETIVO (ID)", "objetivo_id", "entero", None, "Opcional: " + ", ".join(f"{k}={v[:25]}" for k, v in objetivos.items())),
                               ("ESTADO", "estado", "select", list(R.ESTADOS_TAREA)),
                               ("VALIDACIÓN", "validacion_director", "select", list(R.VALIDACIONES_TAREA)),
                               ("COMENTARIO DEL LÍDER", "comentario_director", "texto")])


# ============================================================
# Director: seguimiento y evaluación
# ============================================================
def seguimiento(u, periodo):
    """Validar tareas, registrar resultados de indicadores, comentar y evaluar."""
    datos = db.okr_datos(u, None)
    tar = datos["tareas"]
    por_validar = tar[(tar["estado"] != "PENDIENTE") & (tar["validacion_director"] == "PENDIENTE") &
                      (tar["empleado_cedula"] != u["cedula"])] if not tar.empty else tar
    nombres = {r["cedula"]: r["nombre"] for r in db._lista(db.df_usuarios())}
    U.titulo(f"Tareas por validar ({len(por_validar)})")
    if por_validar.empty:
        st.caption("No hay tareas pendientes de validación.")
    for t in por_validar.itertuples():
        with st.container(border=True):
            a, b, c = st.columns([3, 1, 1], vertical_alignment="center")
            a.markdown(f"**{t.titulo}** · {nombres.get(t.empleado_cedula, t.empleado_cedula)}  \n"
                       f"Respuesta: **{'✅ Cumplida' if t.estado == 'CUMPLIDA' else '❌ No cumplida'}** · "
                       f"{R.texto(t.comentario_empleado) or 'sin comentario'}")
            com = a.text_input("Comentario", key=f"vc_{t.id}", label_visibility="collapsed", placeholder="Comentario del líder")
            if b.button("👍 Aprobar", key=f"va_{t.id}", width="stretch", type="primary"):
                ok, msg = db.validar_tarea(u, t.id, "APROBADA", com)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
            if c.button("👎 Rechazar", key=f"vr_{t.id}", width="stretch"):
                ok, msg = db.validar_tarea(u, t.id, "RECHAZADA", com)
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()

    U.titulo("Resultados de los indicadores", "Escriba el resultado de cada persona en el mes y mire el cumplimiento en los gráficos.")
    ajenos = [k for k in db._lista(datos["kpi"]) if k["empleado_cedula"] != u["cedula"]]
    if not ajenos:
        st.caption("Sin indicadores en su equipo. Créelos en «Crear y asignar».")
    else:
        _registrar_mediciones(u, datos, ajenos, nombres)
        propios = {k["id"] for k in ajenos}
        panel_kpi({**datos, "kpi": datos["kpi"][datos["kpi"]["id"].isin(propios)]}, periodo, nombres, "seg_kpi", varias=True)

    U.titulo("Evaluación del periodo", f"{R.nombre_periodo(periodo)}: puntajes calculados + su valoración (0-100) y comentarios.")
    p = _selector_persona(u, "okr_ev_persona")
    if not p:
        return
    res = db.resumen_desempeno(u, periodo, [p["cedula"]])
    fila = res.iloc[0].to_dict() if not res.empty else {}
    previa = datos["evaluaciones"]
    previa = previa[(previa["empleado_cedula"] == p["cedula"]) & (previa["periodo"] == periodo)] if not previa.empty else previa
    prev = previa.iloc[0].to_dict() if not previa.empty else {}
    c1, c2 = st.columns([1, 2.4], vertical_alignment="center")
    with c1:
        U.html(f'<div style="text-align:center">{U.anillo(fila.get("PUNTAJE"), "Puntaje actual")}</div>')
    with c2:
        U.kpi_fila([{"label": "OKR", "value": f"{U.num(fila.get('AVANCE OKR %'), 0)} %" if fila.get("AVANCE OKR %") is not None else "—"},
                    {"label": "KPI", "value": f"{U.num(fila.get('CUMPLIMIENTO KPI %'), 0)} %" if fila.get("CUMPLIMIENTO KPI %") is not None else "—"},
                    {"label": "Tareas", "value": f"{U.num(fila.get('CUMPLIMIENTO TAREAS %'), 0)} %" if fila.get("CUMPLIMIENTO TAREAS %") is not None else "—"},
                    {"label": "Estado", "value": prev.get("estado", "SIN EVALUAR")}])
    with st.expander("💬 Comentarios y sugerencias de esta persona"):
        panel_comentarios(u, [p["cedula"]], db.okr_datos(u, periodo, [p["cedula"]]), nombres, f"seg_com_{p['cedula']}")
    k = f"okr_ev_{p['cedula']}_{periodo}"
    pdir = st.slider("Valoración del líder (0-100)", 0, 100, int(R.a_float(prev.get("puntaje_director"), 75) or 75), key=f"{k}_s",
                     help="Competencias, actitud y valores Moon que los números no capturan.")
    a, b, c = st.columns(3)
    fort = a.text_area("Fortalezas", R.texto(prev.get("fortalezas")), key=f"{k}_f")
    opo = b.text_area("Oportunidades de mejora", R.texto(prev.get("oportunidades")), key=f"{k}_o")
    comp = c.text_area("Compromisos", R.texto(prev.get("compromisos")), key=f"{k}_c")
    ok_cl = U.clausula_responsabilidad(u, f"{k}_cl")
    b1, b2 = st.columns(2)
    datos_ev = {"puntaje_director": pdir, "fortalezas": fort, "oportunidades": opo, "compromisos": comp}
    if b1.button("💾 Guardar borrador", key=f"{k}_b", disabled=not ok_cl, width="stretch"):
        ok, msg = db.guardar_evaluacion(u, p["cedula"], periodo, datos_ev, False)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()
    if b2.button("📣 Publicar evaluación al empleado", key=f"{k}_p", disabled=not ok_cl, type="primary", width="stretch"):
        ok, msg = db.guardar_evaluacion(u, p["cedula"], periodo, datos_ev, True)
        flash(msg if ok else "", [] if ok else [msg])
        st.rerun()


def _registrar_mediciones(u, datos, kpis, nombres):
    """Tabla para digitar resultados por persona, y un atajo para dar el mismo resultado a todo un grupo."""
    mes = C.selector_mes("okr_med_mes", "Mes del resultado")
    med = datos["mediciones"]
    valores = {int(r["kpi_id"]): r for r in db._lista(med[med["periodo"] == mes] if not med.empty else med)}
    v = pd.DataFrame([{"ID": int(k["id"]), "PERSONA": nombres.get(k["empleado_cedula"], k["empleado_cedula"]), "INDICADOR": k["nombre"], "META": R.a_float(k["meta"]), "UNIDAD": k["unidad"],
                       "RESULTADO": R.a_float((valores.get(int(k["id"])) or {}).get("valor")), "NOTA": (valores.get(int(k["id"])) or {}).get("nota")} for k in kpis])
    v = C.filtro_tabla(C.a_objeto(C.a_numero(v, ["RESULTADO", "META"]), ["NOTA", "UNIDAD"]), "okr_med")
    k = f"okr_med_{mes}_{ss.get('okr_med_v', 0)}_{C._huella_filas(v)}"
    _editor(v, key=k, hide_index=True, width="stretch", num_rows="fixed", disabled=["ID", "PERSONA", "INDICADOR", "META", "UNIDAD"], column_config={"ID": None})
    cambios = (ss.get(k) or {}).get("edited_rows") or {}
    if cambios and st.button(f"💾 Guardar {len(cambios)} resultado(s) de {R.nombre_periodo(mes)}", key=f"{k}_g", type="primary"):
        nuevas, editadas = [], {}
        for i, cols in cambios.items():
            f = v.iloc[int(i)]
            fila = {"valor": cols.get("RESULTADO", f["RESULTADO"]), "nota": cols.get("NOTA", f["NOTA"])}
            if int(f["ID"]) in valores:
                editadas[int(valores[int(f["ID"])]["id"])] = fila
            else:
                nuevas.append({"kpi_id": int(f["ID"]), "periodo": mes, **fila})
        ok, msg, errs = db.guardar_gestion("kpi_mediciones", nuevas, editadas, [], u, "Resultado del indicador", "OKR")
        ss["okr_med_v"] = ss.get("okr_med_v", 0) + 1
        flash("Resultados guardados." if ok else "", [] if ok else [msg] + errs)
        st.rerun()
    grupos = {}
    for x in kpis:
        if R.texto(x.get("grupo")):
            grupos.setdefault(x["grupo"], []).append(x)
    if grupos:
        with st.expander("👥 Dar el mismo resultado a todo un grupo"):
            a, b, c = st.columns([2, 1, 1], vertical_alignment="bottom")
            g = a.selectbox("Indicador de grupo", list(grupos), format_func=lambda i: f"{grupos[i][0]['nombre']} · {len(grupos[i])} persona(s)", key="med_g")
            val = b.number_input("Resultado", value=None, key="med_gv", format="%.2f")
            if c.button("Guardar para todos", key="med_gg", disabled=val is None, width="stretch"):
                ok, msg = DE.medir_grupo(u, g, mes, val)
                ss["okr_med_v"] = ss.get("okr_med_v", 0) + 1
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()


# ============================================================
# Tableros de desempeño
# ============================================================
def tablero(u, periodo):
    """Tablero de desempeño: lo propio, el área o toda la empresa, según quién lo abra."""
    maestro = bool(u.get("es_maestro"))
    if maestro:
        alcance = "Toda la empresa"
        st.caption("👑 Gerencia ve todas las áreas.")
    elif u.get("director"):
        alcance = f"Área {R.texto(u.get('area')).title()}"
        st.caption(f"⭐ Usted ve su área ({R.texto(u.get('area')).title()}) y a usted mismo.")
    else:
        alcance = "Personal"
        st.caption("🙋 Usted ve solo su propio desempeño.")
    res = db.resumen_desempeno(u, periodo)
    if res.empty:
        U.vacio("📊", "Sin personas para mostrar", "Cree objetivos, indicadores y tareas para ver el tablero.")
        return
    if maestro:
        areas = sorted(res["AREA"].dropna().unique())
        filtro = st.pills("Áreas", areas, selection_mode="multi", key="okr_tab_areas")
        if filtro:
            res = res[res["AREA"].isin(filtro)]
    con = res[res["PUNTAJE"].notna()]
    U.kpi_fila([{"label": "Personas", "value": f"{len(res)}", "nota": alcance},
                {"label": "Puntaje promedio", "value": U.num(con["PUNTAJE"].mean(), 1) if not con.empty else "—", "tono": "oro"},
                {"label": "Tareas cumplidas", "value": f"{int(res['TAREAS CUMPLIDAS'].sum())}/{int(res['TAREAS'].sum())}"},
                {"label": "Tareas vencidas", "value": f"{int(res['TAREAS VENCIDAS'].sum())}", "tono": "alerta" if res["TAREAS VENCIDAS"].sum() else "bien"},
                {"label": "KPI en rojo", "value": f"{int(res['KPI EN ROJO'].sum())}", "tono": "mal" if res["KPI EN ROJO"].sum() else "bien"}])
    g1, g2 = st.columns(2)
    with g1:
        r = con.sort_values("PUNTAJE")
        fig = None
        if not r.empty:
            colores = [U.color_pct(x) for x in r["PUNTAJE"]]
            fig = go.Figure(go.Bar(x=r["PUNTAJE"], y=r["NOMBRE"], orientation="h", marker_color=colores,
                                   text=[f"{x:.0f}" for x in r["PUNTAJE"]], textposition="outside",
                                   cliponaxis=False, hovertemplate="%{y}: %{x:.1f}<extra></extra>"))
            fig.add_vline(x=75, line_dash="dot", line_color=U.tk("MUTED"), annotation_text="Cumple", annotation_font_color=U.tk("MUTED"), annotation_position="top")
            fig.update_layout(title="Puntaje por persona (0-100)")
            fig = U.estilo(fig, max(280, 80 + 34 * len(r)))
            fig.update_xaxes(range=[0, 108])
        U.mostrar(fig, "Aún no hay puntajes: registre avances, mediciones o tareas.", key="okr_g_rank")
        st.caption("🟢 ≥ 90 Sobresaliente · 🟡 70-89 · 🔴 < 70 · la línea punteada (75) es el mínimo para cumplir")
    with g2:
        comp = res.groupby("AREA", as_index=False)[["AVANCE OKR %", "CUMPLIMIENTO KPI %", "CUMPLIMIENTO TAREAS %"]].mean()
        comp = comp.dropna(how="all", subset=["AVANCE OKR %", "CUMPLIMIENTO KPI %", "CUMPLIMIENTO TAREAS %"])
        fig = None
        if not comp.empty:
            fig = go.Figure()
            for i, (col, nombre) in enumerate((("AVANCE OKR %", "OKR"), ("CUMPLIMIENTO KPI %", "KPI"), ("CUMPLIMIENTO TAREAS %", "Tareas"))):
                fig.add_bar(x=comp["AREA"], y=comp[col], name=nombre, marker_color=U.PALETA[i],
                            text=comp[col].map(lambda x: "" if pd.isna(x) else f"{x:.0f}%"), textposition="outside", cliponaxis=False)
            fig.update_layout(barmode="group", title="Componentes del desempeño por área (%)")
            fig = U.estilo(fig)
            fig.update_yaxes(range=[0, 118], ticksuffix=" %")
            fig.update_layout(bargap=U.proporcion_barras(len(comp) * 2))
        U.mostrar(fig, "Sin componentes medidos en el periodo.", key="okr_g_comp")
    g1, g2 = st.columns(2)
    with g1:
        est = pd.DataFrame({"ESTADO": ["Cumplidas", "No cumplidas / rechazadas", "Vencidas sin marcar", "Pendientes en plazo"],
                            "N": [int(res["TAREAS CUMPLIDAS"].sum()), int(res["TAREAS NO CUMPLIDAS"].sum()),
                                  int(res["TAREAS VENCIDAS"].sum()), int(res["TAREAS PENDIENTES"].sum())]})
        colores = {"Cumplidas": U.ESTADO_GRAF["VERDE"], "No cumplidas / rechazadas": U.ESTADO_GRAF["ROJO"],
                   "Vencidas sin marcar": U.ESTADO_GRAF["AMARILLO"], "Pendientes en plazo": U.ESTADO_GRAF["GRIS"]}
        U.mostrar(U.dona(est, "ESTADO", "N", "Estado de las tareas", f"{int(est['N'].sum())}<br>tareas", colores),
                  "Sin tareas registradas.", key="okr_g_tar")
    with g2:
        fig = None
        hist = []
        for m in reversed(R.periodos_recientes(db.hoy(), n_meses=6, n_trimestres=0)):
            rm = db.resumen_desempeno(u, m, res["CEDULA"].tolist())
            if not rm.empty and rm["PUNTAJE"].notna().any():
                hist.append({"MES": R.nombre_periodo(m), "PUNTAJE": rm["PUNTAJE"].mean()})
        if len(hist) >= 2:
            h = pd.DataFrame(hist)
            fig = go.Figure(go.Scatter(x=h["MES"], y=h["PUNTAJE"], mode="lines+markers+text", line=dict(color=U.SERIE, width=2.5),
                                       marker=dict(size=9, color=U.SERIE, line=dict(color="white", width=2)),
                                       text=h["PUNTAJE"].map(lambda x: f"{x:.0f}"), textposition="top center"))
            fig.update_layout(title="Tendencia del puntaje promedio (últimos 6 meses)")
            fig.update_yaxes(range=[0, 105])
            fig = U.estilo(fig)
        U.mostrar(fig, "La tendencia aparece cuando hay al menos dos meses con puntaje.", key="okr_g_trend")
    U.titulo("Resultado de los indicadores")
    datos = db.okr_datos(u, periodo, res["CEDULA"].tolist())
    nombres = dict(zip(res["CEDULA"], res["NOMBRE"]))
    panel_kpi(datos, periodo, nombres, "tab_kpi", varias=len(res) > 1)
    U.titulo("Detalle por persona")
    vista = C.filtro_tabla(res.rename(columns={"CEDULA": "CÉDULA", "AREA": "ÁREA"}), "okr_tab")
    _tabla(vista, hide_index=True, width="stretch",
           column_config={"PUNTAJE": st.column_config.ProgressColumn("PUNTAJE", min_value=0, max_value=100, format="%.0f"),
                          "AVANCE OKR %": st.column_config.NumberColumn(format="%.0f %%"),
                          "CUMPLIMIENTO KPI %": st.column_config.NumberColumn(format="%.0f %%"),
                          "CUMPLIMIENTO TAREAS %": st.column_config.NumberColumn(format="%.0f %%")})
    ini, fin = R.rango_periodo(periodo)
    kpi = DE.resultados_kpi(datos, periodo, nombres).drop(columns=["KPI_ID"])
    C.descargar("⬇️ Descargar tablero (Excel)", lambda: X.libro({"Desempeño": vista, "Indicadores": kpi}, C.portada(
        "Metas y desempeño", None, ini, fin, [("Personas", len(vista), "num"), ("Puntaje promedio", float(con["PUNTAJE"].mean()) if not con.empty else None, "num"),
                                              ("Tareas cumplidas", int(res["TAREAS CUMPLIDAS"].sum()), "num")], [("Alcance", alcance)])),
        f"Moon_Metas_{periodo}.xlsx", "okr_dl")
