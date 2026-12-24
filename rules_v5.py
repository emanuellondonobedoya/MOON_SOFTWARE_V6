# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Reglas de negocio de la versión 5 (rules_v5.py)

Para qué sirve: cálculos puros (sin pantalla y sin base de datos) para poder probarlos uno por uno.
  * Manifiesto de vuelo: pasajeros netos, carga en kilos y validaciones V1–V7.
  * Archivo Aerocivil: vuelo sugerido y redondeo de la carga.
  * Pago de pilotos: acumulado por vuelo y acumulado diario.
  * Combustible: bolsa por proveedor, reparto del IVA y factura electrónica XML de la DIAN.
  * Licencias (semáforo), cuentas por pagar, solicitudes y buzón anónimo.
"""
from __future__ import annotations

import calendar
import math
import re
import secrets
from datetime import date, timedelta

import rules_engine as R

LB_A_KG = 0.45359237


def redondear(v, dec: int = 0) -> float | None:
    """Redondeo mitad hacia arriba, como Excel. Ejemplo: redondear(361.5) → 362."""
    f = R.a_float(v)
    if f is None:
        return None
    m = 10 ** int(dec or 0)
    r = math.floor(f * m + 0.5 + 1e-9) / m
    return int(r) if not dec else r


# ============================================================
# Manifiesto de vuelo (peso y balance MO-A10-003)
# ============================================================
def carga_a_bordo_lb(m: dict) -> float | None:
    """Carga = casilla CARGA de BODEGA PPAL + casilla CARGA de POD. Nunca usa EQUIPAJE ni TOTAL."""
    a, b = R.a_float(m.get("bodega_carga_lb")), R.a_float(m.get("pod_carga_lb"))
    return None if a is None and b is None else (a or 0) + (b or 0)


def carga_a_bordo_kg(m: dict) -> float | None:
    """Kilos para la Aerocivil, con un decimal. Ejemplo: 362 lb + 435 lb = 797 lb → 361,5 kg."""
    lb = carga_a_bordo_lb(m)
    return None if lb is None else redondear(lb * LB_A_KG, 1)


def pax_neto(m: dict, restar_bebes: bool = False) -> int | None:
    """Pasajeros a bordo − tripadis − tránsitos. Los bebés (NIBRA) NO se restan: 'PASAJEROS A BORDO' ya no los incluye
    (manifiesto 4700 del 17/12/2026: 16 adultos + 2 niños = 18 a bordo y 1 bebé aparte)."""
    t = R.a_int(m.get("pax_total"))
    if t is None:
        return None
    v = t - (R.a_int(m.get("tripadis"), 0) or 0) - (R.a_int(m.get("pax_transito"), 0) or 0)
    if restar_bebes:
        v -= R.a_int(m.get("bebes"), 0) or 0
    return max(0, v)


def validar_manifiesto(m: dict, catalogo: dict | None = None, matriculas: set | None = None) -> list[dict]:
    """
    Revisa el manifiesto. Devuelve [{codigo, nombre, ok: True|False|None, detalle}]. ok=None = no hay datos para revisar.
    Nunca corrige un valor para que cuadre: solo avisa.
    catalogo: {numero_vuelo: {'origen','destino'}} · matriculas: {'HK-4844', …}
    """
    def n(c):
        return R.a_float(m.get(c))

    def igual(cod, nombre, izq, der, texto_izq, texto_der):
        ok = None if izq is None or der is None else abs(izq - der) < 0.5
        det = f"{texto_izq} = {_n(izq)} · {texto_der} = {_n(der)}"
        return {"codigo": cod, "nombre": nombre, "ok": ok, "detalle": det}

    def suma(*xs):
        return None if all(x is None for x in xs) else sum(x or 0 for x in xs)

    neto = None if n("pax_total") is None else n("pax_total") - (n("tripadis") or 0) - (n("pax_transito") or 0)
    out = [igual("V1", "Pasajeros que pagan", neto, n("pagan"), "A bordo − tripadis − tránsitos", "PAGAN"),
           igual("V2", "Pasajeros por zona", suma(n("zona_adulto"), n("zona_nimed")), n("pax_total"), "Adultos + niños", "A bordo"),
           igual("V3", "Carga", carga_a_bordo_lb(m), n("peso_carga_lb"), "Bodega + POD", "Peso de carga"),
           igual("V4", "Equipaje", suma(n("bodega_equipaje_lb"), n("pod_equipaje_lb")), n("peso_equipaje_lb"), "Bodega + POD",
                 "Peso de equipaje")]
    if n("_bodega_total") is not None or n("_pod_total") is not None:
        b = suma(n("bodega_equipaje_lb"), n("bodega_carga_lb"))
        p = suma(n("pod_equipaje_lb"), n("pod_carga_lb"))
        ok = all(t is None or s is None or abs(s - t) < 0.5 for s, t in ((b, n("_bodega_total")), (p, n("_pod_total"))))
        out.append({"codigo": "V5", "nombre": "Total de cada bodega", "ok": ok,
                    "detalle": f"Bodega {_n(b)} / {_n(n('_bodega_total'))} · POD {_n(p)} / {_n(n('_pod_total'))}"})
    nro, charter = R.normalizar_nro_vuelo(m.get("numero_vuelo"), m.get("matricula"))
    if catalogo is not None:
        ruta = catalogo.get(nro) if nro else None
        o, d = R.norm_iata(m.get("origen")), R.norm_iata(m.get("destino"))
        if charter:
            ok, det = True, "Vuelo chárter (número igual a la matrícula)"
        elif not ruta:
            ok, det = False, f"El vuelo {nro or 'sin número'} no está en el catálogo"
        else:
            ok = R.norm_iata(ruta.get("origen")) == o and R.norm_iata(ruta.get("destino")) == d
            det = f"Manifiesto {o}-{d} · catálogo {ruta.get('origen')}-{ruta.get('destino')}"
        out.append({"codigo": "V6", "nombre": "Vuelo en el catálogo", "ok": ok, "detalle": det})
    if matriculas is not None:
        mat = R.norm_matricula(m.get("matricula"))
        out.append({"codigo": "V7", "nombre": "Avión registrado", "ok": mat in matriculas, "detalle": mat or "Sin matrícula"})
    return out


def _n(v) -> str:
    """Número o cero."""
    return "—" if v is None else (str(int(v)) if float(v).is_integer() else f"{v:.1f}")


def manifiesto_valido(validaciones: list[dict]) -> tuple[int, str]:
    """(1, '') si ninguna validación falla; (0, motivos) si alguna falla."""
    malas = [f"{v['nombre']}: {v['detalle']}" for v in validaciones if v["ok"] is False]
    return (0, " · ".join(malas)) if malas else (1, "")


def salida_numerica(m: dict, valido: int) -> dict:
    """Los datos del manifiesto solo en números (sin LBS, PAX ni HK-)."""
    f = R.parse_fecha(m.get("fecha"))
    lb = carga_a_bordo_lb(m)
    return {"vlo": R.a_int(m.get("numero_vuelo")), "fecha": int(f.strftime("%Y%m%d")) if f else None,
            "matricula": R.a_int(R.digitos_matricula(m.get("matricula"))), "pax_a_bordo": R.a_int(m.get("pax_total")),
            "tripadis": R.a_int(m.get("tripadis"), 0), "pax_transito": R.a_int(m.get("pax_transito"), 0),
            "pagan": R.a_int(m.get("pagan")), "pax_neto": pax_neto(m), "zona_adulto": R.a_int(m.get("zona_adulto")),
            "zona_nimed": R.a_int(m.get("zona_nimed")), "zona_nibra": R.a_int(m.get("bebes")),
            "carga_bodega_lb": R.a_int(m.get("bodega_carga_lb")), "carga_pod_lb": R.a_int(m.get("pod_carga_lb")),
            "carga_lb": R.a_int(lb), "carga_kg": carga_a_bordo_kg(m),
            "equipaje_lb": R.a_int((R.a_float(m.get("bodega_equipaje_lb")) or 0) + (R.a_float(m.get("pod_equipaje_lb")) or 0)),
            "valido": valido}


def vuelo_sugerido(nro, origen, destino, hora_min, catalogo: dict) -> str | None:
    """Vuelo del catálogo más probable cuando el número leído no existe. Primero prueba 49xx→47xx (error frecuente de
    lectura: 4914 en vez de 4714) y si no, misma ruta y hora más cercana. Solo sugiere: nunca se cambia solo."""
    s, o, d = R.solo_digitos(nro), R.norm_iata(origen), R.norm_iata(destino)

    def ruta_ok(r):
        return R.norm_iata(r.get("origen")) == o and R.norm_iata(r.get("destino")) == d
    if len(s) == 4 and s.startswith("49") and ("47" + s[2:]) in catalogo and (not o or ruta_ok(catalogo["47" + s[2:]])):
        return "47" + s[2:]
    cand = [(k, r) for k, r in catalogo.items() if o and d and ruta_ok(r)]
    if not cand:
        return None
    h = R.a_int(hora_min)

    def dist(x):
        hr = R.parse_hora(x[1].get("hora"))
        return abs(hr - h) if hr is not None and h is not None else 9999
    return min(cand, key=lambda x: (dist(x), x[0]))[0]


# ============================================================
# Pago de pilotos: acumulado por vuelo y diario (hojas del Excel de Contabilidad)
# ============================================================
def acumulado_por_vuelo(tramos: list[dict], tarifas: dict, base: float = 1800, tarifa_silla: dict | None = None) -> list[dict]:
    """
    tramos en orden: [{fecha, hk, ruta, minutos, piloto, copiloto}] (piloto y copiloto = llave de la persona).
    tarifas: {persona: valor_hora}. tarifa_silla: {'piloto': v, 'copiloto': v} si se paga por silla y no por persona.
    Minutos pagos del vuelo = max(0, acumulado − base) − max(0, acumulado anterior − base).
    """
    acum: dict = {}
    ganado: dict = {}
    out = []
    for t in tramos:
        fila = {k: t.get(k) for k in ("fecha", "hk", "ruta", "minutos")}
        m = R.a_int(t.get("minutos"), 0) or 0
        for silla in ("piloto", "copiloto"):
            p = t.get(silla)
            fila[silla] = p
            if not p:
                continue
            antes = acum.get(p, 0)
            acum[p] = antes + m
            pagos = max(0, acum[p] - base) - max(0, antes - base)
            vh = R.a_float((tarifa_silla or {}).get(silla)) if tarifa_silla else R.a_float(tarifas.get(p))
            valor = pagos * (vh or 0) / 60
            ganado[p] = ganado.get(p, 0) + valor
            fila.update({f"acum_{silla}": acum[p], f"pagos_{silla}": pagos, f"valor_{silla}": valor, f"total_{silla}": ganado[p]})
        out.append(fila)
    return out


def acumulado_diario(tramos: list[dict], anio: int, mes: int, base: float = 1800) -> dict:
    """{persona: [minutos pagos acumulados al día 1, al día 2, …]} para todo el mes."""
    dias = calendar.monthrange(anio, mes)[1]
    por_dia: dict = {}
    for t in tramos:
        f = R.parse_fecha(t.get("fecha"))
        if not f or (f.year, f.month) != (anio, mes):
            continue
        for silla in ("piloto", "copiloto"):
            if t.get(silla):
                fila = por_dia.setdefault(t[silla], [0] * dias)
                fila[f.day - 1] += R.a_int(t.get("minutos"), 0) or 0
    out = {}
    for p, mins in por_dia.items():
        acum, serie = 0, []
        for m in mins:
            acum += m
            serie.append(max(0, int(acum - base)))
        out[p] = serie
    return out


# ============================================================
# Bolsa de combustible por proveedor
# ============================================================
def saldo_bolsa(movimientos: list[dict], consumos: list[dict], proveedor: dict, hoy: date) -> dict:
    """
    movimientos: [{fecha, tipo RECARGA|AJUSTE, valor, nota}] · consumos: recibos valorizados [{fecha, valor, galones, recibo…}].
    Saldo = recargas ± ajustes − consumos. Los consumos salen de los recibos: si se corrige un recibo, el saldo se corrige solo.
    Solo cuentan los consumos desde 'bolsa_desde' (o desde el primer movimiento registrado).
    """
    fechas = [R.parse_fecha(m.get("fecha")) for m in movimientos if R.parse_fecha(m.get("fecha"))]
    inicio = R.parse_fecha(proveedor.get("bolsa_desde")) or (min(fechas) if fechas else None)
    filas = [{"fecha": R.parse_fecha(m.get("fecha")), "orden": 0, "tipo": m.get("tipo"), "detalle": m.get("nota"),
              "valor": R.a_float(m.get("valor"), 0.0)} for m in movimientos]
    sin_valor = 0
    for c in consumos:
        f = R.parse_fecha(c.get("fecha"))
        if inicio is None or f is None or f < inicio:
            continue
        v = R.a_float(c.get("valor"))
        if v is None:
            sin_valor += 1
            continue
        filas.append({"fecha": f, "orden": 1, "tipo": "CONSUMO", "detalle": None, "valor": -v, "recibo": c.get("recibo"),
                      "ruta": c.get("ruta"), "galones": R.a_float(c.get("galones")), "matricula": c.get("matricula")})
    filas.sort(key=lambda x: (x["fecha"] or date.min, x["orden"]))
    saldo = 0.0
    for x in filas:
        saldo += x["valor"]
        x["saldo"] = saldo
    cons = [x for x in filas if x["tipo"] == "CONSUMO"]
    recientes = [x for x in cons if x["fecha"] and x["fecha"] > hoy - timedelta(days=30) and x["fecha"] <= hoy]
    # Promedio diario de los últimos 30 días (o desde que empezó la bolsa, si es más nueva)
    ventana = min(30, max(1, (hoy - inicio).days + 1)) if inicio else 30
    diario = -sum(x["valor"] for x in recientes) / ventana if recientes else 0.0
    dias = saldo / diario if diario > 0 else None
    lp, ld = R.a_float(proveedor.get("limite_pesos")), R.a_float(proveedor.get("limite_dias"))
    if inicio is None:
        estado = "SIN BOLSA"
    elif saldo <= 0:
        estado = "ROJO"
    elif (lp is not None and saldo < lp) or (ld is not None and dias is not None and dias < ld):
        estado = "AMARILLO"
    else:
        estado = "VERDE"
    return {"saldo": saldo, "estado": estado, "movimientos": filas, "diario": diario, "dias": dias, "sin_valor": sin_valor,
            "hoy": -sum(x["valor"] for x in cons if x["fecha"] == hoy),
            "mes": -sum(x["valor"] for x in cons if x["fecha"] and (x["fecha"].year, x["fecha"].month) == (hoy.year, hoy.month)),
            "inicio": inicio}


def repartir_iva(iva_total, recibos: list[dict]) -> dict:
    """Reparte el IVA certificado en la factura entre sus recibos según los galones. Devuelve {id: {iva, sin_iva}}.
    No usa porcentajes: la base del IVA del combustible no es visible (impuestos, tasas y márgenes)."""
    iva = R.a_float(iva_total)
    total = sum(R.a_float(r.get("galones"), 0) or 0 for r in recibos)
    if iva is None or total <= 0:
        return {}
    out, asignado = {}, 0
    for i, r in enumerate(recibos):
        parte = round(iva - asignado) if i == len(recibos) - 1 else round(iva * (R.a_float(r.get("galones"), 0) or 0) / total)
        asignado += parte
        vt = R.a_float(r.get("valor_total"))
        out[r["id"]] = {"iva_valor": parte, "valor_sin_iva": None if vt is None else vt - parte}
    return out


def leer_factura_xml(raw: bytes) -> dict:
    """Factura electrónica de la DIAN (XML UBL 2.1), sola o dentro del 'AttachedDocument'.
    Devuelve {numero, fecha, nit, proveedor, galones, base, iva, total}."""
    import xml.etree.ElementTree as ET
    if b"<!DOCTYPE" in raw[:4000].upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("El XML trae instrucciones no permitidas. Descárguelo de nuevo desde la DIAN.")
    try:
        raiz = ET.fromstring(raw.lstrip(b"\xef\xbb\xbf").strip())
    except ET.ParseError:
        raise ValueError("El archivo no es un XML válido.") from None

    def local(e):
        return e.tag.rsplit("}", 1)[-1]
    if local(raiz) == "AttachedDocument":
        interno = next((e.text for e in raiz.iter() if local(e) == "Description" and e.text and "<Invoice" in e.text), None)
        if not interno:
            raise ValueError("El XML no contiene una factura.")
        return leer_factura_xml(interno.strip().encode("utf-8"))
    if local(raiz) != "Invoice":
        raise ValueError("El XML no es una factura electrónica.")

    def hijo(e, *ruta):
        for r in ruta:
            e = next((x for x in e if local(x) == r), None) if e is not None else None
        return e

    def txt(e):
        return (e.text or "").strip() if e is not None else None
    prov = hijo(raiz, "AccountingSupplierParty", "Party", "PartyTaxScheme")
    iva = 0.0
    for t in [x for x in raiz if local(x) == "TaxTotal"]:
        subs = [s for s in t if local(s) == "TaxSubtotal"]
        for s in subs:
            nombre = R.texto(txt(hijo(s, "TaxCategory", "TaxScheme", "Name"))).upper()
            codigo = R.texto(txt(hijo(s, "TaxCategory", "TaxScheme", "ID")))
            if codigo == "01" or "IVA" in nombre:
                iva += float(txt(hijo(s, "TaxAmount")) or 0)
    galones = 0.0
    for li in [x for x in raiz if local(x) == "InvoiceLine"]:
        galones += float(txt(hijo(li, "InvoicedQuantity")) or 0)
    tot = hijo(raiz, "LegalMonetaryTotal")
    return {"numero": txt(hijo(raiz, "ID")), "fecha": R.parse_fecha(txt(hijo(raiz, "IssueDate"))),
            "nit": R.solo_digitos(txt(hijo(prov, "CompanyID"))) or None, "proveedor": txt(hijo(prov, "RegistrationName")),
            "galones": round(galones, 2) or None, "base": float(txt(hijo(tot, "LineExtensionAmount")) or 0),
            "iva": iva, "total": float(txt(hijo(tot, "PayableAmount")) or 0)}


# ============================================================
# Licencias y cursos
# ============================================================
SEMAFORO = {"VENCIDA": ("⚫", 0), "URGENTE": ("🔴", 1), "PRÓXIMA": ("🟡", 2), "VIGENTE": ("🟢", 3), "SIN FECHA": ("⚪", 4)}


def sumar_meses(f: date, meses: int) -> date:
    """31/01 + 1 mes → 28/02 (último día válido)."""
    n = f.month - 1 + int(meses)
    a, m = f.year + n // 12, n % 12 + 1
    return date(a, m, min(f.day, calendar.monthrange(a, m)[1]))


def semaforo_licencia(vence, hoy: date, aviso=30, preaviso=30) -> tuple[str, int | None]:
    """≤0 días VENCIDA · menos que el aviso URGENTE · menos que aviso+preaviso PRÓXIMA · si no VIGENTE."""
    f = R.parse_fecha(vence)
    if f is None:
        return "SIN FECHA", None
    dias = (f - hoy).days
    a = R.a_int(aviso, 30)
    a = 30 if a is None else a
    p = R.a_int(preaviso, 30)
    p = 30 if p is None else p
    if dias <= 0:
        return "VENCIDA", dias
    if dias < a:
        return "URGENTE", dias
    return ("PRÓXIMA" if dias < a + p else "VIGENTE"), dias


def separar_cedulas(texto: str) -> list[str]:
    """Cédulas pegadas una por línea o separadas por coma, punto y coma o espacio (admite puntos de miles). Sin repetir."""
    out = []
    for p in re.split(r"[\s,;]+", str(texto or "")):
        c = R.solo_digitos(p)
        if len(c) >= 5 and c not in out:
            out.append(c)
    return out


def enlace_whatsapp(numero) -> str | None:
    """'300 123 4567' → 'https://wa.me/573001234567'."""
    n = R.solo_digitos(numero)
    if len(n) == 10:
        n = "57" + n
    return f"https://wa.me/{n}" if 11 <= len(n) <= 15 else None


# ============================================================
# Cuentas por pagar
# ============================================================
CAMPOS_CXP = {"nit": "NIT", "proveedor": "Proveedor", "codigo": "Tipo (V/P/G/A)", "documento": "Documento",
              "vencimiento": "Vencimiento", "saldo": "Saldo"}
_ALIAS_CXP = {"nit": ("nit", "identificacion", "tercero nit"), "proveedor": ("proveedor", "nombre", "tercero", "razon social"),
              "codigo": ("v/p", "tipo", "codigo"), "documento": ("documento", "factura", "comprobante"),
              "vencimiento": ("vencimiento", "vence", "fecha venc"), "saldo": ("saldo", "valor", "total")}
# Significado visto en el reporte de Contabilidad: V = vencida, P = por vencer, G = gasto de viaje, A = anticipo / saldo a favor
CODIGOS_CXP = {"V": "Vencida", "P": "Por vencer", "G": "Gasto de viaje", "A": "Anticipo o saldo a favor"}


def detectar_columnas_cxp(encabezados: list) -> dict:
    """Reconoce las columnas del reporte de Siigo por su título."""
    out, usados = {}, set()
    for campo, alias in _ALIAS_CXP.items():
        for a in alias:
            h = next((e for e in encabezados if e not in usados and a in R.sin_tildes(str(e)).lower()), None)
            if h is not None:
                out[campo] = h
                usados.add(h)
                break
    return out


def grupo_cxp(d: dict) -> str:
    """ANTICIPO (saldo negativo o código A) · GASTO DE VIAJE (código G) · FACTURA."""
    if (R.a_float(d.get("saldo"), 0) or 0) < 0 or R.texto(d.get("codigo")).upper() == "A":
        return "ANTICIPO"
    return "GASTO DE VIAJE" if R.texto(d.get("codigo")).upper() == "G" else "FACTURA"


def resumen_cxp(docs: list[dict], hoy: date) -> dict:
    """Indicadores del tablero de Contabilidad. Gastos de viaje y anticipos quedan fuera del total por pagar."""
    r = {"total": 0.0, "vencido": 0.0, "por_vencer": 0.0, "por_vencer_7": 0.0, "viajes": 0.0, "anticipos": 0.0,
         "antiguedad": {"0 a 30 días": 0.0, "31 a 60 días": 0.0, "61 a 90 días": 0.0, "Más de 90 días": 0.0}, "semanas": {}}
    for d in docs:
        if d.get("estado") == "PAGADA":
            continue
        s, g = R.a_float(d.get("saldo"), 0) or 0, grupo_cxp(d)
        if g == "ANTICIPO":
            r["anticipos"] += s
            continue
        if g == "GASTO DE VIAJE" or d.get("estado") == "NO PAGAR":
            r["viajes"] += s
            continue
        r["total"] += s
        f = R.parse_fecha(d.get("vencimiento"))
        if f and f < hoy:
            r["vencido"] += s
            m = (hoy - f).days
            r["antiguedad"]["0 a 30 días" if m <= 30 else "31 a 60 días" if m <= 60 else "61 a 90 días" if m <= 90 else "Más de 90 días"] += s
        else:
            r["por_vencer"] += s
            if f:
                if (f - hoy).days <= 7:
                    r["por_vencer_7"] += s
                lunes = f - timedelta(days=f.weekday())
                r["semanas"][lunes] = r["semanas"].get(lunes, 0) + s
    return r


# ============================================================
# Solicitudes y buzón
# ============================================================
FLUJO = {"PQRS": {"PENDIENTE": ("EN TRÁMITE", "RESUELTO", "RECHAZADO"), "EN TRÁMITE": ("RESUELTO", "RECHAZADO")},
         "COMPRA": {"SOLICITADA": ("APROBADA", "RECHAZADA"), "APROBADA": ("EN COMPRA", "RECHAZADA"), "EN COMPRA": ("ENTREGADA", "RECHAZADA")}}
ESTADO_INICIAL = {"PQRS": "PENDIENTE", "COMPRA": "SOLICITADA"}
CERRADOS = ("RESUELTO", "RECHAZADO", "ENTREGADA", "RECHAZADA")
EXIGE_RESPUESTA = ("RESUELTO", "RECHAZADO", "RECHAZADA")
ICONO_SOL = {"PENDIENTE": "🟠", "SOLICITADA": "🟠", "EN TRÁMITE": "🔵", "APROBADA": "🔵", "EN COMPRA": "🔵", "RESUELTO": "🟢",
             "ENTREGADA": "🟢", "RECHAZADO": "🔴", "RECHAZADA": "🔴"}


def validar_cambio_estado(familia: str, actual: str, nuevo: str, comentario: str) -> str | None:
    """None si el cambio se permite; si no, el motivo en lenguaje claro."""
    if nuevo not in FLUJO.get(familia, {}).get(actual, ()):
        return f"No se puede pasar de {actual} a {nuevo}."
    if nuevo in EXIGE_RESPUESTA and len(R.texto(comentario)) < 5:
        return "Escriba la respuesta para quien hizo la solicitud."
    return None


def dias_habiles(desde: date, hasta: date) -> int:
    """Días de lunes a viernes transcurridos entre dos fechas (sin contar el primer día)."""
    n, d = 0, desde
    while d < hasta:
        d += timedelta(days=1)
        n += d.weekday() < 5
    return n


_LETRAS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"      # sin I, O, 0 ni 1 para que no se confundan al copiarlo


def codigo_seguimiento() -> str:
    """Código aleatorio para seguir una denuncia sin identificarse. Ejemplo: BZ-7K3F-9QX2-HM4T."""
    return "BZ-" + "-".join("".join(secrets.choice(_LETRAS) for _ in range(4)) for _ in range(3))


def normalizar_codigo(c) -> str:
    """Código de seguimiento en su forma BZ-XXXX-XXXX-XXXX."""
    s = re.sub(r"[^A-Z0-9]", "", str(c or "").upper())
    s = s[2:] if s.startswith("BZ") else s
    return "BZ-" + "-".join(s[i:i + 4] for i in range(0, len(s), 4))
