# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Subir documentos de vuelo (mod_captura.py)

Para qué sirve: pantalla donde se suben el recibo de combustible, el manifiesto de vuelo y el libro de vuelo.
  * Acepta fotos y PDF, varios a la vez. Un PDF de varias hojas se separa en un documento por hoja.
  * Dos caminos en la misma pantalla: "Leer documento" (automático) o "Llenar a mano". Si la lectura falla, lo que sí se
    leyó queda en el formulario.
  * También se puede llenar sin documento y adjuntar el soporte después.
Al guardar, el archivo de la Aerocivil, el pago de pilotos y la bolsa de combustible se actualizan solos.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

import database as db
import lector_pdf as PDF
import rules_engine as R
import rules_v5 as RV
import ui_comun as C
import ui_styles as U
import vision_ocr as V
from ui_comun import _editor, _tabla, a_numero, a_objeto, flash, ss

CONSEJOS = {"COMB": "Que se vean completos el número del recibo, los galones y la tira impresa del medidor (de ahí sale la hora).",
            "FV": "Mejor el PDF original: se lee al instante y sin errores. También sirve una foto de la hoja completa.",
            "LV": "Foto de frente a la hoja completa, incluida la fila TOTALES."}
TRAMO_COLS = [("VUELO", "numero_vuelo", "t"), ("ORIGEN", "origen", "t"), ("DESTINO", "destino", "t"),
              ("GAL TANQ.", "galones_tanqueados", "n"), ("RECIBO COMB.", "recibo_combustible", "t"),
              ("LBS SALIDA", "lbs_comb_salida", "n"), ("PAX TOTAL", "pax_total", "n"), ("PAX TTO", "pax_transito", "n"),
              ("H. SALIDA", "hora_salida_min", "h"), ("H. DESPEGUE", "hora_despegue_min", "h"),
              ("H. ATERRIZAJE", "hora_aterrizaje_min", "h"), ("H. LLEGADA", "hora_llegada_min", "h"),
              ("T. VUELO", "tiempo_vuelo_min", "d"), ("T. NOCTURNO", "tiempo_nocturno_min", "d"),
              ("T. INSTRUM.", "tiempo_instrumentos_min", "d"), ("T. TOTAL", "tiempo_total_min", "d"),
              ("LBS LLEGADA", "lbs_comb_llegada", "n"), ("LBS USADO", "lbs_comb_usado", "n")]
MANT_COLS = [("ITEM", "item"), ("REPORTE", "reporte"), ("ACCIÓN CORRECTIVA", "accion_correctiva"), ("P/N ON", "pn_on"),
             ("S/N ON", "sn_on"), ("P/N OFF", "pn_off"), ("S/N OFF", "sn_off"), ("POSICIÓN", "posicion"), ("RII", "rii"),
             ("TÉCNICO", "tecnico_nombre"), ("LICENCIA TÉC.", "tecnico_licencia"), ("BASE", "base")]


def _fmt_celda(v, tipo):
    """Valor guardado → texto de la tabla."""
    if tipo == "h":
        return R.fmt_hora(v) or None
    if tipo == "d":
        return R.fmt_duracion(v) or None
    if tipo == "f":
        d = R.parse_fecha(v)
        return d.strftime("%d/%m/%Y") if d else None
    return v


def _parse_celda(v, tipo):
    """Texto de la tabla → valor para guardar."""
    if tipo == "h":
        return R.parse_hora(v)
    if tipo == "d":
        return R.parse_duracion(v)
    if tipo == "f":
        return R.parse_fecha(v)
    if tipo == "n":
        return R.a_float(v)
    return R.texto(v) or None


FILA_IA = "Nº FILA LEÍDA"


def _df_desde_lista(filas, cols, dudosos_prefijo=None, dudosos=None):
    """Lista de filas → tabla, marcando lo dudoso."""
    datos = {et: [_fmt_celda(f.get(campo), tp) for f in filas] for et, campo, tp in cols}
    df = pd.DataFrame(datos, columns=[c[0] for c in cols])
    # Llave estable de cada fila leída: si el usuario inserta o borra filas, las correcciones a la IA se comparan
    # contra la fila correcta (las filas agregadas a mano quedan sin número).
    df.insert(0, FILA_IA, pd.Series([i + 1 for i in range(len(df))], dtype=object))
    numericas = [et for et, _, tp in cols if tp == "n"]
    df = a_numero(df, numericas)
    df = a_objeto(df, [et for et, _, tp in cols if tp != "n"])
    if dudosos_prefijo is not None:
        revisar = []
        for i in range(len(df)):
            campos = [d.split(".", 1)[1] for d in (dudosos or []) if d.startswith(f"{dudosos_prefijo}[{i}].")]
            etq = {campo: et for et, campo, _ in cols}
            revisar.append(", ".join(etq.get(c, c) for c in campos) or None)
        df["REVISAR"] = pd.Series(revisar, dtype=object)
    return df


def _lista_desde_df(df: pd.DataFrame, cols) -> list[dict]:
    """Tabla → lista de filas con sus valores."""
    out = []
    for _, r in df.iterrows():
        fila = {campo: _parse_celda(r.get(et), tp) for et, campo, tp in cols}
        if any(v is not None for v in fila.values()):
            fila["_fila_ia"] = R.a_int(r.get(FILA_IA)) if FILA_IA in df.columns else None
            out.append(fila)
    return out


def _sin_llave(filas: list[dict]) -> list[dict]:
    """Quita las llaves internas de cada fila."""
    return [{k: v for k, v in f.items() if k != "_fila_ia"} for f in filas]


def _correcciones_filas(ia_filas: list[dict], finales: list[dict], prefijo: str) -> list[dict]:
    """Compara cada fila confirmada con la MISMA fila leída por la IA (por su número estable, no por posición).
    Registra también las filas leídas que el humano eliminó y las que agregó."""
    out, vistas = [], set()
    for f in finales:
        k = f.get("_fila_ia")
        limpio = {c: v for c, v in f.items() if c != "_fila_ia"}
        if k and 1 <= k <= len(ia_filas):
            vistas.add(k)
            out += _correcciones(ia_filas[k - 1], limpio, f"{prefijo}[{k - 1}].")
        else:
            out.append({"campo": f"{prefijo}[nueva]", "ia": None, "humano": json.dumps(limpio, default=str, ensure_ascii=False)[:500]})
    for k in range(1, len(ia_filas) + 1):
        if k not in vistas and any(not R.es_vacio(v) for v in (ia_filas[k - 1] or {}).values()):
            out.append({"campo": f"{prefijo}[{k - 1}]", "ia": json.dumps(ia_filas[k - 1], default=str, ensure_ascii=False)[:500],
                        "humano": "(fila eliminada por el responsable)"})
    return out


