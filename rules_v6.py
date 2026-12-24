# -*- coding: utf-8 -*-
"""
Moon Aerolínea · Reglas de cálculo de la versión 6 (rules_v6.py)

Para qué sirve: cálculos puros (sin pantalla y sin base de datos): periodos y títulos de los informes, semáforos por fecha,
pago de pilotos en cualquier rango de días, tabla de anticipos de combustible y lectura del Excel de tiempos por ruta.
Como no tocan nada externo, son los más fáciles de probar: ver tests/test_reglas_v6.py.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta

import rules_engine as R

MES = {k: v.lower() for k, v in R.MESES_ES.items()}


# ============================================================
# Periodos y títulos
# ============================================================
def semana_de(f: date) -> tuple[date, date]:
    """Lunes y domingo de la semana de esa fecha."""
    lunes = f - timedelta(days=f.weekday())
    return lunes, lunes + timedelta(days=6)


def mes_de(f: date) -> tuple[date, date]:
    """Primer y último día del mes de esa fecha."""
    return f.replace(day=1), f.replace(day=calendar.monthrange(f.year, f.month)[1])


def tipo_periodo(desde: date, hasta: date) -> str:
    """Reconoce el rango: DIARIO, SEMANAL, MENSUAL, ANUAL, TOTAL o PERSONALIZADO."""
    if desde == hasta:
        return "DIARIO"
    if (desde, hasta) == mes_de(desde):
        return "MENSUAL"
    if (desde, hasta) == (date(desde.year, 1, 1), date(desde.year, 12, 31)):
        return "ANUAL"
    if (desde, hasta) == semana_de(desde):
        return "SEMANAL"
    return "TOTAL" if desde.year <= 2000 else "PERSONALIZADO"


def titulo_consolidado(desde: date, hasta: date) -> str:
    """Título del informe según el rango. Ejemplo: 1 al 31 de diciembre → «Consolidado diciembre 2026»."""
    t = tipo_periodo(desde, hasta)
    if t == "DIARIO":
        return f"Consolidado del día {desde.day} de {MES[desde.month]} de {desde.year}"
    if t == "MENSUAL":
        return f"Consolidado {MES[desde.month]} {desde.year}"
    if t == "ANUAL":
        return f"Consolidado año {desde.year}"
    if t == "SEMANAL":
        return f"Consolidado semana del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"
    return "Consolidado total" if t == "TOTAL" else f"Consolidado del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"


def texto_rango(desde: date | None, hasta: date | None) -> str:
    """'01/12/2026 al 31/12/2026' (o 'Toda la información' si no hay rango)."""
    if not desde or not hasta or desde.year <= 2000:
        return "Toda la información" + (f" hasta el {hasta:%d/%m/%Y}" if hasta else "")
    return f"{desde:%d/%m/%Y}" if desde == hasta else f"{desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"


# ============================================================
# Semáforo por fecha (cuentas por pagar y compras)
# ============================================================
ICONO_SEMAFORO = {"VENCIDA": "⚫", "ROJO": "🔴", "AMARILLO": "🟡", "VERDE": "🟢", "SIN FECHA": "⚪", "CERRADA": "✅"}
ORDEN_SEMAFORO = ("VENCIDA", "ROJO", "AMARILLO", "VERDE", "SIN FECHA", "CERRADA")


def semaforo_fecha(vence, hoy: date, rojo=5, amarillo=15) -> tuple[str, int | None]:
    """(color, días que faltan). VENCIDA: ya pasó · ROJO: faltan 'rojo' días o menos (incluye hoy) · AMARILLO: hasta 'amarillo' · VERDE."""
    f = R.parse_fecha(vence)
    if f is None:
        return "SIN FECHA", None
    dias = (f - hoy).days
    r, a = R.a_int(rojo, 5), R.a_int(amarillo, 15)
    r = 5 if r is None else r
    a = max(r, 15 if a is None else a)
    return ("VENCIDA" if dias < 0 else "ROJO" if dias <= r else "AMARILLO" if dias <= a else "VERDE"), dias


# ============================================================
# Pago de pilotos en un rango de días
# ============================================================
def pago_por_vuelo(vuelos: list[dict], tarifas: dict, bases: dict, base_general: float = 1800, hora_copiloto: float | None = None) -> list[dict]:
    """
    Reparte el pago de un MES vuelo por vuelo. Las 30 horas (1.800 minutos) que cubre el salario son del mes completo, así que los
    minutos pagos de un vuelo son los que pasan de esa base: max(0, acumulado − base) − max(0, acumulado anterior − base).

    vuelos   : del día 1 en adelante, en orden: [{fecha, hk, ruta, minutos, piloto, copiloto}] (piloto y copiloto = llave de la persona)
    tarifas  : {persona: valor de la hora} · bases: {persona: minutos que cubre el salario}
    hora_copiloto: solo si la empresa decide pagar los minutos en silla de copiloto a la tarifa de copiloto
    """
    acum, ganado, out = {}, {}, []
    for v in vuelos:
        fila = dict(v)
        m = R.a_int(v.get("minutos"), 0) or 0
        for silla in ("piloto", "copiloto"):
            p = v.get(silla)
            if not p:
                continue
            base = R.a_float(bases.get(p), base_general)
            base = base_general if base is None else base
            antes = acum.get(p, 0)
            acum[p] = antes + m
            pagos = max(0, acum[p] - base) - max(0, antes - base)
            hora = hora_copiloto if hora_copiloto is not None and silla == "copiloto" else R.a_float(tarifas.get(p))
            valor = pagos * (hora or 0) / 60
            ganado[p] = ganado.get(p, 0) + valor
            fila.update({f"acum_{silla}": acum[p], f"pagos_{silla}": pagos, f"valor_{silla}": valor, f"total_{silla}": ganado[p]})
        out.append(fila)
    return out


def resumen_en_rango(vuelos_pagados: list[dict], desde: date, hasta: date) -> dict:
    """{persona: {min_piloto, min_copiloto, acumulado, min_pagos, valor}} de los vuelos entre dos fechas.
    'acumulado' son los minutos que la persona lleva en el mes al terminar el rango."""
    out: dict = {}
    for v in vuelos_pagados:
        f = R.parse_fecha(v["fecha"])
        if f is None or not desde <= f <= hasta:
            continue
        for silla in ("piloto", "copiloto"):
            p = v.get(silla)
            if not p:
                continue
            r = out.setdefault(p, {"min_piloto": 0, "min_copiloto": 0, "acumulado": 0, "min_pagos": 0, "valor": 0.0})
            r[f"min_{silla}"] += R.a_int(v.get("minutos"), 0) or 0
            r["acumulado"] = max(r["acumulado"], v.get(f"acum_{silla}", 0))
            r["min_pagos"] += v.get(f"pagos_{silla}", 0)
            r["valor"] += v.get(f"valor_{silla}", 0.0)
    return out


def rutas_sin_tiempo(tramos: list[dict], rutas: list[dict]) -> dict:
    """{'MDE-PSO': cuántos vuelos} de las rutas voladas que no tienen tiempo fijo ni tiempo manual."""
    out: dict = {}
    for t in tramos:
        if R.a_float(t.get("tiempo_pilotos_min")) is not None:
            continue
        o, d = R.norm_iata(t.get("origen")), R.norm_iata(t.get("destino"))
        if o and d and R.minutos_ruta(rutas, o, d, t.get("fecha")) is None:
            out[f"{o}-{d}"] = out.get(f"{o}-{d}", 0) + 1
    return dict(sorted(out.items(), key=lambda x: (-x[1], x[0])))


def leer_tiempos(hojas: dict[str, list[list]]) -> list[dict]:
    """
    Encuentra la tabla de tiempos por ruta en un Excel, tenga o no hojas ocultas. hojas = {nombre: filas}.
    Reconoce «RUTA | TIEMPO» (hoja RUTAS de Contabilidad) y también «ORIGEN | DESTINO | MINUTOS».
    Devuelve [{ruta, origen, destino, minutos, hoja, error}].
    """
    mejor: list[dict] = []
    for nombre, filas in hojas.items():
        for i, fila in enumerate(filas[:40]):
            tit = [R.sin_tildes(R.texto(c)).upper() for c in fila]
            j_min = next((j for j, t in enumerate(tit) if "MINUTO" in t or ("TIEMPO" in t and "VUELO" not in t and "TOTAL" not in t and "MANUAL" not in t)), None)
            j_ruta = next((j for j, t in enumerate(tit) if t == "RUTA" or t.startswith("RUTA ")), None)
            j_o = next((j for j, t in enumerate(tit) if t == "ORIGEN"), None)
            j_d = next((j for j, t in enumerate(tit) if t == "DESTINO"), None)
            if j_min is None or (j_ruta is None and (j_o is None or j_d is None)):
                continue
            encontradas, vistas = [], {}
            for f in filas[i + 1:]:
                celda = lambda j: f[j] if j is not None and j < len(f) else None
                ruta = R.texto(celda(j_ruta)).upper().replace(" ", "") if j_ruta is not None else f"{R.texto(celda(j_o))}-{R.texto(celda(j_d))}".upper()
                if len(ruta) < 6 or "-" not in ruta:
                    continue
                o, d = (R.norm_iata(x) for x in ruta.split("-", 1))
                m = R.a_int(celda(j_min))
                err = "La ruta debe tener dos códigos de 3 letras" if not o or not d or len(o) != 3 or len(d) != 3 else \
                    "Los minutos deben estar entre 1 y 999" if m is None or not 0 < m < 1000 else None
                clave = f"{o}-{d}"
                if clave in vistas:
                    if vistas[clave] != m and m is not None:       # hoja de vuelos (la misma ruta con tiempos distintos): no es la tabla
                        encontradas = []
                        break
                    continue
                vistas[clave] = m
                encontradas.append({"ruta": clave, "origen": o, "destino": d, "minutos": m, "hoja": nombre, "error": err})
            if len(encontradas) > len(mejor):
                mejor = encontradas
            break
    return mejor


# ============================================================
# Anticipos de combustible (formato CONTROL ANTICIPO)
# ============================================================
COLUMNAS_ANTICIPO = ["FECHA PAGO", "VALOR", "FACTURA", "RECIBO", "FECHA DE CONSUMO", "MATRICULA", "PRODUCTO", "RUTA", "CONSUMO", "VALOR UNIT",
                     "VALOR TOTAL", "SALDO", "OBSERVACION"]


def filas_anticipo(movimientos: list[dict], consumos: list[dict], desde: date, hasta: date, inicio: date | None = None,
                   ruta_destino: bool = False) -> dict:
    """
    Arma la tabla de anticipos de UN proveedor como la lleva Contabilidad: cada pago va en la misma fila del consumo de ese día y
    SALDO = saldo anterior + pago − consumo.

    movimientos: recargas y ajustes [{id, fecha, tipo, valor, nota}] · consumos: recibos [{id, fecha, recibo, valor_total…}]
    inicio: fecha desde la que se descuentan recibos (vacío = desde el primer movimiento)
    ruta_destino: False → RUTA es el aeropuerto donde se tanqueó · True → el destino del vuelo
    Devuelve {'filas', 'saldo_inicial', 'ingresado', 'ajustes', 'consumido', 'saldo_final', 'sin_valor'}
    """
    fecha = lambda x: R.parse_fecha(x.get("fecha"))
    movs = sorted((m for m in movimientos if fecha(m)), key=lambda m: (fecha(m), m.get("id") or 0))
    if inicio is None and movs:
        inicio = fecha(movs[0])
    cons = sorted((c for c in consumos if fecha(c) and (inicio is None or fecha(c) >= inicio)),
                  key=lambda c: (fecha(c), R.a_int(c.get("hora_min"), 0) or 0, c.get("id") or 0))
    saldo = sum(R.a_float(m.get("valor"), 0.0) or 0.0 for m in movs if fecha(m) < desde) - \
        sum(R.a_float(c.get("valor_total"), 0.0) or 0.0 for c in cons if fecha(c) < desde)
    r = {"filas": [], "saldo_inicial": saldo, "ingresado": 0.0, "ajustes": 0.0, "consumido": 0.0, "sin_valor": 0}
    movs = [m for m in movs if desde <= fecha(m) <= hasta]
    cons = [c for c in cons if desde <= fecha(c) <= hasta]
    for f in sorted({fecha(x) for x in movs + cons}):
        pagos, recibos = [m for m in movs if fecha(m) == f], [c for c in cons if fecha(c) == f]
        for i in range(max(len(pagos), len(recibos))):
            m, c = (pagos[i] if i < len(pagos) else None), (recibos[i] if i < len(recibos) else None)
            entra = R.a_float((m or {}).get("valor"), 0.0) or 0.0
            sale = R.a_float((c or {}).get("valor_total"))
            r["ingresado" if (m or {}).get("tipo") != "AJUSTE" else "ajustes"] += entra
            r["consumido"] += sale or 0.0
            r["sin_valor"] += 1 if c and sale is None else 0
            saldo += entra - (sale or 0.0)
            c = c or {}
            nota = " · ".join(x for x in (("Ajuste: " if (m or {}).get("tipo") == "AJUSTE" else "") + R.texto((m or {}).get("nota")) if m else "",
                                          R.texto(c.get("observacion"))) if x.strip())
            r["filas"].append({"FECHA PAGO": f if m else None, "VALOR": entra if m else None, "FACTURA": c.get("numero_factura"),
                               "RECIBO": c.get("recibo"), "FECHA DE CONSUMO": f if c else None, "MATRICULA": c.get("matricula"),
                               "PRODUCTO": c.get("producto"), "RUTA": (c.get("destino") if ruta_destino else (c.get("estacion") or c.get("origen"))) if c else None,
                               "CONSUMO": R.a_float(c.get("galones")), "VALOR UNIT": R.a_float(c.get("valor_unit")), "VALOR TOTAL": sale,
                               "SALDO": saldo, "OBSERVACION": nota or None, "_recibo_id": c.get("id"), "_mov_id": (m or {}).get("id")})
    r["saldo_final"] = saldo
    return r
