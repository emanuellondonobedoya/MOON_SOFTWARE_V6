# -*- coding: utf-8 -*-
"""Pruebas del motor de reglas (lógica pura, sin base de datos)."""
from datetime import date, datetime

import pytest

import rules_engine as R


# ---------------- Normalizadores ----------------
@pytest.mark.parametrize("entrada,esperado", [("0555", 355), ("5:55", 355), ("05:55", 355), ("5h55", 355), ("23:59", 1439), ("25:00", None), ("", None)])
def test_parse_hora(entrada, esperado):
    assert R.parse_hora(entrada) == esperado


@pytest.mark.parametrize("entrada", ["18/11/2026", "2026-11-18", "18112026"])
def test_parse_fecha(entrada):
    assert R.parse_fecha(entrada) == date(2026, 11, 18)


def test_matricula_y_decimales():
    assert R.norm_matricula("hk4350") == "HK-4350"
    assert R.a_float("1.234,5") == 1234.5 and R.a_float("6.70") == 6.7 and R.a_float("19.500") == 19500


def test_enum_se_compara_en_mayusculas():
    """Regresión: editar RII, estado o tipo de vuelo no puede dejar la celda en blanco."""
    assert R.normalizar_valor("enum:SI|NO", "si") == "SI"
    assert R.normalizar_valor("enum:R|A|C", "c") == "C"
    assert R.normalizar_valor("enum:ABIERTO|CERRADO", "otro") is None


# ---------------- Fórmulas seguras ----------------
def test_formula_segura_rechaza_codigo():
    for malicioso in ("__import__('os').system('x')", "open('a')", "(1).__class__", "lambda: 1"):
        assert R.validar_formula(malicioso, ("x",)) is not None


def test_formula_division_por_cero_no_rompe():
    val, err = R.evaluar_formula("galones / precio_galon", {"galones": 10, "precio_galon": 0})
    assert val is None or val == 0 or err


def test_valor_combustible_formula_y_pendiente():
    assert R.valor_combustible(100, 15000)[0] == 1_500_000
    assert R.valor_combustible(100, 15000, "galones*precio_galon*(1+iva_pct/100)")[0] is None   # iva en blanco = pendiente
    assert R.valor_combustible(100, 15000, "galones*precio_galon*(1+iva_pct/100)", {"iva_pct": 19})[0] == 1_785_000


# ---------------- Tarifas ----------------
TARIFAS = [{"id": 1, "producto": "JET A1", "estacion": None, "vigente_desde": "2026-01-01", "precio_galon": 14000},
           {"id": 2, "producto": "JET A1", "estacion": "EOH", "vigente_desde": "2026-11-01", "precio_galon": 15200},
           {"id": 3, "producto": "JET A1", "estacion": None, "vigente_desde": "2026-11-15", "precio_galon": 14500},
           {"id": 4, "producto": "JET A1", "estacion": "UIB", "vigente_desde": "2026-01-01", "vigente_hasta": "2026-06-30", "precio_galon": 16000}]


@pytest.mark.parametrize("estacion,fecha,precio", [("EOH", "2026-11-20", 15200), ("UIB", "2026-11-20", 14500),
                                                    ("UIB", "2026-03-01", 16000), ("CAQ", "2026-11-10", 14000)])
def test_precio_por_estacion_y_vigencia(estacion, fecha, precio):
    assert R.precio_combustible_vigente(TARIFAS, "JET A1", estacion, fecha)[0] == precio


def test_sin_tarifa_queda_pendiente():
    assert R.precio_combustible_vigente(TARIFAS, "AVGAS 100LL", "EOH", "2026-11-20") == (None, None)


def test_tarifa_personal_prevalece_en_liquidacion():
    cat, pers = R.tarifas_tripulacion_periodo([{"id": 1, "categoria": "PTL", "valor_hora": 250000, "vigente_desde": "2000-01-01"},
                                               {"id": 2, "cedula": "111222333", "valor_hora": 300000, "vigente_desde": "2026-11-01"}],
                                              "2026-11-01", "2026-11-30")
    filas = R.liquidar_tripulacion([{"cedula": "111222333", "nombre": "A", "rol_vuelo": "PTL", "minutos": 1860}],
                                   {"min_smlv": 1800, "tarifa_ptl": cat["PTL"], "tarifas_personas": pers, "formula_total": "min_excedentes * valor_minuto"})
    assert filas[0]["VALOR HORA"] == 300000 and filas[0]["TOTAL A PAGAR (COP)"] == 300000


