# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Datos de Contabilidad (datos_contabilidad.py)

Para qué sirve: lee y guarda lo de Contabilidad que necesita más de una tabla:
  * Pago de pilotos para cualquier rango de fechas        → informe_pago_pilotos()
  * Tiempos fijos por ruta desde Excel                    → leer_tiempos_archivo() y aplicar_tiempos()
  * Cuentas por pagar: registro a mano, abonos, semáforo  → df_cxp(), abonar(), marcar_pagadas()
  * Anticipos y bolsa de combustible, y sus consolidados  → anticipos(), guardar_consolidado()
Los cálculos están en rules_v6.py; aquí solo se reúnen los datos.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from datetime import date, datetime, timedelta

import pandas as pd

import database as db
import rules_engine as R
import rules_v6 as R6

METODOS_PAGO = ["Transferencia Bancolombia", "Transferencia Davivienda", "Transferencia Colpatria", "Efectivo", "Tarjeta", "Otro"]


# ============================================================
# Pago de pilotos
# ============================================================
def _numero(v):
    """'HK-4803' → 4803 · 'Libro 448' → 448 (como lo escribe Contabilidad)."""
    d = R.solo_digitos(v)
    return int(d) if d else (R.texto(v) or None)


def _primer_vuelo() -> date:
    """Fecha del primer libro guardado (para no recorrer años vacíos cuando se pide «Total»)."""
    r = db.consulta("SELECT MIN(fecha) f FROM libros_vuelo WHERE eliminado=0")
    return R.parse_fecha(r[0]["f"]) or db.hoy()