def _cfg_editor(cols, editable=True) -> dict:
    """Configuración de columnas de la tabla."""
    cfg = {}
    for c in cols:
        et, campo, tp = c
        if tp == "n":
            cfg[et] = st.column_config.NumberColumn(et, format="%.1f" if "LBS" not in et and "PAX" not in et else "%d")
        elif tp in ("h", "d"):
            cfg[et] = st.column_config.TextColumn(et, help="Formato H:MM (acepta 0555, 5:55, 5h55)", max_chars=8)
        elif tp == "f":
            cfg[et] = st.column_config.TextColumn(et, help="DD/MM/AAAA", max_chars=10)
        else:
            cfg[et] = st.column_config.TextColumn(et)
    cfg["REVISAR"] = st.column_config.TextColumn("🟡 REVISAR", disabled=True, help="Campos leídos con duda por la IA")
    cfg[FILA_IA] = st.column_config.NumberColumn(FILA_IA, disabled=True, format="%d",
                                                 help="Número de la fila tal como se leyó. Las filas que usted agregue quedan sin número.")
    return cfg


def _etq(label, campo, dudosos, valor):
    """Etiqueta de un campo, con aviso si es dudoso o falta."""
    if any(d == campo or d.endswith("." + campo) or d.startswith(campo) for d in dudosos):
        return f"🟡 {label}"
    if R.es_vacio(valor):
        return f"✍️ {label}"
    return label


def _correcciones(ia: dict | None, final: dict, prefijo="") -> list[dict]:
    """Lo que la persona cambió frente a lo que se leyó."""
    if not ia:
        return []
    out = []
    for k, v in final.items():
        a = ia.get(k)
        if isinstance(a, date):
            a = a.isoformat()
        b = v.isoformat() if isinstance(v, date) else v
        if R.texto(a) != R.texto(b) and not (R.a_float(a) is not None and R.a_float(b) is not None and abs(R.a_float(a) - R.a_float(b)) < 1e-6):
            out.append({"campo": prefijo + k, "ia": a, "humano": b})
    return out


def _guardar_documento(tipo, estado, fecha, hora_min, matricula, charter, registrar_fn):
    """Guarda el archivo y el registro juntos. Si la base falla, se borra el archivo (no quedan sueltos).
    Sin archivo (llenado a mano) solo guarda el registro."""
    if not estado.get("raw"):
        return registrar_fn(None), {"nombre": "sin documento adjunto (puede agregarlo después en Mis envíos)"}
    doc, ev = _archivar(tipo, estado, fecha, hora_min, matricula, charter)
    try:
        rid = registrar_fn(doc)
    except sqlite3.IntegrityError:
        V.eliminar_evidencia(ev["ruta_archivo"])
        raise ValueError("Este documento ya fue registrado antes.") from None
    except Exception:
        V.eliminar_evidencia(ev["ruta_archivo"])
        raise
    return rid, ev


def _archivar(tipo, estado, fecha, hora_min, matricula, charter) -> tuple[dict, dict]:
    """Guarda la foto o el PDF y luego el registro; si el registro falla, borra el archivo."""
    seq = db.siguiente_seq(tipo, fecha, matricula)
    ev = V.guardar_evidencia(estado["raw"], tipo, fecha, hora_min, matricula, seq, charter, estado["ext"])
    cal = estado["calidad"]
    return {"tipo": tipo, "fecha_doc": fecha, "hora_min": hora_min, "matricula": matricula, "seq_dia": ev["seq"],
            "es_charter": charter, "ruta_archivo": ev["ruta_archivo"], "sha256": ev["sha256"], "ancho": cal["ancho"],
            "alto": cal["alto"], "nitidez": cal["nitidez"], "extraccion_ia": estado.get("crudo"),
            "campos_dudosos": estado.get("dudosos"), "paginas": estado.get("paginas"), "pagina": estado.get("pagina"),
            "sha_origen": estado.get("sha_origen"), "nombre_original": estado.get("nombre")}, ev


def render_captura_documental(usuario: dict, tipos_permitidos: list[str], origen_carga: str, key_prefix: str):
    """Pestañas por tipo de documento. La usan Pilotos, Contabilidad y Operaciones."""
    ia_ok, ia_msg = V.ia_disponible()
    if not ia_ok:
        st.info("✍️ " + ia_msg + " Los manifiestos en PDF digital sí se leen solos.")
    tabs = st.tabs([f"{V.TIPOS_DOC[t]['icono']} {V.TIPOS_DOC[t]['nombre']}" for t in tipos_permitidos])
    for tab, tipo in zip(tabs, tipos_permitidos):
        with tab:
            _captura_tipo(usuario, tipo, origen_carga, f"{key_prefix}_{tipo}", ia_ok)


def _preparar(doc: dict, tipo: str) -> dict:
    """Estado inicial de un documento: calidad de la imagen y si ya estaba registrado."""
    img = V.abrir_imagen(doc["jpeg"])
    if doc["digital"]:
        cal = {"ok": True, "motivos": [], "ancho": img.width, "alto": img.height, "nitidez": None}
    else:
        p = db.params_dict()
        cal = V.evaluar_calidad(img, p.get("ia_min_lado_px") or 800, p.get("ia_umbral_nitidez") or 45)
    return {**doc, "tipo": tipo, "calidad": cal, "datos": None, "ia": None, "dudosos": [], "ronda": 0,
            "duplicado": db.documento_por_origen(doc["sha_origen"]),
            "preview": V.jpeg_bytes(V.recorte_documento(img)[0], 1600, 85)}


def _estado_doc(d: dict) -> str:
    """Estado de un documento en la lista."""
    if d.get("guardado"):
        return "✅ guardado"
    if d.get("duplicado"):
        return "⛔ ya registrado"
    if not d["calidad"]["ok"] and not d.get("forzar"):
        return "📸 borroso"
    return "🟡 por comparar" if d.get("datos") is not None else "⚪ sin leer"


def _leer(d: dict):
    """Lee el documento (texto del PDF o IA) y deja los datos listos para comparar."""
    r = V.leer_documento(d["tipo"], d)
    if not (r.get("ia_fallo") and not V.ia_disponible()[0]) and (r.get("crudo") or {}).get("metodo") != "TEXTO DEL PDF":
        db.registrar_uso_ia(ss.get("usuario"), "DOCUMENTO", r.get("exito"))
    if r.get("exito"):
        datos = _datos_desde_ia(d["tipo"], r)
        d.update({"datos": datos, "ia": json.loads(json.dumps(datos, default=str)), "dudosos": r.get("dudosos", []), "crudo": r.get("crudo"),
                  "de_donde": r.get("de_donde") or {}, "ronda": d["ronda"] + 1, "error_ia": None})
    else:
        d.update({"error_ia": r.get("motivo_error"), "ia_fallo": r.get("ia_fallo", False)})


