# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Datos de los módulos nuevos de la versión 5 (datos_v5.py)

Para qué sirve: consultas y guardado de bolsa de combustible, IVA, cuentas por pagar, licencias, solicitudes (PQRS y compras),
buzón de denuncias, perfil de las personas y uso de MIA. Los cálculos están en rules_v5.py; aquí solo se lee y se guarda.
"""
from __future__ import annotations

import hashlib
import io
import json
import re

import pandas as pd

import database as db
import rules_engine as R
import rules_v5 as RV
import rules_v6 as R6

EMPRESAS_CXP = [("Moon Flights SAS", "COP"), ("Moon Flight Services SAS", "COP"), ("Moon Flights USD", "USD")]


# ============================================================
# Módulos encendidos
# ============================================================
def modulo_activo(clave: str) -> bool:
    """Un módulo está encendido salvo que el parámetro 'modulos_activos' diga lo contrario."""
    act = db.get_param("modulos_activos")
    return bool((act if isinstance(act, dict) else {}).get(clave, True))


# ============================================================
# Combustible: bolsa, IVA y plano contable
# ============================================================
def proveedores() -> list[str]:
    """Nombres de los proveedores de combustible activos."""
    return [r["nombre"] for r in db.consulta("SELECT nombre FROM proveedores_combustible WHERE activo=1 ORDER BY nombre")]


def bolsas() -> list[dict]:
    """Estado de la bolsa de cada proveedor activo: saldo, semáforo, consumo y movimientos con saldo corrido."""
    movs = db._lista(db.df_gestion("bolsa_combustible_movimientos"))
    cons = db.consulta("SELECT id, proveedor, fecha_consumo fecha, recibo, matricula, galones, valor_total valor, "
                       "COALESCE(origen, estacion,'?')||'-'||COALESCE(destino,'?') ruta FROM combustible_tiquetes WHERE eliminado=0")
    out = []
    for p in db.consulta("SELECT * FROM proveedores_combustible WHERE activo=1 ORDER BY nombre"):
        r = RV.saldo_bolsa([m for m in movs if m["proveedor"] == p["nombre"]], [c for c in cons if (c["proveedor"] or "") == p["nombre"]],
                           p, db.hoy())
        out.append({**r, "proveedor": p["nombre"], "datos": p})
    return out


def tratamientos_iva() -> dict:
    """{destino: tratamiento del IVA y cuentas}."""
    return {r["destino"]: r for r in db.consulta("SELECT * FROM tratamiento_iva_destino WHERE activo=1")}


def plano_combustible(desde, hasta, proveedor=None) -> pd.DataFrame:
    """Plano contable por recibo: ruta, galones, valor, IVA, tratamiento del IVA según el destino y cuenta contable."""
    tiq = db.df_tiquetes(desde, hasta)
    if proveedor and not tiq.empty:
        tiq = tiq[tiq["proveedor"] == proveedor]
    nit = {r["nombre"]: r["nit"] for r in db.consulta("SELECT nombre, nit FROM proveedores_combustible WHERE activo=1")}
    trat, cta = tratamientos_iva(), db.get_param("siigo_cuenta_gasto_combustible")
    filas = []
    for q in db._lista(tiq):
        t = trat.get(R.norm_iata(q.get("destino"))) or {}
        gasto = t.get("tratamiento") == "IVA MAYOR VALOR DEL GASTO"
        filas.append({"RECIBO": q.get("recibo"), "FECHA": q.get("fecha_consumo"), "PROVEEDOR": q.get("proveedor"),
                      "NIT": nit.get(q.get("proveedor")), "ORIGEN": q.get("origen") or q.get("estacion"), "DESTINO": q.get("destino"),
                      "RUTA": f"{q.get('origen') or q.get('estacion') or '?'}-{q.get('destino') or '?'}", "MATRÍCULA": q.get("matricula"),
                      "Nº VUELO": q.get("numero_vuelo"), "GALONES": R.a_float(q.get("galones")), "PRECIO GALÓN": R.a_float(q.get("valor_unit")),
                      "VALOR TOTAL": R.a_float(q.get("valor_total")), "IVA": R.a_float(q.get("iva_valor")),
                      "VALOR SIN IVA": R.a_float(q.get("valor_sin_iva")),
                      "TRATAMIENTO IVA": "Falta el destino" if not q.get("destino") else t.get("tratamiento") or "IVA DESCONTABLE",
                      "CUENTA CONTABLE": t.get("cuenta_gasto") or cta, "CUENTA IVA": None if gasto else t.get("cuenta_iva"),
                      "Nº FACTURA": q.get("numero_factura") or None,
                      "ESTADO": "Sin precio" if q.get("valor_total") is None else ("IVA pendiente de factura" if q.get("iva_valor") is None else "Completo")})
    cols = ["RECIBO", "FECHA", "PROVEEDOR", "NIT", "ORIGEN", "DESTINO", "RUTA", "MATRÍCULA", "Nº VUELO", "GALONES", "PRECIO GALÓN",
            "VALOR TOTAL", "IVA", "VALOR SIN IVA", "TRATAMIENTO IVA", "CUENTA CONTABLE", "CUENTA IVA", "Nº FACTURA", "ESTADO"]
    return pd.DataFrame(filas, columns=cols)


def asociar_factura(factura: dict, ids: list[int], usuario, motivo) -> tuple[bool, str]:
    """Guarda la factura y reparte su IVA entre los recibos elegidos, por galones."""
    if not factura.get("numero") or R.a_float(factura.get("iva")) is None:
        return False, "Escriba el número de la factura y el valor del IVA."
    if db.consulta("SELECT 1 FROM facturas_iva WHERE activo=1 AND numero=? AND COALESCE(nit,'')=?", (factura["numero"], factura.get("nit") or "")):
        return False, f"La factura {factura['numero']} ya está registrada."
    marcas = ",".join("?" * len(ids))
    rec = db.consulta(f"SELECT id, galones, valor_total, fecha_consumo FROM combustible_tiquetes WHERE eliminado=0 AND id IN ({marcas}) ORDER BY id",
                      tuple(int(i) for i in ids))
    reparto = RV.repartir_iva(factura["iva"], rec)
    if not reparto:
        return False, "Elija al menos un recibo con galones."
    cerrados = [r["fecha_consumo"] for r in rec if not db.periodo_editable("CONTABILIDAD", r["fecha_consumo"])]
    if cerrados:
        return False, f"El {cerrados[0]} está cerrado. Gerencia debe reabrir el periodo."
    ok, msg, err = db.guardar_gestion("facturas_iva", [factura], {}, [], usuario, motivo, "CONTABILIDAD")
    if not ok:
        return False, msg + " " + " ".join(err)
    for rid, v in reparto.items():
        db.actualizar_registro("combustible_tiquetes", rid, {**v, "numero_factura": factura["numero"]}, usuario,
                               f"IVA de la factura {factura['numero']}", "CONTABILIDAD")
    return True, f"IVA de la factura {factura['numero']} repartido entre {len(reparto)} recibo(s)."


# ============================================================
# Cuentas por pagar
# ============================================================
def leer_cxp(nombre: str, contenido: bytes) -> tuple[pd.DataFrame, list[str]]:
    """Lee el Excel o CSV de cuentas por pagar y encuentra la fila de los títulos."""
    if (nombre or "").lower().endswith(".csv"):
        txt = contenido.decode("utf-8-sig", errors="replace")
        crudo = pd.read_csv(io.StringIO(txt), header=None, dtype=object, sep=";" if txt.count(";") > txt.count(",") else ",")
    else:
        crudo = pd.read_excel(io.BytesIO(contenido), header=None, dtype=object)
    crudo = crudo.dropna(how="all").dropna(axis=1, how="all")
    if crudo.empty:
        raise ValueError("El archivo está vacío.")
    mejor = max(range(min(15, len(crudo))), key=lambda i: len(RV.detectar_columnas_cxp([R.texto(x) for x in crudo.iloc[i] if R.texto(x)])))
    enc = [R.texto(x) or f"Columna {j + 1}" for j, x in enumerate(crudo.iloc[mejor])]
    datos = crudo.iloc[mejor + 1:].copy()
    datos.columns = enc
    return datos.dropna(how="all").reset_index(drop=True), enc


def importar_cxp(datos: pd.DataFrame, mapa: dict, empresa: str, moneda: str, archivo: str, usuario, motivo) -> tuple[bool, str]:
    """Carga el reporte: actualiza saldos, agrega documentos nuevos y retira los que ya no aparecen (Siigo ya los descargó).
    Las cuentas escritas a mano no se tocan. Conserva las marcas 'NO PAGAR' y las notas; una factura marcada PAGADA que sigue en el reporte se deja como PAGADA."""
    nuevos = {}
    for f in datos.to_dict("records"):
        d = {c: f.get(h) for c, h in mapa.items()}
        saldo = R.a_float(d.get("saldo"))
        if saldo is None or not (R.texto(d.get("proveedor")) or R.texto(d.get("nit"))):
            continue
        nit = R.solo_digitos(str(d["nit"]).split(".")[0]) if isinstance(d.get("nit"), float) else R.texto(d.get("nit"))
        reg = {"empresa": empresa, "moneda": moneda, "nit": nit or None, "proveedor": R.texto(d.get("proveedor")) or None,
               "codigo": R.texto(d.get("codigo")).upper()[:3] or None, "documento": R.texto(d.get("documento")) or None,
               "vencimiento": R.normalizar_valor("fecha", d.get("vencimiento")), "saldo": saldo, "archivo": archivo[:200]}
        clave = (nit, reg["documento"] or "", reg["vencimiento"] or "")
        if clave in nuevos:
            nuevos[clave]["saldo"] += saldo
        else:
            nuevos[clave] = reg
    if not nuevos:
        return False, "No encontré filas con proveedor y saldo. Revise qué columna corresponde a cada dato."
    n = act = ret = 0
    t = db.ahora_txt()
    with db.conexion(True) as con:
        actuales = {(R.texto(r["nit"]), r["documento"] or "", r["vencimiento"] or ""): r for r in db._filas(
            con, "SELECT * FROM cxp_documentos WHERE activo=1 AND origen='SIIGO' AND empresa=? AND moneda=?", (empresa, moneda))}
        for k, reg in nuevos.items():
            a = actuales.pop(k, None)
            if a:
                con.execute("UPDATE cxp_documentos SET saldo=?, codigo=?, proveedor=?, archivo=?, fecha_actualizacion=?, fecha_carga=? WHERE id=?",
                            (reg["saldo"], reg["codigo"], reg["proveedor"], reg["archivo"], t, t, a["id"]))
                act += 1
            else:
                c = {**reg, "origen": "SIIGO", "valor_total": reg["saldo"], "fecha_carga": t, "activo": 1, "creado_por_cedula": usuario.get("cedula"), "creado_por_nombre": usuario.get("nombre"), "fecha_creacion": t}
                con.execute(f"INSERT INTO cxp_documentos ({','.join(c)}) VALUES ({','.join('?' * len(c))})", list(c.values()))
                n += 1
        for a in actuales.values():
            con.execute("UPDATE cxp_documentos SET activo=0, fecha_actualizacion=? WHERE id=?", (t, a["id"]))
            ret += 1
        db.registrar_auditoria(con, usuario, "CONTABILIDAD", "cxp_documentos", None, "CREAR", None, None,
                               {"archivo": archivo, "nuevos": n, "actualizados": act, "retirados": ret}, motivo)
    return True, f"{n} documento(s) nuevos, {act} actualizados y {ret} que ya no aparecen en el reporte."


# ============================================================
# Licencias y cursos
# ============================================================
def df_licencias(cedulas=None, historial=False) -> pd.DataFrame:
    """Licencias de las personas con su semáforo. Días de aviso: el de la persona → el del catálogo → el general."""
    p = db.params_dict()
    g = p.get("dias_aviso_licencias")
    pre = p.get("dias_preaviso_licencias")
    q = ("SELECT l.*, c.nombre licencia, c.tipo, c.dias_aviso aviso_cat, c.vigencia_meses, c.critico_para_volar, u.nombre, u.area, u.cargo, "
         "u.whatsapp, u.telefono, u.email, u.jefe_cedula, p.empresa, p.contacto prov_contacto, p.whatsapp prov_whatsapp, p.telefono prov_telefono, "
         "p.email prov_email FROM licencias_personal l JOIN catalogo_licencias c ON c.id=l.licencia_id "
         "LEFT JOIN usuarios u ON u.cedula=l.cedula "
         "LEFT JOIN proveedores_servicio p ON p.id=COALESCE(l.proveedor_id, c.proveedor_id) AND p.activo=1 "
         "WHERE l.activo=1 AND COALESCE(u.eliminado,0)=0" + ("" if historial else " AND l.vigente=1"))
    filas = []
    for r in db.consulta(q + " ORDER BY l.fecha_vencimiento"):
        if cedulas is not None and r["cedula"] not in cedulas:
            continue
        aviso = next((x for x in (r["dias_aviso"], r["aviso_cat"], g) if x is not None), 30)
        r["color"], r["dias"] = RV.semaforo_licencia(r["fecha_vencimiento"], db.hoy(), aviso, pre)
        filas.append(r)
    return pd.DataFrame(filas)


def registrar_licencias(cedulas: list[str], licencia_id: int, fecha_realizacion, fecha_vencimiento, usuario, numero=None, soporte=None,
                        notas=None, meses=None, proveedor_id=None) -> tuple[int, int]:
    """Un registro por persona. Si ya tenía esa licencia, el registro anterior queda como historial. Devuelve (guardados, renovados).
    El vencimiento es, en orden: la fecha escrita → la realización + 'meses' → la realización + la vigencia del catálogo."""
    lic = db.consulta("SELECT * FROM catalogo_licencias WHERE id=?", (int(licencia_id),))[0]
    fr, fv = R.parse_fecha(fecha_realizacion), R.parse_fecha(fecha_vencimiento)
    meses = R.a_int(meses) or lic["vigencia_meses"]
    if fv is None and fr and meses:
        fv = RV.sumar_meses(fr, meses)
    n = ren = 0
    t = db.ahora_txt()
    with db.conexion(True) as con:
        for c in cedulas:
            r = con.execute("UPDATE licencias_personal SET vigente=0, actualizado_por_cedula=?, fecha_actualizacion=? WHERE cedula=? AND "
                            "licencia_id=? AND vigente=1 AND activo=1", (usuario.get("cedula"), t, c, int(licencia_id))).rowcount
            ren += 1 if r else 0
            datos = {"cedula": c, "licencia_id": int(licencia_id), "numero_documento": numero or None, "soporte": soporte, "notas": notas or None,
                     "fecha_realizacion": fr.isoformat() if fr else None, "fecha_vencimiento": fv.isoformat() if fv else None, "vigente": 1,
                     "proveedor_id": R.a_int(proveedor_id) or None,
                     "activo": 1, "creado_por_cedula": usuario.get("cedula"), "creado_por_nombre": usuario.get("nombre"), "fecha_creacion": t}
            cur = con.execute(f"INSERT INTO licencias_personal ({','.join(datos)}) VALUES ({','.join('?' * len(datos))})", list(datos.values()))
            db.registrar_auditoria(con, usuario, "OPERACIONES", "licencias_personal", cur.lastrowid, "CREAR", None, None, datos, "Registro de licencia")
            n += 1
    return n, ren


def renovar_licencias(ids: list[int], fecha_realizacion, meses, fecha_vencimiento, usuario, numero=None, proveedor_id=None) -> tuple[int, str]:
    """Marca como renovadas las licencias elegidas: crea el registro nuevo con su vencimiento y deja el anterior en el historial."""
    if not db.puede(usuario, "licencias", R.EDITAR):
        return 0, "No tiene permiso para renovar licencias."
    if R.parse_fecha(fecha_realizacion) is None or not (R.a_int(meses) or R.parse_fecha(fecha_vencimiento)):
        return 0, "Indique la fecha de renovación y por cuánto tiempo (meses o fecha de vencimiento)."
    n = 0
    for i in ids:
        r = db.consulta("SELECT cedula, licencia_id, proveedor_id, numero_documento FROM licencias_personal WHERE id=? AND activo=1", (int(i),))
        if r:
            r = r[0]
            n += registrar_licencias([r["cedula"]], r["licencia_id"], fecha_realizacion, fecha_vencimiento, usuario, numero or r["numero_documento"],
                                     None, "Renovación", meses, proveedor_id or r["proveedor_id"])[0]
    return n, f"{n} licencia(s) renovadas. El registro anterior queda en el historial."


def proveedores_servicio() -> list[dict]:
    """Empresas que prestan el servicio de renovar licencias, cursos y certificados, con su contacto."""
    return db.consulta("SELECT * FROM proveedores_servicio WHERE activo=1 ORDER BY empresa")


def personas_por_cedula(cedulas: list[str]) -> dict:
    """{cédula: persona} de las que existen en la base (con o sin acceso al sistema)."""
    return {r["cedula"]: r for r in db.consulta("SELECT cedula, nombre, area, cargo, activo FROM usuarios WHERE eliminado=0") if r["cedula"] in set(cedulas)}


def personas_activas() -> list[dict]:
    """Personas activas de la empresa, con y sin acceso al sistema, por nombre."""
    return db.consulta("SELECT cedula, nombre, area, cargo, rol, es_director, jefe_cedula, telefono, whatsapp, email, con_acceso FROM usuarios "
                       "WHERE activo=1 AND eliminado=0 ORDER BY nombre")


# ============================================================
# Solicitudes: PQRS y compras (mismo motor)
# ============================================================
def crear_solicitud(usuario, tipo: str, area_destino, asunto, descripcion, urgencia="NORMAL", cantidad=None, fecha_requerida=None,
                    adjuntos: list[tuple[str, bytes, str]] | None = None, telefono=None, correo=None, lider_cedula=None, area_origen=None) -> tuple[bool, str]:
    """Radica una solicitud con número consecutivo por año (PQRS-2026-0001 o COMPRA-2026-0001). La fecha no se puede cambiar."""
    t = db.consulta("SELECT * FROM tipos_solicitud WHERE nombre=? AND activo=1", (tipo,))
    if not t:
        return False, "Elija el tipo de solicitud."
    if len(R.texto(asunto)) < 3 or len(R.texto(descripcion)) < 5:
        return False, "Escriba qué necesita y explique el motivo."
    contacto, err = db.limpiar_contacto({"telefono": telefono, "email": correo})
    if err:
        return False, err
    lider = db.consulta("SELECT cedula, nombre FROM usuarios WHERE cedula=? AND eliminado=0", (R.solo_digitos(lider_cedula),)) if lider_cedula else []
    fam = t[0]["familia"]
    import vision_ocr as V
    guardados = [(n, V.guardar_archivo_privado(b, "adjuntos_solicitudes", ext)) for n, b, ext in adjuntos or []]
    ahora = db.ahora_txt()
    with db.conexion(True) as con:
        pref = f"{fam}-{ahora[:4]}-"
        ult = con.execute("SELECT MAX(CAST(SUBSTR(radicado, ?) AS INTEGER)) FROM solicitudes WHERE radicado LIKE ?",
                          (len(pref) + 1, pref + "%")).fetchone()[0] or 0
        rad = f"{pref}{ult + 1:04d}"
        d = {"radicado": rad, "familia": fam, "tipo": tipo, "fecha_radicado": ahora, "solicitante_cedula": usuario["cedula"],
             "solicitante_nombre": usuario.get("nombre"), "area_origen": R.texto(area_origen) or usuario.get("area"), "area_destino": area_destino,
             "contacto_telefono": contacto.get("telefono"), "contacto_email": contacto.get("email"),
             "lider_cedula": lider[0]["cedula"] if lider else None, "lider_nombre": lider[0]["nombre"] if lider else None,
             "asunto": R.texto(asunto)[:200], "descripcion": R.texto(descripcion)[:4000], "urgencia": urgencia, "cantidad": R.a_float(cantidad),
             "fecha_requerida": R.normalizar_valor("fecha", fecha_requerida), "estado": RV.ESTADO_INICIAL[fam]}
        sid = con.execute(f"INSERT INTO solicitudes ({','.join(d)}) VALUES ({','.join('?' * len(d))})", list(d.values())).lastrowid
        con.execute("INSERT INTO solicitud_eventos (solicitud_id, fecha, usuario_cedula, usuario_nombre, estado, comentario) VALUES (?,?,?,?,?,?)",
                    (sid, ahora, usuario["cedula"], usuario.get("nombre"), d["estado"], "Solicitud radicada"))
        for n, ruta in guardados:
            con.execute("INSERT INTO solicitud_adjuntos (solicitud_id, nombre, ruta, fecha) VALUES (?,?,?,?)", (sid, n[:200], ruta, ahora))
        db.registrar_auditoria(con, usuario, "SOLICITUDES", "solicitudes", rad, "CREAR", None, None, {"tipo": tipo, "asunto": d["asunto"]}, "Radicado")
    return True, rad


def _etapa_compra(estado: str) -> str:
    """Permiso que hace falta según el estado de la compra."""
    return "compras_aprobar" if estado == "SOLICITADA" else "compras"


def puede_atender(usuario, s: dict) -> bool:
    """Compras: aprueba quien tenga 'Aprobar compras' (dirección administrativa o quien Gerencia autorice); gestiona 'Compras'.
    PQRS: quien tenga el permiso de atender, solo de su área (Gerencia, todas). Nadie se aprueba su propia compra."""
    if s["familia"] == "COMPRA":
        propia = s["solicitante_cedula"] == usuario.get("cedula") and s["estado"] == "SOLICITADA" and not usuario.get("es_maestro")
        return db.puede(usuario, _etapa_compra(s["estado"]), R.EDITAR) and not propia
    if s.get("responsable_cedula") and s["responsable_cedula"] == usuario.get("cedula"):
        return True
    return bool(usuario.get("es_maestro")) or (db.puede(usuario, "pqrs", R.EDITAR) and R.texto(s.get("area_destino")) == R.texto(usuario.get("area")))


def cambiar_estado(usuario, sid: int, nuevo: str, comentario: str, fecha_estimada=None) -> tuple[bool, str]:
    """Pasa la solicitud al siguiente estado y deja el comentario en su historial. 'fecha_estimada' es la entrega que ve el solicitante."""
    s = db.consulta("SELECT * FROM solicitudes WHERE id=? AND eliminado=0", (int(sid),))
    if not s:
        return False, "Solicitud no encontrada."
    s = s[0]
    if not puede_atender(usuario, s):
        return False, "No tiene permiso para atender esta solicitud."
    err = RV.validar_cambio_estado(s["familia"], s["estado"], nuevo, comentario)
    if err:
        return False, err
    t = db.ahora_txt()
    entrega = R.normalizar_valor("fecha", fecha_estimada) or s["fecha_estimada"]
    with db.conexion(True) as con:
        con.execute("UPDATE solicitudes SET estado=?, respuesta=COALESCE(?, respuesta), fecha_cierre=?, fecha_estimada=? WHERE id=?",
                    (nuevo, R.texto(comentario) or None, t if nuevo in RV.CERRADOS else None, entrega, int(sid)))
        con.execute("INSERT INTO solicitud_eventos (solicitud_id, fecha, usuario_cedula, usuario_nombre, estado, comentario) VALUES (?,?,?,?,?,?)",
                    (int(sid), t, usuario["cedula"], usuario.get("nombre"), nuevo, R.texto(comentario) or None))
        db.registrar_auditoria(con, usuario, "SOLICITUDES", "solicitudes", s["radicado"], "EDITAR", "estado", s["estado"], nuevo, comentario)
    return True, f"{s['radicado']}: {nuevo.lower()}."


def anotar_solicitud(usuario, sid: int, observacion: str, fecha_estimada) -> tuple[bool, str]:
    """Guarda una observación y la fecha estimada de entrega sin cambiar el estado. Las dos las ve quien pidió."""
    s = db.consulta("SELECT * FROM solicitudes WHERE id=? AND eliminado=0", (int(sid),))
    if not s or not (puede_atender(usuario, s[0]) or puede_gestionar(usuario, s[0])):
        return False, "No tiene permiso para atender esta solicitud."
    s, obs, entrega = s[0], R.texto(observacion)[:2000] or None, R.normalizar_valor("fecha", fecha_estimada)
    if obs == s["observacion"] and entrega == s["fecha_estimada"]:
        return False, "No cambió nada."
    partes = ([f"Entrega estimada: {entrega}"] if entrega != s["fecha_estimada"] else []) + ([obs] if obs and obs != s["observacion"] else [])
    with db.conexion(True) as con:
        con.execute("UPDATE solicitudes SET observacion=?, fecha_estimada=? WHERE id=?", (obs, entrega, s["id"]))
        con.execute("INSERT INTO solicitud_eventos (solicitud_id, fecha, usuario_cedula, usuario_nombre, estado, comentario) VALUES (?,?,?,?,?,?)",
                    (s["id"], db.ahora_txt(), usuario["cedula"], usuario.get("nombre"), s["estado"], " · ".join(partes) or "Se borró la observación"))
        db.registrar_auditoria(con, usuario, "SOLICITUDES", "solicitudes", s["radicado"], "EDITAR", "observacion", s["observacion"], obs, "Observación o entrega")
    return True, "Observación y entrega guardadas."


def puede_gestionar(usuario, s: dict) -> bool:
    """Quien puede anotar observaciones: en compras, quien aprueba o gestiona; en PQRS, quien atiende el área."""
    if s["familia"] == "COMPRA":
        return db.puede(usuario, "compras", R.EDITAR) or db.puede(usuario, "compras_aprobar", R.EDITAR)
    return puede_atender(usuario, s)


def asignar_responsable(usuario, sid: int, cedula: str) -> tuple[bool, str]:
    """Deja a una persona encargada de una PQRS."""
    s = db.consulta("SELECT * FROM solicitudes WHERE id=?", (int(sid),))
    if not s or not puede_atender(usuario, s[0]):
        return False, "No tiene permiso para asignar esta solicitud."
    with db.conexion(True) as con:
        con.execute("UPDATE solicitudes SET responsable_cedula=? WHERE id=?", (cedula or None, int(sid)))
    return True, "Responsable asignado."


def solicitud_a_tarea(usuario, s: dict, cedula: str, fecha_limite) -> tuple[bool, str]:
    """Crea la tarea en el módulo de metas y la enlaza con el radicado."""
    if not puede_atender(usuario, s) or not (db.puede_gestionar_empleado(usuario, cedula) or cedula == usuario.get("cedula")):
        return False, "Solo puede crear tareas para personas de su equipo."
    ok, msg, err = db.guardar_gestion("okr_tareas", [{"empleado_cedula": cedula, "titulo": f"{s['radicado']} · {s['asunto']}"[:200],
                                                      "descripcion": s["descripcion"], "fecha_limite": fecha_limite}], {}, [], usuario,
                                      f"Tarea creada desde {s['radicado']}", "OKR", {"area": usuario.get("area")})
    if not ok:
        return False, msg
    tid = db.consulta("SELECT MAX(id) n FROM okr_tareas WHERE empleado_cedula=?", (cedula,))[0]["n"]
    with db.conexion(True) as con:
        con.execute("UPDATE solicitudes SET tarea_id=?, responsable_cedula=? WHERE id=?", (tid, cedula, s["id"]))
    return True, "Tarea creada y enlazada al radicado."


def df_solicitudes(where="1=1", params=()) -> pd.DataFrame:
    """Solicitudes (sin las borradas) con días hábiles transcurridos, si están atrasadas y su semáforo.
    Compras: el semáforo sale de la entrega estimada (o de la fecha en que la necesitan). PQRS: de los días de respuesta del tipo."""
    df = db.df_sql("SELECT s.*, t.dias_respuesta FROM solicitudes s LEFT JOIN tipos_solicitud t ON t.nombre=s.tipo AND t.activo=1 "
                   f"WHERE s.eliminado=0 AND {where} ORDER BY s.id DESC", tuple(params))
    if df.empty:
        return df
    p, dias, atrasada, sem, faltan = db.params_dict(), [], [], [], []
    for r in db._lista(df):
        cerrada = r["estado"] in RV.CERRADOS
        fin = R.parse_fecha(str(r["fecha_cierre"])[:10]) if r.get("fecha_cierre") else db.hoy()
        d = RV.dias_habiles(R.parse_fecha(r["fecha_radicado"][:10]), fin)
        limite = R.a_int(r.get("dias_respuesta"))
        at = not cerrada and limite is not None and d > limite
        if cerrada:
            color, f = "CERRADA", None
        elif r["familia"] == "COMPRA":
            color, f = R6.semaforo_fecha(r.get("fecha_estimada") or r.get("fecha_requerida"), db.hoy(), p.get("compras_dias_rojo"), p.get("compras_dias_amarillo"))
        elif limite is None:
            color, f = "SIN FECHA", None
        else:
            f = limite - d
            color = "VENCIDA" if f < 0 else "ROJO" if f <= 1 else "AMARILLO" if f <= 3 else "VERDE"
        dias.append(d)
        atrasada.append(at or color == "VENCIDA")
        sem.append(color)
        faltan.append(f)
    df["dias"], df["atrasada"], df["semaforo"], df["faltan"] = dias, atrasada, sem, faltan
    return df


def eventos(sid) -> list[dict]:
    """Historial de una solicitud."""
    return db.consulta("SELECT * FROM solicitud_eventos WHERE solicitud_id=? ORDER BY id", (int(sid),))


def adjuntos(sid) -> list[dict]:
    """Soportes de una solicitud."""
    return db.consulta("SELECT * FROM solicitud_adjuntos WHERE solicitud_id=? ORDER BY id", (int(sid),))


# ============================================================
# Buzón de quejas y denuncias
# ============================================================
def _hash_codigo(codigo: str) -> str:
    """Huella del código de seguimiento: el código nunca se guarda."""
    return hashlib.sha256(("moon-buzon|" + RV.normalizar_codigo(codigo)).encode()).hexdigest()


def lectores_buzon() -> list[dict]:
    """Personas que pueden leer el buzón: Gerencia y a quienes Gerencia les dio el permiso."""
    return db.consulta("SELECT cedula, nombre, cargo FROM usuarios WHERE activo=1 AND eliminado=0 AND (rol='GERENCIA' OR cedula IN "
                       "(SELECT usuario_cedula FROM permisos_usuario WHERE modulo='buzon' AND activo=1 AND nivel>=1)) ORDER BY nombre")


def crear_caso(usuario: dict | None, categoria, descripcion, adjuntos_raw: list[bytes], excluidos: list[str]) -> tuple[bool, str]:
    """
    usuario=None → caso ANÓNIMO: no se guarda cédula, nombre ni hora exacta, y no se escribe nada en el historial de cambios.
    Devuelve (True, código de seguimiento). El código no se guarda: solo su huella, así que nadie puede leerlo en la base.
    """
    if len(R.texto(descripcion)) < 10:
        return False, "Cuente qué pasó (mínimo 10 letras)."
    import vision_ocr as V
    try:
        limpios = [V.limpiar_adjunto(b) for b in adjuntos_raw]
    except Exception as exc:
        return False, f"No se pudo leer un adjunto: {exc}"
    rutas = [V.guardar_archivo_privado(b, "adjuntos_buzon", ext) for b, ext in limpios]
    codigo = RV.codigo_seguimiento()
    fecha = db.hoy().isoformat()
    with db.conexion(True) as con:
        cid = con.execute("INSERT INTO buzon_casos (codigo_hash, anonimo, cedula, nombre, categoria, descripcion, fecha, estado, excluidos) "
                          "VALUES (?,?,?,?,?,?,?,?,?)",
                          (_hash_codigo(codigo), 0 if usuario else 1, usuario["cedula"] if usuario else None,
                           usuario.get("nombre") if usuario else None, categoria, R.texto(descripcion)[:8000], fecha, "PENDIENTE",
                           json.dumps(excluidos))).lastrowid
        for r in rutas:
            con.execute("INSERT INTO buzon_adjuntos (caso_id, ruta) VALUES (?,?)", (cid, r))
    return True, codigo


def caso_por_codigo(codigo: str) -> dict | None:
    """Caso del buzón que corresponde a un código, o None."""
    r = db.consulta("SELECT id, categoria, descripcion, fecha, estado, respuesta, fecha_cierre FROM buzon_casos WHERE codigo_hash=?",
                    (_hash_codigo(codigo),))
    return r[0] if r else None


def casos_para(usuario) -> list[dict]:
    """Casos que esta persona puede leer. Si la denuncia es sobre ella, no la ve. El usuario maestro siempre ve los casos en que
    quien radicó excluyó a todos los lectores."""
    if not db.puede(usuario, "buzon"):
        return []
    todos = db.consulta("SELECT * FROM buzon_casos WHERE eliminado=0 ORDER BY id DESC")
    lect = {x["cedula"] for x in lectores_buzon()}
    out = []
    for c in todos:
        exc = set(json.loads(c["excluidos"] or "[]"))
        if usuario.get("maestro"):
            c["sin_lector"] = not (lect - exc)
            out.append(c)
        elif usuario.get("cedula") not in exc:
            out.append(c)
    return out


def mensajes_caso(cid) -> list[dict]:
    """Conversación de un caso, sin nombres."""
    return db.consulta("SELECT autor, fecha, texto FROM buzon_mensajes WHERE caso_id=? ORDER BY id", (int(cid),))


def adjuntos_caso(cid) -> list[str]:
    """Rutas de los soportes de un caso."""
    return [r["ruta"] for r in db.consulta("SELECT ruta FROM buzon_adjuntos WHERE caso_id=?", (int(cid),))]


def escribir_en_caso(cid, autor: str, texto: str) -> tuple[bool, str]:
    """autor: 'QUIEN RADICÓ' o 'COMITÉ' (nunca un nombre)."""
    if len(R.texto(texto)) < 2:
        return False, "Escriba el mensaje."
    with db.conexion(True) as con:
        con.execute("INSERT INTO buzon_mensajes (caso_id, autor, fecha, texto) VALUES (?,?,?,?)",
                    (int(cid), autor, db.hoy().isoformat(), R.texto(texto)[:4000]))
    return True, "Mensaje enviado."


def estado_caso(usuario, cid, nuevo, respuesta) -> tuple[bool, str]:
    """Cambia el estado de un caso del buzón."""
    c = next((x for x in casos_para(usuario) if x["id"] == int(cid)), None)
    if not c or not db.puede(usuario, "buzon", R.EDITAR):
        return False, "No tiene permiso para gestionar este caso."
    err = RV.validar_cambio_estado("PQRS", c["estado"], nuevo, respuesta)
    if err:
        return False, err
    with db.conexion(True) as con:
        con.execute("UPDATE buzon_casos SET estado=?, respuesta=COALESCE(?, respuesta), fecha_cierre=? WHERE id=?",
                    (nuevo, R.texto(respuesta) or None, db.hoy().isoformat() if nuevo in RV.CERRADOS else None, int(cid)))
    return True, f"Caso {nuevo.lower()}."


# ============================================================
# Personas
# ============================================================
def guardar_perfil(usuario, telefono, whatsapp, extension, email, mostrar: bool, foto: bytes | None = None) -> tuple[bool, str]:
    """Cada persona edita SU perfil. La foto se recorta cuadrada a 400 px y se guarda sin metadatos."""
    if usuario.get("maestro"):
        return False, "El usuario maestro no tiene perfil."
    if R.texto(whatsapp) and not RV.enlace_whatsapp(whatsapp):
        return False, "El WhatsApp debe tener 10 números (ej. 300 123 4567)."
    if R.texto(email) and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", R.texto(email)):
        return False, "El correo no es válido."
    datos = {"telefono": R.solo_digitos(telefono) or None, "whatsapp": R.solo_digitos(whatsapp) or None, "extension": R.texto(extension)[:10] or None,
             "email": R.texto(email) or None, "mostrar_contacto": 1 if mostrar else 0, "fecha_actualizacion_perfil": db.ahora_txt()}
    if foto:
        import vision_ocr as V
        from PIL import Image, ImageOps
        try:
            img = ImageOps.fit(V.abrir_imagen(foto), (400, 400), Image.Resampling.LANCZOS)
        except V.ImagenInvalida as exc:
            return False, str(exc)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=86)
        anterior = db.consulta("SELECT foto_ruta FROM usuarios WHERE cedula=?", (usuario["cedula"],))[0]["foto_ruta"]
        datos["foto_ruta"] = V.guardar_archivo_privado(buf.getvalue(), "fotos", "jpg")
        if anterior:
            V.eliminar_evidencia(anterior)
    with db.conexion(True) as con:
        con.execute(f"UPDATE usuarios SET {','.join(k + '=?' for k in datos)} WHERE cedula=?", list(datos.values()) + [usuario["cedula"]])
        db.registrar_auditoria(con, usuario, "PERFIL", "usuarios", usuario["cedula"], "EDITAR", "perfil", None, None, "Actualización del perfil propio")
    return True, "Perfil actualizado."


def guardar_preferencia(usuario, campo: str, valor) -> None:
    """Preferencias personales: 'tema' (CLARO/OSCURO) y 'guias_vistas'. El usuario maestro no se guarda."""
    if campo in ("tema", "guias_vistas") and not usuario.get("maestro"):
        with db.conexion(True) as con:
            con.execute(f"UPDATE usuarios SET {campo}=? WHERE cedula=?", (valor, usuario["cedula"]))


def directorio() -> list[dict]:
    """Personas activas. El teléfono, WhatsApp y correo solo salen si la persona lo autorizó (Ley 1581 de 2012)."""
    out = []
    for r in db.consulta("SELECT cedula, nombre, area, cargo, rol, es_director, jefe_cedula, foto_ruta, telefono, whatsapp, extension, email, "
                         "mostrar_contacto FROM usuarios WHERE activo=1 AND eliminado=0 ORDER BY nombre"):
        if not r["mostrar_contacto"]:
            r.update({"telefono": None, "whatsapp": None, "extension": None, "email": None, "foto_ruta": None})
        out.append(r)
    return out


# ============================================================
# Avisos de la pantalla de inicio
# ============================================================
def avisos_para(u) -> list[tuple[str, str]]:
    """[(texto, color)] según los permisos de la persona."""
    out = []
    if modulo_activo("bolsa") and (db.puede(u, "bolsa")):
        for b in bolsas():
            alcanza = f" Alcanza para {b['dias']:.0f} día(s)." if b["dias"] is not None and b["saldo"] > 0 else ""
            if b["estado"] == "ROJO":
                out.append((f"⛽ {b['proveedor']}: sin saldo. Se le deben $ {abs(b['saldo']):,.0f}.".replace(",", "."), "rojo"))
            elif b["estado"] == "AMARILLO":
                out.append((f"⛽ {b['proveedor']}: quedan $ {b['saldo']:,.0f}.".replace(",", ".") + alcanza, "amarillo"))
    if modulo_activo("licencias") and not u.get("maestro"):
        equipo = {r["cedula"] for r in db.consulta("SELECT cedula FROM usuarios WHERE jefe_cedula=? AND activo=1 AND eliminado=0", (u["cedula"],))}
        lic = df_licencias({u["cedula"]} | equipo)
        if not lic.empty:
            for r in lic[lic["color"].isin(["VENCIDA", "URGENTE", "PRÓXIMA"])].head(6).itertuples():
                quien = "Su" if r.cedula == u["cedula"] else f"{r.nombre}:"
                cuando = "está vencida" if r.color == "VENCIDA" else f"vence en {int(r.dias)} día(s)"
                out.append((f"🪪 {quien} «{r.licencia}» {cuando}.", "amarillo" if r.color == "PRÓXIMA" else "rojo"))
    if modulo_activo("cxp") and db.puede(u, "cxp"):
        import datos_contabilidad as DC
        rec = DC.recordatorios_cxp()
        if rec:
            venc = sum(1 for f in rec if f["semaforo"] == "VENCIDA")
            out.append((f"🧾 {len(rec)} cuenta(s) por pagar para revisar hoy" + (f", {venc} vencida(s)." if venc else "."), "rojo" if venc else "amarillo"))
    if modulo_activo("compras"):
        for perm, est, txt in (("compras_aprobar", "SOLICITADA", "por aprobar"), ("compras", "APROBADA", "aprobada(s) para comprar")):
            if db.puede(u, perm, R.EDITAR):
                n = db.consulta("SELECT COUNT(*) n FROM solicitudes WHERE eliminado=0 AND familia='COMPRA' AND estado=?", (est,))[0]["n"]
                if n:
                    out.append((f"🛒 {n} compra(s) {txt}.", "azul"))
        if db.puede(u, "compras", R.EDITAR):
            c = df_solicitudes("s.familia='COMPRA' AND s.estado IN ('APROBADA','EN COMPRA')")
            n = int(c["semaforo"].isin(["VENCIDA", "ROJO"]).sum()) if not c.empty else 0
            if n:
                out.append((f"🛒 {n} compra(s) con entrega vencida o muy próxima.", "rojo"))
        mias = df_solicitudes("s.familia='COMPRA' AND s.estado='EN COMPRA' AND s.solicitante_cedula=? AND s.fecha_estimada IS NOT NULL", (u.get("cedula"),))
        for r in mias.head(3).itertuples():
            out.append((f"🛒 {r.radicado} «{r.asunto}» está en proceso. Entrega estimada: {R.parse_fecha(r.fecha_estimada):%d/%m/%Y}.", "azul"))
    if modulo_activo("solicitudes") and db.puede(u, "pqrs", R.EDITAR):
        f, p = ("", ()) if u.get("es_maestro") else (" AND s.area_destino=?", (u.get("area"),))
        s = df_solicitudes("s.familia='PQRS' AND s.estado IN ('PENDIENTE','EN TRÁMITE')" + f, p)
        if not s.empty:
            at = int(s["atrasada"].sum())
            out.append((f"📨 {len(s)} PQRS abierta(s)" + (f", {at} fuera de tiempo." if at else "."), "rojo" if at else "azul"))
    if modulo_activo("buzon") and db.puede(u, "buzon"):
        n = sum(1 for c in casos_para(u) if c["estado"] == "PENDIENTE")
        if n:
            out.append((f"🔒 {n} caso(s) sin atender en el buzón.", "rojo"))
    return out


# ============================================================
# MIA
# ============================================================
def registrar_pregunta_mia(modulo, pregunta, con_ia: bool) -> int:
    """Guarda la pregunta SIN nombre, cédula ni números largos: sirve para mejorar la guía. Quién usó la IA se cuenta aparte (ia_uso)."""
    with db.conexion(True) as con:
        return con.execute("INSERT INTO mia_preguntas (fecha, modulo, pregunta, con_ia) VALUES (?,?,?,?)",
                           (db.hoy().isoformat(), modulo, re.sub(r"\d{5,}", "###", R.texto(pregunta))[:500], 1 if con_ia else 0)).lastrowid


def calificar_mia(pid: int, util: bool):
    """Guarda si la respuesta sirvió."""
    with db.conexion(True) as con:
        con.execute("UPDATE mia_preguntas SET util=? WHERE id=?", (1 if util else 0, int(pid)))