def informe_pago_pilotos(desde: date, hasta: date) -> dict:
    """
    Todo lo que lleva el Excel de pago de pilotos entre dos fechas. Un mes completo da exactamente lo mismo que la liquidación
    mensual (con sus ajustes a mano). En un rango corto, los minutos pagos de cada vuelo salen del acumulado del mes, porque las
    30 horas que cubre el salario son mensuales. Las claves del resultado están descritas en exports.excel_pago_pilotos.
    """
    desde, hasta = max(desde, _primer_vuelo()), min(hasta, db.hoy() + timedelta(days=366))
    p = db.params_dict()
    base_general = R.a_float(p.get("min_smlv"), 1800.0) or 1800.0
    vuelos, por_vuelo, personas, diarios = [], [], {}, {}
    completo = True
    mes = desde.replace(day=1)
    while mes <= hasta:
        ini, fin = R6.mes_de(mes)
        corte, entero = min(hasta, fin), desde <= ini and hasta >= fin
        completo = completo and entero
        liq, det = db.datos_liquidacion(ini, fin, f"{ini:%Y-%m}")
        filas = [f for f in db._lista(det) if R.parse_fecha(f["FECHA"]) and R.parse_fecha(f["FECHA"]) <= corte]
        filas.sort(key=lambda f: (f["FECHA"], R.a_int(f.get("_salida"), 9999), f["TRAMO_ID"]))
        gente = {f["CLAVE"]: f for f in db._lista(liq)}
        nombre = lambda k: (gente.get(k) or {}).get("NOMBRE") or None
        base = [{"fecha": R.parse_fecha(f["FECHA"]), "hk": _numero(f["MATRICULA"]), "ruta": f["RUTA"], "pax": R.a_int(f.get("_pax")),
                 "tiempo_vuelo": f.get("_tv"), "tiempo_total": f.get("_tt"), "minutos": R.a_int(f.get("_tp")), "libro": _numero(f["LIBRO Nº"]),
                 "manual": R.a_int(f.get("TIEMPO MANUAL (min)")), "nombre_piloto": nombre(f["_piloto"]), "nombre_copiloto": nombre(f["_copiloto"]),
                 "piloto": f["_piloto"] or None, "copiloto": f["_copiloto"] or None} for f in filas]
        hora_copiloto = None
        if R.a_int(p.get("pagar_pca_a_tarifa_pca"), 0):
            por_cat, _ = R.tarifas_tripulacion_periodo(db._lista(db.df_gestion("tarifas_tripulacion")), ini, fin)
            hora_copiloto = R.a_float(por_cat.get("PCA", p.get("tarifa_hora_pca")))
        pagados = R6.pago_por_vuelo(base, {k: g["VALOR HORA"] for k, g in gente.items()}, {k: g["MIN SMLV"] for k, g in gente.items()},
                                    base_general, hora_copiloto)
        dentro = [v for v in pagados if desde <= v["fecha"] <= hasta]
        por_vuelo += dentro
        vuelos += [{**v, "piloto": v["nombre_piloto"], "copiloto": v["nombre_copiloto"]} for v in dentro]
        parcial = R6.resumen_en_rango(pagados, desde, hasta)
        for k, g in gente.items():
            r = parcial.get(k)
            if not entero and not r:
                continue
            q = personas.setdefault(k, {"nombre": g["NOMBRE"], "cedula": g["CEDULA"] or None, "min_piloto": 0, "min_copiloto": 0, "volados": 0, "smlv": 0,
                                        "min_pagos": 0, "valor_hora": g["VALOR HORA"], "valor_minuto": g["VALOR MINUTO"], "total": 0.0, "ajustes": ""})
            if entero:
                smlv = R.a_float(g["MIN SMLV"], 0) or 0
                sumas = (g["MIN PILOTO"], g["MIN COPILOTO"], g["MIN VOLADOS"], smlv, (g["MIN VOLADOS"] or 0) - smlv, g["TOTAL A PAGAR (COP)"])
            else:
                sumas = (r["min_piloto"], r["min_copiloto"], r["min_piloto"] + r["min_copiloto"], R.a_float(g["MIN SMLV"], base_general), r["min_pagos"], r["valor"])
            for campo, x in zip(("min_piloto", "min_copiloto", "volados", "smlv", "min_pagos", "total"), sumas):
                q[campo] += x or 0
            q["ajustes"] = q["ajustes"] or g["AJUSTES MANUALES"] or ""
        if pagados:
            dias = corte.day if not entero else fin.day
            diarios[f"{ini:%Y-%m}"] = {"primer_dia": datetime(ini.year, ini.month, 1), "dias": dias,
                                       "personas": _serie_diaria(pagados, gente, base_general, dias)}
        mes = R6.mes_de(mes)[1] + timedelta(days=1)
    rutas_cfg = db.cfg_tiempo_pilotos(p)["rutas"]
    cuenta: dict = {}
    for v in vuelos:
        cuenta[v["ruta"]] = cuenta.get(v["ruta"], 0) + 1
    vigentes = {f"{r['origen']}-{r['destino']}": R.minutos_ruta(rutas_cfg, r["origen"], r["destino"], hasta) for r in rutas_cfg}
    sin_fijo = {v["ruta"] for v in vuelos if v["ruta"] not in vigentes and v["manual"] is None}
    rutas = [{"ruta": r, "minutos": m, "vuelos": cuenta.get(r, 0)} for r, m in vigentes.items() if m is not None] + \
            [{"ruta": r, "minutos": None, "vuelos": cuenta[r]} for r in sin_fijo]
    notas = [] if completo else ["Las 30 horas (1.800 minutos) que cubre el salario son del mes completo.",
                                 "MIN PAGOS: minutos de estos días que pasan de esa base, según lo que la persona lleva acumulado en el mes."]
    if any(v["minutos"] is None for v in vuelos):
        notas.append("Celda amarilla en TIEMPO PILOTOS: la ruta no tiene tiempo fijo ni tiempo manual; ese vuelo no suma.")
    return {"titulo": _titulo_periodo(desde, hasta), "nombre_hoja": _titulo_periodo(desde, hasta).replace("/", "-"), "completo": completo,
            "vuelos": vuelos, "resumen": sorted(personas.values(), key=lambda q: (-(q["min_copiloto"] > q["min_piloto"]), R.texto(q["nombre"]))),
            "rutas": sorted(rutas, key=lambda r: (-r["vuelos"], r["ruta"])), "por_vuelo": por_vuelo, "diarios": diarios, "notas": notas,
            "cambios": _cambios_a_mano(desde, hasta), "desde": desde, "hasta": hasta}