def _captura_tipo(usuario, tipo, origen_carga, k, ia_ok):
    """Pantalla de un tipo de documento: subir, leer, comparar y guardar."""
    sk = f"cap_{k}"
    caja = ss.setdefault(sk, {"n": 0, "docs": [], "errores": [], "huella": None})
    n = caja["n"]
    col_img, col_form = st.columns([1, 1.35], gap="large")
    with col_img:
        modo = st.segmented_control("Origen", ["📁 Subir archivos", "📷 Tomar foto"], default="📁 Subir archivos", key=f"{k}_origen_{n}",
                                    required=True, label_visibility="collapsed")
        if modo == "📷 Tomar foto":
            foto = st.camera_input("Foto del documento", key=f"{k}_cam_{n}")
            archivos = [foto] if foto else []
        else:
            archivos = st.file_uploader(f"{V.TIPOS_DOC[tipo]['nombre']}: fotos o PDF (puede escoger varios)", accept_multiple_files=True,
                                        type=["pdf", "jpg", "jpeg", "png", "webp"], key=f"{k}_up_{n}") or []
    huella = tuple(getattr(a, "file_id", a.name) for a in archivos)
    if archivos and huella != caja["huella"]:
        previos = {d["sha_origen"]: d for d in caja["docs"] if d.get("sha_origen")}
        docs, errores = [], []
        with st.spinner("Abriendo los documentos…"):
            for a in archivos:
                try:
                    for doc in V.paginas_documento(a.getvalue(), a.name):
                        docs.append(previos.get(doc["sha_origen"]) or _preparar(doc, tipo))
                except (V.ImagenInvalida, PDF.PdfInvalido) as exc:
                    errores.append(f"{a.name}: {exc}")
        unicos = {d["sha_origen"]: d for d in docs}
        caja.update({"docs": list(unicos.values()), "errores": errores, "huella": huella})
    elif not archivos and caja["huella"]:
        caja.update({"docs": [], "errores": [], "huella": None})
    docs = caja["docs"]
    with col_img:
        for e in caja["errores"]:
            st.error(e)
    if not docs:
        with col_form:
            U.stepper(1)
            U.vacio(V.TIPOS_DOC[tipo]["icono"], "Suba el documento en foto o PDF", CONSEJOS[tipo])
            if st.button("✍️ Llenar a mano, sin documento", key=f"{k}_sin_{n}", width="stretch",
                         help="Llene el formulario ahora y adjunte la foto o el PDF después, en «Mis envíos»."):
                caja["docs"] = [{"tipo": tipo, "sha_origen": None, "raw": None, "jpeg": None, "calidad": {"ok": True}, "dudosos": [], "ronda": 1,
                                 "datos": _datos_vacios(tipo), "ia": None, "nombre": "Llenado a mano"}]
                st.rerun()
        return

    # --- Varios documentos: lista con su estado ---
    i = 0
    if len(docs) > 1:
        with col_img:
            pend = [j for j, d in enumerate(docs) if not d.get("guardado") and not d.get("duplicado")]
            ksel = f"{k}_sel_{n}"
            if ss.pop(f"{k}_avanzar", False) and pend:
                ss[ksel] = pend[0]
            i = st.selectbox(f"Documento ({len(docs) - len(pend)} de {len(docs)} terminados)", range(len(docs)), key=ksel,
                             format_func=lambda j: f"{j + 1}. {docs[j]['nombre']}" + (f" · hoja {docs[j]['pagina']}" if docs[j].get("paginas", 1) > 1 else "")
                             + f" · {_estado_doc(docs[j])}")
            sin = [d for d in docs if d.get("datos") is None and not d.get("duplicado") and d["calidad"]["ok"]]
            if len(sin) > 1 and st.button(f"🔍 Leer los {len(sin)} documentos", key=f"{k}_todos_{n}", width="stretch"):
                barra = st.progress(0.0, "Leyendo…")
                for j, d in enumerate(sin, 1):
                    _leer(d)
                    barra.progress(j / len(sin), f"Leído {j} de {len(sin)}")
                st.rerun()
    d = docs[i]
    kd = f"{k}_{n}_{i}"
    with col_img:
        if d.get("preview"):
            st.image(d["preview"], caption=d["nombre"], width="stretch")
    with col_form:
        if d.get("guardado"):
            U.stepper(6)
            g = d["guardado"]
            U.ok_card(g["titulo"], g["texto"])
            for a in g.get("avisos", []):
                st.info(a)
            faltan = [x for x in docs if not x.get("guardado") and not x.get("duplicado")]
            if faltan and st.button(f"➡️ Seguir con el siguiente ({len(faltan)})", type="primary", key=f"{kd}_sig"):
                ss[f"{k}_avanzar"] = True
                st.rerun()
            if not faltan and st.button("Subir más documentos", type="primary", key=f"{kd}_otro"):
                ss[sk] = {"n": n + 1, "docs": [], "errores": [], "huella": None}
                st.rerun()
            return
        if d.get("duplicado"):
            U.stepper(2)
            st.error(f"Este documento ya está registrado como «{Path(d['duplicado']['ruta_archivo']).name}». No se cuenta dos veces.")
            return
        cal = d["calidad"]
        if not cal["ok"] and not d.get("forzar"):
            U.stepper(2)
            st.error("📸 La foto no se ve bien:")
            for m in cal["motivos"]:
                st.markdown(f"- {m}")
            st.caption("Lo mejor es repetirla. Si no puede, siga y llene los datos a mano.")
            if st.button("Seguir con esta foto", key=f"{kd}_forzar"):
                d["forzar"] = True
                st.rerun()
            return
        if d.get("datos") is None:
            U.stepper(3)
            if d.get("digital"):
                st.success("✅ PDF digital: se lee al instante.")
            if d.get("error_ia"):
                st.error(f"{d['error_ia']} Puede llenarlo a mano.")
            b1, b2 = st.columns([1.3, 1])
            if b1.button("🔍 Leer documento", type="primary", key=f"{kd}_leer", width="stretch", disabled=not (ia_ok or (d.get("digital") and tipo == "FV"))):
                with st.spinner("Leyendo el documento…"):
                    _leer(d)
                st.rerun()
            if b2.button("✍️ Llenar a mano", key=f"{kd}_manual", width="stretch"):
                d.update({"datos": _datos_vacios(tipo), "ia": None, "dudosos": [], "ronda": d["ronda"] + 1})
                st.rerun()
            return
        U.stepper(4)
        U.aviso_dudoso(d.get("dudosos") or [])
        {"COMB": _form_combustible, "LV": _form_libro, "FV": _form_manifiesto}[tipo](usuario, d, kd, origen_carga)


def _datos_vacios(tipo):
    """Formulario en blanco para llenar a mano."""
    if tipo == "COMB":
        return {"fecha_consumo": db.hoy(), "producto": "JET A1"}
    if tipo == "LV":
        return {"cabecera": {"fecha": db.hoy()}, "totales": {}, "tramos": [{}], "mantenimiento": [], "parametros_motor": []}
    return {"vuelos": [{"fecha": db.hoy(), "tripadis": 0, "pax_transito": 0}], "observaciones": None}


