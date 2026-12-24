# -*- coding: utf-8 -*-
"""
Pruebas «golden» de la versión 5: casos con resultado conocido.

Las que necesitan archivos reales de la empresa (manifiesto en PDF, nómina de octubre, catálogo de vuelos)
solo corren si se indica la carpeta local con la variable MOON_GOLDEN_DIR. Esos archivos NUNCA van en el
repositorio ni en el zip: contienen nombres y cédulas de empleados.
"""
import os
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

import rules_v5 as RV
import datos_v5 as DV

HOY = date(2026, 12, 22)
GOLDEN = Path(os.environ["MOON_GOLDEN_DIR"]) if os.environ.get("MOON_GOLDEN_DIR") else None


def test_semaforo_licencias_umbrales():
    assert RV.semaforo_licencia(HOY + timedelta(days=0), HOY)[0] == "VENCIDA"
    assert RV.semaforo_licencia(HOY - timedelta(days=3), HOY)[0] == "VENCIDA"
    assert RV.semaforo_licencia(HOY + timedelta(days=15), HOY)[0] == "URGENTE"
    assert RV.semaforo_licencia(HOY + timedelta(days=45), HOY)[0] == "PRÓXIMA"
    assert RV.semaforo_licencia(HOY + timedelta(days=90), HOY)[0] == "VIGENTE"


def test_carga_manifiesto_lb_a_kg_guia():
    # Caso de referencia del manifiesto GUIA: BODEGA PPAL CARGA 562 lb + POD CARGA 322 lb = 884 lb → 401 kg
    m = {"bodega_carga_lb": 562, "pod_carga_lb": 322, "equipaje_lb": 999, "total_lb": 9999}
    assert RV.carga_a_bordo_lb(m) == 884
    assert RV.redondear(RV.carga_a_bordo_kg(m), 0) == 401


def test_carga_nunca_usa_equipaje_ni_total():
    m = {"equipaje_lb": 500, "total_lb": 800}
    assert RV.carga_a_bordo_lb(m) is None


def test_codigo_seguimiento_formato():
    cod = RV.codigo_seguimiento()
    assert re.fullmatch(r"BZ-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}", cod)
    assert RV.normalizar_codigo(cod.lower()) == cod


def test_whatsapp_colombia():
    assert RV.enlace_whatsapp("3001234567") == "https://wa.me/573001234567"


def test_bitacora_apagada_por_defecto(base):
    assert int(base.get_param("bitacora_activa") or 0) == 0


def test_modulos_apagados_por_defecto(base):
    assert DV.modulo_activo("oma") is False
    assert DV.modulo_activo("bolsa") is True


def test_apagar_modulo_no_borra_datos(base, gerencia):
    act = dict(base.get_param("modulos_activos") or {})
    act["cxp"] = False
    base.set_param("modulos_activos", act, gerencia, "prueba", "GERENCIA")
    assert DV.modulo_activo("cxp") is False
    act["cxp"] = True
    base.set_param("modulos_activos", act, gerencia, "prueba", "GERENCIA")
    assert DV.modulo_activo("cxp") is True


def test_buzon_anonimo_no_guarda_identidad(base):
    ok, codigo = DV.crear_caso(None, "Denuncia", "Texto de prueba del buzón", [], [])
    assert ok and codigo.startswith("BZ-")
    fila = dict(base.consulta("SELECT * FROM buzon_casos ORDER BY id DESC LIMIT 1")[0])
    assert fila["anonimo"] == 1
    assert fila["cedula"] is None and fila["nombre"] is None
    assert "1000000000" not in str(fila)  # no aparece ninguna cédula de prueba


# ---------- Pruebas que necesitan archivos reales (solo si MOON_GOLDEN_DIR está definida) ----------

@pytest.mark.skipif(GOLDEN is None or not (GOLDEN / "GUIA.pdf").exists(), reason="Falta MOON_GOLDEN_DIR con GUIA.pdf")
def test_manifiesto_guia_lectura_exacta():
    import lector_pdf as PDF
    m = PDF.leer_manifiesto((GOLDEN / "GUIA.pdf").read_bytes(), 0)
    assert m is not None
    assert m["vuelo"] == "4701" and m["matricula"] == "HK-4844"
    assert m["pagan"] == 3 and m["bodega_carga_lb"] == 562 and m["pod_carga_lb"] == 322
    assert RV.redondear(RV.carga_a_bordo_kg(m), 0) == 401