def _titulo_periodo(desde: date, hasta: date) -> str:
    """'OCTUBRE 2026', '05/10/2026' o '05/10/2026 AL 11/10/2026'."""
    if (desde, hasta) == R6.mes_de(desde):
        return f"{R.MESES_ES[desde.month].upper()} {desde.year}"
    return R6.texto_rango(desde, hasta).upper()


def _serie_diaria(pagados: list[dict], gente: dict, base_general: float, dias: int) -> list[dict]:
    """Minutos pagos acumulados de cada persona al terminar cada día del mes (hoja ACUMULADO DIARIO)."""
    por_dia: dict = {}
    for v in pagados:
        for silla in ("piloto", "copiloto"):
            if v.get(silla):
                por_dia.setdefault(v[silla], {}).setdefault(v["fecha"].day, 0)
                por_dia[v[silla]][v["fecha"].day] += v["minutos"] or 0
    ganado: dict = {}
    for v in pagados:
        for silla in ("piloto", "copiloto"):
            if v.get(silla):
                ganado[v[silla]] = v.get(f"total_{silla}", 0)
    out = []
    for k, d in por_dia.items():
        g = gente.get(k) or {}
        base = R.a_float(g.get("MIN SMLV"), base_general) or 0
        acum, serie = 0, []
        for n in range(1, dias + 1):
            acum += d.get(n, 0)
            serie.append(max(0, acum - base))
        out.append({"nombre": g.get("NOMBRE"), "valor_hora": g.get("VALOR HORA"), "base": base, "serie": serie, "volados": acum, "total": ganado.get(k, 0)})
    return sorted(out, key=lambda q: R.texto(q["nombre"]))


def _cambios_a_mano(desde: date, hasta: date) -> pd.DataFrame:
    """Ajustes de la liquidación y novedades de los vuelos: lo que alguien digitó con su motivo."""
    ajustes = db.df_sql("SELECT a.periodo PERIODO, COALESCE(u.nombre, a.clave_persona) PERSONA, a.campo CAMPO, a.valor VALOR, a.motivo MOTIVO, "
                        "a.usuario_cedula 'HECHO POR (C.C.)', a.fecha FECHA FROM liquidacion_ajustes a LEFT JOIN usuarios u ON u.cedula=a.clave_persona "
                        "WHERE a.periodo BETWEEN ? AND ? ORDER BY a.id", (f"{desde:%Y-%m}", f"{hasta:%Y-%m}"))
    return ajustes


def rutas_por_configurar(desde, hasta) -> dict:
    """{'MDE-PSO': 3}: rutas voladas en el periodo que no tienen tiempo fijo ni tiempo manual."""
    cfg = db.cfg_tiempo_pilotos()
    return R6.rutas_sin_tiempo(db._lista(db.df_tramos(desde, hasta)), cfg["rutas"]) if cfg["modo"] == "RUTA" else {}


# ============================================================
# Tiempos fijos por ruta
# ============================================================
def leer_tiempos_archivo(contenido: bytes, fecha: date | None = None) -> list[dict]:
    """Lee el Excel (también sus hojas ocultas) y lo compara con lo que ya está guardado.
    Devuelve [{ruta, origen, destino, minutos, actual, estado}] con estado NUEVA, CAMBIA, IGUAL o el error de esa fila."""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(contenido), data_only=True, read_only=True)
    try:
        hojas = {ws.title: [list(f) for f in ws.iter_rows(max_row=3000, values_only=True)] for ws in wb.worksheets}
    finally:
        wb.close()
    cfg = db.cfg_tiempo_pilotos()["rutas"]
    out = []
    for f in R6.leer_tiempos(hojas):
        actual = R.minutos_ruta(cfg, f["origen"], f["destino"], fecha or db.hoy())
        f["actual"] = actual
        f["estado"] = f["error"] or ("NUEVA" if actual is None else "IGUAL" if actual == f["minutos"] else "CAMBIA")
        out.append(f)
    return out