def _datos_desde_ia(tipo, r):
    """Datos leídos → campos del formulario."""
    if tipo == "COMB":
        return r["datos"]
    if tipo == "LV":
        return {k: r.get(k) for k in ("cabecera", "totales", "tramos", "mantenimiento", "parametros_motor")}
    return {"vuelos": r.get("vuelos") or [], "observaciones": r.get("observaciones")}


# ============================================================
# Recibo de combustible
# ============================================================
def _form_combustible(usuario, estado, k, origen_carga):
    """Formulario del recibo de combustible."""
    d, dud, kk = estado["datos"], estado.get("dudosos") or [], f"{k}_{estado['ronda']}"
    U.titulo("Compare los datos con el recibo", "🟡 = lectura dudosa · ✍️ = dato vacío, escríbalo si aplica.")
    c1, c2 = st.columns(2)

    def txt(col, etq, campo, dudas=None, ayuda=None, valor=None, ph=None):
        v = d.get(campo) if valor is None else valor
        return col.text_input(_etq(etq, dudas or campo, dud, v), "" if R.es_vacio(v) else str(v), key=f"{kk}_{campo}", help=ayuda, placeholder=ph)
    recibo = txt(c1, "Número del recibo", "recibo")
    provs = db.consulta("SELECT nombre FROM proveedores_combustible WHERE activo=1 ORDER BY nombre")
    provs = [p["nombre"] for p in provs]
    leido = R.texto(d.get("proveedor")).upper()
    pi = next((p for p in provs if p and p in leido), None) or ("TERPEL" if "TERPEL" in provs else (provs or [""])[0])
    prov = c2.selectbox("Proveedor", provs or ["TERPEL"], index=(provs or ["TERPEL"]).index(pi) if pi in (provs or ["TERPEL"]) else 0, key=f"{kk}_prov",
                        help="Los proveedores se crean en Bolsa de combustible → Proveedores y límites.")
    fi = R.parse_fecha(d.get("fecha_consumo")) or db.hoy()
    fecha = c1.date_input(_etq("Fecha", "fecha", dud, d.get("fecha_consumo")), min(fi, db.hoy()), min_value=db.hoy() - timedelta(days=400),
                          max_value=db.hoy(), key=f"{kk}_fec", format="DD/MM/YYYY")
    boleto = txt(c2, "Número de boleto", "numero_boleto", ayuda="Está en la tira impresa del medidor.")
    hora = txt(c1, "Hora de inicio", "hora_min", "hora_inicio", "Línea INICIAR de la tira impresa del medidor. Ej.: 06:43", R.fmt_hora(d.get("hora_min")))
    hora_f = txt(c2, "Hora final", "hora_fin_min", "hora_fin", "Línea FINALIZAR de la tira impresa.", R.fmt_hora(d.get("hora_fin_min")))
    matricula = txt(c1, "Matrícula del avión", "matricula", ph="HK-4803")
    galones = c2.number_input(_etq("Galones entregados", "galones", dud, d.get("galones")), min_value=0.0, max_value=20000.0,
                              value=float(d.get("galones") or 0.0), step=0.1, format="%.1f", key=f"{kk}_gal")
    estacion = txt(c1, "Aeropuerto donde tanqueó (origen)", "estacion", ph="EOH", ayuda="Código de 3 letras.")
    destino = txt(c2, "Destino del vuelo", "destino", ph="PSO", ayuda="Muy importante para Contabilidad: según el destino, el IVA es descontable o es gasto.")
    vuelo = txt(c1, "Número de vuelo", "numero_vuelo")
    producto = c2.selectbox("Producto", R.PRODUCTOS, index=R.PRODUCTOS.index(d.get("producto") or "JET A1"), key=f"{kk}_prod")
    es_p = usuario["rol"] == "PILOTO"
    piloto = txt(c1, "Piloto o representante", "piloto_nombre", ayuda="No es el operador de Terpel.", valor=d.get("piloto_nombre") or (usuario["nombre"] if es_p else None))
    ced = txt(c2, "Cédula del piloto", "piloto_cedula", "piloto_identificacion", valor=d.get("piloto_cedula") or (usuario["cedula"] if es_p else None))
    obs = st.text_input("Observación", d.get("observacion") or "", key=f"{kk}_obs", max_chars=500)

    mat = R.norm_matricula(matricula)
    conocidos = V.iata_conocidos()
    errores, avisos = [], []
    if galones <= 0:
        errores.append("Escriba los galones entregados.")
    if not mat.startswith("HK-"):
        errores.append("Escriba la matrícula del avión (HK-1234).")
    if not R.texto(recibo):
        errores.append("Escriba el número del recibo.")
    for etq, v in (("inicio", hora), ("final", hora_f)):
        if R.texto(v) and R.parse_hora(v) is None:
            errores.append(f"La hora de {etq} no es válida. Ejemplo: 06:43.")
    if R.solo_digitos(ced) and not 6 <= len(R.solo_digitos(ced)) <= 10:
        errores.append("La cédula del piloto debe tener entre 6 y 10 números.")
    if R.texto(recibo) and mat and db.consulta("SELECT id FROM combustible_tiquetes WHERE eliminado=0 AND REPLACE(recibo,' ','')=? AND matricula=?",
                                                (recibo.replace(" ", ""), mat)):
        errores.append(f"El recibo {recibo} ya está registrado para {mat}.")
    if not R.texto(destino):
        avisos.append("Falta el destino: Contabilidad lo necesita para clasificar el IVA.")
    elif R.norm_iata(destino) not in conocidos:
        avisos.append(f"Revise el destino: {R.norm_iata(destino)} no es un aeropuerto que la empresa haya usado.")
    if not R.texto(hora):
        avisos.append("Falta la hora de inicio. Está en la línea INICIAR de la tira impresa.")
    for a in avisos:
        U.aviso_manual(a)
    for e in errores:
        st.warning(e)
    if galones > 0 and R.norm_iata(estacion):
        precio, _ = db.precio_vigente(producto, estacion, fecha, prov)
        valor, _ = db.calcular_valor_combustible(galones, precio)
        st.caption(f"Valor: {U.cop(valor)} ({U.cop(precio)} por galón). Se descuenta de la bolsa de {prov}." if valor else
                   f"Sin precio vigente de {prov} en {R.norm_iata(estacion)}: Contabilidad lo completa después.")
    ok = U.clausula_responsabilidad(usuario, f"{kk}_cl")
    if st.button("✅ Guardar recibo", type="primary", disabled=not ok or bool(errores), key=f"{kk}_save", width="stretch"):
        final = {"recibo": R.texto(recibo), "proveedor": prov, "numero_boleto": R.texto(boleto) or None, "fecha_consumo": fecha,
                 "hora_min": R.parse_hora(hora), "hora_fin_min": R.parse_hora(hora_f), "estacion": R.norm_iata(estacion) or None,
                 "matricula": mat, "producto": producto, "destino": R.norm_iata(destino) or None, "numero_vuelo": R.solo_digitos(vuelo) or None,
                 "galones": galones, "piloto_nombre": R.texto(piloto) or None, "piloto_cedula": R.solo_digitos(ced) or None,
                 "observacion": R.texto(obs) or None}
        corr = _correcciones(estado.get("ia"), final)
        guardar = {**final, "operador_nombre": d.get("operador_nombre"), "_origen": db.origen_campos(estado.get("ia"), final)}
        _, charter = R.normalizar_nro_vuelo(final["numero_vuelo"], mat)
        try:
            _, ev = _guardar_documento("COMB", estado, fecha, final["hora_min"], mat, charter,
                                       lambda doc: db.registrar_tiquete(guardar, doc, usuario, origen_carga, corr))
        except ValueError as exc:
            st.error(str(exc))
            return
        estado["guardado"] = {"titulo": "Recibo de combustible guardado", "texto": f"{mat} · {U.num(galones, 1)} gal · recibo {final['recibo']} · {ev['nombre']}"}
        st.rerun()


