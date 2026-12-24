# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Licencias y cursos (mod_licencias.py)

Para qué sirve: controlar el vencimiento de licencias, certificados y cursos de todo el personal (de aire y de tierra),
marcar lo que ya se renovó y por cuánto tiempo, y tener a la mano el contacto de cada persona y de cada empresa que presta el servicio.
Colores: negro = vencida · rojo = urgente · amarillo = próxima · verde = vigente.

Una persona puede estar aquí sin tener usuario del sistema: se agrega en «Personas» con sus datos de contacto.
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
import ui_styles as U
from ui_comun import _tabla, flash, guardar_con_clausula, ss

ORDEN_COLOR = ["VENCIDA", "URGENTE", "PRÓXIMA", "VIGENTE", "SIN FECHA"]
ICONO = {"VENCIDA": "⚫", "URGENTE": "🔴", "PRÓXIMA": "🟡", "VIGENTE": "🟢"}


def modulo_licencias(u):
    """Pantalla principal con sus pestañas."""
    U.encabezado("licencias")
    with C.permiso("licencias"):
        t1, t2, t3, t4, t5 = st.tabs(["📋 Tablero y lista", "➕ Registrar licencia o curso", "👤 Personas", "🏢 Empresas que prestan el servicio", "📚 Catálogo y avisos"])
        with t1:
            _tablero(u)
        with t2:
            _registrar(u)
        with t3:
            _personas(u)
        with t4:
            _empresas(u)
        with t5:
            _catalogo(u)


def _equipo_visible(u) -> set:
    """Cédulas que la persona puede ver: todas si edita Licencias; si no, ella misma y su equipo directo."""
    if u.get("es_maestro") or db.puede(u, "licencias", R.EDITAR):
        return {p["cedula"] for p in DV.personas_activas()}
    return {u["cedula"]} | {p["cedula"] for p in DV.personas_activas() if p["jefe_cedula"] == u["cedula"]}


def _enlace(numero, texto=None) -> str | None:
    """Enlace de WhatsApp listo para pulsar."""
    link = RV.enlace_whatsapp(numero) if R.texto(numero) else None
    return link and (link + (f"?text={texto}" if texto else ""))


# ============================================================
# Tablero, renovación y borrado
# ============================================================
def _tablero(u):
    """Semáforo, a quién contactar hoy y lista completa con filtros; desde la lista se renueva, se corrige o se borra."""
    lic = DV.df_licencias(_equipo_visible(u))
    if lic.empty:
        U.vacio("🪪", "Aún no hay licencias registradas", "Cree el curso en «Catálogo y avisos» y después regístrelo a las personas.")
        return
    cuenta = lic["color"].value_counts()
    U.kpi_fila([{"label": "⚫ Vencidas", "value": f"{cuenta.get('VENCIDA', 0)}", "tono": "mal" if cuenta.get("VENCIDA", 0) else "bien"},
                {"label": "🔴 Urgentes", "value": f"{cuenta.get('URGENTE', 0)}", "tono": "mal" if cuenta.get("URGENTE", 0) else ""},
                {"label": "🟡 Próximas", "value": f"{cuenta.get('PRÓXIMA', 0)}", "tono": "alerta" if cuenta.get("PRÓXIMA", 0) else ""},
                {"label": "🟢 Vigentes", "value": f"{cuenta.get('VIGENTE', 0)}", "tono": "bien"}])
    _para_hoy(lic)
    U.titulo("Lista completa", "Marque ✔ para renovar o borrar.")
    v = lic.sort_values("dias", na_position="last")
    f1, f2 = st.columns([2, 1])
    ver = f1.pills("Estado", ORDEN_COLOR, selection_mode="multi", key="lic_f_col", format_func=lambda c: f"{ICONO.get(c, '⚪')} {c.title()}")
    historial = f2.toggle("Ver también las anteriores", key="lic_hist", help="Registros que ya se renovaron")
    if historial:
        v = DV.df_licencias(_equipo_visible(u), historial=True).sort_values("dias", na_position="last")
    if ver:
        v = v[v["color"].isin(ver)]
    fecha = lambda s: pd.to_datetime(s, errors="coerce").dt.date
    wa = [R.texto(x) for x in v["whatsapp"]]
    tabla = pd.DataFrame({"ID": v["id"].astype(int), "ESTADO": [f"{ICONO.get(c, '⚪')} {c}" + ("" if vig else " · ANTERIOR") for c, vig in zip(v["color"], v["vigente"])],
                          "DÍAS": pd.to_numeric(v["dias"], errors="coerce"), "PERSONA": v["nombre"], "CÉDULA": v["cedula"], "ÁREA": v["area"],
                          "LICENCIA O CURSO": v["licencia"], "REALIZADO": fecha(v["fecha_realizacion"]), "VENCE": fecha(v["fecha_vencimiento"]),
                          "NÚMERO": v["numero_documento"], "CELULAR": v["telefono"].where(v["telefono"].notna(), "sin celular"),
                          "WHATSAPP": [_enlace(n) for n in wa], "EMPRESA QUE PRESTA EL SERVICIO": v["empresa"]})
    tabla = C.a_objeto(tabla, ["REALIZADO", "VENCE", "NÚMERO", "EMPRESA QUE PRESTA EL SERVICIO"])
    tabla = C.filtro_tabla(tabla, "lic_t")
    if tabla.empty:
        st.caption("Nada con ese filtro.")
        return
    _lista(u, tabla)
    hoja = tabla.drop(columns=["ID", "WHATSAPP"])
    hoja["ESTADO"] = [x.split(" ", 1)[-1] for x in hoja["ESTADO"]]
    c = hoja["ESTADO"].str.split(" ·").str[0].value_counts()
    C.descargar("⬇️ Descargar lista (Excel con colores)", lambda: X.excel_licencias(hoja, C.portada(
        "Licencias y cursos del personal", "Operaciones", resumen=[(k.title(), int(c.get(k, 0)), "num") for k in ORDEN_COLOR], titulo=f"Licencias y cursos al {db.hoy():%d/%m/%Y}")),
        f"Moon_Licencias_y_cursos_{db.hoy():%Y%m%d}.xlsx", "lic_dl")