def aplicar_tiempos(filas: list[dict], vigente_desde: date, usuario, motivo: str) -> tuple[int, str]:
    """Guarda las rutas nuevas y las que cambian desde esa fecha. El tiempo anterior se cierra el día antes, así que los meses ya
    liquidados no cambian. Devuelve (cuántas, mensaje)."""
    if len(R.texto(motivo)) < 5:
        return 0, "Escriba el motivo (mínimo 5 letras)."
    nuevas = [f for f in filas if f["estado"] in ("NUEVA", "CAMBIA")]
    desde, t = vigente_desde.isoformat(), db.ahora_txt()
    with db.conexion(True) as con:
        for f in nuevas:
            if f["estado"] == "CAMBIA":
                con.execute("UPDATE tiempos_ruta_pilotos SET activo=0, fecha_actualizacion=? WHERE activo=1 AND origen=? AND destino=? AND vigente_desde>=?",
                            (t, f["origen"], f["destino"], desde))
                con.execute("UPDATE tiempos_ruta_pilotos SET vigente_hasta=?, fecha_actualizacion=? WHERE activo=1 AND origen=? AND destino=? AND "
                            "(vigente_hasta IS NULL OR vigente_hasta>=?)", ((vigente_desde - timedelta(days=1)).isoformat(), t, f["origen"], f["destino"], desde))
            d = {"origen": f["origen"], "destino": f["destino"], "minutos": f["minutos"], "vigente_desde": desde if f["estado"] == "CAMBIA" else "2000-01-01",
                 "notas": R.texto(motivo)[:200], "activo": 1, "creado_por_cedula": usuario.get("cedula"), "creado_por_nombre": usuario.get("nombre"), "fecha_creacion": t}
            rid = con.execute(f"INSERT INTO tiempos_ruta_pilotos ({','.join(d)}) VALUES ({','.join('?' * len(d))})", list(d.values())).lastrowid
            db.registrar_auditoria(con, usuario, "CONTABILIDAD", "tiempos_ruta_pilotos", rid, "CREAR", None, f.get("actual"), f["minutos"], motivo)
    return len(nuevas), f"{len(nuevas)} ruta(s) guardadas."


# ============================================================
# Cuentas por pagar
# ============================================================
def df_cxp(empresa: str | None = None, incluir_pagadas=True) -> pd.DataFrame:
    """Cuentas con lo abonado, su semáforo y los días que faltan. NO PAGAR y PAGADA no llevan color de urgencia."""
    p = db.params_dict()
    df = db.df_sql("SELECT d.*, COALESCE((SELECT SUM(valor) FROM cxp_abonos a WHERE a.documento_id=d.id AND a.activo=1),0) abonado FROM cxp_documentos d "
                   "WHERE d.activo=1" + (" AND d.empresa=?" if empresa else "") + ("" if incluir_pagadas else " AND d.estado<>'PAGADA'") +
                   " ORDER BY COALESCE(d.vencimiento,'9999'), d.proveedor", (empresa,) if empresa else ())
    colores = [R6.semaforo_fecha(v, db.hoy(), p.get("cxp_dias_rojo"), p.get("cxp_dias_amarillo")) for v in df["vencimiento"]]
    df["semaforo"] = ["CERRADA" if e == "PAGADA" else c[0] for e, c in zip(df["estado"], colores)]
    df["dias"] = [None if e == "PAGADA" else c[1] for e, c in zip(df["estado"], colores)]
    return df


def recordatorios_cxp() -> list[dict]:
    """Cuentas que hay que mirar hoy: con recordatorio cumplido, vencidas o en rojo."""
    hoy = db.hoy().isoformat()
    df = df_cxp(incluir_pagadas=False)
    df = df[df["estado"] != "NO PAGAR"] if not df.empty else df
    return [f for f in db._lista(df) if (R.a_float(f["saldo"], 0) or 0) > 0 and
            (f["semaforo"] in ("VENCIDA", "ROJO") or (f.get("fecha_recordatorio") and f["fecha_recordatorio"] <= hoy))]


def _puede_cxp(usuario) -> bool:
    """La pantalla ya oculta los botones; aquí se vuelve a revisar para que nadie guarde sin permiso."""
    return usuario.get("rol") == "SISTEMA" or db.puede(usuario, "cxp", R.EDITAR)