# ---------------- TIEMPO PILOTOS ----------------
def test_tiempo_pilotos_modos():
    t = {"tiempo_vuelo_min": 26, "tiempo_total_min": 34}
    assert R.tiempo_pilotos_efectivo(t, {"modo": "MANUAL"}) == (None, "PENDIENTE")
    assert R.tiempo_pilotos_efectivo(t, {"modo": "FORMULA", "formula": "tiempo_total + 5"}) == (39, "FORMULA")
    assert R.tiempo_pilotos_efectivo({**t, "tiempo_pilotos_min": 45}, {"modo": "FORMULA", "formula": "1"}) == (45, "MANUAL")
    rangos = [{"desde": 0, "hasta": 30, "resultado": "45"}, {"desde": 31, "hasta": None, "resultado": "tiempo_vuelo + 15"}]
    assert R.tiempo_pilotos_efectivo(t, {"modo": "RANGOS", "rangos": rangos, "base": "tiempo_vuelo"}) == (45, "RANGO")


# ---------------- Permisos ----------------
def test_permisos_por_rol_y_explicitos():
    assert R.nivel_efectivo("OPERACIONES", "tarifas") == R.EDITAR          # Operaciones edita precios
    assert R.nivel_efectivo("OPERACIONES", "formulas") == R.NINGUNO        # pero no fórmulas
    assert R.nivel_efectivo("CONTABILIDAD", "formulas") == R.EDITAR
    assert R.nivel_efectivo("COLABORADOR", "tablero", explicitos={"tablero": R.VER}) == R.VER
    assert R.nivel_efectivo("CONTABILIDAD", "contabilidad", es_director=1, area="CONTABILIDAD") == R.DIRECTOR
    assert R.nivel_efectivo("GERENCIA", "oma") == R.MAESTRO


def test_delegacion_de_director():
    d = {"cedula": "1", "rol": "CONTABILIDAD", "area": "CONTABILIDAD", "es_director": 1,
         "permisos": R.permisos_completos("CONTABILIDAD", 1, "CONTABILIDAD")}
    e = {"cedula": "2", "rol": "CONTABILIDAD", "area": "CONTABILIDAD", "es_director": 0}
    assert R.validar_delegacion(d, e, "contabilidad", R.VER) is None
    assert R.validar_delegacion(d, e, "oma", R.VER) is not None            # no dirige OMA
    assert R.validar_delegacion(d, e, "contabilidad", R.DIRECTOR) is not None   # no nombra directores
    assert R.validar_delegacion(d, {**e, "area": "OPERACIONES"}, "contabilidad", R.VER) is not None
    assert R.validar_delegacion(d, d, "contabilidad", R.VER) is not None   # no a sí mismo


# ---------------- OKR / KPI ----------------
def test_progreso_y_cumplimiento():
    assert R.progreso_kr(0, 100, 50) == 0.5
    assert R.progreso_kr(10, 2, 4, "MENOR") == 0.75
    assert R.progreso_kr(0, 100, None) is None
    assert R.cumplimiento_kpi(95, 100) == 0.95 and R.cumplimiento_kpi(5, 4, "MENOR") == 0.8
    assert R.semaforo(1.0) == "VERDE" and R.semaforo(0.92) == "AMARILLO" and R.semaforo(0.5) == "ROJO"


def test_tareas_y_puntaje_final():
    t = R.evaluar_tareas([{"estado": "CUMPLIDA"}, {"estado": "PENDIENTE", "fecha_limite": "2026-11-01"},
                          {"estado": "CUMPLIDA", "validacion_director": "RECHAZADA"}, {"estado": "PENDIENTE", "fecha_limite": "2026-12-30"}],
                         date(2026, 11, 30))
    assert (t["cumplidas"], t["vencidas"], t["rechazadas"], t["pendientes"]) == (1, 1, 1, 1)
    assert round(t["puntaje"], 3) == round(1 / 3, 3)
    assert R.puntaje_final({"okr": 1.0, "kpi": None, "tareas": 0.5, "director": None}, {"okr": 50, "kpi": 30, "tareas": 20, "director": 0}) == pytest.approx(85.7, 0.1)
    assert R.puntaje_final({"okr": None}) is None


def test_periodos():
    assert R.rango_periodo("2026-T4") == (date(2026, 10, 1), date(2026, 12, 31))
    assert R.meses_de_periodo("2026-T1") == ["2026-01", "2026-02", "2026-03"]
    assert R.periodos_futuros(date(2026, 11, 30))[:2] == ["2027-T1", "2027-T2"]