def _para_hoy(lic):
    """Vencidas y urgentes, con contacto de la persona y de la empresa que renueva."""
    hoy = lic[lic["color"].isin(["VENCIDA", "URGENTE"])].sort_values("dias")
    if hoy.empty:
        return
    with st.expander(f"📞 Para hoy: {len(hoy)} vencida(s) o urgente(s)", expanded=True):
        for r in hoy.head(25).to_dict("records"):
            c1, c2, c3 = st.columns([3, 1.1, 1.6], vertical_alignment="center")
            d = int(r["dias"])
            c1.markdown(f"{ICONO[r['color']]} **{r['nombre'] or r['cedula']}** · {r['licencia']}  \n"
                        f"{'Venció' if d <= 0 else 'Vence'} el {R.parse_fecha(r['fecha_vencimiento']):%d/%m/%Y} ({abs(d)} día(s))")
            link = _enlace(r["whatsapp"])
            if link:
                c2.link_button("💬 WhatsApp", link, width="stretch")
            else:
                c2.caption("Sin WhatsApp" + (f" · 📞 {r['telefono']}" if R.texto(r["telefono"]) else ""))
            if R.texto(r["empresa"]):
                prov = _enlace(r["prov_whatsapp"])
                c3.markdown(f"🏢 {r['empresa']}" + (f" · [WhatsApp]({prov})" if prov else f" · {r['prov_telefono']}" if R.texto(r["prov_telefono"]) else ""))
        if len(hoy) > 25:
            st.caption(f"Y {len(hoy) - 25} más en la lista.")