def crear_cxp(d: dict, usuario) -> tuple[bool, str]:
    """Cuenta por pagar escrita a mano. d: empresa, moneda, proveedor, nit, documento, concepto, fecha_factura, vencimiento, valor_total,
    abono (opcional), metodo, fecha_recordatorio, tipo ('FACTURA', 'GASTO DE VIAJE' o 'ANTICIPO') y nota."""
    if not _puede_cxp(usuario):
        return False, "No tiene permiso para crear cuentas por pagar."
    valor, abono = R.a_float(d.get("valor_total")), R.a_float(d.get("abono"), 0.0) or 0.0
    if not R.texto(d.get("proveedor")):
        return False, "Escriba el proveedor."
    if valor is None or valor <= 0:
        return False, "Escriba cuánto hay que pagar (mayor que cero)."
    if not 0 <= abono <= valor:
        return False, "El abono no puede ser mayor que el valor."
    if R.parse_fecha(d.get("vencimiento")) is None:
        return False, "Escriba la fecha en que vence."
    if R.texto(d.get("documento")) and db.consulta("SELECT 1 FROM cxp_documentos WHERE activo=1 AND empresa=? AND documento=? AND UPPER(proveedor)=UPPER(?)",
                                                   (d["empresa"], R.texto(d["documento"]), R.texto(d["proveedor"]))):
        return False, "Ese documento de ese proveedor ya está registrado."
    fila = {k: d.get(k) for k in ("empresa", "moneda", "proveedor", "nit", "documento", "concepto", "fecha_factura", "vencimiento", "fecha_recordatorio", "nota")}
    fila.update({"valor_total": valor, "saldo": valor, "estado": "PENDIENTE", "origen": "MANUAL",
                 "codigo": {"GASTO DE VIAJE": "G", "ANTICIPO": "A"}.get(d.get("tipo"))})
    ok, msg, err = db.guardar_gestion("cxp_documentos", [fila], {}, [], usuario, "Registro a mano", "CONTABILIDAD")
    if not ok:
        return False, " ".join([msg, *err])
    if abono:
        did = db.consulta("SELECT MAX(id) n FROM cxp_documentos WHERE creado_por_cedula=? AND origen='MANUAL'", (usuario.get("cedula"),))[0]["n"]
        return abonar(did, abono, db.hoy(), d.get("metodo"), "Abono inicial", usuario)
    return True, "Cuenta por pagar registrada."


def abonar(documento_id: int, valor, fecha, metodo, nota, usuario) -> tuple[bool, str]:
    """Registra un abono y descuenta el saldo. Si queda en cero, la cuenta pasa a PAGADA."""
    if not _puede_cxp(usuario):
        return False, "No tiene permiso para registrar abonos."
    v, f = R.a_float(valor), R.parse_fecha(fecha)
    doc = db._fila_unica("SELECT * FROM cxp_documentos WHERE id=? AND activo=1", (int(documento_id),))
    if not doc:
        return False, "Esa cuenta ya no existe."
    saldo = R.a_float(doc["saldo"], 0.0) or 0.0
    if v is None or v <= 0:
        return False, "El abono debe ser mayor que cero."
    if v > saldo + 0.01:
        return False, f"El abono es mayor que lo que se debe ({saldo:,.0f}).".replace(",", ".")
    if f is None or f > db.hoy():
        return False, "La fecha del abono no puede ser futura."
    queda = round(saldo - v, 2)
    t = db.ahora_txt()
    with db.conexion(True) as con:
        aid = con.execute("INSERT INTO cxp_abonos (documento_id, fecha, valor, metodo, nota, activo, creado_por_cedula, creado_por_nombre, fecha_creacion) "
                          "VALUES (?,?,?,?,?,1,?,?,?)", (doc["id"], f.isoformat(), v, R.texto(metodo) or None, R.texto(nota)[:300] or None, usuario.get("cedula"),
                                                         usuario.get("nombre"), t)).lastrowid
        pagada = queda <= 0.005
        con.execute("UPDATE cxp_documentos SET saldo=?, estado=?, metodo_pago=?, fecha_pago=?, pagado_por=?, actualizado_por_cedula=?, fecha_actualizacion=? WHERE id=?",
                    (0 if pagada else queda, "PAGADA" if pagada else doc["estado"], R.texto(metodo) or None if pagada else doc["metodo_pago"],
                     f.isoformat() if pagada else None, usuario.get("nombre") if pagada else None, usuario.get("cedula"), t, doc["id"]))
        db.registrar_auditoria(con, usuario, "CONTABILIDAD", "cxp_abonos", aid, "CREAR", "valor", saldo, queda, nota or "Abono")
    return True, "Cuenta pagada por completo." if pagada else f"Abono guardado. Quedan por pagar {queda:,.0f}.".replace(",", ".")