# ---------------- Peso y balance ----------------
def test_peso_despegue_y_margen():
    tow, det, falt = R.peso_despegue(4500, 2, 85, 15, 80, 1, None, 300, 0, 1500)
    assert falt == [] and tow == pytest.approx(6770.4, 0.1)
    assert R.peso_despegue(None, 2, 85, 15, 80)[0] is None                  # falta el peso vacío: pendiente, no se inventa
    assert R.margen_peso(7100, 7350, 7000) == (7000, -100.0, "EXCEDE")


# ---------------- Itinerario ----------------
def test_itinerario_alerta_por_soporte_faltante():
    prog = [{"id": 1, "fecha": "2026-11-29", "numero_vuelo": "8501", "origen": "EOH", "destino": "UIB", "hora_salida_min": 420, "hora_llegada_min": 480}]
    tr = [{"id": 10, "fecha": "2026-11-29", "numero_vuelo": "8501", "origen": "EOH", "destino": "UIB", "hora_salida_min": 425}]
    res, no_prog = R.cruzar_itinerario(prog, tr, [], datetime(2026, 11, 30, 8, 0))
    assert res[0]["tramo_id"] == 10 and res[0]["faltantes"] == "Ficha / cierre" and res[0]["alerta"] and not no_prog


# ---------------- Proveedor (Terpel) y Siigo ----------------
def test_deteccion_columnas_y_conciliacion_3_vias():
    mapa = R.detectar_columnas_factura(["Fecha Entrega", "No. Remisión", "Aeropuerto", "Cantidad (Gal)", "Vr. Unitario", "Valor Total"])
    assert mapa["recibo"] == "No. Remisión" and mapa["galones"] == "Cantidad (Gal)" and mapa["precio_galon"] == "Vr. Unitario"
    fac = [R.normalizar_fila_factura({"Fecha Entrega": "18/11/2026", "No. Remisión": "56923", "Aeropuerto": "EOH",
                                      "Cantidad (Gal)": "90", "Vr. Unitario": "15200", "Valor Total": "1368000"}, mapa)]
    tiq = [{"id": 7, "recibo": "EOH Nº56923", "fecha_consumo": "2026-11-18", "galones": 90.4, "estacion": "EOH", "matricula": "HK-4854"}]
    r = R.conciliar_facturas(fac, tiq, {7: {"estado": "CONCILIADO"}})
    assert r[0]["tiquete_id"] == 7 and r[0]["estado_3v"] == "CONCILIADO 3 VÍAS"


def test_asientos_siigo_cuadran_y_avisan_pendientes():
    cfg = {"tipo_comprobante": "CC-1", "cuenta_gasto_combustible": "61350501", "cuenta_proveedor": "22050501", "nit_proveedor": "800000000",
           "cuenta_gasto_honorarios": "51101001", "cuenta_honorarios_por_pagar": "23352501", "cuenta_retencion_honorarios": "23651501",
           "retencion_honorarios_pct": 10}
    lineas = R.asientos_combustible([{"id": 1, "fecha_consumo": "2026-11-18", "matricula": "HK-4854", "valor_total": 1368000, "galones": 90}], cfg)
    lineas += R.asientos_honorarios([{"CEDULA": "1000123456", "NOMBRE": "Diego", "CATEGORIA": "PTL", "TOTAL A PAGAR (COP)": 750000}], "2026-11", cfg, 2)
    assert R.validar_asientos(lineas) == []
    assert R.validar_asientos(R.asientos_combustible([{"id": 1, "fecha_consumo": "2026-11-18", "valor_total": 10}], {}))  # cuentas en blanco: avisa
    enc, filas = R.filas_siigo(lineas, R.SIIGO_LAYOUT_DEFECTO)
    assert enc[0] == "Tipo de comprobante" and len(filas) == len(lineas)


def test_layout_desde_plantilla_siigo():
    lay = dict(R.layout_desde_encabezados(["Tipo de comprobante", "Consecutivo comprobante", "Código cuenta contable",
                                           "Identificación tercero", "Débito", "Crédito", "Código centro/subcentro de costos"]))
    assert lay["Consecutivo comprobante"] == "consecutivo" and lay["Código cuenta contable"] == "cuenta"
    assert lay["Código centro/subcentro de costos"] == "centro_costo"