# ============================================================
# Manifiesto de vuelo
# ============================================================
_CAMPOS_MAN = [  # (etiqueta en pantalla, campo, etiqueta del formato, columna 0-2)
    ("Pasajeros a bordo", "pax_total", "PASAJEROS A BORDO"), ("Tripadis", "tripadis", "TRIPADI A BORDO"),
    ("Tránsitos", "pax_transito", "EXENTOS POR TRÁNSITOS"), ("Pagan", "pagan", "PAGAN"),
    ("Adultos", "zona_adulto", "Zona, fila TOTAL, ADULTO"), ("Niños", "zona_nimed", "Zona, fila TOTAL, NIMED"),
    ("Bebés", "bebes", "Zona, fila TOTAL, NIBRA"), ("Combustible básico (lb)", "combustible_basico_lbs", "COMBUSTIBLE BÁSICO"),
    ("Carga bodega (lb)", "bodega_carga_lb", "BODEGA PPAL, columna CARGA"), ("Carga POD (lb)", "pod_carga_lb", "POD, columna CARGA"),
    ("Equipaje bodega (lb)", "bodega_equipaje_lb", "BODEGA PPAL, columna EQUIPAJE"), ("Equipaje POD (lb)", "pod_equipaje_lb", "POD, columna EQUIPAJE"),
    ("Peso de carga (lb)", "peso_carga_lb", "CÁLCULOS DE PESO, PESO DE CARGA"), ("Peso de equipaje (lb)", "peso_equipaje_lb", "CÁLCULOS DE PESO, PESO DE EQUIPAJE")]


def _campos_manifiesto(v: dict, dud: list, kk: str, de_donde: dict) -> dict:
    """Formulario de un vuelo. Devuelve los datos ya normalizados."""
    c = st.columns(4)

    def t(col, etq, campo, valor=None, ayuda=None):
        x = v.get(campo) if valor is None else valor
        return col.text_input(_etq(etq, campo, dud, x), "" if R.es_vacio(x) else str(x), key=f"{kk}_{campo}", help=ayuda)
    fi = R.parse_fecha(v.get("fecha")) or db.hoy()
    out = {"fecha": c[0].date_input(_etq("Fecha", "fecha", dud, v.get("fecha")), min(fi, db.hoy()), max_value=db.hoy(),
                                    min_value=db.hoy() - timedelta(days=400), key=f"{kk}_fecha", format="DD/MM/YYYY"),
           "numero_vuelo": R.solo_digitos(t(c[1], "Número de vuelo", "numero_vuelo")) or None,
           "origen": R.norm_iata(t(c[2], "Origen", "origen")) or None, "destino": R.norm_iata(t(c[3], "Destino", "destino")) or None,
           "matricula": R.norm_matricula(t(c[0], "Matrícula (REGISTRO)", "matricula")) or None,
           "hora_min": R.parse_hora(t(c[1], "Hora de elaboración", "hora_min", R.fmt_hora(v.get("hora_min")))),
           "piloto_nombre": R.texto(t(c[2], "Piloto", "piloto_nombre")) or None,
           "copiloto_nombre": R.texto(t(c[3], "Copiloto", "copiloto_nombre")) or None}
    c = st.columns(4)
    for j, (etq, campo, formato) in enumerate(_CAMPOS_MAN):
        x = v.get(campo)
        out[campo] = R.a_float(t(c[j % 4], etq, campo, None if x is None else (str(int(x)) if float(x).is_integer() else str(x)),
                                 f"En el formato: {de_donde.get(campo) or formato}"))
    out["observaciones"] = R.texto(st.text_input("Observaciones", v.get("observaciones") or "", key=f"{kk}_obs")) or None
    return out