def marcar_pagadas(ids: list[int], metodo, usuario) -> tuple[int, list[str]]:
    """Paga lo que falta de cada cuenta (un abono por el saldo). Devuelve (pagadas, errores)."""
    n, errores = 0, []
    for i in ids:
        d = db._fila_unica("SELECT saldo, proveedor FROM cxp_documentos WHERE id=? AND activo=1", (int(i),))
        if d and (R.a_float(d["saldo"], 0) or 0) <= 0:
            errores.append(f"{d['proveedor']}: es un anticipo o saldo a favor, no se paga.")
            continue
        ok, msg = abonar(i, d["saldo"] if d else 0, db.hoy(), metodo, "Pago total", usuario)
        n += 1 if ok else 0
        errores += [] if ok else [msg]
    return n, errores


def cambiar_estado_cxp(ids: list[int], estado: str, usuario, motivo: str) -> tuple[bool, str]:
    """PENDIENTE o NO PAGAR (por ejemplo, un gasto de viaje cuyo anticipo no está legalizado). Volver a pendiente deshace el «Pago total»."""
    if not _puede_cxp(usuario):
        return False, "No tiene permiso para cambiar cuentas por pagar."
    if estado not in ("PENDIENTE", "NO PAGAR") or not ids:
        return False, "Seleccione al menos una cuenta."
    t = db.ahora_txt()
    with db.conexion(True) as con:
        for i in ids:
            d = db._fila(con, "SELECT * FROM cxp_documentos WHERE id=? AND activo=1", (int(i),))
            if not d:
                continue
            saldo = R.a_float(d["saldo"], 0.0) or 0.0
            if d["estado"] == "PAGADA":
                for a in db._filas(con, "SELECT id, valor FROM cxp_abonos WHERE documento_id=? AND activo=1 AND nota='Pago total' AND fecha_creacion>=COALESCE(?,'')",
                                   (d["id"], d["fecha_carga"])):
                    con.execute("UPDATE cxp_abonos SET activo=0, actualizado_por_cedula=?, fecha_actualizacion=? WHERE id=?", (usuario.get("cedula"), t, a["id"]))
                    saldo += a["valor"]
            con.execute("UPDATE cxp_documentos SET estado=?, saldo=?, fecha_pago=NULL, pagado_por=NULL, metodo_pago=NULL, actualizado_por_cedula=?, fecha_actualizacion=? "
                        "WHERE id=?", (estado, saldo, usuario.get("cedula"), t, d["id"]))
            db.registrar_auditoria(con, usuario, "CONTABILIDAD", "cxp_documentos", d["id"], "EDITAR", "estado", d["estado"], estado, motivo)
    return True, f"{len(ids)} cuenta(s): {estado.lower()}."


def abonos_de(documento_id: int) -> pd.DataFrame:
    """Abonos de una cuenta por pagar, del más nuevo al más viejo."""
    return db.df_sql("SELECT id, fecha, valor, metodo, nota, creado_por_nombre FROM cxp_abonos WHERE documento_id=? AND activo=1 ORDER BY fecha, id", (int(documento_id),))