def _lista(u, tabla):
    """Tabla con casillas. Se corrigen fechas y número en la celda; con las marcadas se renueva o se borra."""
    puede = C.puede_editar()
    vista = tabla.copy()
    vista.insert(0, "✔", bool(st.toggle(f"Marcar las {len(vista)} que se ven", key="lic_todas")) if puede else False)
    k = f"lic_ed_{ss.get('lic_v', 0)}_{C._huella_filas(vista)}"
    editable = {"REALIZADO": "fecha_realizacion", "VENCE": "fecha_vencimiento", "NÚMERO": "numero_documento"} if puede else {}
    fecha = st.column_config.DateColumn(format="DD/MM/YYYY")
    ed = C._editor(vista, key=k, hide_index=True, width="stretch", height=420, disabled=[c for c in vista.columns if c not in editable and (c != "✔" or not puede)],
                   column_config={"ID": None, "✔": st.column_config.CheckboxColumn(width="small") if puede else None, "REALIZADO": fecha, "VENCE": fecha,
                                  "DÍAS": st.column_config.NumberColumn(format="%d", width="small"),
                                  "WHATSAPP": st.column_config.LinkColumn("WHATSAPP", display_text="💬 Escribir", help="Vacío = sin WhatsApp")})
    camb = {}
    for i, cols in ((ss.get(k) or {}).get("edited_rows") or {}).items():
        c = {editable[col]: val for col, val in cols.items() if col in editable}
        if c:
            camb[int(vista.iloc[int(i)]["ID"])] = c

    def fin(msg, errores=()):
        ss["lic_v"] = ss.get("lic_v", 0) + 1
        ss.pop("lic_todas", None)
        flash(msg, list(errores))
        st.rerun()
    if camb:
        with st.container(border=True):
            pulsado, motivo = guardar_con_clausula(u, f"{k}_g", f"💾 Guardar {len(camb)} corrección(es)")
            if pulsado:
                ok, msg, err = db.guardar_gestion("licencias_personal", [], camb, [], u, motivo, "OPERACIONES")
                fin(msg if ok else "", [] if ok else [msg, *err])
    ids = ed.loc[ed["✔"], "ID"].astype(int).tolist()
    if not ids:
        return
    with st.container(border=True):
        st.markdown(f"**🔁 Ya se renovó ({len(ids)} marcada(s))**")
        a, b, c, d = st.columns(4)
        fr = a.date_input("¿Cuándo se renovó?", db.hoy(), key="lic_r_f", format="DD/MM/YYYY")
        meses = b.number_input("¿Por cuántos meses?", 1, 240, 12, key="lic_r_m")
        otra = c.date_input("O escriba el vencimiento", None, key="lic_r_v", format="DD/MM/YYYY", help="Si la escribe, vale esta fecha y no los meses")
        num = d.text_input("Número nuevo (opcional)", key="lic_r_n") if len(ids) == 1 else None
        vence = otra or RV.sumar_meses(fr, meses)
        if st.button(f"✅ Marcar renovada hasta el {vence:%d/%m/%Y}", type="primary", key="lic_r_ok"):
            n, msg = DV.renovar_licencias(ids, fr, meses, otra, u, num)
            fin(msg if n else "", [] if n else [msg])
    C.borrar_marcadas("licencias_personal", ids, u, "OPERACIONES", "lic_del", lambda: (ss.update(lic_v=ss.get("lic_v", 0) + 1), ss.pop("lic_todas", None)))