def _form_manifiesto(usuario, estado, k, origen_carga):
    """Formulario del manifiesto de vuelo."""
    dud, kk = estado.get("dudosos") or [], f"{k}_{estado['ronda']}"
    vuelos_ia = estado["datos"].get("vuelos") or [{}]
    U.titulo("Compare los datos con el manifiesto", "Ponga el cursor en el signo de ayuda para ver de qué casilla sale cada dato.")
    aviones = set(db.aeronaves_dict())
    finales, errores = [], []
    cajas = st.tabs([f"Vuelo {v.get('numero_vuelo') or i}" for i, v in enumerate(vuelos_ia, 1)]) if len(vuelos_ia) > 1 else [st.container()]
    for i, (v, caja) in enumerate(zip(vuelos_ia, cajas)):
        with caja:
            dv = [x.split(".", 1)[1] for x in dud if x.startswith(f"vuelos[{i}].")]
            f = _campos_manifiesto(v, dv, f"{kk}_{i}", estado.get("de_donde") or {})
            extra = {c: v[c] for c in ("_bodega_total", "_pod_total") if c in v}
            catalogo = db.CatalogoVuelos().en(f["fecha"])
            val = RV.validar_manifiesto({**f, **extra}, catalogo, aviones)
            neto, kg, lb = RV.pax_neto(f, bool(R.a_int(db.get_param("restar_nibra_en_neto"), 0))), RV.carga_a_bordo_kg(f), RV.carga_a_bordo_lb(f)
            U.kpi_fila([{"label": "Pasajeros para la Aerocivil", "value": "—" if neto is None else f"{neto}", "nota": "A bordo − tripadis − tránsitos"},
                        {"label": "Carga para la Aerocivil", "value": "—" if kg is None else f"{U.num(kg, 1)} kg",
                         "nota": "—" if lb is None else f"{U.num(lb)} lb = bodega + POD"}])
            U.chips([(("✔ " if x["ok"] else "✖ " if x["ok"] is False else "– ") + x["nombre"], "ok" if x["ok"] else "bad" if x["ok"] is False else "info") for x in val])
            for x in val:
                if x["ok"] is False:
                    st.warning(f"{x['nombre']}: {x['detalle']}")
            n = f" (vuelo {i + 1})" if len(vuelos_ia) > 1 else ""
            if not R.texto(f["matricula"]).startswith("HK-"):
                errores.append("Escriba la matrícula (HK-1234)" + n + ".")
            if not f["numero_vuelo"]:
                errores.append("Escriba el número de vuelo" + n + ".")
            if f["pax_total"] is None:
                errores.append("Escriba los pasajeros a bordo" + n + ".")
            if f["numero_vuelo"] and f["matricula"] and db.manifiesto_registrado(f["numero_vuelo"], f["fecha"], f["matricula"]):
                errores.append(f"Este manifiesto ya está registrado: vuelo {f['numero_vuelo']} del {f['fecha']:%d/%m/%Y}, {f['matricula']}.")
            llave = (f["numero_vuelo"], f["fecha"], f["matricula"])
            if any((x["numero_vuelo"], x["fecha"], x["matricula"]) == llave for x in finales):
                errores.append(f"El vuelo {f['numero_vuelo']} está repetido en este documento.")
            finales.append({**f, **extra, "_origen": db.origen_campos(v if estado.get("ia") else None, f)})
    for e in errores:
        st.error(e)
    ok = U.clausula_responsabilidad(usuario, f"{kk}_cl")
    if st.button("✅ Guardar manifiesto", type="primary", disabled=not ok or bool(errores), key=f"{kk}_save", width="stretch"):
        v0 = finales[0]
        ia = (estado.get("ia") or {}).get("vuelos") or []
        corr = [c for a, b in zip(ia, finales) for c in _correcciones(a, {x: y for x, y in b.items() if not x.startswith("_")})]
        _, charter = R.normalizar_nro_vuelo(v0["numero_vuelo"], v0["matricula"])
        try:
            _, ev = _guardar_documento("FV", estado, v0["fecha"], v0.get("hora_min"), v0["matricula"], charter,
                                       lambda doc: db.registrar_fichas(finales, doc, usuario, origen_carga, corr))
        except ValueError as exc:
            st.error(str(exc))
            return
        fechas = sorted({v["fecha"] for v in finales})
        sync = db.sincronizar_plano(fechas[0], fechas[-1], usuario)
        estado["guardado"] = {"titulo": "Manifiesto de vuelo guardado", "texto": " · ".join(f"{v['numero_vuelo']} {v['origen']}-{v['destino']}" for v in finales) + f" · {ev['nombre']}",
                              "avisos": [f"Archivo de la Aerocivil: {sync['actualizadas']} vuelo(s) actualizado(s) con este manifiesto." if sync["actualizadas"] else
                                         "Cuando se suba el libro de vuelo de ese día, este manifiesto se une solo a su vuelo."]}
        st.rerun()