# ============================================================
# Anticipos y bolsa de combustible
# ============================================================
def anticipos(proveedores: list[str], desde: date, hasta: date, ruta_destino=False) -> dict[str, dict]:
    """{proveedor: tabla de anticipos} con el formato CONTROL ANTICIPO (ver rules_v6.filas_anticipo)."""
    out = {}
    for p in db.consulta("SELECT * FROM proveedores_combustible WHERE activo=1 ORDER BY nombre"):
        if p["nombre"] not in proveedores:
            continue
        movs = db.consulta("SELECT id, fecha, tipo, valor, nota FROM bolsa_combustible_movimientos WHERE activo=1 AND proveedor=?", (p["nombre"],))
        cons = db.consulta("SELECT id, fecha_consumo fecha, hora_min, recibo, matricula, producto, estacion, origen, destino, galones, valor_unit, valor_total, "
                           "numero_factura, observacion FROM combustible_tiquetes WHERE eliminado=0 AND proveedor=?", (p["nombre"],))
        out[p["nombre"]] = R6.filas_anticipo(movs, cons, desde, hasta, R.parse_fecha(p["bolsa_desde"]), ruta_destino)
    return out


def totales_anticipos(tablas: dict[str, dict]) -> dict:
    """Suma de todos los proveedores: saldo_inicial, ingresado, ajustes, consumido, saldo_final y sin_valor."""
    return {k: sum(t[k] for t in tablas.values()) for k in ("saldo_inicial", "ingresado", "ajustes", "consumido", "saldo_final", "sin_valor")}


def guardar_consolidado(tablas: dict[str, dict], desde: date, hasta: date, usuario) -> tuple[bool, str]:
    """Guarda una foto de los anticipos de ese periodo: aunque después cambien los recibos, este consolidado no cambia."""
    n = sum(len(t["filas"]) for t in tablas.values())
    if not n:
        return False, "No hay movimientos en ese periodo."
    crudo = json.dumps(tablas, ensure_ascii=False, default=lambda x: x.isoformat() if isinstance(x, (date, datetime)) else str(x)).encode("utf-8")
    d = {"titulo": R6.titulo_consolidado(desde, hasta), "periodo": R6.tipo_periodo(desde, hasta), "desde": desde.isoformat(), "hasta": hasta.isoformat(),
         "proveedores": ", ".join(tablas), "n_registros": n, "resumen": json.dumps(totales_anticipos(tablas)), "snapshot": gzip.compress(crudo),
         "sha256": hashlib.sha256(crudo).hexdigest(), "creado_por_cedula": usuario.get("cedula"), "creado_por_nombre": usuario.get("nombre"), "fecha_creacion": db.ahora_txt()}
    with db.conexion(True) as con:
        cid = con.execute(f"INSERT INTO bolsa_consolidados ({','.join(d)}) VALUES ({','.join('?' * len(d))})", list(d.values())).lastrowid
        db.registrar_auditoria(con, usuario, "CONTABILIDAD", "bolsa_consolidados", cid, "CREAR", None, None, {"titulo": d["titulo"], "registros": n}, "Consolidado guardado")
    return True, f"{d['titulo']} guardado ({n} movimientos)."


def consolidados_guardados(desde=None, hasta=None) -> pd.DataFrame:
    """Consolidados de combustible guardados cuyo periodo toca ese rango."""
    q, p = "SELECT id, titulo, periodo, desde, hasta, proveedores, n_registros, resumen, creado_por_nombre, fecha_creacion FROM bolsa_consolidados WHERE eliminado=0", ()
    if desde and hasta:
        q, p = q + " AND hasta>=? AND desde<=?", (str(desde), str(hasta))
    return db.df_sql(q + " ORDER BY desde DESC, id DESC", p)


def abrir_consolidado(cid: int) -> tuple[dict, dict]:
    """(tablas, datos) de un consolidado guardado, listo para volver a descargarlo."""
    r = db._fila_unica("SELECT * FROM bolsa_consolidados WHERE id=?", (int(cid),))
    crudo = gzip.decompress(r["snapshot"])
    tablas = json.loads(crudo)
    for t in tablas.values():
        for f in t["filas"]:
            for c in ("FECHA PAGO", "FECHA DE CONSUMO"):
                f[c] = R.parse_fecha(f[c]) if f.get(c) else None
    r["integro"] = hashlib.sha256(crudo).hexdigest() == r["sha256"]
    r.pop("snapshot")
    return tablas, r