# ============================================================
# Registrar
# ============================================================
def _registrar(u):
    """Registra una licencia o curso a una persona o a muchas (eligiéndolas de la lista o pegando cédulas)."""
    if not C.puede_editar():
        C.aviso_solo_lectura()
        return
    cat = {c["id"]: c for c in db.consulta("SELECT * FROM catalogo_licencias WHERE activo=1 ORDER BY nombre")}
    if not cat:
        st.info("Primero cree el curso o la licencia en «Catálogo y avisos».")
        return
    a, b, c = st.columns(3)
    lid = a.selectbox("Licencia o curso", list(cat), format_func=lambda i: cat[i]["nombre"], key="lic_g_lic")
    fr = b.date_input("Fecha en que lo hizo", db.hoy(), key="lic_g_fr", format="DD/MM/YYYY")
    fv = c.date_input("Vence el (opcional)", None, key="lic_g_fv", format="DD/MM/YYYY",
                      help=f"En blanco se calcula con la vigencia del catálogo: {cat[lid]['vigencia_meses'] or 'sin definir'} meses.")
    provs = {p["id"]: p["empresa"] for p in DV.proveedores_servicio()}
    pid = a.selectbox("Empresa que lo dio (opcional)", [None] + list(provs), format_func=lambda i: provs.get(i, "—"), key="lic_g_prov")
    numero = b.text_input("Número del documento (opcional)", key="lic_g_num")
    if fv is None and not cat[lid]["vigencia_meses"]:
        st.warning("Este curso no tiene vigencia en el catálogo: escriba cuándo vence para que el sistema pueda avisar.")
    personas = {p["cedula"]: p for p in DV.personas_activas()}
    elegidas = st.multiselect("Personas", list(personas), format_func=lambda x: f"{personas[x]['nombre']} · {x}", key="lic_g_per", placeholder="Escriba un nombre o una cédula")
    pegadas = RV.separar_cedulas(st.text_area("O pegue varias cédulas (una por línea)", height=90, key="lic_g_ced"))
    todas = list(dict.fromkeys(elegidas + pegadas))
    validas = [x for x in todas if x in personas]
    if todas:
        tiene = {r["cedula"] for r in db.consulta("SELECT cedula FROM licencias_personal WHERE licencia_id=? AND vigente=1 AND activo=1", (int(lid),))}
        _tabla(pd.DataFrame([{"CÉDULA": x, "NOMBRE": personas[x]["nombre"] if x in personas else "—",
                              "RESULTADO": "✖ no está en la base: agréguela en «Personas»" if x not in personas else
                              "🔁 ya la tenía: queda como renovación" if x in tiene else "✔ lista"} for x in todas]), hide_index=True, width="stretch")
    pulsado, _ = guardar_con_clausula(u, "lic_g", f"Guardar para {len(validas)} persona(s)", motivo=False, extra_ok=bool(validas))
    if pulsado:
        n, ren = DV.registrar_licencias(validas, lid, fr, fv, u, numero, proveedor_id=pid)
        flash(f"{n} registro(s) guardados" + (f", {ren} como renovación." if ren else "."))
        for k in ("lic_g_per", "lic_g_ced", "lic_g_num"):
            ss.pop(k, None)
        st.rerun()


# ============================================================
# Personas y empresas
# ============================================================
def _personas(u):
    """Agregar a mano personas que no están en la base, y corregir nombre y contacto de todas."""
    if C.puede_editar():
        with st.expander("➕ Agregar una persona que no está en la base"):
            st.caption("Queda sin acceso al sistema: solo para licencias, cursos y contacto. Si después necesita ingresar, su director le da acceso en «Mi equipo».")
            C.formulario_contacto(u, "lic_np", db.areas_empresa())
    visibles = _equipo_visible(u)
    df = db.df_usuarios()
    df = df[df["cedula"].isin(visibles)]
    v = pd.DataFrame({"ID": df["id"].astype(int), "CÉDULA": df["cedula"], "NOMBRE": df["nombre"], "CARGO": df["cargo"], "ÁREA": df["area"],
                      "CELULAR": df["telefono"], "WHATSAPP": df["whatsapp"], "CORREO": df["email"],
                      "ESCRIBIR": [_enlace(x) for x in df["whatsapp"]], "ACCESO AL SISTEMA": ["Sí" if x else "No" for x in df["con_acceso"]]})
    v = C.a_objeto(v, ["CARGO", "ÁREA", "CELULAR", "WHATSAPP", "CORREO"])
    C.editor_personas(v, u, "lic_per", {"NOMBRE": "nombre", "CARGO": "cargo", "ÁREA": "area", "CELULAR": "telefono", "WHATSAPP": "whatsapp", "CORREO": "email"},
                      {"ÁREA": st.column_config.SelectboxColumn(options=db.areas_empresa()),
                       "ESCRIBIR": st.column_config.LinkColumn("ESCRIBIR", display_text="💬 WhatsApp", help="Vacío = sin WhatsApp")}, borrar=True)
    st.caption("Borrar a una persona retirada también elimina sus licencias cuando se cumplan los días de la papelera.")