# ============================================================
# Libro de vuelo
# ============================================================
def _form_libro(usuario, estado, k, origen_carga):
    """Formulario del libro de vuelo."""
    d, dud, kk = estado["datos"], estado.get("dudosos") or [], f"{k}_{estado['ronda']}"
    cab = d.get("cabecera") or {}
    U.titulo("Encabezado y tripulación", "Compare cada casilla con la hoja del libro.")
    c1, c2, c3 = st.columns(3)
    numero = c1.text_input(_etq("Libro Nº", "numero_libro", dud, cab.get("numero_libro")), cab.get("numero_libro") or "", key=f"{kk}_num")
    fecha_ini = R.parse_fecha(cab.get("fecha")) or db.hoy()
    fecha = c2.date_input(_etq("Fecha", "fecha", dud, cab.get("fecha")), min(fecha_ini, db.hoy()), min_value=db.hoy() - timedelta(days=400),
                          max_value=db.hoy(), key=f"{kk}_fec", format="DD/MM/YYYY")
    matricula = c3.text_input(_etq("Matrícula (A/C REG)", "matricula", dud, cab.get("matricula")), cab.get("matricula") or "", key=f"{kk}_mat")
    c1, c2, c3 = st.columns(3)
    piloto = c1.text_input(_etq("Piloto al mando (PTL)", "piloto", dud, cab.get("piloto_nombre")),
                           cab.get("piloto_nombre") or (usuario["nombre"] if usuario["rol"] == "PILOTO" else ""), key=f"{kk}_pil")
    lic_p = c2.text_input("Licencia piloto", cab.get("piloto_licencia") or "", key=f"{kk}_lp")
    ced_p = c3.text_input("Cédula piloto (si difiere de la licencia)", usuario["cedula"] if usuario["rol"] == "PILOTO" else "", key=f"{kk}_cp")
    copiloto = c1.text_input(_etq("Copiloto (PCA)", "copiloto", dud, cab.get("copiloto_nombre")), cab.get("copiloto_nombre") or "", key=f"{kk}_cop")
    lic_c = c2.text_input("Licencia copiloto", cab.get("copiloto_licencia") or "", key=f"{kk}_lc")
    ced_c = c3.text_input("Cédula copiloto", "", key=f"{kk}_cc")
    con_mant = bool(R.a_int(db.get_param("captura_mantenimiento"), 0))      # sección O: apagado por ahora, sin borrar datos
    horas_tot = ciclos_tot = prox = None
    with st.expander("Datos del formato (código, revisión y fecha impresos arriba a la derecha)"):
        f1, f2, f3 = st.columns(3)
        cod_f = f1.text_input("Código del formato", cab.get("codigo_formato") or "MO-A3-004", key=f"{kk}_cf")
        rev_f = f2.text_input("Revisión", cab.get("revision_formato") or "", key=f"{kk}_rf")
        fec_f = f3.text_input("Fecha de la revisión", cab.get("fecha_formato") or "", key=f"{kk}_ff")
    if con_mant:
        with st.expander("Horas, ciclos y próxima inspección del avión (opcional)"):
            h1, h2, h3 = st.columns(3)
            horas_tot = h1.text_input("Horas totales", R.texto(cab.get("horas_totales")), key=f"{kk}_ht")
            ciclos_tot = h2.text_input("Ciclos totales", R.texto(cab.get("ciclos_totales")), key=f"{kk}_ct")
            prox = h3.text_input("Próxima inspección", R.texto(cab.get("proxima_inspeccion")), key=f"{kk}_pi")

    U.titulo("Tramos del día", "Horas en H:MM (hora Colombia). Puede agregar o quitar filas. Las celdas vacías que se puedan deducir se calculan.")
    if f"{kk}_dft" not in estado:
        estado[f"{kk}_dft"] = _df_desde_lista(d.get("tramos") or [{}], TRAMO_COLS, "tramos", dud)
    ed_tramos = _editor(estado[f"{kk}_dft"], key=f"{kk}_tramos", num_rows="dynamic", hide_index=True, width="stretch",
                               column_config=_cfg_editor(TRAMO_COLS))
    tramos = _lista_desde_df(ed_tramos.drop(columns=["REVISAR"], errors="ignore"), TRAMO_COLS)
    calculados = []
    avisos = []
    for i, t in enumerate(tramos):
        for c in R.completar_tramo(t):
            calculados.append(f"tramo {i + 1}: {c.replace('_min', '').replace('_', ' ')}")
        avisos += R.validar_tramo(t, i)
    if calculados:
        U.aviso_manual("Calculado automáticamente (celdas vacías deducibles): " + ", ".join(calculados))
    catalogo = db.CatalogoVuelos().en(fecha)
    for i, t in enumerate(tramos):
        nro, ch = R.normalizar_nro_vuelo(t.get("numero_vuelo"), matricula)
        if nro and not ch and catalogo and nro not in catalogo:
            sug = RV.vuelo_sugerido(nro, t.get("origen"), t.get("destino"), t.get("hora_salida_min"), catalogo)
            avisos.append(f"Tramo {i + 1}: el vuelo {nro} no está en el catálogo." + (f" ¿Será el {sug}? Corríjalo en la tabla si es así." if sug else ""))
    for a in avisos:
        st.warning(a)

    U.titulo("Comparación con la fila TOTALES del libro")
    tot = d.get("totales") or {}
    t1, t2, t3, t4, t5 = st.columns(5)
    tv = t1.text_input("TOTAL t. vuelo", R.fmt_duracion(tot.get("tot_tiempo_vuelo_min")), key=f"{kk}_tv")
    tn = t2.text_input("TOTAL t. nocturno", R.fmt_duracion(tot.get("tot_tiempo_nocturno_min")), key=f"{kk}_tn")
    ti = t3.text_input("TOTAL t. instrum.", R.fmt_duracion(tot.get("tot_tiempo_instrumentos_min")), key=f"{kk}_ti")
    tt = t4.text_input("TOTAL t. total", R.fmt_duracion(tot.get("tot_tiempo_total_min")), key=f"{kk}_tt")
    tl = t5.text_input("TOTAL lbs usado", R.texto(tot.get("tot_lbs_usado")), key=f"{kk}_tl")
    totales = {"tiempo_vuelo_min": R.parse_duracion(tv), "tiempo_nocturno_min": R.parse_duracion(tn),
               "tiempo_instrumentos_min": R.parse_duracion(ti), "tiempo_total_min": R.parse_duracion(tt),
               "lbs_comb_usado": R.a_float(tl)}
    validacion = R.validar_totales_libro(tramos, totales)
    if validacion:
        vdf = pd.DataFrame(validacion)[["CONCEPTO", "SUMA TRAMOS", "FILA TOTALES", "ESTADO"]]
        _tabla(vdf.style.apply(lambda r: [f"background-color: {'#F6DEDC' if r['ESTADO'] == 'DESCUADRE' else ('#DCEBE3' if r['ESTADO'] == 'OK' else U.AMARILLO_MANUAL)}"] * len(r), axis=1),
                     hide_index=True, width="stretch")
    descuadre = any(v["ESTADO"] == "DESCUADRE" for v in validacion)
    ack, obs_desc = True, ""
    if descuadre:
        st.error("La suma vertical de los tramos no coincide con la fila TOTALES. Corrija el dato mal leído/digitado. "
                 "Si el libro físico tiene el error, déjelo documentado para auditoría:")
        ack = st.checkbox("El libro físico presenta el descuadre: registrar la discrepancia para auditoría", key=f"{kk}_ack")
        obs_desc = st.text_input("Explique el descuadre (obligatorio)", key=f"{kk}_obsdesc") if ack else ""
        ack = ack and len(obs_desc.strip()) >= 5

    ed_mant = pd.DataFrame(columns=[c[0] for c in MANT_COLS])
    if con_mant:
        U.titulo("Mantenimiento (bloque OMA del libro)", "Deje la tabla vacía si no hubo reportes.")
        if f"{kk}_dfm" not in estado:
            filas = d.get("mantenimiento") or []
            estado[f"{kk}_dfm"] = a_objeto(pd.DataFrame({et: [f.get(c) for f in filas] for et, c in MANT_COLS},
                                                        columns=[c[0] for c in MANT_COLS]), [c[0] for c in MANT_COLS])
        ed_mant = _editor(estado[f"{kk}_dfm"], key=f"{kk}_mant", num_rows="dynamic", hide_index=True, width="stretch",
                                 column_config={"RII": st.column_config.SelectboxColumn("RII", options=["SI", "NO"])})
    obs = st.text_area("Observaciones de la tripulación", R.texto(cab.get("observaciones")) or estado.get("nota_ia") or "", key=f"{kk}_obs")

    mat_n = R.norm_matricula(matricula)
    errores = []
    if not mat_n.startswith("HK-"):
        errores.append("Escriba una matrícula válida (HK-1234).")
    if not tramos:
        errores.append("Registre al menos un tramo.")
    if not R.texto(piloto):
        errores.append("Escriba el nombre del piloto al mando.")
    if R.solo_digitos(numero) and mat_n and db.consulta("SELECT id FROM libros_vuelo WHERE eliminado=0 AND numero_libro=? AND matricula=?",
                                                        (R.solo_digitos(numero), mat_n)):
        errores.append(f"El libro Nº {numero} ya está registrado para {mat_n}.")
    for e in errores:
        st.warning(e)
    vencidos = db.vencidos_para_vuelo(fecha, mat_n, [R.solo_digitos(ced_p) or db.buscar_cedula_por_nombre_o_licencia(piloto, lic_p),
                                                     R.solo_digitos(ced_c) or db.buscar_cedula_por_nombre_o_licencia(copiloto, lic_c)])
    ack_venc = True
    if vencidos:
        modo = R.texto(db.get_param("vencimientos_modo", "ALERTA")).upper()
        detalle = "; ".join(f"{d.get('documento')} de {d.get('nombre_entidad') or d.get('entidad')} (venció {d.get('fecha_vencimiento')})"
                            for d in vencidos)
        if modo == "BLOQUEO":
            st.error(f"⛔ Documentos críticos vencidos para la fecha del vuelo: {detalle}. Por política de la empresa no se puede "
                     "guardar hasta que Operaciones actualice el documento en Licencias y cursos.")
            ack_venc = False
        else:
            st.error(f"⚠️ Documentos críticos vencidos para la fecha del vuelo: {detalle}. El vuelo se registra (ya ocurrió), "
                     "pero quedará reportado como hallazgo alto en la auditoría.")
            ack_venc = st.checkbox("Entiendo que este vuelo se registra con documentos vencidos y que se reporta a Gerencia",
                                   key=f"{kk}_venc")
    ok = U.clausula_responsabilidad(usuario, f"{kk}_cl")
    if st.button("✅ Guardar libro de vuelo", type="primary", disabled=not (ok and ack and ack_venc) or bool(errores),
                 key=f"{kk}_save", width="stretch"):
        sumas = {v["CAMPO"]: v["_suma"] for v in validacion}
        cabecera = {"numero_libro": numero, "fecha": fecha, "matricula": mat_n, "piloto_nombre": piloto, "piloto_licencia": lic_p,
                    "piloto_cedula": R.solo_digitos(ced_p) or None, "copiloto_nombre": copiloto, "copiloto_licencia": lic_c,
                    "copiloto_cedula": R.solo_digitos(ced_c) or None, "horas_totales": horas_tot, "ciclos_totales": ciclos_tot,
                    "proxima_inspeccion": prox, "codigo_formato": cod_f, "revision_formato": rev_f, "fecha_formato": fec_f,
                    "tot_tiempo_vuelo_min": totales["tiempo_vuelo_min"] if totales["tiempo_vuelo_min"] is not None else sumas.get("tiempo_vuelo_min"),
                    "tot_tiempo_nocturno_min": totales["tiempo_nocturno_min"] if totales["tiempo_nocturno_min"] is not None else sumas.get("tiempo_nocturno_min"),
                    "tot_tiempo_instrumentos_min": totales["tiempo_instrumentos_min"] if totales["tiempo_instrumentos_min"] is not None else sumas.get("tiempo_instrumentos_min"),
                    "tot_tiempo_total_min": totales["tiempo_total_min"] if totales["tiempo_total_min"] is not None else sumas.get("tiempo_total_min"),
                    "tot_lbs_usado": totales["lbs_comb_usado"] if totales["lbs_comb_usado"] is not None else sumas.get("lbs_comb_usado"),
                    "observaciones": " · ".join(x for x in [R.texto(obs), (f"DESCUADRE: {obs_desc}" if descuadre else "")] if x) or None,
                    "descuadre_totales": descuadre, "parametros_motor": d.get("parametros_motor")}
        mant = [{c: R.texto(r.get(et)) or None for et, c in MANT_COLS} for _, r in ed_mant.iterrows()]
        mant = [m for m in mant if any(m.values())]
        base_ia = (estado.get("ia") or {}).get("cabecera") or {}
        cabecera["_origen"] = db.origen_campos(base_ia, {c: cabecera[c] for c in ("numero_libro", "fecha", "matricula", "piloto_nombre",
                                                                                 "piloto_licencia", "copiloto_nombre", "copiloto_licencia")})
        corr = _correcciones((estado.get("ia") or {}).get("cabecera"), {k2: cabecera[k2] for k2 in ("numero_libro", "fecha", "matricula", "piloto_nombre", "copiloto_nombre")})
        if estado.get("ia"):
            corr += _correcciones_filas((estado.get("ia") or {}).get("tramos") or [], tramos, "tramos")
        tramos = _sin_llave(tramos)
        hora0 = next((t.get("hora_salida_min") for t in tramos if t.get("hora_salida_min") is not None), 0)
        _, charter = R.normalizar_nro_vuelo(tramos[0].get("numero_vuelo"), mat_n)
        try:
            rid, ev = _guardar_documento("LV", estado, fecha, hora0, mat_n, charter,
                                         lambda doc: db.registrar_libro(cabecera, tramos, mant, doc, usuario, origen_carga, corr))
        except ValueError as exc:
            st.error(str(exc))
            return
        sync = db.sincronizar_plano(fecha, fecha, usuario)
        estado["guardado"] = {"titulo": "Libro de vuelo guardado",
                              "texto": f"{mat_n} · Libro Nº {numero or 's/n'} · {len(tramos)} tramo(s) · {ev['nombre']}",
                              "avisos": [f"Archivo de la Aerocivil actualizado: {sync['creadas']} vuelo(s) nuevos y {sync['actualizadas']} actualizado(s)."]}
        st.rerun()


# ============================================================
# Pantalla del módulo
# ============================================================
def modulo_pilotos(u):
    """Pantalla «Subir documentos de vuelo»."""
    C.requiere("pilotos")
    U.encabezado("pilotos")
    sec = st.segmented_control("Sección", ["📤 Subir documentos", "📂 Mis envíos"], default="📤 Subir documentos", key="pil_sec", required=True,
                               label_visibility="collapsed")
    with C.permiso("pilotos"):
        if sec.startswith("📂"):
            mis_envios(u)
        elif C.puede_editar():
            render_captura_documental(u, ["COMB", "FV", "LV"], u["rol"] if u["rol"] in ("PILOTO", "CONTABILIDAD", "OPERACIONES") else "ADMINISTRATIVO", "pil")
        else:
            C.aviso_solo_lectura()


def mis_envios(u):
    """Documentos enviados en los últimos 45 días y registros a los que les falta el soporte."""
    sin = db.registros_sin_documento(None if db.puede(u, "operaciones", R.EDITAR) else u["cedula"])
    U.titulo("Registros sin documento", "Se llenaron a mano. Adjunte la foto o el PDF cuando lo tenga.")
    if sin.empty:
        st.caption("Todo tiene su soporte.")
    elif C.puede_editar():
        etq = {j: f"{V.TIPOS_DOC[r.tipo]['nombre']} · {r.fecha} · {r.matricula} · {r.numero or 's/n'}" for j, r in enumerate(sin.itertuples())}
        c1, c2 = st.columns(2)
        j = c1.selectbox("Registro", list(etq), format_func=etq.get, key="env_reg")
        a = c2.file_uploader("Foto o PDF", type=["pdf", "jpg", "jpeg", "png", "webp"], key=f"env_up_{ss.get('env_v', 0)}")
        if a is not None and st.button("📎 Adjuntar documento", type="primary", key="env_btn"):
            fila = sin.iloc[j]
            try:
                doc = _preparar(V.paginas_documento(a.getvalue(), a.name)[0], fila["tipo"])
                if doc["duplicado"]:
                    raise ValueError("Ese archivo ya está en otro registro.")
                reg, ev = _archivar(fila["tipo"], doc, fila["fecha"], None, fila["matricula"], False)
                ok, msg = db.adjuntar_documento(fila["tabla"], int(fila["id"]), reg, u, "ADJUNTO")
                if not ok:
                    V.eliminar_evidencia(ev["ruta_archivo"])
                ss["env_v"] = ss.get("env_v", 0) + 1
                flash(msg if ok else "", [] if ok else [msg])
                st.rerun()
            except (ValueError, V.ImagenInvalida, PDF.PdfInvalido, sqlite3.IntegrityError) as exc:
                st.error(f"No se pudo adjuntar: {exc}")
    U.titulo("Mis documentos de los últimos 45 días")
    df = db.df_documentos(db.hoy() - timedelta(days=45), db.hoy(), cedula=u["cedula"])
    if df.empty:
        st.caption("Aún no ha enviado documentos.")
        return
    _tabla(pd.DataFrame({"DOCUMENTO": df["tipo"].map(lambda t: V.TIPOS_DOC[t]["nombre"]), "FECHA": df["fecha_doc"], "MATRÍCULA": df["matricula"],
                         "ARCHIVO": df["ruta_archivo"].map(lambda s: Path(s).name), "SUBIDO": df["fecha_creacion"]}), hide_index=True, width="stretch")
    st.caption("¿Se equivocó en un dato? Pídale a Contabilidad u Operaciones que lo corrija en su tabla.")