def _empresas(u):
    """Empresas a las que se les paga el curso, la licencia o el certificado."""
    st.caption("Escriba el WhatsApp con 10 números para poder abrir la conversación desde aquí.")
    df = db.df_gestion("proveedores_servicio")
    C.editor_gestion(df, tabla="proveedores_servicio", key="lic_prov", usuario=u, modulo="OPERACIONES",
                     columnas=[("EMPRESA", "empresa", "texto"), ("QUÉ SERVICIO PRESTA", "servicio", "texto", None, "Certificado médico, curso de mercancías peligrosas…"),
                               ("PERSONA DE CONTACTO", "contacto", "texto"), ("CELULAR O TELÉFONO", "telefono", "texto"), ("WHATSAPP", "whatsapp", "texto"),
                               ("CORREO", "email", "texto"), ("CIUDAD", "ciudad", "texto"), ("NOTAS", "notas", "texto")])
    botones = [p for p in db._lista(df) if _enlace(p.get("whatsapp")) or R.texto(p.get("email"))]
    if botones:
        U.titulo("Contactar")
        cols = st.columns(3)
        for i, p in enumerate(botones):
            with cols[i % 3].container(border=True):
                st.markdown(f"**{p['empresa']}**  \n{R.texto(p.get('servicio')) or '—'}")
                if _enlace(p.get("whatsapp")):
                    st.link_button("💬 WhatsApp", _enlace(p["whatsapp"]), width="stretch")
                if R.texto(p.get("email")):
                    st.link_button("✉️ Correo", f"mailto:{p['email']}", width="stretch")


def _catalogo(u):
    """Licencias y cursos que existen, su vigencia, quién los dicta y con cuántos días se avisa."""
    U.titulo("Catálogo de licencias y cursos", "La vigencia se usa para calcular el vencimiento. Los días de aviso en blanco usan los generales.")
    provs = {p["empresa"]: p["id"] for p in DV.proveedores_servicio()}
    df = db.df_gestion("catalogo_licencias")
    C.editor_gestion(df, tabla="catalogo_licencias", key="lic_cat", usuario=u, modulo="OPERACIONES",
                     columnas=[("NOMBRE", "nombre", "texto"), ("TIPO", "tipo", "texto", None, "Licencia, certificado, curso…"),
                               ("APLICA A", "aplica_a", "texto", None, "Pilotos, cabina, tierra, todos…"), ("ENTIDAD EMISORA", "entidad_emisora", "texto"),
                               ("VIGENCIA (MESES)", "vigencia_meses", "entero"), ("DÍAS DE AVISO", "dias_aviso", "entero"), ("CRÍTICO PARA VOLAR", "critico_para_volar", "bool")])
    if provs and not df.empty and C.puede_editar():
        with st.expander("🏢 Qué empresa presta cada servicio"):
            a, b = st.columns(2)
            cat = {int(r["id"]): r for r in db._lista(df)}
            lid = a.selectbox("Licencia o curso", list(cat), format_func=lambda i: cat[i]["nombre"], key="lic_cp_l")
            actual = next((e for e, i in provs.items() if i == cat[lid].get("proveedor_id")), None)
            op = [None] + list(provs)
            emp = b.selectbox("Empresa", op, index=op.index(actual), format_func=lambda x: x or "—", key=f"lic_cp_e_{lid}")
            if emp != actual and st.button("Guardar empresa", key="lic_cp_g", type="primary"):
                ok, msg, err = db.guardar_gestion("catalogo_licencias", [], {lid: {"proveedor_id": provs.get(emp)}}, [], u, "Empresa que presta el servicio", "OPERACIONES")
                flash(msg if ok else "", [] if ok else [msg, *err])
                st.rerun()
    U.titulo("Avisos")
    p = db.params_dict()
    a, b = st.columns(2)
    antes = (R.a_int(p.get("dias_aviso_licencias"), 30), R.a_int(p.get("dias_preaviso_licencias"), 30))
    aviso = a.number_input("🔴 Urgente cuando falten menos de estos días", 1, 365, antes[0], key="lic_aviso", disabled=not C.puede_editar())
    pre = b.number_input("🟡 Días de amarillo antes de pasar a rojo", 0, 365, antes[1], key="lic_pre", disabled=not C.puede_editar())
    if (aviso, pre) != antes:
        pulsado, motivo = guardar_con_clausula(u, "lic_av", "Guardar días de aviso")
        if pulsado:
            db.set_param("dias_aviso_licencias", aviso, u, motivo, "OPERACIONES")
            db.set_param("dias_preaviso_licencias", pre, u, motivo, "OPERACIONES")
            flash("Días de aviso guardados.")
            st.rerun()
